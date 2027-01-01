# Captionverse

Captionverse is split into two application folders in this repository:

- [`frontend/`](frontend/README.md) — React and Vite website, project dashboard, upload UI, and caption editor.
- [`backend/`](backend/README.md) — FastAPI API, local project/video storage, transcription, script alignment, subtitle exports, and FFmpeg rendering.

The browser frontend calls the backend API over HTTP. Both run independently in separate terminals. Start the backend first, then the frontend.

**Backend — Terminal 1, from repository root:**

```powershell
cd C:\Users\Susmitha\Downloads\Captionverse
.\.venv\Scripts\Activate.ps1
uvicorn app.main:app --app-dir backend --reload --host 127.0.0.1 --port 8000
```

**Frontend — Terminal 2:**

```powershell
cd C:\Users\Susmitha\Downloads\Captionverse\frontend
npm run dev -- --host 127.0.0.1
```

Open http://localhost:5173. Setup and install instructions are in each folder's README. Backend API docs: http://127.0.0.1:8000/docs.

Only the application folders contain app code. Root files support Git, documentation links, and GitHub Actions. `develop` is the development branch; `main` is reserved for approved releases.
