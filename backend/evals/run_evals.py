"""Evaluation harness measuring editorial craft, retrieval precision, retake removal, and render validity."""

from __future__ import annotations

import json
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.agent.director import run_chat_refinement, run_director_edit
from app.config import Settings, get_settings
from app.db import Database
from app.indexer.embeddings import cosine_similarity, embed_query_text
from app.indexer.pipeline import index_asset
from app.media.ffmpeg_utils import compute_sha256, probe_video
from app.media.sample_generator import ensure_sample_footage_pack


def _overlap_seconds(a_start: float, a_end: float, b_start: float, b_end: float) -> float:
    return max(0.0, min(a_end, b_end) - max(a_start, b_start))


def run_benchmark_suite(
    settings: Optional[Settings] = None,
    mode: str = "simulated",
    api_key: Optional[str] = None,
) -> Dict[str, Any]:
    """Execute end-to-end editorial, retrieval, and reframe benchmarks in an isolated temp DB."""
    cfg = settings or get_settings()
    t0 = time.monotonic()

    manifest = ensure_sample_footage_pack(cfg.samples_dir)
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        eval_settings = Settings(
            GEMINI_API_KEY=api_key or cfg.effective_gemini_key,
            CUTMIND_DATA_DIR=tmp_dir,
            CUTMIND_AUTO_SIMULATE_IF_NO_KEY=True,
        )
        eval_settings.ensure_dirs()
        db = Database(eval_settings.db_path)

        proj_id = f"eval_proj_{uuid.uuid4().hex[:6]}"
        target_dur = float(manifest.get("target_duration_s", 16.0))
        db.upsert_project(
            project_id=proj_id,
            name="Eval Benchmark Project",
            creative_brief=manifest["default_brief"],
            aspect_ratio="16:9",
            target_duration_s=target_dur,
        )

        # Register & index all 3 studio sample clips
        for idx, clip_info in enumerate(manifest["clips"], start=1):
            p = Path(clip_info["path"])
            meta = probe_video(p)
            asset_id = f"{proj_id}_asset_{idx:02d}"
            db.upsert_asset(
                {
                    "id": asset_id,
                    "project_id": proj_id,
                    "filename": clip_info["filename"],
                    "file_path": str(p),
                    "sha256": compute_sha256(p),
                    "role_hint": clip_info.get("role_hint", "auto"),
                    "duration_s": meta.duration_s,
                    "width": meta.width,
                    "height": meta.height,
                    "fps": meta.fps,
                    "has_audio": meta.has_audio,
                    "status": "uploaded",
                }
            )
            index_asset(
                db=db,
                settings=eval_settings,
                project_id=proj_id,
                asset_id=asset_id,
                api_key=api_key,
                mode=mode,
            )

        shots = db.list_shots(proj_id)
        assets = db.list_assets(proj_id)
        aroll_asset = next(a for a in assets if "aroll" in a["filename"])
        bad_shots = [
            s
            for s in shots
            if s["asset_id"] == aroll_asset["id"] and (s["is_retake"] or s["shot_type"] == "dead_air")
        ]
        hook_shots = [
            s
            for s in shots
            if s["asset_id"] == aroll_asset["id"] and not s["is_retake"] and s["shot_type"] == "a_roll_talking_head"
        ]

        # Benchmark 1: Full Agentic Director Edit
        edit_res = run_director_edit(
            db=db,
            settings=eval_settings,
            project_id=proj_id,
            brief=manifest["default_brief"],
            aspect_ratio="16:9",
            target_duration_s=target_dur,
            api_key=api_key,
            mode=mode,
        )
        tl = edit_res["timeline"]
        diag = edit_res["diagnostics"]
        critic = edit_res["critic"]
        v1_clips = tl["v1_clips"]

        retake_overlap = sum(
            _overlap_seconds(c["source_in_s"], c["source_out_s"], bs["start_s"], bs["end_s"])
            for c in v1_clips
            if c["asset_id"] == aroll_asset["id"]
            for bs in bad_shots
        )
        retake_dead_air_clean = retake_overlap < 0.25

        hook_first = False
        if v1_clips and hook_shots:
            first = v1_clips[0]
            best_hook = hook_shots[0]
            hook_first = (
                first["asset_id"] == best_hook["asset_id"]
                and _overlap_seconds(first["source_in_s"], first["source_out_s"], best_hook["start_s"], best_hook["end_s"])
                >= 1.0
            )

        rendered_16_9 = eval_settings.renders_dir / f"{edit_res['run_id']}.mp4"
        render_valid = rendered_16_9.exists() and rendered_16_9.stat().st_size > 10_000
        probed_16_9 = probe_video(rendered_16_9) if render_valid else None

        scenario_1_checks = {
            "retake_and_dead_air_removed": retake_dead_air_clean,
            "strongest_hook_placed_first": hook_first,
            "zero_unmasked_jump_cuts": diag["unmasked_jump_cuts"] == 0,
            "broll_coverage_above_18pct": diag["broll_coverage_pct"] >= 18.0,
            "jl_cut_transition_applied": diag["jl_cut_count"] >= 1,
            "captions_generated": diag["caption_coverage_pct"] >= 65.0,
            "critic_approved": bool(critic["approved"]) and critic["score"] >= 85,
            "ffmpeg_render_valid": bool(probed_16_9 and probed_16_9.duration_s > 3.0),
        }
        s1_score = round(100.0 * sum(1 for v in scenario_1_checks.values() if v) / len(scenario_1_checks), 1)

        # Benchmark 2: Multimodal Retrieval Precision@1
        retrieval_cases = [
            ("multi-track timeline editing and playhead cutaways", "02_broll_timeline_ui.mp4"),
            ("eval metrics telemetry critic score export", "03_broll_eval_telemetry.mp4"),
            ("stumbled opening take restart", "01_founder_aroll_takes.mp4"),
        ]
        asset_by_id = {a["id"]: a for a in assets}
        retrieval_details: List[Dict[str, Any]] = []
        retrieval_hits = 0
        dim = len(shots[0]["embedding"]) if shots and shots[0].get("embedding") else 256
        for query, expected_filename in retrieval_cases:
            qv = embed_query_text(
                query=query,
                target_dim=dim,
                api_key=api_key if mode == "live" and dim != 256 else None,
                model=eval_settings.gemini_embedding_model,
            )
            best_shot = max(
                shots,
                key=lambda s: cosine_similarity(qv, s.get("embedding", []))
                + 0.08 * sum(1 for tok in query.lower().split() if len(tok) > 2 and tok in (s["summary"] + " " + " ".join(s["tags"])).lower()),
            )
            got_file = asset_by_id[best_shot["asset_id"]]["filename"]
            passed = got_file == expected_filename
            if passed:
                retrieval_hits += 1
            retrieval_details.append(
                {
                    "query": query,
                    "expected": expected_filename,
                    "predicted": got_file,
                    "passed": passed,
                }
            )
        s2_score = round(100.0 * retrieval_hits / len(retrieval_cases), 1)

        # Benchmark 3: Conversational Vertical 9:16 Reframe & Re-render
        chat_res = run_chat_refinement(
            db=db,
            settings=eval_settings,
            project_id=proj_id,
            message="Reframe this cut to 9:16 vertical for Reels and keep kinetic captions.",
            api_key=api_key,
            mode=mode,
        )
        rendered_9_16 = eval_settings.renders_dir / f"{chat_res['run_id']}.mp4"
        probed_9_16 = probe_video(rendered_9_16) if rendered_9_16.exists() else None
        s3_passed = bool(
            chat_res["changed_timeline"]
            and chat_res["timeline"]["aspect_ratio"] == "9:16"
            and probed_9_16
            and probed_9_16.width == 720
            and probed_9_16.height == 1280
        )
        s3_score = 100.0 if s3_passed else 0.0

        overall = round((s1_score * 0.55) + (s2_score * 0.25) + (s3_score * 0.20), 1)
        return {
            "mode": mode,
            "overall_score": overall,
            "duration_ms": int(round((time.monotonic() - t0) * 1000)),
            "scenarios": [
                {
                    "name": "Multi-Take Retake Cleanup & Editorial Craft",
                    "score": s1_score,
                    "checks": scenario_1_checks,
                    "metrics": {
                        "raw_duration_s": diag["raw_duration_s"],
                        "final_duration_s": diag["total_duration_s"],
                        "broll_coverage_pct": diag["broll_coverage_pct"],
                        "unmasked_jump_cuts": diag["unmasked_jump_cuts"],
                        "critic_score": critic["score"],
                        "tool_calls": edit_res["telemetry"]["tool_calls"],
                    },
                },
                {
                    "name": "Semantic Shot & B-Roll Retrieval (P@1)",
                    "score": s2_score,
                    "cases": retrieval_details,
                },
                {
                    "name": "Conversational 9:16 Vertical Reframe & Re-render",
                    "score": s3_score,
                    "output_resolution": (
                        f"{probed_9_16.width}x{probed_9_16.height}" if probed_9_16 else "missing"
                    ),
                    "passed": s3_passed,
                },
            ],
        }


if __name__ == "__main__":
    result = run_benchmark_suite(mode="simulated")
    print(json.dumps(result, indent=2))
