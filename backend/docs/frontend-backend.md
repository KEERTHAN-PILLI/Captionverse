# Frontend and backend responsibilities

Captionverse has two independent applications in one repository. They have separate dependencies, start commands, and responsibilities. The browser client does not read the database or video files directly; it uses the FastAPI HTTP API.

## Frontend: `frontend/`

**Technology:** React, Vite, and Lucide.  
**Purpose:** the website and creator experience.

The frontend owns:

- Landing page and project dashboard.
- Video selection and upload form.
- Language and output mode controls.
- Project editor, playback, caption timeline, and caption editing.
- Script text/file selection and alignment results display.
- Caption style controls.
- SRT, VTT, and rendered-video download actions.

Run it from the `frontend` directory with `npm ci` and `npm run dev -- --host 127.0.0.1`. Vite serves it at `http://localhost:5173`.

The API origin is read from `VITE_API_URL`; it defaults to `http://127.0.0.1:8000`. Put a local override in `frontend/.env`. `frontend/.env.example` shows the default.

## Backend: `backend/`

**Technology:** Python, FastAPI, SQLite, Faster Whisper, and FFmpeg.  
**Purpose:** data, media processing, and API behavior.

The backend owns:

- Project metadata and caption persistence in SQLite.
- Video validation, local storage, and media serving.
- Audio extraction and local speech transcription.
- Word timestamps, language handling, and Roman Telugu conversion.
- Custom script matching and DOCX text extraction.
- SRT/VTT generation and styled MP4 rendering.
- API validation, error responses, and OpenAPI documentation.

Run it from the repository root after activating `.venv` and installing `backend/requirements.txt`: `uvicorn app.main:app --app-dir backend --reload --host 127.0.0.1 --port 8000`. It serves the API at `http://127.0.0.1:8000`; docs are at `/docs`.

Backend settings are read from `backend/.env`: `STORAGE_PATH`, `MAX_UPLOAD_MB`, `WHISPER_MODEL`, `WHISPER_DEVICE`, and `WHISPER_COMPUTE_TYPE`, `WHISPER_CPU_THREADS`, and `WHISPER_BEAM_SIZE`. Local database, videos, generated files, and cached models live under `storage/`, which Git ignores.

## How the pieces connect

```mermaid
flowchart LR
  Browser[React frontend<br/>localhost:5173] -->|HTTP requests| API[FastAPI backend<br/>127.0.0.1:8000]
  API --> DB[(SQLite projects and captions)]
  API --> Files[Local uploaded videos]
  API --> AI[Faster Whisper on CPU]
  API --> Media[FFmpeg audio and video processing]
```

The frontend uploads a video to the backend. The backend validates it and stores it locally. Transcription and rendering run on the backend machine. Project data and generated captions come back to the frontend through API responses.

## Run and verify independently

Start the backend first in Terminal 1. Start the frontend in Terminal 2. Each process can be stopped with `Ctrl+C` in its own terminal.

```powershell
# Terminal 1, repository root
.\.venv\Scripts\Activate.ps1
uvicorn app.main:app --app-dir backend --reload --host 127.0.0.1 --port 8000

# Terminal 2, frontend directory
cd frontend
npm run dev -- --host 127.0.0.1
```

Check the backend at `http://127.0.0.1:8000/api/health` and open the website at `http://localhost:5173`.

## Code placement rule

- Website layout, browser controls, and UI state belong in `frontend/`.
- API routes, validation, database access, AI processing, and FFmpeg work belong in `backend/`.
- Shared API and architecture notes live in `backend/docs/`.
- Do not place server secrets or uploaded media in frontend files or Git.
