"""CutMind REST and SSE API routes."""

from __future__ import annotations

import asyncio
import json
import queue
import shutil
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, File, Form, Header, HTTPException, Query, UploadFile
from sse_starlette.sse import EventSourceResponse

from app.agent.director import run_chat_refinement, run_director_edit
from app.config import Settings, get_settings
from app.db import Database
from app.indexer.embeddings import cosine_similarity, embed_query_text
from app.indexer.pipeline import index_asset
from app.media.ffmpeg_utils import compute_sha256, extract_thumbnail, get_ffmpeg_exe, probe_video
from app.media.sample_generator import ensure_sample_footage_pack
from app.timeline.engine import TimelineEngine
from app.api.schemas import (
    ChatRefinementRequest,
    CreateProjectRequest,
    EditProjectRequest,
    IndexProjectRequest,
    RunEvalRequest,
    SampleProjectRequest,
)
from evals.run_evals import run_benchmark_suite

router = APIRouter()


def get_db(settings: Settings) -> Database:
    return Database(settings.db_path)


def _to_media_url(path_str: str, settings: Settings) -> str:
    if not path_str:
        return ""
    p = Path(path_str).resolve()
    mappings = [
        (settings.renders_dir.resolve(), "/media/renders"),
        (settings.uploads_dir.resolve(), "/media/uploads"),
        (settings.samples_dir.resolve(), "/media/samples"),
        (settings.cache_dir.resolve(), "/media/cache"),
    ]
    for base, prefix in mappings:
        try:
            rel = p.relative_to(base)
            return f"{prefix}/{rel.as_posix()}"
        except ValueError:
            continue
    return ""


def _serialize_project_state(db: Database, settings: Settings, project_id: str) -> Dict[str, Any]:
    project = db.get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")

    assets = db.list_assets(project_id)
    for a in assets:
        a["video_url"] = _to_media_url(a["file_path"], settings)
        a["thumbnail_url"] = _to_media_url(a.get("thumbnail_path", ""), settings)

    shots = db.list_shots(project_id)
    for s in shots:
        s["thumbnail_url"] = _to_media_url(s.get("thumbnail_path", ""), settings)
        # Omit large raw vectors from default UI payload
        s.pop("embedding", None)

    latest = db.get_latest_timeline_run(project_id)
    if latest:
        latest["render_url"] = _to_media_url(latest.get("render_path", ""), settings)
        sb_path = latest.get("telemetry", {}).get("storyboard_path", "")
        latest["storyboard_url"] = _to_media_url(sb_path, settings)
        if latest.get("render_path"):
            srt_p = Path(latest["render_path"]).with_suffix(".srt")
            latest["srt_url"] = _to_media_url(str(srt_p), settings) if srt_p.exists() else None
        latest["trace_events"] = db.list_trace_events(latest["id"])

    return {
        "project": project,
        "assets": assets,
        "shots": shots,
        "latest_run": latest,
    }


@router.get("/health")
def health() -> Dict[str, Any]:
    settings = get_settings()
    ffmpeg_ok = False
    ffmpeg_path = ""
    try:
        ffmpeg_path = get_ffmpeg_exe()
        ffmpeg_ok = Path(ffmpeg_path).exists() or bool(shutil.which("ffmpeg"))
    except Exception:
        ffmpeg_ok = False
    return {
        "status": "ok",
        "ffmpeg_available": ffmpeg_ok,
        "ffmpeg_path": ffmpeg_path,
        "gemini_server_key_configured": bool(settings.effective_gemini_key),
        "auto_simulate_if_no_key": settings.auto_simulate_if_no_key,
        "models": {
            "indexer": settings.gemini_indexer_model,
            "director": settings.gemini_director_model,
            "critic": settings.gemini_critic_model,
            "embedding": settings.gemini_embedding_model,
        },
    }


@router.get("/projects")
def list_projects() -> Dict[str, Any]:
    settings = get_settings()
    db = get_db(settings)
    return {"projects": db.list_projects()}


@router.post("/projects")
def create_project(req: CreateProjectRequest) -> Dict[str, Any]:
    settings = get_settings()
    db = get_db(settings)
    project_id = f"proj_{uuid.uuid4().hex[:8]}"
    project = db.upsert_project(
        project_id=project_id,
        name=req.name,
        creative_brief=req.creative_brief,
        aspect_ratio=req.aspect_ratio,
        target_duration_s=req.target_duration_s,
    )
    return {"project": project}


