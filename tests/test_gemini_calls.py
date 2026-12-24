"""Gemini calls on google-genai (google-generativeai is deprecated). No network: a fake client.

Run: python3 -m pytest tests/test_gemini_calls.py -q
"""
import asyncio
from types import SimpleNamespace

import pytest

import src.imports as imports
from src import image_processing


class FakeModels:
    def __init__(self, text="ok", error=None):
        self.text, self.error, self.calls = text, error, []

    def generate_content(self, model, contents, config=None):
        self.calls.append(SimpleNamespace(model=model, contents=contents, config=config))
        if self.error:
            raise self.error
        return SimpleNamespace(text=self.text)


@pytest.fixture
def fake(monkeypatch):
    models = FakeModels()
    keys = []

    def client(api_key):
        keys.append(api_key)
        return SimpleNamespace(models=models)

    monkeypatch.setattr(imports, "gemini_client", client)
    monkeypatch.setattr(imports, "MIN_API_INTERVAL", 0)
    return models, keys


def test_safe_call_returns_text_with_model_and_temperature(fake):
    models, keys = fake
    out = asyncio.run(imports.safe_gemini_call("KEY_A", "gemini-2.5-flash", "hi", "1", timeout=5))
    assert out == "ok" and keys == ["KEY_A"]
    call = models.calls[0]
    assert call.model == "gemini-2.5-flash" and call.contents == "hi"
    assert call.config.temperature == imports.DEFAULT_TEMPERATURE


def test_empty_response_raises_so_the_caller_retries(fake):
    models, _ = fake
    models.text = ""
    with pytest.raises(ValueError):
        asyncio.run(imports.safe_gemini_call("KEY_A", "m", "hi", timeout=5))


def test_quota_error_text_is_still_recognised(fake, monkeypatch):
    """The retry loop matches error text; google-genai's 429 still says RESOURCE_EXHAUSTED."""
    models, _ = fake
    models.error = RuntimeError("429 RESOURCE_EXHAUSTED. {'error': {'code': 429}}")
    monkeypatch.setattr(imports, "get_api_key_for_user", lambda uid: ("KEY_A", "1"))
    monkeypatch.setattr(asyncio, "sleep", _no_sleep)
    assert asyncio.run(imports.async_generate_content_with_retry("hi", user_id=None, max_attempts=2)) is None
    assert len(models.calls) == 2


async def _no_sleep(_):
    return None


def test_one_client_per_key():
    a1 = imports.gemini_client("KEY_A")
    assert imports.gemini_client("KEY_A") is a1
    assert imports.gemini_client("KEY_B") is not a1


@pytest.mark.parametrize("head,mime", [
    (b"\x89PNG\r\n\x1a\n" + b"0" * 8, "image/png"),
    (b"RIFF\x00\x00\x00\x00WEBP", "image/webp"),
    (b"\xff\xd8\xff\xe0" + b"0" * 8, "image/jpeg"),
    (b"", "image/jpeg"),
])
def test_image_mime_type(head, mime):
    assert image_processing.image_mime_type(head) == mime


def test_image_text_sends_the_image_bytes(fake, monkeypatch):
    models, _ = fake
    models.text = "  hello  "
    monkeypatch.setattr(imports, "get_api_key_for_user", lambda uid: ("KEY_A", "1"))
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 16
    ok, text, err = asyncio.run(image_processing.process_image_file(png, user_id=1))
    assert (ok, text, err) == (True, "hello", None)
    part = models.calls[0].contents[0]
    assert part.inline_data.mime_type == "image/png" and part.inline_data.data == png


def test_image_error_is_reported_not_raised(fake, monkeypatch):
    models, _ = fake
    models.error = RuntimeError("boom")
    monkeypatch.setattr(imports, "get_api_key_for_user", lambda uid: ("KEY_A", "1"))
    ok, text, _ = asyncio.run(image_processing.process_image_file(b"\xff\xd8\xff", user_id=1))
    assert ok is False and "boom" in text
