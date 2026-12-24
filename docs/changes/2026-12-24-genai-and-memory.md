# google-genai instead of the deprecated SDK, dead langchain code removed, malloc arena cap (2026-12-24)

## What
- `main.py`: `_limit_malloc_arenas()` runs before any other import: the same as `MALLOC_ARENA_MAX=2` (glibc), copied from simplequizzer_1 where it already runs in production. Linux only; a `MALLOC_ARENA_MAX` variable on Railway still wins.
- `src/imports.py`: Gemini calls use `google-genai` (`gemini_client(api_key)`, one client per key, reused) instead of the deprecated `google-generativeai`. An empty or blocked answer raises, so the existing retry loop tries again, as the old SDK did. Quota errors still contain "429"/"resource_exhausted", so key cooldown works unchanged.
- Fixes a race: the old `genai.configure()` set the key globally, so two calls at once on different keys could use each other's key.
- Removed unused functions (no callers anywhere): `async_get_llm_with_retry`, `get_llm_with_retry`, `get_llm_with_key` (langchain) and `get_gemini_with_key`.
- `src/image_processing.py`: sends the image bytes with their real type (PNG, WebP or JPEG; it always said PNG).
- `requirements.txt`: `google-genai>=1.20.0` in place of `google-generativeai` and `langchain-google-genai`.
- `tests/test_gemini_calls.py`: the first tests in this repo (fake client, no network).

## Why
- Railway bills memory (about $1 a month per 100 MB held). On 8 vCPUs glibc can keep up to 64 malloc arenas, so memory freed after a busy moment stays counted. Two arenas let it go back to the OS. Expected effect: lower memory after peaks; no behaviour change.
- `google-generativeai` is deprecated by Google; the other bots already use `google-genai`.

## How to test
- `python3 -m pytest tests/test_gemini_calls.py -q`: 10 passed (text, temperature and model passed through; empty answer retried; quota error recognised; one client per key; image type; image errors reported). `import main` OK.
- Not tested against the real Gemini API from here: after deploy, make one quiz from text and one from a photo.
- After deploy: `railway metrics -s 2_dmtt_quizzer --since 7d --memory` a week later, compared with the week before (median and p95).

## Rollback
- Revert this commit and push. Or, without a deploy, set the Railway variable `MALLOC_ARENA_MAX=8` (the variable wins over the code).
