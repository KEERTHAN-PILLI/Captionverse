# Captionverse backend

The backend is a Python FastAPI service. Its `npm start` script is only a short Windows launcher for the Python server; backend dependencies are still installed with pip.

## First-time setup (run once from the repository root)

```powershell
cd C:\Users\Susmitha\Downloads\Captionverse
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt
Copy-Item backend\.env.example backend\.env
```

FFmpeg and FFprobe must be on `PATH`; FFmpeg needs libass and libx264 for video rendering.

## Start the backend

```powershell
cd C:\Users\Susmitha\Downloads\Captionverse\backend
npm start
```

API: http://127.0.0.1:8000
Health: http://127.0.0.1:8000/api/health
API docs: http://127.0.0.1:8000/docs

Settings live in `backend/.env`: `STORAGE_PATH`, `MAX_UPLOAD_MB`, `WHISPER_MODEL`, `WHISPER_DEVICE`, and `WHISPER_COMPUTE_TYPE`, `WHISPER_CPU_THREADS`, and `WHISPER_BEAM_SIZE`. Data and model files stay local under `storage/` by default.

## Translated dubbing

The editor's **Dub & translate** action creates a rendered MP4 with independently selected English or Telugu subtitles and speech. By default, Captionverse uses local CPU int8 ONNX builds of AI4Bharat IndicTrans2 for English↔Indic and Indic↔Indic translation. The first translation downloads the models (about 1 GB total) under `storage/models`; later translation runs locally without a service key, usage quota, or internet connection. Install dependencies with `pip install -r backend\requirements.txt`, then restart the API. `LIBRETRANSLATE_URL` remains an optional override for a compatible translator that supports your selected languages. Speech synthesis uses Edge TTS and requires internet access. Speech timing follows caption segments, and the export replaces the original audio. Review translated subtitle and speech text before rendering.

Run tests from the repository root:

```powershell
.\.venv\Scripts\python.exe -m pytest backend\tests -q
```

Transcription uses one CPU worker, caches the Whisper model while the backend is running, and reports a live remaining-time estimate after speech processing begins. The estimate is based on measured progress and may change as the clip is analyzed.
