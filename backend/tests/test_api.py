import shutil
import subprocess
from io import BytesIO

import pytest
from docx import Document
from fastapi.testclient import TestClient

import app.main as api


@pytest.fixture
def client(tmp_path, monkeypatch):
    store = tmp_path / "storage"
    monkeypatch.setattr(api, "STORE", store)
    monkeypatch.setattr(api, "UPLOADS", store / "uploads")
    monkeypatch.setattr(api, "DB_PATH", store / "test.sqlite3")
    with TestClient(api.app) as test_client:
        yield test_client


@pytest.fixture
def video_file(tmp_path):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("FFmpeg is not installed")
    output = tmp_path / "test-video.mp4"
    subprocess.run(
        [ffmpeg, "-y", "-f", "lavfi", "-i", "color=c=navy:s=320x180:d=2",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-shortest",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(output),
         "-hide_banner", "-loglevel", "error"], check=True, timeout=30,
    )
    return output


def upload(client, video_file, **fields):
    with video_file.open("rb") as video:
        return client.post("/api/projects", files={"file": ("clip.mp4", video, "video/mp4")}, data=fields)


def test_health(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_interrupted_transcription_jobs_are_reset_for_retry(client, video_file):
    project_id = upload(client, video_file).json()["id"]
    with api.connect() as db:
        db.execute("UPDATE projects SET status='processing', progress=48, stage='Transcribing', eta_seconds=70 WHERE id=?", (project_id,))
        db.commit()
    api.recover_interrupted_jobs()
    project = client.get(f"/api/projects/{project_id}").json()
    assert project["status"] == "uploaded"
    assert project["progress"] == 0
    assert project["stage"] == "Ready to retry transcription"
    assert project["eta_seconds"] is None


def test_backend_root_points_to_frontend(client):
    response = client.get("/")
    assert response.status_code == 200
    assert response.json()["website"] == "http://127.0.0.1:5173"


def test_roman_telugu_normalization():
    assert api.romanize_telugu("హాయ్ ఎలా ఉన్నావు? తిన్నావా? ఏం చేస్తున్నావ్? English") == "Hi ela unnavu? tinnava? em chestunnav? English"


def test_roman_telugu_keeps_english_words_and_uses_natural_spelling():
    phrase = "iPhone \u0c1a\u0c3e\u0c32\u0c3e \u0c2c\u0c3e\u0c17\u0c41\u0c02\u0c26\u0c3f"
    assert api.romanize_telugu(phrase) == "iPhone chala bagundhi"


def test_shruti_word_grouping_preserves_each_word_timing_and_romanizes():
    words = [
        {"word": "iPhone", "start": 0.1, "end": 0.4, "probability": 0.92},
        {"word": "చాలా", "start": 0.42, "end": 0.8, "probability": 0.88},
        {"word": "బాగుంది", "start": 0.81, "end": 1.2, "probability": 0.9},
    ]
    captions = api.group_timed_words(words, 2, romanize=True)
    assert captions[0]["text"] == "iPhone chala bagundhi"
    assert [(word["text"], word["start"], word["end"]) for word in captions[0]["words"]] == [
        ("iPhone", 0.1, 0.4), ("chala", 0.42, 0.8), ("bagundhi", 0.81, 1.2),
    ]


def test_upload_caption_edit_export_and_delete(client, video_file):
    created = upload(client, video_file, language="en", mode="native")
    assert created.status_code == 201, created.text
    project = created.json()
    assert project["language"] == "en"
    assert project["width"] == 320
    assert client.get(project["media_url"]).status_code == 200
    thumbnail = client.get(f"/api/projects/{project['id']}/thumbnail")
    assert thumbnail.status_code == 200 and thumbnail.headers["content-type"] == "image/jpeg"
    assert thumbnail.content[:2] == b"\xff\xd8"

    saved = client.put(f"/api/projects/{project['id']}/captions", json={
        "captions": [{"id": "one", "start": 0.2, "end": 1.2, "text": "Hello world"}]
    })
    assert saved.status_code == 200
    exported = client.get(f"/api/projects/{project['id']}/export/srt")
    assert "Hello world" in exported.text
    assert "00:00:00,200 --> 00:00:01,200" in exported.text
    rendered = client.post(f"/api/projects/{project['id']}/render")
    assert rendered.status_code == 200, rendered.text
    assert rendered.content[4:8] == b"ftyp"
    assert client.delete(f"/api/projects/{project['id']}").status_code == 204
    assert client.get(f"/api/projects/{project['id']}").status_code == 404


def test_rejects_unsupported_file_and_bad_caption_timing(client, video_file):
    with video_file.open("rb") as video:
        rejected = client.post("/api/projects", files={"file": ("clip.txt", video, "text/plain")})
    assert rejected.status_code == 415
    created = upload(client, video_file)
    project_id = created.json()["id"]
    invalid = client.put(f"/api/projects/{project_id}/captions", json={
        "captions": [{"start": 1.5, "end": 1.0, "text": "Bad timing"}]
    })
    assert invalid.status_code == 422


def test_custom_script_alignment_marks_unmatched_words(client, video_file):
    created = upload(client, video_file, language="en")
    project_id = created.json()["id"]
    client.put(f"/api/projects/{project_id}/captions", json={
        "captions": [{"id": "line", "start": 0, "end": 1, "text": "hello captionverse",
                      "words": [{"text": "hello", "start": 0, "end": .4, "confidence": .9},
                                {"text": "captionverse", "start": .5, "end": 1, "confidence": .8}]}]
    })
    checked = client.post(f"/api/projects/{project_id}/align-script", json={"script": "1\n00:00:00,000 --> 00:00:01,000\nHello CaptionVerse extra"})
    assert checked.status_code == 200
    assert checked.json()["alignment"]["matched_count"] == 2
    assert checked.json()["alignment"]["unmatched_script"] == ["extra"]
    applied = client.post(f"/api/projects/{project_id}/align-script", json={"script": "1\n00:00:00,000 --> 00:00:01,000\nHello CaptionVerse extra", "apply_matches": True})
    assert applied.json()["project"]["captions"][0]["text"] == "Hello CaptionVerse"


def test_caption_style_is_validated_and_used_for_render(client, video_file):
    project_id = upload(client, video_file).json()["id"]
    client.put(f"/api/projects/{project_id}/captions", json={
        "captions": [{"start": 0.1, "end": 1.0, "text": "Styled caption",
                      "words": [{"text": "Styled", "start": 0.1, "end": 0.5},
                                {"text": "caption", "start": 0.55, "end": 1.0}]}]
    })
    updated = client.patch(f"/api/projects/{project_id}", json={
        "style": {"font_size": 38, "font_color": "#A78BFA", "highlight_color": "#FFCC44",
                  "font_family": "Georgia", "position": "top", "bold": True}
    })
    assert updated.status_code == 200
    assert updated.json()["style"]["font_size"] == 38
    assert updated.json()["style"]["position"] == "top"
    assert updated.json()["style"]["highlight_color"] == "#FFCC44"
    assert updated.json()["style"]["font_family"] == "Georgia"
    invalid = client.patch(f"/api/projects/{project_id}", json={"style": {"font_size": 300}})
    assert invalid.status_code == 422
    rendered = client.post(f"/api/projects/{project_id}/render")
    assert rendered.status_code == 200 and rendered.content[4:8] == b"ftyp"
    video_stream = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name,profile,width,height",
         "-of", "csv=p=0", "pipe:0"], input=rendered.content, capture_output=True, check=True, timeout=30,
    ).stdout.decode().strip()
    audio_stream = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=codec_name",
         "-of", "csv=p=0", "pipe:0"], input=rendered.content, capture_output=True, check=True, timeout=30,
    ).stdout.decode().strip()
    assert video_stream.startswith("h264,Constrained Baseline,320,180")
    assert audio_stream == "aac"


