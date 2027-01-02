import difflib
import importlib.util
from io import BytesIO
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from starlette.background import BackgroundTask
from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = Path(__file__).resolve().parents[1]
load_dotenv(BACKEND_DIR / ".env")
if not (BACKEND_DIR / ".env").exists():
    load_dotenv(ROOT / ".env")
STORE = Path(os.getenv("STORAGE_PATH", ROOT / "storage")).resolve()
UPLOADS = STORE / "uploads"
DB_PATH = STORE / "captionverse.sqlite3"
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "500"))
ALLOWED = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"}
DEFAULT_STYLE = {"font_size": 30, "font_color": "#FFFFFF", "highlight_color": "#A78BFA", "font_family": "Arial", "background_opacity": 72, "position": "bottom", "bold": True}
DB_LOCK = threading.RLock()
JOB_LOCK = threading.Lock()
MODEL_CACHE_LOCK = threading.Lock()
MODEL_CACHE = {}
SHRUTI_MODEL_REVISION = "a048972e06043f1f569c00e01f54481a88580436"

def get_whisper_model():
    model_name = os.getenv("WHISPER_MODEL", "small")
    device = os.getenv("WHISPER_DEVICE", "cpu")
    compute_type = os.getenv("WHISPER_COMPUTE_TYPE", "int8")
    cpu_threads = int(os.getenv("WHISPER_CPU_THREADS", str(min(os.cpu_count() or 4, 6))))
    key = (model_name, device, compute_type, cpu_threads)
    with MODEL_CACHE_LOCK:
        if key not in MODEL_CACHE:
            from faster_whisper import WhisperModel
            MODEL_CACHE[key] = WhisperModel(
                model_name, device=device, compute_type=compute_type,
                cpu_threads=cpu_threads, download_root=str(STORE / "models"),
            )
        return MODEL_CACHE[key]


def recover_interrupted_jobs():
    with DB_LOCK, connect() as db:
        db.execute("""UPDATE projects SET status='uploaded', progress=0,
            stage='Ready to retry transcription', error=NULL, eta_seconds=NULL, updated_at=?
            WHERE status IN ('queued','processing')
               OR (status='failed' AND error LIKE 'The local transcription worker handles one video at a time%')""", (now(),))
        db.commit()


@asynccontextmanager
async def lifespan(app):
    init_db()
    recover_interrupted_jobs()
    yield

app = FastAPI(title="Captionverse API", version="0.2.0", description="Local-first Telugu subtitle creation platform", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

class ProjectUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=160)
    language: Optional[str] = None
    mode: Optional[str] = None
    style: Optional[dict] = None

class CaptionUpdate(BaseModel):
    captions: list[dict]

class ScriptAlignment(BaseModel):
    script: str = Field(min_length=1, max_length=30000)
    apply_matches: bool = False


class DubRender(BaseModel):
    source_language: str = Field(default="auto", pattern="^(auto|en|te|hi)$")
    subtitle_language: str = Field(pattern="^(en|te)$")
    audio_language: str = Field(pattern="^(en|te)$")
    voice: str = Field(min_length=1, max_length=120)
    style: str = Field(default="natural", pattern="^(natural|bright|calm|energetic)$")
    captions: list[dict] = Field(min_length=1, max_length=3000)
    subtitle_captions: Optional[list[dict]] = None
    audio_captions: Optional[list[dict]] = None


class DubTranslate(BaseModel):
    source_language: str = Field(default="auto", pattern="^(auto|en|te|hi)$")
    subtitle_language: str = Field(pattern="^(en|te)$")
    audio_language: str = Field(pattern="^(en|te)$")
    captions: list[dict] = Field(min_length=1, max_length=500)


def now():
    return datetime.now(timezone.utc).isoformat()


def connect():
    STORE.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=15)
    db.row_factory = sqlite3.Row
    return db


