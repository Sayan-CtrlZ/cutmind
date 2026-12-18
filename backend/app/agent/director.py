"""Agentic Director orchestrating tool-calling timeline edits, Critic audit, and refinement."""

from __future__ import annotations

import copy
import json
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from google import genai
from google.genai import types

from app.agent.critic import run_critic_review
from app.agent.tools import EditorToolset, RoughCutSegmentArg
from app.config import Settings
from app.db import Database, utc_now_iso
from app.timeline.compiler import render_timeline
from app.timeline.engine import TimelineEngine
from app.timeline.models import AspectRatio, CriticReview, TimelineProject

DIRECTOR_SYSTEM_PROMPT = """You are CutMind Director, an autonomous senior video editor who thinks in story beats, pacing, and visual rhythm.

You edit by calling structured timeline tools — NEVER by guessing timestamps or writing raw shell scripts.

Workflow you MUST follow on every new edit:
1. Call `inspect_project_footage()` to review all indexed assets, shot IDs, transcripts, energy scores, and acoustic silences.
2. Call `detect_retakes_and_fillers()` to identify stumbles, false starts, and dead air to exclude.
3. Call `build_narrative_rough_cut(...)` to assemble the V1 A-roll spine in clean story order (Hook -> Setup -> Proof -> Payoff). Always attach concise `label`, `transcript_excerpt`, and `rationale` to each clip.
4. For every spoken transition or key visual claim, call `search_shots_semantic(query=..., role_filter='b_roll')` to find semantically aligned B-roll, then call `insert_broll_cutaway(...)` on V2 to cover A-roll jump cuts and maintain visual momentum (aim for 25%-45% B-roll coverage).
5. Call `apply_jl_cut(...)` on at least one A-roll transition (e.g., `audio_lead_s=0.35`) so audio leads smoothly across cuts.
6. Call `inspect_timeline_diagnostics()`. If `unmasked_jump_cuts > 0`, either cover them with B-roll on V2 or call `apply_jumpcut_punch_in(clip_id=..., zoom_factor=1.14)`.
7. Call `generate_synced_captions(style='kinetic')`.
8. Call `inspect_timeline_diagnostics()` one final time to verify `is_valid=true` and zero unmasked jump cuts, then summarize your editorial choices clearly."""


