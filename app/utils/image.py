"""Image processing utilities."""

import base64
import io
import zlib
from collections.abc import Iterator

from PIL import Image

from app.config import MAX_LLM_IMAGE_PIXELS

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def resize_image_for_llm(
    image: Image.Image, max_pixels: int = MAX_LLM_IMAGE_PIXELS
) -> Image.Image:
    """
    Resize image to no more than max_pixels while preserving aspect ratio.
    Does not upscale smaller images.
    """
    width, height = image.size
    current_pixels = width * height

    # Don't upscale if already below the limit
    if current_pixels <= max_pixels:
        return image

    # Calculate new dimensions preserving aspect ratio
    new_width = int(width * (max_pixels / current_pixels) ** 0.5)
    new_height = int(height * (max_pixels / current_pixels) ** 0.5)

    # Ensure dimensions are at least 1
    new_width = max(1, new_width)
    new_height = max(1, new_height)

    return image.resize((new_width, new_height), Image.Resampling.LANCZOS)


def encode_image_to_base64(image: Image.Image) -> str:
    """Encode a PIL Image to base64 string."""
    buffered = io.BytesIO()
    image.save(buffered, format="PNG")
    return base64.b64encode(buffered.getvalue()).decode("utf-8")


def _png_chunk(chunk_type: bytes, payload: bytes) -> bytes:
    framing = chunk_type + payload
    return len(payload).to_bytes(4, "big") + framing + zlib.crc32(framing).to_bytes(4, "big")


def _png_text_chunk(keyword: str, value: str) -> bytes:
    try:
        return _png_chunk(b"tEXt", keyword.encode("latin-1") + b"\x00" + value.encode("latin-1"))
    except UnicodeEncodeError:
        # tEXt is latin-1 only; an uncompressed iTXt keeps other scripts verbatim.
        return _png_chunk(b"iTXt", keyword.encode("latin-1") + b"\x00" * 5 + value.encode("utf-8"))


def _iter_png_chunks(image_bytes: bytes) -> Iterator[tuple[str, bytes, int]]:
    """Walk the chunk chain; Pillow cannot reach text after IDAT without decoding the bitmap."""
    if not image_bytes.startswith(PNG_SIGNATURE):
        return

    position = len(PNG_SIGNATURE)
    while position + 12 <= len(image_bytes):
        length = int.from_bytes(image_bytes[position : position + 4], "big")
        payload = image_bytes[position + 8 : position + 8 + length]
        if len(payload) != length:
            return
        yield image_bytes[position + 4 : position + 8].decode("latin-1"), payload, position
        position += 12 + length


def _decode_text_chunk(chunk_type: str, payload: bytes) -> tuple[str, str] | None:
    keyword, _, rest = payload.partition(b"\x00")
    try:
        if chunk_type == "tEXt":
            return keyword.decode("latin-1"), rest.decode("latin-1", "replace")

        # iTXt: keyword, compression flag, method, language, translated keyword, text.
        if chunk_type != "iTXt" or len(rest) < 2:
            return None
        compressed = rest[0]
        _, _, rest = rest[2:].partition(b"\x00")
        _, _, text = rest.partition(b"\x00")
        if compressed:
            text = zlib.decompress(text)
        return keyword.decode("latin-1"), text.decode("utf-8", "replace")
    except (ValueError, zlib.error):
        return None


def png_text_chunks(image_bytes: bytes) -> dict[str, str]:
    """The generation endpoint writes the prompt to `parameters` and the sampling settings to `generation_data`."""
    texts: dict[str, str] = {}
    for chunk_type, payload, _ in _iter_png_chunks(image_bytes):
        if chunk_type in ("tEXt", "iTXt"):
            decoded = _decode_text_chunk(chunk_type, payload)
            if decoded:
                texts[decoded[0]] = decoded[1]
    return texts


def add_png_text_chunks(image_bytes: bytes, chunks: dict[str, str]) -> bytes:
    """Add text before IDAT, where readers that only call `Image.open()` look; keywords already in the image win."""
    existing: set[str] = set()
    insert_at = None
    for chunk_type, payload, offset in _iter_png_chunks(image_bytes):
        if insert_at is None and chunk_type == "IDAT":
            insert_at = offset
        if chunk_type in ("tEXt", "iTXt"):
            existing.add(payload.partition(b"\x00")[0].decode("latin-1", "replace"))
        elif chunk_type == "IEND" and insert_at is None:
            insert_at = offset

    if insert_at is None:
        return image_bytes

    additions = b"".join(
        _png_text_chunk(keyword, value)
        for keyword, value in chunks.items()
        if keyword not in existing
    )
    if not additions:
        return image_bytes

    return image_bytes[:insert_at] + additions + image_bytes[insert_at:]
