"""Tests for the /api/upscale and provider-configuration routes."""

import base64
import io
import json

import pytest
from fastapi.testclient import TestClient
from PIL import Image, PngImagePlugin

import app.routes.config as config_routes
import app.routes.generation as generation_routes
from app.config import DEFAULT_UPSCALE_MODEL
from app.main import app

SOURCE_PARAMETERS = "a portrait of a cat, 35mm"
SOURCE_CHUNKS = {
    "parameters": SOURCE_PARAMETERS,
    "generation_data": json.dumps({"model": "krea2", "seed": 42, "prompt": SOURCE_PARAMETERS}),
}
EDIT_CHUNKS = {"edit_data": json.dumps({"model": "qwen_image21", "seed": 7})}


class StubService:
    """Stand-in for LLMService recording upscale calls and returning a PNG labelled with its own edit_data."""

    upscale_model = DEFAULT_UPSCALE_MODEL

    def __init__(self):
        self.calls = []

    async def upscale_image(self, image, width, height, model=None):
        self.calls.append({"size": image.size, "target": (width, height), "model": model})
        return base64.b64encode(png_bytes(width, height, EDIT_CHUNKS)).decode("utf-8")

    async def list_edit_models(self):
        return ["edit-model"]


@pytest.fixture(autouse=True)
def stub_service(monkeypatch):
    stub = StubService()
    monkeypatch.setattr(generation_routes, "create_llm_service", lambda: stub)
    monkeypatch.setattr(config_routes, "create_llm_service", lambda: stub)
    return stub


@pytest.fixture
def output_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(generation_routes, "OUTPUT_DIR", tmp_path)
    return tmp_path


@pytest.fixture
def client():
    return TestClient(app)


def png_bytes(width: int = 64, height: int = 48, chunks: dict[str, str] | None = None) -> bytes:
    buffer = io.BytesIO()
    pnginfo = PngImagePlugin.PngInfo()
    for keyword, value in (chunks or {}).items():
        pnginfo.add_text(keyword, value)
    Image.new("RGB", (width, height)).save(buffer, format="PNG", pnginfo=pnginfo)
    return buffer.getvalue()


def png_upload(width: int = 64, height: int = 48, chunks: dict[str, str] | None = None) -> dict:
    return {"file": ("image.png", png_bytes(width, height, chunks), "image/png")}


def image_info(data_url: str) -> dict:
    """Text metadata as Pillow sees it right after open(), the way metadata readers do it."""
    return Image.open(io.BytesIO(base64.b64decode(data_url.split(",", 1)[1]))).info


class TestUpscaleRoute:
    def test_upscale_returns_data_url_at_the_scaled_size(self, client, stub_service) -> None:
        response = client.post("/api/upscale", files=png_upload(), data={"factor": "2"})

        assert response.status_code == 200
        body = response.json()
        assert (body["factor"], body["width"], body["height"]) == (2.0, 128, 96)
        payload = base64.b64decode(body["image"].split(",", 1)[1])
        assert Image.open(io.BytesIO(payload)).size == (128, 96)
        assert stub_service.calls == [{"size": (64, 48), "target": (128, 96), "model": ""}]

    def test_upscale_uses_configured_factor_when_omitted(self, client, stub_service, monkeypatch) -> None:
        monkeypatch.setattr(generation_routes, "get_providers", lambda: {"upscale_factor": 3.0})

        response = client.post("/api/upscale", files=png_upload())

        assert response.status_code == 200
        assert response.json()["width"] == 192
        assert stub_service.calls[0]["target"] == (192, 144)

    def test_upscale_forwards_selected_model(self, client, stub_service) -> None:
        response = client.post(
            "/api/upscale", files=png_upload(), data={"factor": "1.5", "model": "Some-Edit"}
        )

        assert response.status_code == 200
        assert stub_service.calls[0]["model"] == "Some-Edit"

    def test_upscale_saves_to_gallery_only_when_asked(self, client, output_dir) -> None:
        client.post("/api/upscale", files=png_upload(), data={"factor": "2"})
        assert list(output_dir.iterdir()) == []

        response = client.post(
            "/api/upscale", files=png_upload(), data={"factor": "2", "save": "true"}
        )

        assert response.status_code == 200
        saved = list(output_dir.iterdir())
        assert len(saved) == 1
        assert saved[0].name.startswith("upscaled-2x-")
        assert saved[0].suffix == ".png"

    @pytest.mark.parametrize("factor", ["0", "0.5", "4.5", "-2"])
    def test_upscale_rejects_factor_out_of_range(self, client, stub_service, factor) -> None:
        response = client.post("/api/upscale", files=png_upload(), data={"factor": factor})

        assert response.status_code == 400
        assert stub_service.calls == []

    def test_upscale_rejects_file_that_is_not_an_image(self, client, stub_service) -> None:
        response = client.post(
            "/api/upscale",
            files={"file": ("notes.txt", b"definitely not a png", "text/plain")},
            data={"factor": "2"},
        )

        assert response.status_code == 400
        assert stub_service.calls == []


