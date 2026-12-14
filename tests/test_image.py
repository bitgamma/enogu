"""Tests for image utilities."""

import io

from PIL import Image, PngImagePlugin

from app.config import MAX_LLM_IMAGE_PIXELS
from app.utils import (
    add_png_text_chunks,
    encode_image_to_base64,
    png_text_chunks,
    resize_image_for_llm,
)


class TestResizeImageForLLM:
    """Tests for image resizing for LLM processing."""

    def test_no_resize_below_limit(self) -> None:
        """Images below the pixel limit should not be resized."""
        img = Image.new("RGB", (100, 100))  # 10,000 pixels
        result = resize_image_for_llm(img)
        assert result.size == (100, 100)

    def test_resize_above_limit(self) -> None:
        """Images above the pixel limit should be resized."""
        img = Image.new("RGB", (2000, 2000))  # 4,000,000 pixels
        result = resize_image_for_llm(img)
        assert result.size[0] * result.size[1] <= MAX_LLM_IMAGE_PIXELS

    def test_preserve_aspect_ratio(self) -> None:
        """Resizing should preserve aspect ratio."""
        img = Image.new("RGB", (2000, 1000))  # 2:1 ratio
        result = resize_image_for_llm(img)
        # Check that the ratio is approximately preserved
        original_ratio = img.size[0] / img.size[1]
        result_ratio = result.size[0] / result.size[1]
        assert abs(original_ratio - result_ratio) < 0.01

    def test_minimum_dimensions(self) -> None:
        """Resized dimensions should be at least 1x1."""
        img = Image.new("RGB", (10000, 1))  # Very narrow
        result = resize_image_for_llm(img)
        assert result.size[0] >= 1
        assert result.size[1] >= 1


class TestEncodeImageToBase64:
    """Tests for image encoding to base64."""

    def test_encode_returns_string(self) -> None:
        img = Image.new("RGB", (100, 100), color="red")
        result = encode_image_to_base64(img)
        assert isinstance(result, str)

    def test_encode_is_valid_base64(self) -> None:
        import base64

        img = Image.new("RGB", (100, 100), color="blue")
        result = encode_image_to_base64(img)
        # Should not raise - validates it's proper base64
        base64.b64decode(result)


def png_with(chunks: dict[str, str] | None = None) -> bytes:
    buffer = io.BytesIO()
    pnginfo = PngImagePlugin.PngInfo()
    for keyword, value in (chunks or {}).items():
        pnginfo.add_text(keyword, value)
    Image.new("RGB", (8, 8), color="teal").save(buffer, format="PNG", pnginfo=pnginfo)
    return buffer.getvalue()


class TestPngTextChunks:
    def test_pillow_written_text_is_read_back(self) -> None:
        assert png_text_chunks(png_with({"parameters": "a cat", "seed": "42"})) == {
            "parameters": "a cat",
            "seed": "42",
        }

    def test_compressed_itxt_is_decompressed(self) -> None:
        buffer = io.BytesIO()
        pnginfo = PngImagePlugin.PngInfo()
        pnginfo.add_itxt("parameters", "a very long prompt " * 40, zip=True)
        Image.new("RGB", (8, 8)).save(buffer, format="PNG", pnginfo=pnginfo)

        assert png_text_chunks(buffer.getvalue())["parameters"] == "a very long prompt " * 40

    def test_bytes_that_are_not_a_png_have_no_text(self) -> None:
        assert png_text_chunks(b"GIF89a-not-a-png") == {}


class TestAddPngTextChunks:
    def test_pixels_are_untouched(self) -> None:
        source = png_with()

        result = add_png_text_chunks(source, {"parameters": "a cat"})

        assert Image.open(io.BytesIO(result)).tobytes() == Image.open(io.BytesIO(source)).tobytes()

    def test_text_lands_before_the_image_data_where_readers_look(self) -> None:
        result = add_png_text_chunks(png_with(), {"parameters": "a cat"})

        # Pillow parses text while opening only if it precedes IDAT; no load() call here.
        assert Image.open(io.BytesIO(result)).info["parameters"] == "a cat"

    def test_existing_keywords_are_not_overwritten(self) -> None:
        result = add_png_text_chunks(png_with({"parameters": "original"}), {"parameters": "impostor"})

        assert png_text_chunks(result) == {"parameters": "original"}

    def test_compressed_itxt_also_blocks_its_keyword(self) -> None:
        buffer = io.BytesIO()
        pnginfo = PngImagePlugin.PngInfo()
        pnginfo.add_itxt("parameters", "original " * 40, zip=True)
        Image.new("RGB", (8, 8)).save(buffer, format="PNG", pnginfo=pnginfo)

        assert add_png_text_chunks(buffer.getvalue(), {"parameters": "impostor"}) == buffer.getvalue()

    def test_latin1_text_is_written_as_text(self) -> None:
        result = add_png_text_chunks(png_with(), {"parameters": "café"})

        assert png_text_chunks(result)["parameters"] == "café"
        assert b"tEXt" in result

    def test_other_scripts_survive_as_itxt(self) -> None:
        result = add_png_text_chunks(png_with(), {"parameters": "猫、日本語、🎨"})

        assert png_text_chunks(result)["parameters"] == "猫、日本語、🎨"
        assert Image.open(io.BytesIO(result)).info["parameters"] == "猫、日本語、🎨"

    def test_non_png_bytes_are_returned_unchanged(self) -> None:
        assert add_png_text_chunks(b"RIFF....WEBPVP8 ", {"parameters": "a cat"}) == b"RIFF....WEBPVP8 "

    def test_truncated_png_is_returned_unchanged(self) -> None:
        truncated = png_with({"parameters": "a cat"})[:60]

        assert add_png_text_chunks(truncated, {"seed": "1"}) == truncated

    def test_nothing_is_added_when_everything_already_exists(self) -> None:
        source = png_with({"parameters": "original"})

        assert add_png_text_chunks(source, {"parameters": "impostor"}) == source