def init_db():
    with DB_LOCK, connect() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS projects (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, original_name TEXT NOT NULL,
            file_path TEXT NOT NULL, mime_type TEXT NOT NULL, size_bytes INTEGER NOT NULL,
            duration REAL NOT NULL DEFAULT 0, width INTEGER, height INTEGER,
            language TEXT NOT NULL DEFAULT 'te', mode TEXT NOT NULL DEFAULT 'native',
            status TEXT NOT NULL DEFAULT 'uploaded', progress INTEGER NOT NULL DEFAULT 0,
            stage TEXT NOT NULL DEFAULT 'Ready to transcribe', error TEXT,
            captions TEXT NOT NULL DEFAULT '[]', style TEXT NOT NULL DEFAULT '{}', eta_seconds INTEGER, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        )""")
        columns = {row["name"] for row in db.execute("PRAGMA table_info(projects)").fetchall()}
        if "style" not in columns:
            db.execute("ALTER TABLE projects ADD COLUMN style TEXT NOT NULL DEFAULT '{}' ")
        if "eta_seconds" not in columns:
            db.execute("ALTER TABLE projects ADD COLUMN eta_seconds INTEGER")
        db.commit()


def row_project(row):
    data = dict(row)
    data["captions"] = json.loads(data["captions"])
    data["style"] = {**DEFAULT_STYLE, **json.loads(data.get("style") or "{}")}
    data["media_url"] = f"/api/projects/{data['id']}/media"
    return data


def get_project(project_id):
    with DB_LOCK, connect() as db:
        row = db.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Project not found")
    return row_project(row)


def executable(name):
    found = shutil.which(name)
    if not found:
        raise RuntimeError(f"{name} is required. Install FFmpeg and add it to PATH.")
    return found


def romanize_telugu(text):
    from indic_transliteration import sanscript
    from indic_transliteration.sanscript import transliterate

    def romanize(match):
        value = transliterate(match.group(0), sanscript.TELUGU, sanscript.ITRANS).lower()
        value = "".join(char for char in unicodedata.normalize("NFKD", value) if not unicodedata.combining(char))
        value = re.sub(r"\belaa\b", "ela", value)
        value = re.sub(r"\bchaalaa\b", "chala", value)
        value = re.sub(r"\bbaagumdi\b", "bagundhi", value)
        value = re.sub(r"\bbaagundi\b", "bagundhi", value)
        value = re.sub(r"\bbagumdi\b", "bagundhi", value)
        return re.sub(r"\bhay\b", "Hi", value)

    return re.sub(r"[\u0c00-\u0c7f]+", romanize, text)


def group_timed_words(words, duration, romanize=False):
    """Turn model word records into editable captions without losing word timing."""
    captions, group = [], []

    def flush():
        if not group:
            return
        caption_words = [dict(word) for word in group]
        text = " ".join(word["text"] for word in caption_words).strip()
        if romanize:
            text = romanize_telugu(text)
            for word in caption_words:
                word["text"] = romanize_telugu(word["text"])
        confidences = [word["confidence"] for word in caption_words if word.get("confidence") is not None]
        start = max(0.0, float(caption_words[0]["start"]))
        end = min(duration, max(float(caption_words[-1]["end"]), start + .02))
        captions.append({"id": uuid.uuid4().hex[:10], "start": start, "end": end,
                         "text": text, "confidence": round(sum(confidences) / len(confidences), 3) if confidences else None,
                         "speaker": None, "words": caption_words})
        group.clear()

    for source in words:
        text = str(source.get("word", source.get("text", ""))).strip()
        if not text:
            continue
        start, end = float(source["start"]), float(source["end"])
        token = {"text": text, "start": start, "end": end,
                 "confidence": round(float(source.get("probability", source.get("confidence", 0.0))), 3)}
        group_text = " ".join(word["text"] for word in group)
        if group and (start - group[-1]["end"] > .75 or len(group_text) + len(text) > 36 or len(group) >= 6):
            flush()
        group.append(token)
    flush()
    return captions


def get_shruti_model():
    key = ("shruti-telugu", SHRUTI_MODEL_REVISION)
    with MODEL_CACHE_LOCK:
        if key not in MODEL_CACHE:
            os.environ["CACTUS_TELEMETRY"] = "0"
            os.environ["NEEDLE_TELEMETRY"] = "0"
            os.environ["DO_NOT_TRACK"] = "1"
            from cactus import Whistle
            from huggingface_hub import hf_hub_download
            model_dir = STORE / "models" / "shruti-telugu"
            model_dir.mkdir(parents=True, exist_ok=True)
            for filename in ("shruti-telugu.cact", "config.json"):
                hf_hub_download("udgamlabs/shruti-telugu", filename=filename,
                                revision=SHRUTI_MODEL_REVISION, local_dir=str(model_dir))
            MODEL_CACHE[key] = Whistle(weights=str(model_dir / "shruti-telugu.cact"))
        return MODEL_CACHE[key]


INDICTRANS_MODELS = {
    "indic-indic": ("hari31416/indictrans2-indic-indic-dist-320M-ONNX-int8", "b04956dee2f2a3e06e44bf09f8d654a6b81af99a", "indictrans2-indic-indic-int8"),
    "indic-en": ("hari31416/indictrans2-indic-en-dist-200M-ONNX-int8", "a7ecdc0ba73148c6e1d051ca372332471d8aff4f", "indictrans2-indic-en-int8"),
    "en-indic": ("hari31416/indictrans2-en-indic-dist-200M-ONNX-int8", "1eaa43a3fb76f382f1b22c76e56f6ab4926ad68b", "indictrans2-en-indic-int8"),
}
INDICTRANS_MODEL_FILES = (
    "encoder_model.onnx", "encoder_model.onnx.data", "decoder_model.onnx",
    "decoder_shared.onnx.data", "decoder_with_past_model.onnx", "tokenizer_src.json",
    "tokenizer_tgt.json", "tokenizer_meta.json", "translate.py",
)


def local_translation_status():
    installed = all(importlib.util.find_spec(name) is not None for name in ("onnxruntime", "tokenizers", "IndicTransToolkit"))
    downloaded = all(
        all((STORE / "models" / directory / name).is_file() for name in INDICTRANS_MODEL_FILES)
        for _, _, directory in INDICTRANS_MODELS.values()
    )
    if os.getenv("LIBRETRANSLATE_URL", "").strip():
        return {"provider": "LibreTranslate", "ready": True, "message": "Using the configured translation service."}
    if not installed:
        return {"provider": "local IndicTrans2", "ready": False, "message": "Install the local translation dependencies with pip install -r backend/requirements.txt."}
    if downloaded:
        return {"provider": "local IndicTrans2", "ready": True, "message": "Local IndicTrans2 is ready. Translation runs on this computer without an API quota."}
    return {"provider": "local IndicTrans2", "ready": True, "message": "The first translations download local English↔Indic and Indic↔Indic models (about 1 GB total); later translations run on this computer without an API quota."}


def get_indictrans_model(direction):
    model_id, revision, directory = INDICTRANS_MODELS[direction]
    model_dir = STORE / "models" / directory
    key = ("indictrans2-onnx-int8", direction, revision)
    with MODEL_CACHE_LOCK:
        if key not in MODEL_CACHE:
            if not all(importlib.util.find_spec(name) is not None for name in ("onnxruntime", "tokenizers", "IndicTransToolkit")):
                raise RuntimeError("Local translation dependencies are missing. Install backend requirements and restart the API.")
            from huggingface_hub import snapshot_download
            model_dir.mkdir(parents=True, exist_ok=True)
            snapshot_download(
                repo_id=model_id, revision=revision,
                local_dir=str(model_dir),
                allow_patterns=["encoder_model.onnx", "encoder_model.onnx.data", "decoder_model.onnx",
                                "decoder_shared.onnx.data", "decoder_with_past_model.onnx", "tokenizer_src.json",
                                "tokenizer_tgt.json", "tokenizer_meta.json", "generation_config.json", "translate.py"],
            )
            runtime_path = model_dir / "translate.py"
            # Import only the toolkit's compiled text processor. Its package
            # __init__ also imports a PyTorch collator that this ONNX runtime
            # does not need and which is not compatible with Transformers 5.
            toolkit_spec = importlib.util.find_spec("IndicTransToolkit")
            if not toolkit_spec or not toolkit_spec.submodule_search_locations:
                raise RuntimeError("IndicTransToolkit is not installed.")
            package_path = Path(next(iter(toolkit_spec.submodule_search_locations)))
            package = sys.modules.get("IndicTransToolkit")
            if package is None or not hasattr(package, "IndicProcessor"):
                package = __import__("types").ModuleType("IndicTransToolkit")
                package.__path__ = [str(package_path)]
                package.__spec__ = toolkit_spec
                sys.modules["IndicTransToolkit"] = package
                processor_path = next(package_path.glob("processor*.pyd"), None)
                if processor_path is None:
                    raise RuntimeError("IndicTransToolkit processor is not installed for this Python version.")
                processor_spec = importlib.util.spec_from_file_location("IndicTransToolkit.processor", processor_path)
                if not processor_spec or not processor_spec.loader:
                    raise RuntimeError("Could not load the IndicTrans text processor.")
                processor_module = importlib.util.module_from_spec(processor_spec)
                sys.modules[processor_spec.name] = processor_module
                processor_spec.loader.exec_module(processor_module)
                package.IndicProcessor = processor_module.IndicProcessor
            spec = importlib.util.spec_from_file_location("captionverse_indictrans_runtime", runtime_path)
            if not spec or not spec.loader:
                raise RuntimeError("Could not load the local IndicTrans runtime.")
            runtime = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(runtime)
            MODEL_CACHE[key] = runtime.IndicTransONNX(str(model_dir))
        return MODEL_CACHE[key]


def detect_local_source_language(text):
    if re.search(r"[\u0c00-\u0c7f]", text):
        return "tel_Telu"
    if re.search(r"[\u0900-\u097f]", text):
        return "hin_Deva"
    if re.search(r"[A-Za-z]", text):
        return "eng_Latn"
    raise HTTPException(422, "Could not identify Hindi, English, or Telugu from this caption. Choose the source language manually.")


def translate_local(text, target_language, source_language="auto"):
    source_codes = {"hi": "hin_Deva", "en": "eng_Latn", "te": "tel_Telu"}
    target_codes = {"en": "eng_Latn", "te": "tel_Telu"}
    source = source_codes.get(source_language) or detect_local_source_language(text)
    target = target_codes[target_language]
    if source == target:
        return text
    direction = "en-indic" if source == "eng_Latn" else "indic-en" if target == "eng_Latn" else "indic-indic"
    try:
        return get_indictrans_model(direction).translate(text, src_lang=source, tgt_lang=target, max_new_tokens=128)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(503, f"Local IndicTrans2 could not translate this caption: {str(exc)[:300]}") from exc


def probe(path):
    result = subprocess.run([executable("ffprobe"), "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height", "-of", "json", str(path)], capture_output=True, text=True, timeout=30, check=True)
    data = json.loads(result.stdout)
    duration = float(data.get("format", {}).get("duration") or 0)
    video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    audio = any(s.get("codec_type") == "audio" for s in data.get("streams", []))
    if not video:
        raise ValueError("This file does not contain a video stream.")
    if not audio:
        raise ValueError("No audio track was found in this video.")
    if duration <= 0 or duration > 8 * 60 * 60:
        raise ValueError("Video duration is invalid or exceeds the 8 hour limit.")
    return duration, video.get("width"), video.get("height")


@app.get("/api/health")
def health():
    try:
        import faster_whisper  # noqa: F401
        transcription = "available"
    except ImportError:
        transcription = "not_installed"
    return {"status": "ok", "service": "captionverse-api", "version": "0.2.0", "transcription": transcription}

@app.get("/")
def root():
    return {"service": "Captionverse API", "status": "ok", "website": "http://127.0.0.1:5173", "api_docs": "/docs", "health": "/api/health"}

@app.get("/api/projects")
def projects():
    with DB_LOCK, connect() as db:
        rows = db.execute("SELECT * FROM projects ORDER BY updated_at DESC").fetchall()
    return [row_project(row) for row in rows]

@app.post("/api/projects", status_code=201)
def create_project(file: UploadFile = File(...), language: str = Form("te"), mode: str = Form("native")):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED:
        raise HTTPException(415, f"Unsupported video extension. Use: {', '.join(sorted(ALLOWED))}.")
    if language not in {"te", "en", "auto"} or mode not in {"native", "roman", "english"}:
        raise HTTPException(422, "Invalid language or subtitle mode.")
    UPLOADS.mkdir(parents=True, exist_ok=True)
    project_id = uuid.uuid4().hex
    destination = UPLOADS / f"{project_id}{ext}"
    size = 0
    try:
        with destination.open("xb") as target:
            while chunk := file.file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD_MB * 1024 * 1024:
                    raise HTTPException(413, f"Video exceeds the {MAX_UPLOAD_MB} MB upload limit.")
                target.write(chunk)
        if size == 0:
            raise HTTPException(400, "The uploaded file is empty.")
        duration, width, height = probe(destination)
        original = Path(file.filename or f"video{ext}").name[:240]
        stamp = now()
        with DB_LOCK, connect() as db:
            db.execute("INSERT INTO projects(id,name,original_name,file_path,mime_type,size_bytes,duration,width,height,language,mode,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", (project_id, Path(original).stem or "Untitled video", original, str(destination), file.content_type or "application/octet-stream", size, duration, width, height, language, mode, stamp, stamp))
            db.commit()
        return get_project(project_id)
    except HTTPException:
        destination.unlink(missing_ok=True)
        raise
    except subprocess.CalledProcessError as exc:
        destination.unlink(missing_ok=True)
        raise HTTPException(422, "Could not read this video. It may be corrupted or use an unsupported codec.") from exc
    except (ValueError, RuntimeError) as exc:
        destination.unlink(missing_ok=True)
        raise HTTPException(422, str(exc)) from exc
    except Exception:
        destination.unlink(missing_ok=True)
        raise

@app.get("/api/projects/{project_id}")
def project(project_id: str):
    return get_project(project_id)

@app.patch("/api/projects/{project_id}")
def update_project(project_id: str, patch: ProjectUpdate):
    get_project(project_id)
    changes = patch.model_dump(exclude_none=True)
    if not changes:
        return get_project(project_id)
    if "language" in changes and changes["language"] not in {"te", "en", "auto"}:
        raise HTTPException(422, "Unsupported language.")
    if "mode" in changes and changes["mode"] not in {"native", "roman", "english"}:
        raise HTTPException(422, "Unsupported subtitle mode.")
    if "style" in changes:
        style = {**get_project(project_id)["style"], **changes["style"]}
        try:
            size = int(style.get("font_size", 30))
            opacity = int(style.get("background_opacity", 72))
        except (TypeError, ValueError) as exc:
            raise HTTPException(422, "Caption font size and background opacity must be numbers.") from exc
        if not 18 <= size <= 72 or not re.fullmatch(r"#[0-9a-fA-F]{6}", str(style.get("font_color", ""))) or not re.fullmatch(r"#[0-9a-fA-F]{6}", str(style.get("highlight_color", ""))):
            raise HTTPException(422, "Caption font size or color is invalid.")
        if style.get("position") not in {"top", "middle", "bottom"} or not 0 <= opacity <= 100:
            raise HTTPException(422, "Caption position or background opacity is invalid.")
        if style.get("font_family") not in {"Arial", "Verdana", "Georgia", "Trebuchet MS", "Impact"}:
            raise HTTPException(422, "Choose a supported caption font.")
        style["font_size"] = size
        style["background_opacity"] = opacity
        style["bold"] = bool(style.get("bold", True))
        changes["style"] = json.dumps(style)
    fields = ",".join(f"{key}=?" for key in changes)
    with DB_LOCK, connect() as db:
        db.execute(f"UPDATE projects SET {fields}, updated_at=? WHERE id=?", (*changes.values(), now(), project_id))
        db.commit()
    return get_project(project_id)

@app.delete("/api/projects/{project_id}", status_code=204)
def delete_project(project_id: str):
    item = get_project(project_id)
    with DB_LOCK, connect() as db:
        db.execute("DELETE FROM projects WHERE id=?", (project_id,))
        still_referenced = db.execute("SELECT 1 FROM projects WHERE file_path=? LIMIT 1", (item["file_path"],)).fetchone()
        db.commit()
    (STORE / "thumbnails" / f"{project_id}.jpg").unlink(missing_ok=True)
    if not still_referenced:
        Path(item["file_path"]).unlink(missing_ok=True)
    return Response(status_code=204)

@app.post("/api/projects/{project_id}/duplicate", status_code=201)
def duplicate_project(project_id: str):
    item = get_project(project_id)
    duplicate_id = uuid.uuid4().hex
    stamp = now()
    captions = json.dumps(item["captions"], ensure_ascii=False)
    with DB_LOCK, connect() as db:
        db.execute("""INSERT INTO projects(id,name,original_name,file_path,mime_type,size_bytes,duration,width,height,language,mode,status,progress,stage,captions,style,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (duplicate_id, (item["name"] + " copy")[:160], item["original_name"], item["file_path"], item["mime_type"], item["size_bytes"], item["duration"], item["width"], item["height"], item["language"], item["mode"], "completed" if item["captions"] else "uploaded", 100 if item["captions"] else 0, "Copied project" if item["captions"] else "Ready to transcribe", captions, json.dumps(item["style"]), stamp, stamp))
        db.commit()
    return get_project(duplicate_id)

