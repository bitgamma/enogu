"""Tests for the /api/upscale and provider-configuration routes."""

import base64
import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import app.routes.config as config_routes
import app.routes.generation as generation_routes
from app.config import DEFAULT_UPSCALE_MODEL
from app.main import app


class StubService:
    """Stand-in for LLMService recording upscale calls and returning a real PNG."""

    upscale_model = DEFAULT_UPSCALE_MODEL

    def __init__(self):
        self.calls = []

    async def upscale_image(self, image_bytes, width, height, model=None, content_type="image/png"):
        self.calls.append(
            {
                "bytes": image_bytes,
                "size": Image.open(io.BytesIO(image_bytes)).size,
                "target": (width, height),
                "model": model,
                "content_type": content_type,
            }
        )
        buffer = io.BytesIO()
        Image.new("RGB", (width, height)).save(buffer, format="PNG")
        return base64.b64encode(buffer.getvalue()).decode("utf-8")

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


def png_bytes(width: int = 64, height: int = 48) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height)).save(buffer, format="PNG")
    return buffer.getvalue()


def png_upload(width: int = 64, height: int = 48) -> dict:
    return {"file": ("image.png", png_bytes(width, height), "image/png")}


class TestUpscaleRoute:
    def test_upscale_returns_data_url_at_the_scaled_size(self, client, stub_service) -> None:
        response = client.post("/api/upscale", files=png_upload(), data={"factor": "2"})

        assert response.status_code == 200
        body = response.json()
        assert (body["factor"], body["width"], body["height"]) == (2.0, 128, 96)
        payload = base64.b64decode(body["image"].split(",", 1)[1])
        assert Image.open(io.BytesIO(payload)).size == (128, 96)
        assert stub_service.calls[0]["size"] == (64, 48)
        assert stub_service.calls[0]["target"] == (128, 96)

    def test_upscale_forwards_the_uploaded_bytes_unchanged(self, client, stub_service) -> None:
        # The endpoint carries the image's own text metadata through, so anything
        # we re-encode here is metadata the saved file loses.
        source = png_bytes()

        response = client.post(
            "/api/upscale",
            files={"file": ("image.png", source, "image/png")},
            data={"factor": "2"},
        )

        assert response.status_code == 200
        assert stub_service.calls[0]["bytes"] == source
        assert stub_service.calls[0]["content_type"] == "image/png"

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


class TestUpscaleModelsRoute:
    def test_upscale_models_lists_edit_capable_models(self, client, stub_service) -> None:
        response = client.get("/api/config/upscale-models")

        assert response.status_code == 200
        assert response.json() == {"models": ["edit-model"]}


class TestProviderSave:
    def test_saving_providers_requires_llm_fields(self, client) -> None:
        response = client.post("/api/config/providers", json={"providers": {"llm_endpoint": "http://x"}})

        assert response.status_code == 422
