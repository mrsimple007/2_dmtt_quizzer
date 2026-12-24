# Changelog

## 2026-12-24

### Changed
- 🔁 Gemini calls use `google-genai` (the old `google-generativeai` SDK is deprecated); fixes a race where calls at the same time could use another key; photos are sent with their real type. Unused langchain code and dependency removed; malloc arena cap at startup. See `docs/changes/2026-12-24-genai-and-memory.md`.