@router.post("/projects/sample")
def load_sample_project(
    req: SampleProjectRequest = SampleProjectRequest(),
    x_gemini_api_key: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    """Generate and register the 3-clip Multi-Take Founder Demo studio project."""
    settings = get_settings()
    db = get_db(settings)
    manifest = ensure_sample_footage_pack(settings.samples_dir)

    project_id = f"proj_sample_{uuid.uuid4().hex[:6]}"
    db.upsert_project(
        project_id=project_id,
        name=manifest["project_name"],
        creative_brief=manifest["default_brief"],
        aspect_ratio=manifest.get("aspect_ratio", "16:9"),
        target_duration_s=float(manifest.get("target_duration_s", 14.0)),
    )

    thumb_dir = settings.cache_dir / "thumbnails" / project_id
    for idx, clip_info in enumerate(manifest["clips"], start=1):
        clip_path = Path(clip_info["path"])
        meta = probe_video(clip_path)
        sha256 = compute_sha256(clip_path)
        asset_id = f"{project_id}_asset_{idx:02d}"
        hero_thumb = thumb_dir / f"{asset_id}_hero.jpg"
        extract_thumbnail(clip_path, min(meta.duration_s * 0.35, max(0.0, meta.duration_s - 0.1)), hero_thumb)
        db.upsert_asset(
            {
                "id": asset_id,
                "project_id": project_id,
                "filename": clip_info["filename"],
                "file_path": str(clip_path),
                "sha256": sha256,
                "role_hint": clip_info.get("role_hint", "auto"),
                "duration_s": meta.duration_s,
                "width": meta.width,
                "height": meta.height,
                "fps": meta.fps,
                "has_audio": meta.has_audio,
                "status": "uploaded",
                "thumbnail_path": str(hero_thumb),
            }
        )
        if req.auto_index:
            index_asset(
                db=db,
                settings=settings,
                project_id=project_id,
                asset_id=asset_id,
                api_key=x_gemini_api_key,
                mode=req.mode,
            )

    return _serialize_project_state(db, settings, project_id)


@router.get("/projects/{project_id}")
def get_project_state(project_id: str) -> Dict[str, Any]:
    settings = get_settings()
    db = get_db(settings)
    return _serialize_project_state(db, settings, project_id)


@router.post("/projects/{project_id}/assets")
async def upload_asset(
    project_id: str,
    file: UploadFile = File(...),
    role_hint: str = Form("auto"),
) -> Dict[str, Any]:
    settings = get_settings()
    db = get_db(settings)
    project = db.get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")

    orig_name = Path(file.filename or "clip.mp4").name
    safe_name = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in orig_name)
    asset_id = f"{project_id}_asset_{uuid.uuid4().hex[:6]}"
    dest_dir = settings.uploads_dir / project_id
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_path = dest_dir / f"{asset_id}_{safe_name}"

    with dest_path.open("wb") as out:
        while chunk := await file.read(1024 * 1024):
            out.write(chunk)

    try:
        meta = probe_video(dest_path)
    except Exception as exc:
        dest_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=f"Invalid media file: {exc}")

    sha256 = compute_sha256(dest_path)
    hero_thumb = settings.cache_dir / "thumbnails" / project_id / f"{asset_id}_hero.jpg"
    extract_thumbnail(dest_path, min(meta.duration_s * 0.25, max(0.0, meta.duration_s - 0.1)), hero_thumb)

    db.upsert_asset(
        {
            "id": asset_id,
            "project_id": project_id,
            "filename": safe_name,
            "file_path": str(dest_path),
            "sha256": sha256,
            "role_hint": role_hint,
            "duration_s": meta.duration_s,
            "width": meta.width,
            "height": meta.height,
            "fps": meta.fps,
            "has_audio": meta.has_audio,
            "status": "uploaded",
            "thumbnail_path": str(hero_thumb),
        }
    )
    return _serialize_project_state(db, settings, project_id)