@app.get("/api/projects/{project_id}/media")
def media(project_id: str):
    item = get_project(project_id)
    path = Path(item["file_path"]).resolve()
    if not path.is_relative_to(UPLOADS.resolve()) or not path.is_file():
        raise HTTPException(404, "Video file not found")
    return FileResponse(path, media_type=item["mime_type"], filename=item["original_name"], content_disposition_type="inline", headers={"Accept-Ranges": "bytes"})

@app.get("/api/projects/{project_id}/thumbnail")
def project_thumbnail(project_id: str):
    item = get_project(project_id)
    source = Path(item["file_path"]).resolve()
    if not source.is_relative_to(UPLOADS.resolve()) or not source.is_file():
        raise HTTPException(404, "Video file not found")
    thumbnail_dir = STORE / "thumbnails"
    thumbnail_dir.mkdir(parents=True, exist_ok=True)
    thumbnail = thumbnail_dir / f"{project_id}.jpg"
    if not thumbnail.is_file():
        stamp = min(1.0, max(0.0, float(item["duration"]) * 0.1))
        temporary = thumbnail_dir / f"{uuid.uuid4().hex}.jpg"
        try:
            result = subprocess.run(
                [executable("ffmpeg"), "-nostdin", "-y", "-ss", str(stamp), "-i", str(source),
                 "-frames:v", "1", "-an", "-vf", "scale='min(640,iw)':-2", "-q:v", "3", str(temporary)],
                capture_output=True, text=True, timeout=60,
            )
            if result.returncode != 0 or not temporary.is_file():
                raise HTTPException(422, "Could not create a preview image from this video.")
            temporary.replace(thumbnail)
        except subprocess.TimeoutExpired as exc:
            temporary.unlink(missing_ok=True)
            raise HTTPException(504, "Video preview generation timed out.") from exc
        finally:
            temporary.unlink(missing_ok=True)
    return FileResponse(thumbnail, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=86400"})


@app.put("/api/projects/{project_id}/captions")
def save_captions(project_id: str, body: CaptionUpdate):
    item = get_project(project_id)
    checked = []
    for index, caption in enumerate(body.captions, 1):
        try:
            start, end = float(caption["start"]), float(caption["end"])
            text = str(caption["text"]).strip()[:2000]
        except (KeyError, TypeError, ValueError):
            raise HTTPException(422, f"Caption {index} has invalid text or timestamps.")
        if not text or start < 0 or end <= start or end > item["duration"] + .1:
            raise HTTPException(422, f"Caption {index} has invalid timing or empty text.")
        checked.append({"id": str(caption.get("id", index)), "start": start, "end": end, "text": text, "confidence": caption.get("confidence"), "speaker": caption.get("speaker"), "words": caption.get("words", []) if isinstance(caption.get("words", []), list) else []})
    checked.sort(key=lambda c: c["start"])
    with DB_LOCK, connect() as db:
        db.execute("UPDATE projects SET captions=?, updated_at=? WHERE id=?", (json.dumps(checked, ensure_ascii=False), now(), project_id))
        db.commit()
    return get_project(project_id)



@app.post("/api/projects/{project_id}/align-script")
def align_script(project_id: str, body: ScriptAlignment):
    item = get_project(project_id)
    text_lines = []
    for line in body.script.splitlines():
        stripped = line.strip()
        if not stripped or stripped.upper() == "WEBVTT" or re.fullmatch(r"\d+", stripped) or "-->" in stripped:
            continue
        text_lines.append(stripped)
    script_words = re.findall(r"[\w]+", " ".join(text_lines), flags=re.UNICODE)
    observed = []
    for caption in item["captions"]:
        for index, word in enumerate(caption.get("words") or []):
            observed.append({"text": word.get("text", ""), "start": word.get("start", caption["start"]), "end": word.get("end", caption["end"]), "caption_id": caption["id"], "word_index": index})
    if len(script_words) > 4000 or len(observed) > 4000:
        raise HTTPException(413, "Script alignment is limited to 4,000 words per pass. Split a longer script into sections.")
    normalize = lambda word: re.sub(r"[^\w]", "", word.casefold(), flags=re.UNICODE)
    matcher = difflib.SequenceMatcher(a=[normalize(word["text"]) for word in observed], b=[normalize(word) for word in script_words], autojunk=False)
    matched, matched_audio, matched_script = [], set(), set()
    blocks = matcher.get_matching_blocks()
    for block in blocks:
        for offset in range(block.size):
            audio_index, script_index = block.a + offset, block.b + offset
            matched_audio.add(audio_index)
            matched_script.add(script_index)
            matched.append({"audio": observed[audio_index]["text"], "script": script_words[script_index], "start": observed[audio_index]["start"], "end": observed[audio_index]["end"]})
    unmatched_script = [word for index, word in enumerate(script_words) if index not in matched_script]
    unmatched_audio = [word["text"] for index, word in enumerate(observed) if index not in matched_audio]
    if body.apply_matches and matched:
        captions = item["captions"]
        caption_index = {caption["id"]: caption for caption in captions}
        for block in blocks:
            for offset in range(block.size):
                word = observed[block.a + offset]
                caption_index[word["caption_id"]]["words"][word["word_index"]]["text"] = script_words[block.b + offset]
        for caption in captions:
            if caption.get("words"):
                caption["text"] = " ".join(word["text"] for word in caption["words"])
        set_job(project_id, item["status"], item["progress"], item["stage"], captions=captions)
        item = get_project(project_id)
    return {"project": item, "alignment": {"matched_count": len(matched), "script_word_count": len(script_words), "audio_word_count": len(observed), "unmatched_script": unmatched_script[:100], "unmatched_audio": unmatched_audio[:100], "matched": matched[:200]}}


@app.post("/api/projects/{project_id}/align-script/file")
def align_script_file(project_id: str, script_file: UploadFile = File(...)):
    get_project(project_id)
    extension = Path(script_file.filename or "").suffix.lower()
    if extension not in {".txt", ".srt", ".vtt", ".docx"}:
        raise HTTPException(415, "Upload a TXT, SRT, VTT, or DOCX script.")
    data = script_file.file.read(2 * 1024 * 1024 + 1)
    if len(data) > 2 * 1024 * 1024:
        raise HTTPException(413, "Script files are limited to 2 MB.")
    try:
        if extension == ".docx":
            from docx import Document
            script = "\n".join(paragraph.text for paragraph in Document(BytesIO(data)).paragraphs)
        else:
            script = data.decode("utf-8-sig")
    except Exception as exc:
        raise HTTPException(422, "Could not read this script file.") from exc
    result = align_script(project_id, ScriptAlignment(script=script))
    return {"script": script, **result}


def set_job(project_id, status, progress, stage, error=None, captions=None, eta_seconds=None):
    with DB_LOCK, connect() as db:
        if captions is None:
            db.execute("UPDATE projects SET status=?,progress=?,stage=?,error=?,eta_seconds=?,updated_at=? WHERE id=?", (status, progress, stage, error, eta_seconds, now(), project_id))
        else:
            db.execute("UPDATE projects SET status=?,progress=?,stage=?,error=?,captions=?,eta_seconds=?,updated_at=? WHERE id=?", (status, progress, stage, error, json.dumps(captions, ensure_ascii=False), eta_seconds, now(), project_id))
        db.commit()


def do_transcribe(project_id):
    acquired = False
    try:
        set_job(project_id, "queued", 2, "Waiting for the local transcription worker")
        JOB_LOCK.acquire()
        acquired = True
        item = get_project(project_id)
        set_job(project_id, "processing", 8, "Extracting audio")
        with tempfile.TemporaryDirectory(prefix="captionverse-") as temp:
            audio = Path(temp) / "audio.wav"
            subprocess.run([executable("ffmpeg"), "-nostdin", "-y", "-i", item["file_path"], "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(audio)], capture_output=True, timeout=3600, check=True)
            use_shruti = item["mode"] in {"native", "roman"} and item["language"] in {"te", "auto"}
            transcription_started = time.monotonic()
            if use_shruti:
                set_job(project_id, "processing", 18, "Loading Telugu-English model (first run downloads about 30 MB)")
                model = get_shruti_model()
                import wave
                all_words, detected_language = [], "te"
                with wave.open(str(audio), "rb") as source:
                    params = source.getparams()
                    frames_per_chunk = 30 * params.framerate
                    chunk_index = 0
                    while True:
                        frames = source.readframes(frames_per_chunk)
                        if not frames:
                            break
                        chunk_path = Path(temp) / f"chunk-{chunk_index}.wav"
                        with wave.open(str(chunk_path), "wb") as chunk_file:
                            chunk_file.setparams(params)
                            chunk_file.writeframes(frames)
                        result = model.transcribe(str(chunk_path), language="te" if item["language"] == "te" else None, word_timestamps=True)
                        detected_language = result.get("language", detected_language)
                        offset = chunk_index * 30
                        all_words.extend({**word, "start": float(word["start"]) + offset, "end": float(word["end"]) + offset} for word in result.get("words", []))
                        processed_audio = min(item["duration"], offset + len(frames) / (params.framerate * params.nchannels * params.sampwidth))
                        progress = min(96, 18 + int(78 * processed_audio / max(item["duration"], .1)))
                        elapsed = time.monotonic() - transcription_started
                        eta_seconds = round(elapsed * max(0.0, item["duration"] - processed_audio) / max(processed_audio, .1))
                        set_job(project_id, "processing", progress, f"Transcribing Telugu-English · {progress}%", eta_seconds=eta_seconds)
                        chunk_index += 1
                captions = group_timed_words(all_words, item["duration"], romanize=item["mode"] == "roman")
                if not all_words:
                    raise RuntimeError("The model did not return timed words. Check the audio or try English translation mode.")
            else:
                set_job(project_id, "processing", 24, "Loading speech model")
                model = get_whisper_model()
                set_job(project_id, "processing", 38, "Transcribing speech")
                language = None if item["language"] == "auto" else item["language"]
                import numpy as np
                waveform = np.fromfile(audio, dtype=np.int16).astype(np.float32) / 32768.0
                task = "translate" if item["mode"] == "english" else "transcribe"
                segments, info = model.transcribe(waveform, language=language, task=task, word_timestamps=True, vad_filter=True, beam_size=1)
                timed_words = []
                for segment in segments:
                    timed_words.extend({"word": word.word.strip(), "start": float(word.start), "end": float(word.end), "probability": float(word.probability)} for word in (segment.words or []) if word.word.strip())
                captions = group_timed_words(timed_words, item["duration"])
                detected_language = info.language
            set_job(project_id, "completed", 100, f"Complete · detected {detected_language.upper()}", captions=captions, eta_seconds=0)
    except Exception as exc:
        set_job(project_id, "failed", 0, "Transcription failed", str(exc)[:1000])
    finally:
        if acquired:
            JOB_LOCK.release()
@app.post("/api/projects/{project_id}/transcribe", status_code=202)
def transcribe(project_id: str, background: BackgroundTasks):
    item = get_project(project_id)
    if item["status"] in {"queued", "processing"}:
        raise HTTPException(409, "This project is already processing.")
    set_job(project_id, "queued", 2, "Queued for local transcription", error=None)
    background.add_task(do_transcribe, project_id)
    return get_project(project_id)

@app.get("/api/projects/{project_id}/export/{format}")
def export_captions(project_id: str, format: str):
    item = get_project(project_id)
    if format not in {"srt", "vtt"}:
        raise HTTPException(404, "Supported subtitle formats are SRT and VTT.")
    def timestamp(seconds):
        ms = max(0, round(seconds * 1000))
        hours, ms = divmod(ms, 3_600_000)
        minutes, ms = divmod(ms, 60_000)
        secs, ms = divmod(ms, 1000)
        return f"{hours:02}:{minutes:02}:{secs:02}{',' if format == 'srt' else '.'}{ms:03}"
    parts = []
    if format == "vtt":
        parts.append("WEBVTT\n")
    for index, caption in enumerate(item["captions"], 1):
        parts.append(f"{index}\n{timestamp(caption['start'])} --> {timestamp(caption['end'])}\n{caption['text']}\n")
    body = "\n".join(parts)
    return Response(body, media_type="text/vtt" if format == "vtt" else "application/x-subrip", headers={"Content-Disposition": f"attachment; filename=\"captionverse-{project_id[:8]}.{format}\""})


@app.get("/api/dubbing/voices")
def dubbing_voices():
    translation = local_translation_status()
    return {
        "translation_configured": translation["ready"],
        "translation_provider": translation["provider"],
        "translation_message": translation["message"],
        "voices": {
            "en": ["en-US-AriaNeural", "en-US-GuyNeural"],
            "te": ["te-IN-ShrutiNeural", "te-IN-MohanNeural"],
        },
        "styles": ["natural", "bright", "calm", "energetic"],
    }


def translate_text(text, target_language, source_language="auto"):
    """Translate one caption using a configured LibreTranslate-compatible service."""
    import urllib.error
    import urllib.parse
    import urllib.request

    endpoint = os.getenv("LIBRETRANSLATE_URL", "").strip().rstrip("/")
    if not endpoint:
        return translate_local(text, target_language, source_language)
    payload = {"q": text, "source": source_language, "target": target_language, "format": "text"}
    api_key = os.getenv("LIBRETRANSLATE_API_KEY", "").strip()
    if api_key:
        payload["api_key"] = api_key
    request = urllib.request.Request(
        endpoint + "/translate", data=urllib.parse.urlencode(payload).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded"}, method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=45) as response:
            result = json.loads(response.read().decode("utf-8"))
        translated = str(result.get("translatedText", "")).strip()
        if not translated:
            raise ValueError("Translation service returned empty text.")
        return translated
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, f"Translation service failed: {str(exc)[:300]}") from exc


def translate_caption_sets(captions, source_language, subtitle_language, audio_language):
    subtitle_result, audio_result = [], []
    for caption in captions:
        def translated(target):
            if source_language != "auto" and source_language == target:
                return caption["text"]
            return translate_text(caption["text"], target, source_language)
        subtitle_text = translated(subtitle_language)
        audio_text = subtitle_text if audio_language == subtitle_language else translated(audio_language)
        subtitle_result.append({**caption, "text": subtitle_text})
        audio_result.append({**caption, "text": audio_text})
    return subtitle_result, audio_result


@app.post("/api/projects/{project_id}/translate-captions")
def translate_captions(project_id: str, body: DubTranslate):
    item = get_project(project_id)
    checked = []
    for index, caption in enumerate(body.captions, 1):
        try:
            start, end = float(caption["start"]), float(caption["end"])
            text = str(caption["text"]).strip()
        except (KeyError, TypeError, ValueError) as exc:
            raise HTTPException(422, f"Caption {index} is invalid.") from exc
        if not text or start < 0 or end <= start or end > item["duration"] + .1:
            raise HTTPException(422, f"Caption {index} has invalid text or timing.")
        checked.append({"id": str(caption.get("id", index)), "start": start, "end": min(end, item["duration"]), "text": text})
    if len(checked) > 500:
        raise HTTPException(413, "Translation preview supports up to 500 caption segments.")
    subtitles, speech = translate_caption_sets(checked, body.source_language, body.subtitle_language, body.audio_language)
    return {"subtitle_captions": subtitles, "audio_captions": speech}


@app.post("/api/projects/{project_id}/dubbed-render")
async def dubbed_render(project_id: str, body: DubRender):
    """Translate captions independently for subtitles and speech, then render a dubbed MP4."""
    item = get_project(project_id)
    if item["status"] != "completed" or not item["captions"]:
        raise HTTPException(409, "Generate captions before creating a dubbed video.")
    if not shutil.which("ffmpeg"):
        raise HTTPException(503, "FFmpeg is required to create a dubbed video.")
    try:
        from edge_tts import Communicate
    except ImportError as exc:
        raise HTTPException(503, "Speech generation is not installed. Install backend requirements and restart the API.") from exc
    if body.voice not in {"en-US-AriaNeural", "en-US-GuyNeural", "te-IN-ShrutiNeural", "te-IN-MohanNeural"}:
        raise HTTPException(422, "Choose a supported English or Telugu voice.")
    source_captions = body.captions
    checked = []
    for index, caption in enumerate(source_captions, 1):
        try:
            start, end = float(caption["start"]), float(caption["end"])
            text = str(caption["text"]).strip()
        except (KeyError, TypeError, ValueError) as exc:
            raise HTTPException(422, f"Caption {index} is invalid.") from exc
        if not text or start < 0 or end <= start or end > item["duration"] + .1:
            raise HTTPException(422, f"Caption {index} has invalid text or timing.")
        checked.append({"id": str(caption.get("id", index)), "start": start, "end": min(end, item["duration"]), "text": text})
    if len(checked) > 500:
        raise HTTPException(413, "Dub exports support up to 500 caption segments per render.")
    if body.subtitle_captions is not None and body.audio_captions is not None:
        if len(body.subtitle_captions) != len(checked) or len(body.audio_captions) != len(checked):
            raise HTTPException(422, "Translated captions must match the source caption count.")
        translated_subtitles, translated_audio = [], []
        for index, source in enumerate(checked):
            sub_text = str(body.subtitle_captions[index].get("text", "")).strip()
            audio_text = str(body.audio_captions[index].get("text", "")).strip()
            if not sub_text or not audio_text:
                raise HTTPException(422, f"Translated caption {index + 1} cannot be empty.")
            translated_subtitles.append({**source, "text": sub_text})
            translated_audio.append({**source, "text": audio_text})
    else:
        translated_subtitles, translated_audio = translate_caption_sets(checked, body.source_language, body.subtitle_language, body.audio_language)

    import tempfile
    from pathlib import Path

    rates = {"natural": "+0%", "bright": "+8%", "calm": "-8%", "energetic": "+14%"}
    export_dir = STORE / "exports"
    export_dir.mkdir(parents=True, exist_ok=True)
    output = export_dir / f"{uuid.uuid4().hex}.mp4"
    try:
        with tempfile.TemporaryDirectory(prefix="captionverse-dub-") as temp_dir:
            temp = Path(temp_dir)
            inputs = ["-i", item["file_path"]]
            filters = []
            labels = []
            for index, caption in enumerate(translated_audio):
                audio_path = temp / f"speech-{index}.mp3"
                await Communicate(caption["text"], body.voice, rate=rates[body.style]).save(str(audio_path))
                inputs += ["-i", str(audio_path)]
                delay = max(0, round(caption["start"] * 1000))
                filters.append(f"[{index + 1}:a]adelay={delay}|{delay},volume=1.0[a{index}]")
                labels.append(f"[a{index}]")
            filters.append(f"{''.join(labels)}amix=inputs={len(labels)}:duration=longest:normalize=0,apad=whole_dur={item['duration']},atrim=duration={item['duration']}[dub]")
            subtitle_file = temp / "translated.ass"
            style = {**DEFAULT_STYLE, **item.get("style", {})}
            color = str(style["font_color"]).lstrip("#")
            ass_color = f"&H00{color[4:6]}{color[2:4]}{color[0:2]}"
            header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {item.get('width') or 1920}
PlayResY: {item.get('height') or 1080}
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{style['font_family']},{int(style['font_size'])},{ass_color},&H000000FF,&HCC000000,&H80000000,{-1 if style['bold'] else 0},0,0,0,100,100,0,0,1,2,0,2,40,40,35,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
            def ass_time(seconds):
                centiseconds = max(0, round(seconds * 100))
                hours, centiseconds = divmod(centiseconds, 360000)
                minutes, centiseconds = divmod(centiseconds, 6000)
                whole, centiseconds = divmod(centiseconds, 100)
                return f"{hours}:{minutes:02}:{whole:02}.{centiseconds:02}"
            lines = []
            for caption in translated_subtitles:
                text = caption["text"].replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\n", "\\N")
                lines.append(f"Dialogue: 0,{ass_time(caption['start'])},{ass_time(caption['end'])},Default,,0,0,0,,{text}")
            subtitle_file.write_text(header + "\n".join(lines) + "\n", encoding="utf-8-sig")
            filter_path = str(subtitle_file.resolve()).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
            filters.append(f"[0:v]subtitles=filename='{filter_path}'[video]")
            cmd = [executable("ffmpeg"), "-nostdin", "-y", *inputs, "-filter_complex", ";".join(filters),
                   "-map", "[video]", "-map", "[dub]", "-c:v", "libx264", "-profile:v", "baseline", "-level", "3.1", "-pix_fmt", "yuv420p", "-preset", "veryfast", "-crf", "21", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(output)]
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=8 * 60 * 60)
            if result.returncode != 0:
                raise RuntimeError(result.stderr[-1200:].strip() or "FFmpeg could not render the dubbed video.")
        safe_name = "".join(char if char.isalnum() or char in "-_ " else "_" for char in item["name"]).strip()[:100] or "captionverse-video"
        return FileResponse(output, media_type="video/mp4", filename=f"{safe_name}-dubbed.mp4", background=BackgroundTask(output.unlink, missing_ok=True))
    except subprocess.TimeoutExpired as exc:
        output.unlink(missing_ok=True)
        raise HTTPException(504, "Dubbed video rendering timed out.") from exc
    except HTTPException:
        output.unlink(missing_ok=True)
        raise
    except Exception as exc:
        output.unlink(missing_ok=True)
        raise HTTPException(422, f"Could not create dubbed video: {str(exc)[:800]}") from exc

@app.post("/api/projects/{project_id}/render")
def render_video(project_id: str):
    item = get_project(project_id)
    if not item["captions"]:
        raise HTTPException(409, "Add or generate captions before rendering the video.")
    export_dir = STORE / "exports"
    export_dir.mkdir(parents=True, exist_ok=True)
    output = export_dir / f"{uuid.uuid4().hex}.mp4"
    try:
        style = {**DEFAULT_STYLE, **item.get("style", {})}
        color = str(style["font_color"]).lstrip("#")
        base_color = f"&H00{color[4:6]}{color[2:4]}{color[0:2]}"
        highlight = str(style["highlight_color"]).lstrip("#")
        active_color = f"&H00{highlight[4:6]}{highlight[2:4]}{highlight[0:2]}"
        back_alpha = round((100 - int(style["background_opacity"])) * 2.55)
        back_color = f"&H{back_alpha:02X}1F0B0D"
        alignment = {"bottom": 2, "middle": 5, "top": 8}[style["position"]]
        with tempfile.TemporaryDirectory(prefix="captionverse-render-") as temp:
            subtitle_file = Path(temp) / "captions.ass"
            header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {item.get('width') or 1920}
PlayResY: {item.get('height') or 1080}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{style['font_family']},{int(style['font_size'])},{active_color},{base_color},&HCC000000,{back_color},{-1 if style['bold'] else 0},0,0,0,100,100,0,0,3,1,0,{alignment},40,40,35,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
            def ass_time(seconds):
                centiseconds = max(0, round(seconds * 100))
                hours, centiseconds = divmod(centiseconds, 360000)
                minutes, centiseconds = divmod(centiseconds, 6000)
                whole, centiseconds = divmod(centiseconds, 100)
                return f"{hours}:{minutes:02}:{whole:02}.{centiseconds:02}"
            dialogue = []
            for caption in item["captions"]:
                def ass_escape(value):
                    return str(value).replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\n", "\\N")
                words = caption.get("words") or []
                if words:
                    pieces = []
                    cursor = float(caption["start"])
                    for word_index, word in enumerate(words):
                        word_start, word_end = float(word.get("start", cursor)), float(word.get("end", cursor + .1))
                        gap_cs = max(0, round((word_start - cursor) * 100))
                        if gap_cs:
                            pieces.append(f"{{\\k{gap_cs}}}")
                        duration_cs = max(1, round(max(.02, word_end - word_start) * 100))
                        pieces.append(f"{{\\kf{duration_cs}}}{ass_escape(word.get('text', ''))}")
                        if word_index < len(words) - 1:
                            pieces.append(" ")
                        cursor = word_end
                    text = "".join(pieces)
                else:
                    text = ass_escape(caption["text"])
                dialogue.append(f"Dialogue: 0,{ass_time(caption['start'])},{ass_time(caption['end'])},Default,,0,0,0,,{text}")
            subtitle_file.write_text(header + "\n".join(dialogue) + "\n", encoding="utf-8-sig")
            # Escape for FFmpeg's filter parser, then pass as an argv item (never through a shell).
            filter_path = str(subtitle_file.resolve()).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
            result = subprocess.run(
                [executable("ffmpeg"), "-nostdin", "-y", "-i", item["file_path"], "-vf", f"subtitles=filename='{filter_path}'",
                 "-map", "0:v:0", "-map", "0:a?", "-c:v", "libx264", "-profile:v", "baseline", "-level", "3.1", "-pix_fmt", "yuv420p",
                 "-preset", "veryfast", "-crf", "21", "-c:a", "aac", "-profile:a", "aac_low",
                 "-b:a", "160k", "-movflags", "+faststart", str(output)],
                capture_output=True, text=True, timeout=8 * 60 * 60,
            )
            if result.returncode != 0:
                detail = result.stderr[-1200:].strip() or "FFmpeg could not render this video."
                raise RuntimeError(detail)
        safe_name = "".join(char if char.isalnum() or char in "-_ " else "_" for char in item["name"]).strip()[:100] or "captionverse-video"
        return FileResponse(output, media_type="video/mp4", filename=f"{safe_name}-captioned.mp4", background=BackgroundTask(output.unlink, missing_ok=True))
    except subprocess.TimeoutExpired as exc:
        output.unlink(missing_ok=True)
        raise HTTPException(504, "Video rendering took longer than the local processing limit.") from exc
    except (RuntimeError, subprocess.CalledProcessError) as exc:
        output.unlink(missing_ok=True)
        raise HTTPException(422, f"Video rendering failed: {str(exc)[:1200]}") from exc
    except Exception:
        output.unlink(missing_ok=True)
        raise
