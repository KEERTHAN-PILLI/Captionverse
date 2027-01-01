# Captionverse frontend

This folder contains the browser application: React screens, project dashboard, video upload UI, editor, script alignment controls, caption styling, and download actions. The frontend communicates with the API; it does not access SQLite, uploaded files, or AI models directly.

## Run independently (Windows PowerShell)

```powershell
cd C:\Users\Susmitha\Downloads\Captionverse\frontend
npm ci
npm run dev -- --host 127.0.0.1
```

Open http://localhost:5173. The API defaults to `http://127.0.0.1:8000`. Override it in `frontend/.env` with `VITE_API_URL` if the backend uses another address. `frontend/.env.example` shows the default.

For a production bundle, run `npm run build` in this folder.
