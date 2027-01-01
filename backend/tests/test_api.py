import shutil
import subprocess

import pytest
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


def test_upload_caption_edit_export_and_delete(client, video_file):
    created = upload(client, video_file, language="en", mode="native")
    assert created.status_code == 201, created.text
    project = created.json()
    assert project["language"] == "en"
    assert project["width"] == 320
    assert client.get(project["media_url"]).status_code == 200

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

