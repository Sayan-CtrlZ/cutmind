"""Multimodal video indexing pipeline combining FFmpeg DSP signals with Gemini 3.8 Flash."""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from google import genai
from google.genai import types

from app.config import Settings
from app.db import Database
from app.indexer.embeddings import embed_shot_multimodal
from app.indexer.models import ClipAnalysisSchema, ExtractedShot
from app.media.ffmpeg_utils import (
    SilenceInterval,
    compute_sha256,
    detect_silences,
    detect_visual_cuts,
    extract_thumbnail,
    probe_video,
)


def _upload_and_wait(client: genai.Client, video_path: Path) -> Any:
    """Upload video via Gemini Files API and poll until ACTIVE."""
    uploaded = client.files.upload(file=str(video_path))
    deadline = time.monotonic() + 180.0
    while not uploaded.state or uploaded.state.name != "ACTIVE":
        if uploaded.state and uploaded.state.name == "FAILED":
            raise RuntimeError(f"Gemini Files API failed to process {video_path.name}")
        if time.monotonic() > deadline:
            raise TimeoutError(f"Timed out waiting for Gemini File processing on {video_path.name}")
        time.sleep(2.0)
        uploaded = client.files.get(name=uploaded.name)
    return uploaded


def _analyze_with_gemini(
    client: genai.Client,
    model_id: str,
    video_path: Path,
    duration_s: float,
    role_hint: str,
    silences: List[SilenceInterval],
    visual_cuts: List[float],
) -> tuple[ClipAnalysisSchema, Dict[str, int]]:
    """Run Gemini multimodal video analysis grounded by deterministic FFmpeg timestamps."""
    uploaded_file = _upload_and_wait(client, video_path)
    silence_str = (
        ", ".join(f"[{s.start_s:.2f}s-{s.end_s:.2f}s]" for s in silences) or "none detected"
    )
    cuts_str = ", ".join(f"{t:.2f}s" for t in visual_cuts) or "continuous take"

    prompt = f"""You are an expert senior video assistant editor indexing raw footage for an AI Director.
Inspect BOTH the audio track and visual frames of `{video_path.name}` (total duration: {duration_s:.3f}s, role_hint: {role_hint}).

Deterministic FFmpeg acoustic & optical anchors (use these to ground exact cut timestamps):
- Acoustic silence intervals (<= -34dB): {silence_str}
- Optical scene transitions: {cuts_str}

Instructions:
1. Partition the full timeline [0.000, {duration_s:.3f}] into chronological, non-overlapping semantic shots/beats.
2. Transcribe spoken dialogue verbatim into `transcript_text` for A-roll segments. Leave `transcript_text` empty for pure B-roll or dead-air silence.
3. Explicitly label dead-air silences (>= 0.6s) as `shot_type="dead_air"`.
4. Explicitly flag stumbled takes, false starts, or superseded takes with `is_retake=true`, `shot_type="retake"`, and a shared `retake_group_id` linking them to the clean repeat take.
5. Classify visual cutaways/screens/UI/dashboards as `b_roll_product`, `b_roll_metrics`, or `b_roll_action`.
6. Score delivery/visual energy 1-10 and attach 3-6 concise retrieval tags.
7. Ensure every `start_s` and `end_s` stays strictly within [0.0, {duration_s:.3f}] with `end_s > start_s`."""

    response = client.models.generate_content(
        model=model_id,
        contents=[uploaded_file, prompt],
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=ClipAnalysisSchema,
            thinking_config=types.ThinkingConfig(thinking_level="LOW"),
        ),
    )

    parsed: ClipAnalysisSchema = response.parsed
    usage = getattr(response, "usage_metadata", None)
    tokens = {
        "input_tokens": int(getattr(usage, "prompt_token_count", 0) or 0),
        "output_tokens": int(getattr(usage, "candidates_token_count", 0) or 0),
        "thought_tokens": int(getattr(usage, "thoughts_token_count", 0) or 0),
    }

    try:
        client.files.delete(name=uploaded_file.name)
    except Exception:
        pass

    return parsed, tokens


