"""Image generation routes."""

import base64
import io
import json
import time

from fastapi import APIRouter, File, Form, HTTPException, UploadFile

from app.config import (
    DEFAULT_UPSCALE_FACTOR,
    MAX_UPSCALE_FACTOR,
    MIN_UPSCALE_FACTOR,
    OUTPUT_DIR,
    PRESETS_DIR,
    PROFILES_DIR,
    get_providers,
)
from app.models import AnalyzeResponse, GenerateResponse, UpscaleResponse
from app.services.llm import create_llm_service
from app.services.preset import get_preset
from app.services.profile import get_profile
from app.utils import (
    PresetManager,
    ProfileManager,
    add_png_text_chunks,
    handle_api_errors,
    png_text_chunks,
)
from app.utils.image import Image

router = APIRouter(prefix="/api", tags=["generation"])


def _save_output_image(image_base64: str, filename: str) -> None:
    """Write base64 image data, data-URL prefix tolerated, into the output folder."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    try:
        image_bytes = base64.b64decode(image_base64)
    except ValueError:
        image_bytes = base64.b64decode(image_base64.split(",", 1)[-1])
    (OUTPUT_DIR / filename).write_bytes(image_bytes)


async def _read_image(file: UploadFile) -> tuple[bytes, Image.Image]:
    """Decode an upload as RGB and keep its bytes; anything undecodable is rejected."""
    data = await file.read()
    try:
        image = Image.open(io.BytesIO(data)).convert("RGB")
    except Exception:
        raise HTTPException(status_code=400, detail="Uploaded file is not a valid image") from None
    if image.width < 16 or image.height < 16:
        raise HTTPException(status_code=400, detail="Uploaded image is too small to upscale")
    return data, image


def _carry_provenance(
    image_base64: str, source_bytes: bytes, *, factor: float, model: str, source_size: tuple[int, int]
) -> str:
    """Re-attach the prompt and settings of the image being upscaled; the edit route describes only its own pass."""
    chunks = png_text_chunks(source_bytes) | {
        "upscale_data": json.dumps(
            {
                "factor": factor,
                "model": model,
                "source_width": source_size[0],
                "source_height": source_size[1],
            }
        )
    }
    encoded = add_png_text_chunks(base64.b64decode(image_base64), chunks)
    return base64.b64encode(encoded).decode("utf-8")


@router.get("/profiles")
@handle_api_errors
async def list_profiles() -> dict:
    """List all available profiles."""
    manager = ProfileManager(PROFILES_DIR)
    return {"profiles": manager.list_profiles()}


@router.get("/presets")
@handle_api_errors
async def list_presets() -> dict:
    """List all available presets."""
    manager = PresetManager(PRESETS_DIR)
    return {"presets": manager.list_presets()}


@router.post("/analyze", response_model=AnalyzeResponse)
@handle_api_errors
async def analyze_image(
    file: UploadFile = File(...),
    profile: str = Form(...),
) -> AnalyzeResponse:
    """
    Analyze uploaded image and return generation prompt.
    Uses the specified profile configuration.
    """
    profile_config = get_profile(profile)
    _, image = await _read_image(file)

    llm_service = create_llm_service()
    result = await llm_service.analyze_image(image, profile_config["extraction_prompt"])

    if result.get("status") != "OK":
        error_reason = result.get("error_reason", result.get("prompt", "Could not analyze image"))
        raise HTTPException(status_code=400, detail=error_reason)

    return AnalyzeResponse(prompt=result["prompt"])


@router.post("/generate", response_model=GenerateResponse)
@handle_api_errors
async def generate_image(
    prompt: str = Form(...),
    preset: str = Form(...),
    width: int = Form(1024),
    height: int = Form(1024),
    seed: int = Form(-1),
    upscale: bool = Form(False),
    save: bool = Form(False),
) -> GenerateResponse:
    """Generate image from prompt using the OpenAI-compatible endpoint.

    Uses the specified preset for the non-changing generation parameters;
    prompt, seed, width, height and upscale are filled from the request. The
    concrete width/height are computed by the client from the preset's
    `target_megapixels` and the selected aspect ratio; the server accepts them
    as given. Optionally saves the image to the output folder.
    """
    if not prompt:
        raise HTTPException(status_code=400, detail="No prompt provided")

    preset_params = get_preset(preset)

    llm_service = create_llm_service()
    image_base64 = await llm_service.generate_image(
        prompt=prompt,
        seed=seed,
        width=width,
        height=height,
        upscale=upscale,
        preset_params=preset_params,
    )

    if save:
        timestamp = int(time.time() * 1000)
        _save_output_image(image_base64, f"{preset}-{timestamp}.png")

    return GenerateResponse(image=f"data:image/png;base64,{image_base64}")


@router.post("/upscale", response_model=UpscaleResponse)
@handle_api_errors
async def upscale_image(
    file: UploadFile = File(...),
    factor: float | None = Form(None),
    model: str = Form(""),
    save: bool = Form(False),
) -> UpscaleResponse:
    """Upscale an uploaded image with an edit model at the requested or configured factor."""
    if factor is None:
        factor = get_providers().get("upscale_factor") or DEFAULT_UPSCALE_FACTOR

    if not MIN_UPSCALE_FACTOR <= factor <= MAX_UPSCALE_FACTOR:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Upscale factor must be between {MIN_UPSCALE_FACTOR:g} "
                f"and {MAX_UPSCALE_FACTOR:g}"
            ),
        )

    source_bytes, image = await _read_image(file)
    width = round(image.width * factor)
    height = round(image.height * factor)

    llm_service = create_llm_service()
    image_base64 = await llm_service.upscale_image(image, width, height, model=model)
    image_base64 = _carry_provenance(
        image_base64,
        source_bytes,
        factor=factor,
        model=model or llm_service.upscale_model,
        source_size=image.size,
    )

    if save:
        timestamp = int(time.time() * 1000)
        _save_output_image(image_base64, f"upscaled-{factor:g}x-{timestamp}.png")

    return UpscaleResponse(
        image=f"data:image/png;base64,{image_base64}", factor=factor, width=width, height=height
    )