class TestUpscaleMetadata:
    def test_upscaled_image_keeps_the_prompt_of_the_image_it_came_from(self, client) -> None:
        response = client.post("/api/upscale", files=png_upload(chunks=SOURCE_CHUNKS), data={"factor": "2"})

        info = image_info(response.json()["image"])
        assert info["parameters"] == SOURCE_PARAMETERS
        assert json.loads(info["generation_data"])["seed"] == 42

    def test_upscale_records_what_it_did(self, client) -> None:
        response = client.post("/api/upscale", files=png_upload(chunks=SOURCE_CHUNKS), data={"factor": "2"})

        assert json.loads(image_info(response.json()["image"])["upscale_data"]) == {
            "factor": 2.0,
            "model": DEFAULT_UPSCALE_MODEL,
            "source_width": 64,
            "source_height": 48,
        }

    def test_upscale_names_the_selected_model(self, client) -> None:
        response = client.post(
            "/api/upscale", files=png_upload(), data={"factor": "2", "model": "Some-Edit"}
        )

        assert json.loads(image_info(response.json()["image"])["upscale_data"])["model"] == "Some-Edit"

    def test_saved_upscale_carries_the_metadata(self, client, output_dir) -> None:
        client.post("/api/upscale", files=png_upload(chunks=SOURCE_CHUNKS), data={"factor": "2", "save": "true"})

        saved = next(iter(output_dir.iterdir()))
        info = Image.open(saved).info
        assert info["parameters"] == SOURCE_PARAMETERS
        assert "upscale_data" in info

    def test_the_edit_route_labels_its_own_pass_and_wins(self, client) -> None:
        stale = {**SOURCE_CHUNKS, "edit_data": json.dumps({"model": "from-1998"})}
        response = client.post("/api/upscale", files=png_upload(chunks=stale), data={"factor": "2"})

        info = image_info(response.json()["image"])
        assert json.loads(info["edit_data"])["model"] == "qwen_image21"
        assert info["parameters"] == SOURCE_PARAMETERS

    def test_upscaling_an_image_without_metadata_still_reports_the_upscale(self, client) -> None:
        response = client.post("/api/upscale", files=png_upload(), data={"factor": "2"})

        info = image_info(response.json()["image"])
        assert "upscale_data" in info
        assert "parameters" not in info

    def test_upscaling_an_upscale_keeps_the_original_prompt(self, client) -> None:
        first = client.post("/api/upscale", files=png_upload(chunks=SOURCE_CHUNKS), data={"factor": "2"}).json()
        second_upload = {"file": ("image.png", base64.b64decode(first["image"].split(",", 1)[1]), "image/png")}

        response = client.post("/api/upscale", files=second_upload, data={"factor": "2"})

        info = image_info(response.json()["image"])
        assert info["parameters"] == SOURCE_PARAMETERS
        assert json.loads(info["upscale_data"])["source_width"] == 128


class TestUpscaleModelsRoute:
    def test_upscale_models_lists_edit_capable_models(self, client, stub_service) -> None:
        response = client.get("/api/config/upscale-models")

        assert response.status_code == 200
        assert response.json() == {"models": ["edit-model"]}


class TestProviderSave:
    def test_saving_providers_requires_llm_fields(self, client) -> None:
        response = client.post("/api/config/providers", json={"providers": {"llm_endpoint": "http://x"}})

        assert response.status_code == 422