def _build_simulated_analysis(
    video_path: Path,
    duration_s: float,
    role_hint: str,
    silences: List[SilenceInterval],
    visual_cuts: List[float],
    samples_dir: Path,
) -> ClipAnalysisSchema:
    """Deterministic DSP + manifest analysis used when running without an API key."""
    manifest_candidates = [
        video_path.parent / "sample_manifest.json",
        samples_dir / "sample_manifest.json",
    ]
    manifest_path = next((p for p in manifest_candidates if p.exists()), None)
    if manifest_path is not None:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for clip_meta in manifest.get("clips", []):
            if clip_meta.get("filename") == video_path.name:
                shots = [
                    ExtractedShot(
                        start_s=float(s["start_s"]),
                        end_s=min(float(s["end_s"]), duration_s),
                        shot_type=s["shot_type"],
                        summary=s["summary"],
                        transcript_text=s.get("transcript_text", ""),
                        energy=int(s.get("energy", 6)),
                        is_retake=bool(s.get("is_retake", False)),
                        retake_group_id=s.get("retake_group_id", ""),
                        tags=list(s.get("tags", [])),
                    )
                    for s in clip_meta.get("shots", [])
                    if float(s["start_s"]) < duration_s
                ]
                hook_idx = next(
                    (
                        i
                        for i, sh in enumerate(shots)
                        if sh.shot_type == "a_roll_talking_head" and not sh.is_retake
                    ),
                    None,
                )
                return ClipAnalysisSchema(
                    overall_role=clip_meta.get("overall_role", "a_roll"),
                    overall_summary=clip_meta.get("overall_summary", video_path.name),
                    shots=shots,
                    best_hook_shot_index=hook_idx,
                    retake_notes=[
                        "Detected stumbled Take 1 + 1.8s dead air prior to clean Take 2 hook."
                    ]
                    if any(s.is_retake for s in shots)
                    else [],
                )

    # Generic deterministic DSP segmentation for arbitrary user-uploaded clips in simulated mode
    boundaries = sorted(
        {
            0.0,
            duration_s,
            *[s.start_s for s in silences],
            *[s.end_s for s in silences],
            *visual_cuts,
        }
    )
    cleaned: List[float] = []
    for b in boundaries:
        if 0.0 <= b <= duration_s and (not cleaned or b - cleaned[-1] >= 0.4):
            cleaned.append(round(b, 3))
    if cleaned[-1] < duration_s:
        if duration_s - cleaned[-1] >= 0.4:
            cleaned.append(round(duration_s, 3))
        else:
            cleaned[-1] = round(duration_s, 3)

    shots: List[ExtractedShot] = []
    is_broll = role_hint == "b_roll" or "broll" in video_path.stem.lower()
    for i in range(len(cleaned) - 1):
        st, en = cleaned[i], cleaned[i + 1]
        mid = (st + en) / 2.0
        in_silence = any(s.start_s <= mid <= s.end_s for s in silences)
        if in_silence and not is_broll:
            shots.append(
                ExtractedShot(
                    start_s=st,
                    end_s=en,
                    shot_type="dead_air",
                    summary=f"Acoustic silence / pause detected between {st:.2f}s and {en:.2f}s.",
                    transcript_text="",
                    energy=1,
                    tags=["silence", "dead_air"],
                )
            )
        else:
            shots.append(
                ExtractedShot(
                    start_s=st,
                    end_s=en,
                    shot_type="b_roll_product" if is_broll else "a_roll_talking_head",
                    summary=(
                        f"B-roll visual segment from {video_path.name} ({st:.2f}s-{en:.2f}s)."
                        if is_broll
                        else f"Spoken segment from {video_path.name} ({st:.2f}s-{en:.2f}s)."
                    ),
                    transcript_text="" if is_broll else f"Spoken beat from {video_path.stem} ({st:.1f}s-{en:.1f}s).",
                    energy=7,
                    tags=["broll", video_path.stem] if is_broll else ["aroll", video_path.stem],
                )
            )

    return ClipAnalysisSchema(
        overall_role="b_roll" if is_broll else "a_roll",
        overall_summary=f"DSP-indexed clip {video_path.name} ({duration_s:.2f}s).",
        shots=shots,
        best_hook_shot_index=0 if not is_broll and shots else None,
        retake_notes=[],
    )


