# Captionverse

**A Universe Beyond Words.** Captionverse is a local-first, Telugu-first video captioning platform. The current MVP includes a landing page and project dashboard, secure local video upload and validation, CPU transcription with Faster Whisper, timed caption editing, script matching, customizable caption styling, video preview, subtitle downloads, and FFmpeg caption rendering.

## Stack
- Frontend: React, Vite, Lucide
- Backend: FastAPI, SQLite, FFmpeg, Faster Whisper
- Speech recognition and rendering run locally; no paid services are required. The model downloads on first use. Uploaded videos and project records stay in local storage.

## Requirements
- Node.js 20.19+ or 22.12+
- Python 3.10+
- FFmpeg and FFprobe on PATH, with libass and libx264 enabled

## Run locally (Windows PowerShell)

Backend, in one terminal:
```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt
Copy-Item .env.example .env
# Add your FFmpeg install directory here if ffmpeg.exe is not already on PATH.
$env:PATH = "C:\ffmpeg\bin;$env:PATH"
uvicorn app.main:app --app-dir backend --reload
```
API: http://127.0.0.1:8000 Â· OpenAPI: http://127.0.0.1:8000/docs

Frontend, in another terminal:
```powershell
cd frontend
npm ci
npm run dev
```
Open http://localhost:5173.

On the first transcription, Faster Whisper downloads the selected model (default `small`) into `storage/models`. Configure `WHISPER_MODEL`, `WHISPER_DEVICE`, `WHISPER_COMPUTE_TYPE`, `STORAGE_PATH`, and `MAX_UPLOAD_MB` with environment variables. CPU transcription can take several minutes per video. The local worker processes one video at a time.

## Working features
- Landing page and searchable local project dashboard with rename and delete.
- Upload MP4, MOV, MKV, WEBM, M4V, or AVI. Checks size, real video/audio streams, duration, and FFprobe integrity.
- Faster Whisper local speech recognition, automatic language detection, Telugu, English, Telugu to English, and Roman Telugu output.
- Word timestamps grouped into readable caption segments; confidence scores where available.
- Video playback with live caption preview, timeline navigation, text and start/end timing edits, add/delete captions, and save.
- Paste or load TXT/SRT/VTT/DOCX scripts, align matching words to spoken timestamps, inspect unmatched script/audio words, and optionally apply only matched corrections.
- Download SRT or VTT. Render and download a playable MP4 with burned-in captions using FFmpeg.
- Backend API with OpenAPI docs and GitHub Actions checks for frontend build and backend tests.

## Known limitations
Roman Telugu uses normalized ITRANS transliteration, including common spoken forms, and still needs native-speaker evaluation before it can be considered conversationally polished. Script matching is exact after Unicode word normalization, not phonetic fuzzy matching. Multi-speaker identification, rich styling/templates/animations, undo/redo, custom dictionaries, account management, and cloud deployments are not implemented. This is a single-user local MVP; it does not yet implement authentication or public-deployment security controls. No transcription accuracy percentage is claimed.

## Branch workflow
- `develop` is the working branch for features and verification.
- `main` is production. Promote through a reviewed pull request only after verification and owner approval.
- Hosting and production deployments are not configured.
