"""Multimodal & heuristic Editor Critic for verifying pacing, cutaways, and audio flow."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from google import genai
from google.genai import types

from app.config import Settings
from app.media.ffmpeg_utils import extract_storyboard_grid
from app.timeline.engine import TimelineEngine
from app.timeline.models import CriticIssue, CriticReview, DiagnosticReport


def _deterministic_critic_baseline(
    diag: DiagnosticReport,
    target_duration_s: float,
) -> tuple[int, List[str], List[CriticIssue]]:
    """Compute transparent deterministic craft checks before or alongside LLM vision audit."""
    score = 100
    strengths: List[str] = []
    issues: List[CriticIssue] = []

    if not diag.is_valid:
        score -= 40
        for err in diag.errors:
            issues.append(
                CriticIssue(
                    severity="critical",
                    category="pacing",
                    description=err,
                    recommended_fix="Build a valid V1 narrative spine before finalizing.",
                )
            )

    if diag.unmasked_jump_cuts > 0:
        penalty = min(24, diag.unmasked_jump_cuts * 12)
        score -= penalty
        issues.append(
            CriticIssue(
                severity="moderate",
                category="jump_cut",
                description=f"{diag.unmasked_jump_cuts} same-angle jump cut(s) lack B-roll cover or punch-in zoom.",
                recommended_fix="Cover jump cuts with V2 B-roll cutaways or apply 1.14x punch-in zoom.",
            )
        )
    else:
        strengths.append("All same-angle A-roll jump cuts are cleanly masked via B-roll or framing punch-in.")

    if diag.total_duration_s > 6.0 and diag.broll_coverage_pct < 15.0:
        score -= 14
        issues.append(
            CriticIssue(
                severity="moderate",
                category="broll_relevance",
                description=f"B-roll coverage is only {diag.broll_coverage_pct:.1f}% (recommended >= 20%).",
                recommended_fix="Insert relevant V2 B-roll cutaways over middle narrative beats.",
            )
        )
    elif diag.v2_broll_count > 0:
        strengths.append(f"Dynamic visual pacing with {diag.v2_broll_count} B-roll cutaway(s) ({diag.broll_coverage_pct:.1f}% coverage).")

    if diag.v1_clip_count >= 2 and diag.jl_cut_count == 0:
        score -= 8
        issues.append(
            CriticIssue(
                severity="polish",
                category="audio_transition",
                description="No J-cut or L-cut audio overlaps across A-roll transitions.",
                recommended_fix="Apply a 0.35s-0.6s J-cut on key V1 transitions for natural cadence.",
            )
        )
    elif diag.jl_cut_count > 0:
        strengths.append(f"Applied {diag.jl_cut_count} J/L-cut audio lead/trail transition(s).")

    if target_duration_s > 0 and diag.total_duration_s > 0:
        diff_ratio = abs(diag.total_duration_s - target_duration_s) / target_duration_s
        if diff_ratio > 0.30:
            score -= 12
            issues.append(
                CriticIssue(
                    severity="moderate",
                    category="duration",
                    description=f"Runtime {diag.total_duration_s:.1f}s misses target {target_duration_s:.1f}s by >30%.",
                    recommended_fix="Trim secondary beats or adjust segment in/out bounds closer to target duration.",
                )
            )
        else:
            strengths.append(f"Runtime ({diag.total_duration_s:.1f}s) tightly matches creative target ({target_duration_s:.1f}s).")

    if diag.caption_coverage_pct >= 65.0:
        strengths.append(f"Synced captions cover {diag.caption_coverage_pct:.1f}% of dialogue.")
    elif diag.v1_clip_count > 0:
        score -= 8
        issues.append(
            CriticIssue(
                severity="polish",
                category="captions",
                description="Synced T1 captions are missing or incomplete.",
                recommended_fix="Run generate_synced_captions(style='kinetic').",
            )
        )

    return max(0, min(100, score)), strengths, issues


def run_critic_review(
    engine: TimelineEngine,
    rendered_video_path: Optional[Path],
    storyboard_output_path: Path,
    settings: Settings,
    api_key: Optional[str] = None,
    use_live: bool = False,
) -> Tuple[CriticReview, Optional[Path], Dict[str, int]]:
    """Evaluate the draft timeline using deterministic craft metrics + Gemini storyboard vision."""
    diag = engine.diagnose_timeline()
    base_score, base_strengths, base_issues = _deterministic_critic_baseline(
        diag, engine.timeline.target_duration_s
    )
    tokens = {"input_tokens": 0, "output_tokens": 0, "thought_tokens": 0}

    storyboard_path: Optional[Path] = None
    if rendered_video_path and rendered_video_path.exists() and diag.total_duration_s > 0.2:
        dur = diag.total_duration_s
        sample_ts = [round(dur * frac, 2) for frac in (0.08, 0.24, 0.42, 0.60, 0.78, 0.92)]
        storyboard_path = extract_storyboard_grid(
            rendered_video_path,
            sample_ts,
            storyboard_output_path,
            cols=3,
        )

    if use_live and api_key and storyboard_path and storyboard_path.exists():
        try:
            client = genai.Client(api_key=api_key)
            img_bytes = storyboard_path.read_bytes()
            prompt = f"""You are a senior supervising film/video editor reviewing an AI-assembled rough cut.
