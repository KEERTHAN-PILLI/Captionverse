# Captionverse

**A Universe Beyond Words.** Captionverse is a local-first, Telugu-first video captioning application.

## Project layout

```text
Captionverse/
├── frontend/                 React and Vite website
│   ├── src/                  Screens, editor, and browser-side interactions
│   └── .env.example          Frontend API URL
├── backend/                  FastAPI service and Python dependencies
│   ├── app/main.py           API, projects, transcription, script alignment, exports
│   └── tests/                Backend API tests
├── docs/                     Architecture and setup notes
├── storage/                  Local database, uploads, and AI model cache (git-ignored)
├── .env.example              Backend and local processing configuration
└── .github/workflows/        Frontend build and backend validation
```

The frontend and backend are separate applications in the same Git repository. The frontend runs in the browser and makes HTTP requests to the backend API. The backend owns projects, uploaded media, the database, speech recognition, script alignment, subtitle files, and video rendering.

See [Frontend and backend guide](docs/frontend-backend.md) for responsibilities and the request flow.

## Run each application separately (Windows PowerShell)

Requirements: Node.js 20.19+ or 22.12+, Python 3.10+, FFmpeg and FFprobe on `PATH` (with libass and libx264 enabled).

**Terminal 1 — backend** (run from the repository root):

```powershell
cd C:\Users\Susmitha\Downloads\Captionverse
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt
Copy-Item .env.example .env
uvicorn app.main:app --app-dir backend --reload --host 127.0.0.1 --port 8000
```

If the virtual environment already exists, skip `py -m venv .venv`. If PowerShell says `ffmpeg` is not found, add your FFmpeg `bin` folder to `PATH` before starting Uvicorn.

Backend API: http://127.0.0.1:8000  
Interactive API docs: http://127.0.0.1:8000/docs

**Terminal 2 — frontend:**

```powershell
cd C:\Users\Susmitha\Downloads\Captionverse\frontend
npm ci
npm run dev -- --host 127.0.0.1
```

Website: http://localhost:5173

Set `VITE_API_URL` in `frontend/.env` only if the backend is running somewhere other than `http://127.0.0.1:8000`. Backend settings such as `WHISPER_MODEL`, `WHISPER_DEVICE`, `WHISPER_COMPUTE_TYPE`, `STORAGE_PATH`, and `MAX_UPLOAD_MB` go in the repository-root `.env` file.

## Features currently implemented

- Project dashboard, video upload and validation, rename, duplicate, and delete.
- Local Faster Whisper transcription with word timestamps and confidence where available.
- Telugu, English, automatic language detection, Telugu-to-English translation, and normalized Roman Telugu output.
- Video preview, editable captions and timing, custom script matching (TXT/SRT/VTT/DOCX), and caption appearance controls.
- SRT/VTT subtitle downloads and FFmpeg MP4 rendering with the saved caption style.

## Current limits

Roman Telugu needs native-speaker review. Script matching uses exact Unicode-normalized words. Multi-speaker labels, custom dictionaries, animation templates, undo/redo, and autosave recovery remain future work. Telugu transcription quality has not been measured against a manually reviewed reference set. Hosting, authentication, and production deployment are not configured.

## Git workflow

Develop and verify changes on `develop`. Keep `main` for approved production releases. Merge only through the approved pull request process; production deployment is not configured yet.