def test_project_duplicate_keeps_shared_media_until_last_copy_is_deleted(client, video_file):
    original = upload(client, video_file).json()
    duplicate = client.post(f"/api/projects/{original['id']}/duplicate")
    assert duplicate.status_code == 201
    copy = duplicate.json()
    assert copy["name"].endswith(" copy")
    assert client.delete(f"/api/projects/{original['id']}").status_code == 204
    assert client.get(copy["media_url"]).status_code == 200
    assert client.delete(f"/api/projects/{copy['id']}").status_code == 204



def test_docx_script_upload_is_extracted_and_aligned(client, video_file):
    project_id = upload(client, video_file).json()["id"]
    client.put(f"/api/projects/{project_id}/captions", json={
        "captions": [{"id": "line", "start": 0, "end": 1, "text": "hello world",
                      "words": [{"text": "hello", "start": 0, "end": .4}, {"text": "world", "start": .5, "end": 1}]}]
    })
    document = Document()
    document.add_paragraph("Hello world")
    stream = BytesIO()
    document.save(stream)
    uploaded = client.post(f"/api/projects/{project_id}/align-script/file", files={
        "script_file": ("dialogue.docx", stream.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    })
    assert uploaded.status_code == 200
    assert uploaded.json()["script"].strip() == "Hello world"
    assert uploaded.json()["alignment"]["matched_count"] == 2


def test_dubbing_voice_catalog_and_translation_setup_status(client, monkeypatch):
    monkeypatch.delenv("LIBRETRANSLATE_URL", raising=False)
    catalog = client.get("/api/dubbing/voices")
    assert catalog.status_code == 200
    assert catalog.json()["translation_configured"] is True
    assert catalog.json()["translation_provider"] == "local IndicTrans2"
    assert "te-IN-ShrutiNeural" in catalog.json()["voices"]["te"]
    monkeypatch.setattr(api, "translate_local", lambda text, target, source: f"{source}-{target}:{text}")
    assert api.translate_text("hello", "te", "en") == "en-te:hello"


def test_local_translation_detects_supported_source_scripts():
    hindi = "".join(chr(code) for code in [0x0928, 0x092E, 0x0938, 0x094D, 0x0924, 0x0947])
    telugu = "".join(chr(code) for code in [0x0C28, 0x0C2E, 0x0C38, 0x0C4D, 0x0C15, 0x0C3E, 0x0C30, 0x0C02])
    assert api.detect_local_source_language(hindi) == "hin_Deva"
    assert api.detect_local_source_language(telugu) == "tel_Telu"
    assert api.detect_local_source_language("Good morning") == "eng_Latn"


def test_dubbed_render_requires_transcription_before_render(client, video_file):
    project_id = upload(client, video_file).json()["id"]
    response = client.post(f"/api/projects/{project_id}/dubbed-render", json={
        "source_language": "hi", "subtitle_language": "en", "audio_language": "te",
        "voice": "te-IN-ShrutiNeural", "style": "natural",
        "captions": [{"start": 0, "end": 1, "text": "Namaste"}],
    })
    assert response.status_code == 409
    assert "Generate captions" in response.json()["detail"]


def test_dubbed_render_replaces_audio_and_burns_translated_subtitles(client, video_file, monkeypatch):
    import sys
    from types import SimpleNamespace

    class FakeCommunicate:
        def __init__(self, text, voice, rate):
            self.text = text

        async def save(self, destination):
            subprocess.run(
                ["ffmpeg", "-nostdin", "-y", "-f", "lavfi", "-i", "sine=frequency=660:duration=0.5",
                 "-c:a", "libmp3lame", destination, "-loglevel", "error"], check=True, timeout=20,
            )

    monkeypatch.setitem(sys.modules, "edge_tts", SimpleNamespace(Communicate=FakeCommunicate))
    project = upload(client, video_file).json()
    project_id = project["id"]
    with api.connect() as db:
        db.execute("UPDATE projects SET status='completed', captions=? WHERE id=?", ('[{"start":0,"end":1,"text":"Hello"}]', project_id))
        db.commit()
    response = client.post(f"/api/projects/{project_id}/dubbed-render", json={
        "source_language": "hi", "subtitle_language": "en", "audio_language": "te",
        "voice": "te-IN-ShrutiNeural", "style": "natural",
        "captions": [{"id":"c1","start":0,"end":1,"text":"\u0ba8\u0bae\u0bb8\u0bcd\u0ba4\u0bc7"}],
        "subtitle_captions": [{"id":"c1","start":0,"end":1,"text":"Hello"}],
        "audio_captions": [{"id":"c1","start":0,"end":1,"text":"\u0c28\u0c2e\u0c38\u0c4d\u0c15\u0c3e\u0c30\u0c02"}],
    })
    assert response.status_code == 200, response.text
    assert response.content[4:8] == b"ftyp"
    dubbed_audio = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=codec_name",
         "-of", "csv=p=0", "pipe:0"], input=response.content, capture_output=True, check=True, timeout=30,
    ).stdout.decode().strip()
    assert dubbed_audio == "aac"


def test_translation_preview_keeps_subtitles_and_speech_independent(client, video_file, monkeypatch):
    project_id = upload(client, video_file).json()["id"]
    monkeypatch.setattr(api, "translate_text", lambda text, target, source: f"{target}:{text}")
    response = client.post(f"/api/projects/{project_id}/translate-captions", json={
        "source_language": "hi", "subtitle_language": "en", "audio_language": "te",
        "captions": [{"id": "line", "start": 0.1, "end": 1.2, "text": "namaste"}],
    })
    assert response.status_code == 200
    assert response.json()["subtitle_captions"][0]["text"] == "en:namaste"
    assert response.json()["audio_captions"][0]["text"] == "te:namaste"
    assert response.json()["audio_captions"][0]["start"] == 0.1
