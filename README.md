# Captionverse

**A Universe Beyond Words.** Captionverse is a local-first, Telugu-first video captioning platform. This repository is the Phase 1 foundation: a branded responsive landing page and a documented FastAPI health endpoint. Speech processing, upload, editing and export are planned phases and are not represented as working features yet.

## Stack
- Frontend: React, Vite, Lucide
- Backend: FastAPI, Uvicorn
- Initial mode: local development; no paid services or external AI calls

## Run locally (Windows PowerShell)

Backend, in one terminal:
```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt
uvicorn app.main:app --app-dir backend --reload
```
API health: http://127.0.0.1:8000/api/health · OpenAPI: http://127.0.0.1:8000/docs

Frontend, in another terminal:
```powershell
cd frontend
npm install
npm run dev
```
Open http://localhost:5173.

## Branch workflow
- `develop` is the default branch for ongoing work and verification.
- `main` is the production branch. Do not develop or release directly from it.
- Release changes through a pull request from `develop` to `main` after verification and owner approval.
- Production deployment is not configured; `dev.captionverse.com` and `captionverse.com` remain placeholders.

## Roadmap
See `docs/architecture.md` for the initial architecture and phased implementation. Never commit secrets, uploaded media, generated artifacts, or model weights.