@router.post("/projects/{project_id}/index")
def index_project_assets(
    project_id: str,
    req: IndexProjectRequest = IndexProjectRequest(),
    x_gemini_api_key: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    settings = get_settings()
    db = get_db(settings)
    project = db.get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")

    assets = db.list_assets(project_id)
    if not assets:
        raise HTTPException(status_code=400, detail="Upload at least one video asset before indexing.")

    results: List[Dict[str, Any]] = []
    for asset in assets:
        if asset["status"] == "indexed" and not req.force:
            results.append(
                {
                    "asset_id": asset["id"],
                    "filename": asset["filename"],
                    "skipped": True,
                    "indexing_mode": asset.get("analysis", {}).get("indexing_mode", "cached"),
                }
            )
            continue
        try:
            res = index_asset(
                db=db,
                settings=settings,
                project_id=project_id,
                asset_id=asset["id"],
                api_key=x_gemini_api_key,
                mode=req.mode,
            )
            results.append(res)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    state = _serialize_project_state(db, settings, project_id)
    return {"indexed_results": results, **state}


@router.post("/projects/{project_id}/edit")
def edit_project(
    project_id: str,
    req: EditProjectRequest,
    x_gemini_api_key: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    settings = get_settings()
    db = get_db(settings)
    try:
        result = run_director_edit(
            db=db,
            settings=settings,
            project_id=project_id,
            brief=req.brief,
            aspect_ratio=req.aspect_ratio,
            target_duration_s=req.target_duration_s,
            api_key=x_gemini_api_key,
            mode=req.mode,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    return {**result, **_serialize_project_state(db, settings, project_id)}


@router.post("/projects/{project_id}/edit/stream")
async def edit_project_stream(
    project_id: str,
    req: EditProjectRequest,
    x_gemini_api_key: Optional[str] = Header(default=None),
) -> EventSourceResponse:
    """Stream real-time Director thoughts, tool calls, timeline updates, and Critic review via SSE."""
    settings = get_settings()
    db = get_db(settings)
    if not db.get_project(project_id):
        raise HTTPException(status_code=404, detail="Project not found.")

    event_queue: queue.Queue[Optional[Dict[str, Any]]] = queue.Queue()

    def worker() -> None:
        try:
            result = run_director_edit(
                db=db,
                settings=settings,
                project_id=project_id,
                brief=req.brief,
                aspect_ratio=req.aspect_ratio,
                target_duration_s=req.target_duration_s,
                api_key=x_gemini_api_key,
                mode=req.mode,
                emit_callback=lambda ev: event_queue.put({"event": ev["step_type"], "data": ev}),
            )
            state = _serialize_project_state(db, settings, project_id)
            event_queue.put({"event": "final", "data": {**result, **state}})
        except Exception as exc:
            event_queue.put({"event": "error", "data": {"message": str(exc)}})
        finally:
            event_queue.put(None)

    threading.Thread(target=worker, daemon=True).start()

    async def event_generator():
        while True:
            try:
                item = await asyncio.to_thread(event_queue.get, True, 0.25)
            except queue.Empty:
                continue
            if item is None:
                break
            yield {
                "event": item["event"],
                "data": json.dumps(item["data"]),
            }

    return EventSourceResponse(event_generator())


@router.post("/projects/{project_id}/chat")
def chat_refine_project(
    project_id: str,
    req: ChatRefinementRequest,
    x_gemini_api_key: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    settings = get_settings()
    db = get_db(settings)
    try:
        result = run_chat_refinement(
            db=db,
            settings=settings,
            project_id=project_id,
            message=req.message,
            api_key=x_gemini_api_key,
            mode=req.mode,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    return {**result, **_serialize_project_state(db, settings, project_id)}


@router.get("/projects/{project_id}/search")
def semantic_search_shots(
    project_id: str,
    q: str = Query(..., min_length=1),
    role: str = Query(default="all"),
    x_gemini_api_key: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    settings = get_settings()
    db = get_db(settings)
    shots = db.list_shots(project_id)
    if not shots:
        return {"query": q, "results": []}

    effective_key = (x_gemini_api_key or settings.effective_gemini_key or "").strip() or None
    dim = len(shots[0].get("embedding", [])) or 256
    q_vec = embed_query_text(
        query=q,
        target_dim=dim,
        api_key=effective_key if dim != 256 else None,
        model=settings.gemini_embedding_model,
    )
    q_tokens = set(q.lower().split())

    scored = []
    for s in shots:
        if role == "b_roll" and not str(s["shot_type"]).startswith("b_roll"):
            continue
        if role == "a_roll" and s["shot_type"] != "a_roll_talking_head":
            continue
        sim = cosine_similarity(q_vec, s.get("embedding", []))
        tag_text = " ".join([s["summary"], s["transcript_text"], *s.get("tags", [])]).lower()
        hits = sum(1 for t in q_tokens if len(t) > 2 and t in tag_text)
        scored.append(
            {
                "shot_id": s["id"],
                "asset_id": s["asset_id"],
                "start_s": s["start_s"],
                "end_s": s["end_s"],
                "shot_type": s["shot_type"],
                "summary": s["summary"],
                "transcript_text": s["transcript_text"],
                "tags": s["tags"],
                "thumbnail_url": _to_media_url(s.get("thumbnail_path", ""), settings),
                "score": round(sim + 0.08 * hits, 4),
            }
        )
    scored.sort(key=lambda item: item["score"], reverse=True)
    return {"query": q, "results": scored[:8]}


@router.post("/evals/run")
def trigger_evals(
    req: RunEvalRequest = RunEvalRequest(),
    x_gemini_api_key: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    settings = get_settings()
    db = get_db(settings)
    report = run_benchmark_suite(
        settings=settings,
        mode=req.mode,
        api_key=x_gemini_api_key,
    )
    eval_id = f"eval_{uuid.uuid4().hex[:8]}"
    db.save_eval_run(
        eval_id=eval_id,
        mode=report["mode"],
        overall_score=report["overall_score"],
        summary=report,
    )
    return {"eval_id": eval_id, **report}


@router.get("/evals/latest")
def get_latest_evals() -> Dict[str, Any]:
    settings = get_settings()
    db = get_db(settings)
    latest = db.get_latest_eval_run()
    if not latest:
        return {"available": False, "report": None}
    return {"available": True, "report": latest}