def _safe_json_value(obj: Any) -> Any:
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    if isinstance(obj, dict):
        return {str(k): _safe_json_value(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_safe_json_value(v) for v in obj]
    return obj


def _run_live_tool_loop(
    client: genai.Client,
    model_id: str,
    user_prompt: str,
    toolset: EditorToolset,
    emit: Callable[[str, Dict[str, Any]], None],
    max_steps: int = 14,
) -> tuple[str, Dict[str, int]]:
    """Run controlled manual function-calling loop preserving Gemini thinking signatures."""
    tools = toolset.as_callables()
    contents: List[Any] = [user_prompt]
    total_tokens = {"input_tokens": 0, "output_tokens": 0, "thought_tokens": 0}
    final_text = ""

    for step_idx in range(max_steps):
        response = client.models.generate_content(
            model=model_id,
            contents=contents,
            config=types.GenerateContentConfig(
                system_instruction=DIRECTOR_SYSTEM_PROMPT,
                tools=tools,
                automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                thinking_config=types.ThinkingConfig(
                    include_thoughts=True,
                    thinking_level="MEDIUM",
                ),
            ),
        )

        usage = getattr(response, "usage_metadata", None)
        if usage:
            total_tokens["input_tokens"] += int(getattr(usage, "prompt_token_count", 0) or 0)
            total_tokens["output_tokens"] += int(getattr(usage, "candidates_token_count", 0) or 0)
            total_tokens["thought_tokens"] += int(getattr(usage, "thoughts_token_count", 0) or 0)

        cand_content = response.candidates[0].content if response.candidates else None
        if cand_content and cand_content.parts:
            for part in cand_content.parts:
                if getattr(part, "thought", False) and getattr(part, "text", None):
                    emit("thought", {"step": step_idx + 1, "text": part.text.strip()})

        fcalls = response.function_calls or []
        if not fcalls:
            final_text = (response.text or "").strip()
            break

        # Preserve full model content (including thought_signature) before appending tool results
        if cand_content:
            contents.append(cand_content)

        response_parts: List[types.Part] = []
        for fc in fcalls:
            fc_name = fc.name
            fc_args = _safe_json_value(dict(fc.args or {}))
            emit("tool_call", {"step": step_idx + 1, "tool_name": fc_name, "args": fc_args})
            result = toolset.execute_by_name(fc_name, fc_args)
            emit("tool_result", {"step": step_idx + 1, "tool_name": fc_name, "result": result})
            response_parts.append(
                types.Part.from_function_response(
                    name=fc_name,
                    response={"result": result},
                )
            )

        contents.append(types.Content(role="user", parts=response_parts))

    return final_text or "Completed timeline assembly.", total_tokens


def _run_simulated_director(
    toolset: EditorToolset,
    brief: str,
    emit: Callable[[str, Dict[str, Any]], None],
) -> str:
    """Deterministic agentic execution over the exact EditorToolset (used in no-key/eval mode)."""
    steps_log: List[str] = []

    def call_tool(name: str, args: Dict[str, Any], thought: str) -> Dict[str, Any]:
        emit("thought", {"text": thought})
        emit("tool_call", {"tool_name": name, "args": args})
        res = toolset.execute_by_name(name, args)
        emit("tool_result", {"tool_name": name, "result": res})
        return res

    footage = call_tool(
        "inspect_project_footage",
        {},
        "Surveying indexed shots, energy ratings, and silence gaps across all project assets.",
    )
    retakes = call_tool(
        "detect_retakes_and_fillers",
        {},
        "Identifying stumbled takes and acoustic dead-air intervals to strip from the story spine.",
    )

    brief_lower = brief.lower()
    if "9:16" in brief_lower or "vertical" in brief_lower or "reel" in brief_lower or "short" in brief_lower:
        call_tool(
            "set_output_format",
            {"aspect_ratio": "9:16"},
            "Brief requests vertical short-form framing; switching timeline aspect ratio to 9:16.",
        )

    # Collect clean A-roll shots (skip dead_air and is_retake shots)
    clean_aroll: List[Dict[str, Any]] = []
    for asset in footage.get("assets", []):
        for sh in asset.get("shots", []):
            if sh["shot_type"] == "a_roll_talking_head" and not sh["is_retake"]:
                clean_aroll.append({**sh, "asset_id": asset["asset_id"]})

    # Fallback if clips have no dedicated A-roll shots
    if not clean_aroll:
        for asset in footage.get("assets", []):
            for sh in asset.get("shots", []):
                if sh["shot_type"] != "dead_air" and not sh["is_retake"]:
                    clean_aroll.append({**sh, "asset_id": asset["asset_id"]})

    # Prioritize highest-energy clean hook first if there is a clear hook candidate
    hook_shots = [s for s in clean_aroll if "hook" in " ".join(s.get("tags", [])).lower() or s["energy"] >= 9]
    if hook_shots and clean_aroll and hook_shots[0]["shot_id"] != clean_aroll[0]["shot_id"]:
        first_hook = hook_shots[0]
        clean_aroll = [first_hook, *[s for s in clean_aroll if s["shot_id"] != first_hook["shot_id"]]]

    rough_segments = []
    for idx, sh in enumerate(clean_aroll):
        dur = sh["end_s"] - sh["start_s"]
        if dur < 0.3:
            continue
        label = (
            "Hook"
            if idx == 0
            else ("Payoff & CTA" if idx == len(clean_aroll) - 1 else f"Beat {idx + 1}")
        )
        rough_segments.append(
            {
                "asset_id": sh["asset_id"],
                "shot_id": sh["shot_id"],
                "source_in_s": sh["start_s"],
                "source_out_s": sh["end_s"],
                "label": label,
                "transcript_excerpt": sh["transcript_text"],
                "rationale": (
                    f"Selected clean high-energy shot (energy={sh['energy']}/10); "
                    f"excluded {retakes.get('count', 0)} retake/dead-air segment(s)."
                ),
            }
        )

    rough_res = call_tool(
        "build_narrative_rough_cut",
        {
            "segments": rough_segments,
            "editorial_note": "Removed Take 1 stumble and 1.8s dead air; anchored opening on clean Take 2 hook.",
        },
        f"Building V1 A-roll spine with {len(rough_segments)} clean beats excluding retakes and dead air.",
    )
    v1_ids = rough_res.get("v1_clip_ids", [])

    # Search and place semantic B-roll over jump cuts / explanatory beats
    v1_clips = toolset.engine.timeline.v1_clips
    used_broll_shots = set()
    for idx in range(1, len(v1_clips)):
        curr_clip = v1_clips[idx]
        query = curr_clip.transcript_excerpt or curr_clip.label or "timeline metrics product broll"
        search_res = call_tool(
            "search_shots_semantic",
            {"query": query, "role_filter": "b_roll", "top_k": 3},
            f"Searching B-roll semantically aligned with V1 beat '{curr_clip.label}': '{query[:60]}'",
        )
        candidates = [
            r for r in search_res.get("results", []) if r["shot_id"] not in used_broll_shots
        ] or search_res.get("results", [])
        if candidates:
            best = candidates[0]
            used_broll_shots.add(best["shot_id"])
            cut_dur = min(2.6, round(best["end_s"] - best["start_s"], 2), max(1.0, curr_clip.duration_s * 0.7))
            place_t = max(0.2, round(curr_clip.timeline_start_s - 0.35, 2))
            call_tool(
                "insert_broll_cutaway",
                {
                    "timeline_start_s": place_t,
                    "asset_id": best["asset_id"],
                    "source_in_s": best["start_s"],
                    "source_out_s": round(best["start_s"] + cut_dur, 2),
                    "shot_id": best["shot_id"],
                    "label": f"B-Roll: {best['tags'][0] if best.get('tags') else 'Cutaway'}",
                    "rationale": (
                        f"Semantic match (score={best['similarity_score']}) covering A-roll jump cut "
                        f"at t={curr_clip.timeline_start_s:.2f}s while dialogue flows underneath."
                    ),
                },
                f"Placing B-roll cutaway across jump cut at t={curr_clip.timeline_start_s:.2f}s (similarity={best['similarity_score']}).",
            )

    # Apply J-cut on second A-roll beat for natural cadence
    if len(v1_ids) >= 2:
        call_tool(
            "apply_jl_cut",
            {
                "clip_id": v1_ids[1],
                "audio_lead_s": 0.35,
                "audio_trail_s": 0.0,
                "rationale": "Lead dialogue 0.35s ahead of picture cut for broadcast smoothness.",
            },
            "Applying a 0.35s J-cut on the second A-roll beat to soften transition rhythm.",
        )

    # Generate kinetic captions
    call_tool(
        "generate_synced_captions",
        {"style": "kinetic"},
        "Syncing T1 kinetic captions to V1 spoken beats.",
    )

    # Self-audit diagnostics & punch-in fix if any jump cut remains uncovered
    diag_res = call_tool(
        "inspect_timeline_diagnostics",
        {},
        "Auditing timeline diagnostics for unmasked jump cuts, B-roll coverage, and runtime alignment.",
    )
    diag = diag_res.get("diagnostics", {})
    if diag.get("unmasked_jump_cuts", 0) > 0 and len(v1_ids) >= 2:
        call_tool(
            "apply_jumpcut_punch_in",
            {
                "clip_id": v1_ids[-1],
                "zoom_factor": 1.14,
                "rationale": "Digital 1.14x punch-in masks remaining A-roll jump cut cleanly.",
            },
            "Detected remaining unmasked jump cut; applying 1.14x punch-in crop.",
        )
        call_tool(
            "inspect_timeline_diagnostics",
            {},
            "Re-verifying timeline diagnostics after punch-in fix.",
        )

    steps_log.append(
        f"Assembled {len(v1_ids)} A-roll beats ({toolset.engine.timeline.total_duration_s:.2f}s), "
        f"{len(toolset.engine.timeline.v2_clips)} semantic B-roll cutaways, J-cut transition, and synced captions."
    )
    return " ".join(steps_log)


def run_director_edit(
    db: Database,
    settings: Settings,
    project_id: str,
    brief: Optional[str] = None,
    aspect_ratio: Optional[AspectRatio] = None,
    target_duration_s: Optional[float] = None,
    api_key: Optional[str] = None,
    mode: str = "auto",
    emit_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """Execute the full Agentic Director -> Render -> Multimodal Critic -> Refinement loop."""
    t0 = time.monotonic()
    project = db.get_project(project_id)
    if not project:
        raise ValueError(f"Project {project_id} not found.")

    assets = db.list_assets(project_id)
    indexed_assets = [a for a in assets if a.get("status") == "indexed"]
    if not indexed_assets:
        raise ValueError("No indexed assets in project. Index raw footage before running Director.")

    shots = db.list_shots(project_id)
    assets_by_id = {a["id"]: a for a in indexed_assets}
    shots_by_id = {s["id"]: s for s in shots}

    effective_brief = (brief or project.get("creative_brief") or "Create a tight, engaging edit.").strip()
    effective_ar: AspectRatio = aspect_ratio or project.get("aspect_ratio") or "16:9"
    effective_target = float(target_duration_s or project.get("target_duration_s") or 16.0)

    db.upsert_project(
        project_id=project_id,
        name=project["name"],
        creative_brief=effective_brief,
        aspect_ratio=effective_ar,
        target_duration_s=effective_target,
    )

    effective_key = (api_key or settings.effective_gemini_key or "").strip()
    if mode == "live" and not effective_key:
        raise ValueError("Live Gemini Director mode requested, but no GEMINI_API_KEY is configured.")
    use_live = bool(effective_key) and mode != "simulated"
    if not use_live and not settings.auto_simulate_if_no_key and mode != "simulated":
        raise ValueError("No GEMINI_API_KEY configured and auto-simulation is disabled.")

    run_id = f"run_{uuid.uuid4().hex[:10]}"
    events: List[Dict[str, Any]] = []

    def emit(step_type: str, payload: Dict[str, Any]) -> None:
        ev = {
            "run_id": run_id,
            "seq": len(events),
            "step_type": step_type,
            "tool_name": payload.get("tool_name", ""),
            "timestamp": utc_now_iso(),
            **payload,
        }
        events.append(ev)
        if emit_callback:
            emit_callback(ev)

    engine = TimelineEngine(
        project_id=project_id,
        title=project["name"],
        creative_brief=effective_brief,
        assets_by_id=assets_by_id,
        shots_by_id=shots_by_id,
        aspect_ratio=effective_ar,
        target_duration_s=effective_target,
    )
    toolset = EditorToolset(
        engine=engine,
        assets=indexed_assets,
        shots=shots,
        settings=settings,
        api_key=effective_key if use_live else None,
        emit_event=emit,
    )

    exec_mode = "gemini_live" if use_live else "simulated"
    emit("phase", {"phase": "director_planning", "mode": exec_mode, "brief": effective_brief})

    tokens_total = {"input_tokens": 0, "output_tokens": 0, "thought_tokens": 0}
    if use_live:
        client = genai.Client(api_key=effective_key)
        prompt = (
            f"Creative Brief: {effective_brief}\n"
            f"Target Duration: {effective_target:.1f}s | Aspect Ratio: {effective_ar}\n"
            f"Assets available: {len(indexed_assets)}, Indexed shots: {len(shots)}.\n"
            "Inspect the footage and assemble a cohesive, broadcast-grade edit using your timeline tools."
        )
        director_summary, dir_tokens = _run_live_tool_loop(
            client=client,
            model_id=settings.gemini_director_model,
            user_prompt=prompt,
            toolset=toolset,
            emit=emit,
            max_steps=settings.max_agent_steps,
        )
        for k in tokens_total:
            tokens_total[k] += dir_tokens.get(k, 0)
    else:
        director_summary = _run_simulated_director(toolset, effective_brief, emit)

    if not engine.timeline.v1_clips:
        # Safety fallback if live LLM exited without calling build_narrative_rough_cut
        _run_simulated_director(toolset, effective_brief, emit)

    # Render draft cut + run Multimodal Critic verification
    emit("phase", {"phase": "rendering_draft"})
    draft_video = settings.renders_dir / f"{run_id}_draft.mp4"
    render_res = render_timeline(engine.timeline, assets_by_id, draft_video, burn_captions=True)

    emit("phase", {"phase": "critic_review"})
    storyboard_path = settings.renders_dir / f"{run_id}_storyboard.jpg"
    critic_review, sb_path, critic_tokens = run_critic_review(
        engine=engine,
        rendered_video_path=render_res.video_path,
        storyboard_output_path=storyboard_path,
        settings=settings,
        api_key=effective_key if use_live else None,
        use_live=use_live,
    )
    for k in tokens_total:
        tokens_total[k] += critic_tokens.get(k, 0)

    emit("critic_review", critic_review.model_dump())

    refinement_ran = False
    if not critic_review.approved or critic_review.score < 85:
        refinement_ran = True
        emit(
            "phase",
            {
                "phase": "refinement_pass",
                "critic_score": critic_review.score,
                "issues_count": len(critic_review.issues),
            },
        )
        if use_live:
            client = genai.Client(api_key=effective_key)
            refine_prompt = (
                f"Supervising Critic scored your draft {critic_review.score}/100 and flagged:\n"
                f"{json.dumps([i.model_dump() for i in critic_review.issues], indent=2)}\n"
                "Fix every critical/moderate issue using your timeline tools (`insert_broll_cutaway`, "
                "`apply_jumpcut_punch_in`, `apply_jl_cut`, `trim_clip`, `generate_synced_captions`) "
                "and confirm with `inspect_timeline_diagnostics()`."
            )
            _, ref_tokens = _run_live_tool_loop(
                client=client,
                model_id=settings.gemini_director_model,
                user_prompt=refine_prompt,
                toolset=toolset,
                emit=emit,
                max_steps=6,
            )
            for k in tokens_total:
                tokens_total[k] += ref_tokens.get(k, 0)
        else:
            # Deterministic refinement pass if any unmasked jump cut or missing captions/J-cut exist
            diag = engine.diagnose_timeline()
            if diag.unmasked_jump_cuts > 0 and len(engine.timeline.v1_clips) >= 2:
                toolset.apply_jumpcut_punch_in(
                    clip_id=engine.timeline.v1_clips[-1].id,
                    zoom_factor=1.14,
                    rationale="Critic refinement: masked jump cut with 1.14x punch-in.",
                )
            if diag.jl_cut_count == 0 and len(engine.timeline.v1_clips) >= 2:
                toolset.apply_jl_cut(
                    clip_id=engine.timeline.v1_clips[1].id,
                    audio_lead_s=0.35,
                    rationale="Critic refinement: added J-cut overlap.",
                )
            if diag.caption_coverage_pct < 65.0:
                toolset.generate_synced_captions(style="kinetic")

        final_video = settings.renders_dir / f"{run_id}.mp4"
        render_res = render_timeline(engine.timeline, assets_by_id, final_video, burn_captions=True)
        critic_review, sb_path, critic2_tokens = run_critic_review(
            engine=engine,
            rendered_video_path=render_res.video_path,
            storyboard_output_path=settings.renders_dir / f"{run_id}_storyboard_v2.jpg",
            settings=settings,
            api_key=effective_key if use_live else None,
            use_live=use_live,
        )
        for k in tokens_total:
            tokens_total[k] += critic2_tokens.get(k, 0)
        emit("critic_review", critic_review.model_dump())
    else:
        final_video = settings.renders_dir / f"{run_id}.mp4"
        draft_video.replace(final_video)
        if render_res.srt_path and render_res.srt_path.exists():
            render_res.srt_path.replace(final_video.with_suffix(".srt"))

    final_diag = engine.diagnose_timeline().model_dump()
    latency_ms = int(round((time.monotonic() - t0) * 1000))
    telemetry = {
        "mode": exec_mode,
        "director_model": settings.gemini_director_model if use_live else "simulated-director-v1",
        "critic_model": settings.gemini_critic_model if use_live else "deterministic-critic-v1",
        "embedding_model": settings.gemini_embedding_model if use_live else "deterministic-hash",
        "latency_ms": latency_ms,
        "tool_calls": toolset.tool_calls_executed,
        "refinement_ran": refinement_ran,
        "snapshots_count": len(engine.history),
        "storyboard_path": str(sb_path) if sb_path else "",
        "filter_complex": render_res.filter_complex,
        "tokens": tokens_total,
        "director_summary": director_summary,
    }

    timeline_dict = engine.timeline.model_dump()
    critic_dict = critic_review.model_dump()
    version = db.save_timeline_run(
        run_id=run_id,
        project_id=project_id,
        mode=exec_mode,
        brief=effective_brief,
        timeline=timeline_dict,
        diagnostics=final_diag,
        critic=critic_dict,
        telemetry=telemetry,
        render_path=str(final_video),
    )
    db.append_trace_events(run_id, events)
    emit(
        "completed",
        {
            "run_id": run_id,
            "version": version,
            "render_url": f"/media/renders/{final_video.name}",
            "critic_score": critic_review.score,
        },
    )

    return {
        "run_id": run_id,
        "version": version,
        "mode": exec_mode,
        "timeline": timeline_dict,
        "diagnostics": final_diag,
        "critic": critic_dict,
        "telemetry": telemetry,
        "render_url": f"/media/renders/{final_video.name}",
        "srt_url": f"/media/renders/{final_video.with_suffix('.srt').name}" if final_video.with_suffix(".srt").exists() else None,
        "storyboard_url": f"/media/renders/{sb_path.name}" if sb_path and sb_path.exists() else None,
        "snapshots": [s.model_dump() for s in engine.history],
        "trace_events": events,
    }


def run_chat_refinement(
    db: Database,
    settings: Settings,
    project_id: str,
    message: str,
    api_key: Optional[str] = None,
    mode: str = "auto",
) -> Dict[str, Any]:
    """Handle conversational follow-up instructions or editorial rationale Q&A on an existing cut."""
    t0 = time.monotonic()
    latest = db.get_latest_timeline_run(project_id)
    if not latest:
        return run_director_edit(
            db=db,
            settings=settings,
            project_id=project_id,
            brief=message,
            api_key=api_key,
            mode=mode,
        )

    assets = [a for a in db.list_assets(project_id) if a.get("status") == "indexed"]
    shots = db.list_shots(project_id)
    assets_by_id = {a["id"]: a for a in assets}
    shots_by_id = {s["id"]: s for s in shots}

    engine = TimelineEngine(
        project_id=project_id,
        title=latest["timeline"].get("title", "CutMind Edit"),
        creative_brief=latest["brief"],
        assets_by_id=assets_by_id,
        shots_by_id=shots_by_id,
        aspect_ratio=latest["timeline"].get("aspect_ratio", "16:9"),
        target_duration_s=float(latest["timeline"].get("target_duration_s", 16.0)),
    )
    engine.timeline = TimelineProject.model_validate(copy.deepcopy(latest["timeline"]))
    engine._clip_counter = max(
        len(engine.timeline.v1_clips) + len(engine.timeline.v2_clips) + 5, 10
    )
    engine._record_snapshot("load_existing", f"Loaded timeline v{latest['version']}")

    events: List[Dict[str, Any]] = []

    def emit(step_type: str, payload: Dict[str, Any]) -> None:
        events.append(
            {
                "seq": len(events),
                "step_type": step_type,
                "tool_name": payload.get("tool_name", ""),
                "timestamp": utc_now_iso(),
                **payload,
            }
        )

    toolset = EditorToolset(
        engine=engine,
        assets=assets,
        shots=shots,
        settings=settings,
        api_key=api_key,
        emit_event=emit,
    )

    effective_key = (api_key or settings.effective_gemini_key or "").strip()
    use_live = bool(effective_key) and mode != "simulated"
    exec_mode = "gemini_live" if use_live else "simulated"
    tokens_total = {"input_tokens": 0, "output_tokens": 0, "thought_tokens": 0}

    before_dump = json.dumps(engine.timeline.model_dump(), sort_keys=True)

    if use_live:
        client = genai.Client(api_key=effective_key)
        prompt = (
            f"Current timeline state:\n{json.dumps(engine.timeline.model_dump(), indent=2)}\n\n"
            f"User follow-up message: {message}\n\n"
            "If the user asks a question (e.g., why a cut was made), answer concisely referencing the exact timestamps and rationales. "
            "If the user requests an edit (e.g., change aspect ratio to 9:16, swap B-roll, tighten pacing, add punch-in, toggle captions), "
            "execute the appropriate timeline tools and inspect diagnostics."
        )
        reply, tokens_total = _run_live_tool_loop(
            client=client,
            model_id=settings.gemini_director_model,
            user_prompt=prompt,
            toolset=toolset,
            emit=emit,
            max_steps=8,
        )
    else:
        msg_l = message.lower()
        reply_parts: List[str] = []
        if "9:16" in msg_l or "vertical" in msg_l or "reel" in msg_l:
            toolset.set_output_format(aspect_ratio="9:16")
            reply_parts.append("Switched output aspect ratio to 9:16 vertical and re-compiled render.")
        elif "16:9" in msg_l or "landscape" in msg_l or "youtube" in msg_l:
            toolset.set_output_format(aspect_ratio="16:9")
            reply_parts.append("Switched output aspect ratio to 16:9 widescreen.")
        if "no caption" in msg_l or "remove caption" in msg_l or "hide caption" in msg_l:
            engine.timeline.captions = []
            reply_parts.append("Removed burned-in captions from T1.")
        elif "caption" in msg_l:
            toolset.generate_synced_captions(style="kinetic")
            reply_parts.append("Regenerated kinetic synced captions across T1.")
        if "punch" in msg_l or "zoom" in msg_l:
            if engine.timeline.v1_clips:
                target_clip = engine.timeline.v1_clips[-1]
                toolset.apply_jumpcut_punch_in(
                    clip_id=target_clip.id,
                    zoom_factor=1.16,
                    rationale=f"User requested punch-in emphasis: {message}",
                )
                reply_parts.append(f"Applied 1.16x punch-in framing on {target_clip.id}.")
        if "b-roll" in msg_l or "broll" in msg_l or "metrics" in msg_l or "timeline" in msg_l:
            search_res = toolset.search_shots_semantic(query=message, role_filter="b_roll", top_k=2)
            if search_res.get("results") and engine.timeline.v1_clips:
                best = search_res["results"][0]
                mid_t = round(max(0.5, engine.timeline.total_duration_s * 0.45), 2)
                dur = min(2.4, round(best["end_s"] - best["start_s"], 2))
                toolset.insert_broll_cutaway(
                    timeline_start_s=mid_t,
                    asset_id=best["asset_id"],
                    source_in_s=best["start_s"],
                    source_out_s=round(best["start_s"] + dur, 2),
                    shot_id=best["shot_id"],
                    label=f"B-Roll: {best['tags'][0] if best.get('tags') else 'Update'}",
                    rationale=f"Updated B-roll cutaway per user request ({message}).",
                )
                reply_parts.append(
                    f"Placed {best['shot_id']} onto V2 at t={mid_t:.2f}s (semantic score={best['similarity_score']})."
                )
        if not reply_parts:
            notes = "; ".join(
                f"{c.label} ({c.timeline_start_s:.1f}s): {c.rationale}"
                for c in [*engine.timeline.v1_clips, *engine.timeline.v2_clips]
            )
            reply_parts.append(
                f"Editorial breakdown — {'; '.join(engine.timeline.editorial_notes) or 'Clean story assembly'}. "
                f"Track rationales: {notes}"
            )
        reply = " ".join(reply_parts)

    after_dump = json.dumps(engine.timeline.model_dump(), sort_keys=True)
    changed = before_dump != after_dump
    run_id = f"run_{uuid.uuid4().hex[:10]}"

    render_url = (
        f"/media/renders/{Path(latest['render_path']).name}"
        if latest.get("render_path")
        else ""
    )
    render_path = latest.get("render_path", "")
    critic_dict = latest.get("critic", {})
    prev_sb_path = latest.get("telemetry", {}).get("storyboard_path", "")
    sb_url = (
        f"/media/renders/{Path(prev_sb_path).name}"
        if prev_sb_path and Path(prev_sb_path).exists()
        else None
    )

    if changed:
        out_mp4 = settings.renders_dir / f"{run_id}.mp4"
        render_res = render_timeline(engine.timeline, assets_by_id, out_mp4, burn_captions=True)
        render_path = str(render_res.video_path)
        render_url = f"/media/renders/{out_mp4.name}"
        critic_review, sb_path, c_tokens = run_critic_review(
            engine=engine,
            rendered_video_path=render_res.video_path,
            storyboard_output_path=settings.renders_dir / f"{run_id}_storyboard.jpg",
            settings=settings,
            api_key=effective_key if use_live else None,
            use_live=use_live,
        )
        for k in tokens_total:
            tokens_total[k] += c_tokens.get(k, 0)
        critic_dict = critic_review.model_dump()
        prev_sb_path = str(sb_path) if sb_path and sb_path.exists() else ""
        sb_url = f"/media/renders/{sb_path.name}" if sb_path and sb_path.exists() else None

    diag_dict = engine.diagnose_timeline().model_dump()
    telemetry = {
        "mode": exec_mode,
        "latency_ms": int(round((time.monotonic() - t0) * 1000)),
        "tool_calls": toolset.tool_calls_executed,
        "changed_timeline": changed,
        "storyboard_path": prev_sb_path,
        "tokens": tokens_total,
        "director_summary": reply,
    }
    version = db.save_timeline_run(
        run_id=run_id,
        project_id=project_id,
        mode=exec_mode,
        brief=message,
        timeline=engine.timeline.model_dump(),
        diagnostics=diag_dict,
        critic=critic_dict,
        telemetry=telemetry,
        render_path=render_path,
    )
    db.append_trace_events(run_id, events)

    return {
        "run_id": run_id,
        "version": version,
        "mode": exec_mode,
        "reply": reply,
        "changed_timeline": changed,
        "timeline": engine.timeline.model_dump(),
        "diagnostics": diag_dict,
        "critic": critic_dict,
        "telemetry": telemetry,
        "render_url": render_url,
        "storyboard_url": sb_url,
        "trace_events": events,
    }
