# Architecture and delivery plan

## Phase 1 foundation
The React/Vite client is static and responsive. The FastAPI service exposes `/api/health` and OpenAPI documentation. The browser calls no paid service. The local backend is the boundary for future uploads and processing.

## Planned module boundaries
- `frontend/`: landing, dashboard, upload flow, editor, preview and export UI.
- `backend/`: validation, project APIs, job lifecycle, local storage policy and rendering orchestration.
- `ai-engine/` (future): speech recognition, VAD, timestamp alignment, Telugu transliteration and dictionaries behind replaceable interfaces.
- `tests/` (future): API, processing, synchronization, browser and Telugu reference evaluation suites.

## Local processing direction
Use FFmpeg for media probing/audio extraction and Faster Whisper as an optional CPU-capable transcription backend. Keep model choice and storage paths configurable. Validate file content, size and duration, generate safe opaque storage names, and never pass user supplied strings to a shell. Investigate Telugu-compatible alignment on a manually annotated corpus before claiming word-level accuracy. Roman Telugu needs evaluation with native speakers and a normalization dictionary. Unclear dialogue should remain marked as uncertain.

## Environments and release
`develop` is the integration and testing branch; `main` is production. Keep secrets and media outside Git. Add independent environment variables, storage locations and deployment workflows when hosting is selected. Promote only a reviewed, verified `develop` commit through a pull request. This repository does not yet configure deployments or branch protection.

## Roadmap
1. Foundation: responsive identity, API health, env and docs.
2. Secure local upload and metadata extraction.
3. Real CPU transcription and observable job status.
4. Telugu/Roman Telugu handling and evaluation.
5. Timestamped subtitle editing and script alignment.
6. Preview, style, history and autosave.
7. Subtitle and rendered video export.
8. Automated quality, accessibility and resource checks.
