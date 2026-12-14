"""Configuration routes."""

from fastapi import APIRouter, HTTPException

from app.config import get_providers, save_providers
from app.models import (
    ConfigResponse,
    ModelListResponse,
    ProviderSaveRequest,
    ProviderSaveResponse,
)
from app.services.llm import create_llm_service
from app.utils import handle_api_errors

router = APIRouter(prefix="/api/config", tags=["config"])


@router.get("/providers", response_model=ConfigResponse)
@handle_api_errors
async def get_config_providers() -> ConfigResponse:
    """Get the providers section of the configuration."""
    return ConfigResponse(providers=get_providers())


@router.post("/providers", response_model=ProviderSaveResponse)
@handle_api_errors
async def save_config_providers(request: ProviderSaveRequest) -> ProviderSaveResponse:
    """Save/update the providers section of the configuration. Applies immediately and persists to file."""
    providers = request.providers.model_dump()

    # Save to file (also updates in-memory via save_providers)
    save_providers(providers)

    return ProviderSaveResponse(providers=providers)


@router.get("/models", response_model=ModelListResponse)
@handle_api_errors
async def get_llm_models() -> ModelListResponse:
    """Fetch available LLM models from the configured LLM endpoint."""
    providers = get_providers()
    llm_endpoint = providers.get("llm_endpoint", "")

    if not llm_endpoint:
        raise HTTPException(status_code=400, detail="LLM endpoint not configured")

    llm_service = create_llm_service()
    models = await llm_service.list_models()
    return ModelListResponse(models=models)


@router.get("/upscale-models", response_model=ModelListResponse)
@handle_api_errors
async def get_upscale_models() -> ModelListResponse:
    """List the edit-capable models offered by the endpoint, which is what upscaling runs on."""
    providers = get_providers()

    if not providers.get("llm_endpoint", ""):
        raise HTTPException(status_code=400, detail="LLM endpoint not configured")

    llm_service = create_llm_service()
    return ModelListResponse(models=await llm_service.list_edit_models())
