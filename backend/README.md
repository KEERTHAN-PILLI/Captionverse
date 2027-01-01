# Captionverse backend

This folder contains the FastAPI service, SQLite project storage, video validation, local speech recognition, script alignment, subtitle exports, and FFmpeg rendering. The API serves the frontend; OpenAPI docs are available at `/docs`.

## Run independently (Windows PowerShell)

From the repository root:

```powershell
cd C:\Users\Susmitha\Downloads\Captionverse
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt
Copy-Item backend\.env.example backend\.env
uvicorn app.main:app --app-dir backend --reload --host 127.0.0.1 --port 8000
```

If `.venv` already exists, skip its creation. FFmpeg and FFprobe must be on `PATH`; FFmpeg needs libass and libx264 for video rendering.

- API: http://127.0.0.1:8000
- Health: http://127.0.0.1:8000/api/health
- API docs: http://127.0.0.1:8000/docs

Backend settings are in `backend/.env`: `STORAGE_PATH`, `MAX_UPLOAD_MB`, `WHISPER_MODEL`, `WHISPER_DEVICE`, and `WHISPER_COMPUTE_TYPE`. Project data, uploaded media, exports, and model files are stored locally under `storage/` by default.

Run API tests from repository root with `python -m pytest backend/tests -q`.

More detail: [architecture](docs/architecture.md) and [frontend/backend connection](docs/frontend-backend.md).
