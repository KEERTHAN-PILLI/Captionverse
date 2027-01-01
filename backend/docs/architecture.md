# Architecture and delivery plan

## Implemented in the local MVP
The React/Vite client includes a landing page, local project dashboard, upload flow, editor, caption preview/timeline, manual edit controls, custom script alignment (including DOCX extraction), caption style controls, subtitle download, and video render. The FastAPI service validates media with FFprobe, stores project metadata and captions in SQLite, stores media locally, runs Faster Whisper on CPU, and renders with FFmpeg/libass. API docs are at `/docs`.

Recognized word timestamps are grouped into short caption segments while individual word times and confidence are retained under each segment. Custom scripts use Unicode normalized exact sequence matching. Only words actually matched to the transcript can be applied, and unmatched spoken words are retained. Roman Telugu keeps spoken English words as written and transliterates Telugu-script words into conversational Latin spelling (for example, ?iPhone chala bagundhi?). Whisper receives mixed Telugu-English verbatim-transcription guidance. Output accuracy remains model-dependent and has not been evaluated against native-speaker references. Caption styles include font size, color, weight, opacity, and position; the FFmpeg render uses the saved project style.

## Module boundaries
- `frontend/`: landing, dashboard, upload flow, editor, preview and export UI.
- `backend/`: validation, project APIs, local storage, transcription, alignment, and rendering orchestration.
- `backend/tests/`: API tests for health, upload validation, caption persistence, script alignment, subtitle export, and MP4 rendering.
- `.github/workflows/validate.yml`: build and API validation for pushes and pull requests to `develop` and `main`.

## Local processing and privacy
FFmpeg probes the video and extracts mono 16 kHz audio. Faster Whisper defaults to `small`, CPU, and int8, with models cached under `storage/models`. Whisper timing is stored per word and grouped for subtitle display. Video paths are opaque generated names, validated against the storage directory, and subprocesses use argument arrays rather than shell commands. Files are limited by `MAX_UPLOAD_MB` and duration is capped at eight hours. Data remains on the device; no remote AI APIs are called.

## Quality and known limits
Automated API tests use locally generated synthetic clips and verify API behavior and rendering. The separate short English speech check verified the installed model produces timestamped words; that is not a Telugu accuracy evaluation. No measured accuracy claims are made. Telugu alignment quality, mixed-language preservation, Roman Telugu normalization, long-video resource use, and multi-accent accuracy need a manually reviewed dataset before production claims.

## Remaining roadmap
- Accessibility review and cross-browser/manual-device testing.
- Telugu reference-corpus evaluation and native-speaker Roman Telugu normalization.
- Multi-speaker labels, custom dictionaries, style templates, animations, undo/redo, and autosave recovery.
- Production hardening, authentication, separate hosted environments, branch protection, and independent deployments.