Creative brief: {engine.timeline.creative_brief}
Target duration: {engine.timeline.target_duration_s:.1f}s | Aspect ratio: {engine.timeline.aspect_ratio}

Timeline JSON:
{json.dumps(engine.timeline.model_dump(), indent=2)}

Deterministic Craft Diagnostics:
{json.dumps(diag.model_dump(), indent=2)}

Baseline heuristic score: {base_score}/100
Baseline findings: {[i.model_dump() for i in base_issues]}

Inspect the attached 6-frame storyboard rendered from the actual compiled MP4.
Check:
1. Visual variety & B-roll alignment with the spoken narrative.
2. Whether jump cuts are covered or punched in cleanly.
3. Whether captions look readable and well-paced.
4. Set `approved=true` ONLY if `score >= 85` and there are no critical/moderate flaws."""

            response = client.models.generate_content(
                model=settings.gemini_critic_model,
                contents=[
                    types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"),
                    prompt,
                ],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=CriticReview,
                    thinking_config=types.ThinkingConfig(thinking_level="LOW"),
                ),
            )
            parsed: CriticReview = response.parsed
            # Ensure deterministic hard flaws cannot be inflated past 84
            final_score = min(parsed.score, base_score) if base_issues else parsed.score
            approved = bool(final_score >= 85 and not any(i.severity == "critical" for i in parsed.issues))
            usage = getattr(response, "usage_metadata", None)
            tokens = {
                "input_tokens": int(getattr(usage, "prompt_token_count", 0) or 0),
                "output_tokens": int(getattr(usage, "candidates_token_count", 0) or 0),
                "thought_tokens": int(getattr(usage, "thoughts_token_count", 0) or 0),
            }
            return (
                CriticReview(
                    score=final_score,
                    approved=approved,
                    strengths=parsed.strengths or base_strengths,
                    issues=parsed.issues or base_issues,
                    summary=parsed.summary,
                ),
                storyboard_path,
                tokens,
            )
        except Exception:
            pass

    approved = base_score >= 85 and not any(i.severity in {"critical", "moderate"} for i in base_issues)
    summary = (
        f"Editorial craft audit scored {base_score}/100: "
        f"{diag.v1_clip_count} A-roll clips, {diag.v2_broll_count} B-roll cutaways "
        f"({diag.broll_coverage_pct:.1f}% coverage), {diag.jl_cut_count} J/L-cut(s), "
        f"{diag.unmasked_jump_cuts} unmasked jump cut(s)."
    )
    return (
        CriticReview(
            score=base_score,
            approved=approved,
            strengths=base_strengths,
            issues=base_issues,
            summary=summary,
        ),
        storyboard_path,
        tokens,
    )
