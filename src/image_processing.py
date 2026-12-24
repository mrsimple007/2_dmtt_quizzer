import os
import logging
import asyncio
from typing import Tuple, Optional
from src import GOOGLE_API_KEY

logger = logging.getLogger(__name__)


def image_mime_type(data: bytes) -> str:
    """The image type from its first bytes (Telegram photos are JPEG; files can be PNG or WebP)."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"

async def process_image_file(image_bytes: bytes, user_id: Optional[int] = None) -> Tuple[bool, str, Optional[str]]:
    try:
        from google.genai import types as genai_types
        from src.imports import get_api_key_for_user, gemini_client, GEMINI_MODELS
        import random

        
        api_key, key_num = get_api_key_for_user(user_id)
        model_name = random.choice(GEMINI_MODELS)
        
        logger.info(f"[IMAGE] Using model {model_name}, key {key_num}")

        def _sync_call():
            response = gemini_client(api_key).models.generate_content(
                model=model_name,
                contents=[
                    genai_types.Part.from_bytes(data=image_bytes, mime_type=image_mime_type(image_bytes)),
                    "Extract all text from this image. Return only the extracted text, nothing else.",
                ],
            )
            return response.text

        loop = asyncio.get_event_loop()
        text = await asyncio.wait_for(loop.run_in_executor(None, _sync_call), timeout=60.0)

        if not text or not text.strip():
            return False, "No text found in image.", None

        return True, text.strip(), None

    except Exception as e:
        logger.error(f"[IMAGE] Error in image processing: {e}")
        return False, f"Error processing image: {e}", None