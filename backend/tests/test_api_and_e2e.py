"""End-to-end API, FFmpeg render, SSE stream, and eval tests using TestClient."""

from __future__ import annotations

from pathlib import Path
import pytest
from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.main import create_app


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("CUTMIND_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("GOOGLE_API_KEY", "")
    monkeypatch.setenv("CUTMIND_AUTO_SIMULATE_IF_NO_KEY", "true")
    get_settings.cache_clear()
    app = create_app()
    with TestClient(app) as tc:
        yield tc
    get_settings.cache_clear()


def test_full_sample_index_edit_chat_search_and_eval_flow(client: TestClient) -> None:
    # 1. Health check
    health = client.get("/api/health")
    assert health.status_code == 200
    hdata = health.json()
    assert hdata["status"] == "ok"
    assert hdata["ffmpeg_available"] is True

    # 2. Load 3-clip multi-take studio sample project
    sample_resp = client.post("/api/projects/sample", json={"auto_index": False})
    assert sample_resp.status_code == 200
    sdata = sample_resp.json()
    project_id = sdata["project"]["id"]
    assert len(sdata["assets"]) == 3

    # 3. Index footage
    idx_resp = client.post(f"/api/projects/{project_id}/index", json={"mode": "simulated"})
    assert idx_resp.status_code == 200
    idata = idx_resp.json()
    assert all(a["status"] == "indexed" for a in idata["assets"])
    assert len(idata["shots"]) >= 5

    # 4. Semantic search across indexed shots
    search_resp = client.get(f"/api/projects/{project_id}/search", params={"q": "timeline playhead", "role": "b_roll"})
    assert search_resp.status_code == 200
    assert len(search_resp.json()["results"]) >= 1
    assert "b_roll" in search_resp.json()["results"][0]["shot_type"]

    # 5. Run Director + Critic + FFmpeg Render via SSE stream
    with client.stream(
        "POST",
        f"/api/projects/{project_id}/edit/stream",
        json={"mode": "simulated", "aspect_ratio": "16:9", "target_duration_s": 14.0},
    ) as stream_resp:
        assert stream_resp.status_code == 200
        body = "".join(chunk for chunk in stream_resp.iter_text())
        assert "event: tool_call" in body
        assert "event: critic_review" in body
        assert "event: final" in body

    # 6. Verify persisted latest run and playable rendered MP4 + storyboard
    proj_state = client.get(f"/api/projects/{project_id}").json()
    latest = proj_state["latest_run"]
    assert latest is not None
    assert latest["critic"]["score"] >= 85
    assert latest["diagnostics"]["unmasked_jump_cuts"] == 0
    assert latest["render_url"].startswith("/media/renders/")
    media_resp = client.get(latest["render_url"])
    assert media_resp.status_code == 200
    assert len(media_resp.content) > 10_000

    # 7. Conversational chat follow-up (Q&A + 9:16 vertical reframe)
    qa_resp = client.post(
        f"/api/projects/{project_id}/chat",
        json={"message": "Why did you pick these cuts?", "mode": "simulated"},
    )
    assert qa_resp.status_code == 200
    assert qa_resp.json()["changed_timeline"] is False

    reframe_resp = client.post(
        f"/api/projects/{project_id}/chat",
        json={"message": "Reframe to 9:16 vertical for Reels", "mode": "simulated"},
    )
    assert reframe_resp.status_code == 200
    rdata = reframe_resp.json()
    assert rdata["changed_timeline"] is True
    assert rdata["timeline"]["aspect_ratio"] == "9:16"

    # 8. Trigger AI Evals endpoint
    eval_resp = client.post("/api/evals/run", json={"mode": "simulated"})
    assert eval_resp.status_code == 200
    edata = eval_resp.json()
    assert edata["overall_score"] >= 90.0