def index_asset(
    db: Database,
    settings: Settings,
    project_id: str,
    asset_id: str,
    api_key: Optional[str] = None,
    mode: str = "auto",
) -> Dict[str, Any]:
    """Probe, detect DSP anchors, run Gemini multimodal analysis + embeddings, and persist shots."""
    asset = db.get_asset(asset_id)
    if not asset:
        raise ValueError(f"Asset {asset_id} not found.")

    video_path = Path(asset["file_path"])
    meta = probe_video(video_path)
    sha256 = asset.get("sha256") or compute_sha256(video_path)

    effective_key = (api_key or settings.effective_gemini_key or "").strip()
    if mode == "live" and not effective_key:
        raise ValueError("Live Gemini indexing requested, but no GEMINI_API_KEY is configured.")

    use_live = bool(effective_key) and mode != "simulated"
    if not use_live and not settings.auto_simulate_if_no_key and mode != "simulated":
        raise ValueError("No GEMINI_API_KEY configured and auto-simulation is disabled.")

    silences = detect_silences(video_path)
    visual_cuts = detect_visual_cuts(video_path)

    thumb_dir = settings.cache_dir / "thumbnails" / project_id
    hero_thumb = thumb_dir / f"{asset_id}_hero.jpg"
    extract_thumbnail(video_path, min(meta.duration_s * 0.35, max(0.0, meta.duration_s - 0.1)), hero_thumb)

    # Check content-hash cache (only reuse Gemini cache when mode matches live/simulated)
    cached = db.find_cached_asset_analysis(sha256)
    indexing_mode = "gemini_multimodal" if use_live else "simulated"
    tokens_used = {"input_tokens": 0, "output_tokens": 0, "thought_tokens": 0}
    cache_hit = False

    if cached and (
        (use_live and cached.get("indexing_mode") == "gemini_multimodal")
        or (not use_live and cached.get("indexing_mode") in {"simulated", "gemini_multimodal"})
    ):
        analysis = ClipAnalysisSchema.model_validate(cached["clip_analysis"])
        cache_hit = True
        indexing_mode = cached.get("indexing_mode", indexing_mode)
    elif use_live:
        client = genai.Client(api_key=effective_key)
        analysis, tokens_used = _analyze_with_gemini(
            client=client,
            model_id=settings.gemini_indexer_model,
            video_path=video_path,
            duration_s=meta.duration_s,
            role_hint=asset.get("role_hint", "auto"),
            silences=silences,
            visual_cuts=visual_cuts,
        )
    else:
        analysis = _build_simulated_analysis(
            video_path=video_path,
            duration_s=meta.duration_s,
            role_hint=asset.get("role_hint", "auto"),
            silences=silences,
            visual_cuts=visual_cuts,
            samples_dir=settings.samples_dir,
        )

    # Persist normalized shots + multimodal embeddings
    shot_records: List[Dict[str, Any]] = []
    embedding_backend = "none"
    for idx, sh in enumerate(analysis.shots):
        st = max(0.0, min(round(sh.start_s, 3), meta.duration_s))
        en = max(st + 0.2, min(round(sh.end_s, 3), meta.duration_s))
        if st >= meta.duration_s:
            continue
        shot_id = f"{asset_id}_shot_{idx + 1:02d}"
        mid_t = round((st + en) / 2.0, 3)
        shot_thumb = thumb_dir / f"{shot_id}.jpg"
        extract_thumbnail(video_path, mid_t, shot_thumb, width=360)

        emb_vec, emb_model = embed_shot_multimodal(
            summary=sh.summary,
            transcript_text=sh.transcript_text,
            tags=sh.tags,
            thumbnail_path=shot_thumb,
            api_key=effective_key if use_live else None,
            model=settings.gemini_embedding_model,
        )
        embedding_backend = emb_model

        shot_records.append(
            {
                "id": shot_id,
                "asset_id": asset_id,
                "start_s": st,
                "end_s": en,
                "shot_type": sh.shot_type,
                "summary": sh.summary,
                "transcript_text": sh.transcript_text,
                "energy": sh.energy,
                "is_retake": sh.is_retake,
                "retake_group_id": sh.retake_group_id,
                "tags": sh.tags,
                "embedding": emb_vec,
                "thumbnail_path": str(shot_thumb),
            }
        )

    db.replace_asset_shots(project_id, asset_id, shot_records)

    analysis_doc = {
        "indexing_mode": indexing_mode,
        "embedding_model": embedding_backend,
        "cache_hit": cache_hit,
        "tokens": tokens_used,
        "silences": [s.__dict__ for s in silences],
        "visual_cuts": visual_cuts,
        "clip_analysis": analysis.model_dump(),
    }

    db.upsert_asset(
        {
            **asset,
            "sha256": sha256,
            "duration_s": meta.duration_s,
            "width": meta.width,
            "height": meta.height,
            "fps": meta.fps,
            "has_audio": meta.has_audio,
            "status": "indexed",
            "analysis": analysis_doc,
            "thumbnail_path": str(hero_thumb),
        }
    )

    return {
        "asset_id": asset_id,
        "filename": asset["filename"],
        "duration_s": meta.duration_s,
        "indexing_mode": indexing_mode,
        "embedding_model": embedding_backend,
        "cache_hit": cache_hit,
        "shot_count": len(shot_records),
        "tokens": tokens_used,
    }
