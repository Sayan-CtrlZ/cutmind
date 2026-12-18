"""Stateful non-destructive timeline editor engine and deterministic diagnostics."""

from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional

from app.timeline.models import (
    AspectRatio,
    CaptionSegment,
    DiagnosticReport,
    TimelineClip,
    TimelineProject,
    TimelineSnapshot,
)


class TimelineEngine:
    """Manages non-destructive timeline edits, history snapshots, and validation."""

    def __init__(
        self,
        project_id: str,
        title: str,
        creative_brief: str,
        assets_by_id: Dict[str, Dict[str, Any]],
        shots_by_id: Dict[str, Dict[str, Any]],
        aspect_ratio: AspectRatio = "16:9",
        target_duration_s: float = 22.0,
    ) -> None:
        self.assets_by_id = assets_by_id
        self.shots_by_id = shots_by_id
        self.timeline = TimelineProject(
            project_id=project_id,
            title=title,
            creative_brief=creative_brief,
            aspect_ratio=aspect_ratio,
            target_duration_s=target_duration_s,
        )
        self.history: List[TimelineSnapshot] = []
        self._clip_counter = 0

    def _next_id(self, prefix: str) -> str:
        self._clip_counter += 1
        return f"{prefix}_{self._clip_counter:03d}"

    def _record_snapshot(self, action: str, summary: str) -> None:
        self.history.append(
            TimelineSnapshot(
                step=len(self.history) + 1,
                action=action,
                summary=summary,
                timeline=copy.deepcopy(self.timeline.model_dump()),
            )
        )

    def _repack_v1_positions(self) -> None:
        """Keep V1 clips contiguous from t=0.0s in exact narrative sequence."""
        cursor = 0.0
        for clip in self.timeline.v1_clips:
            clip.duration_s = round(
                (clip.source_out_s - clip.source_in_s) / clip.playback_rate, 3
            )
            clip.timeline_start_s = round(cursor, 3)
            cursor += clip.duration_s

    def _clamp_source_range(
        self, asset_id: str, source_in_s: float, source_out_s: float
    ) -> tuple[float, float, Dict[str, Any]]:
        asset = self.assets_by_id.get(asset_id)
        if not asset:
            raise ValueError(f"Unknown asset_id: {asset_id}")
        asset_dur = float(asset.get("duration_s", 0.0) or 0.0)
        in_s = max(0.0, round(float(source_in_s), 3))
        out_s = round(float(source_out_s), 3)
        if asset_dur > 0:
            out_s = min(out_s, round(asset_dur, 3))
        if out_s - in_s < 0.2:
            raise ValueError(
                f"Clip range too short or out of bounds for {asset_id}: [{in_s}, {out_s}] (asset duration {asset_dur}s)"
            )
        return in_s, out_s, asset

    def set_output_format(
        self, aspect_ratio: Optional[AspectRatio] = None, target_duration_s: Optional[float] = None
    ) -> Dict[str, Any]:
        """Update timeline aspect ratio or target duration."""
        if aspect_ratio:
            self.timeline.aspect_ratio = aspect_ratio
        if target_duration_s is not None and target_duration_s > 0:
            self.timeline.target_duration_s = round(float(target_duration_s), 2)
        self._record_snapshot(
            "set_output_format",
            f"Format={self.timeline.aspect_ratio}, target={self.timeline.target_duration_s}s",
        )
        return {
            "aspect_ratio": self.timeline.aspect_ratio,
            "target_duration_s": self.timeline.target_duration_s,
        }

    def build_narrative_rough_cut(
        self,
        segments: List[Dict[str, Any]],
        editorial_note: str = "",
    ) -> Dict[str, Any]:
        """Construct or replace the V1 A-roll spine from ordered clip/shot specs."""
        if not segments:
            raise ValueError("build_narrative_rough_cut requires at least one segment.")

        new_v1: List[TimelineClip] = []
        for seg in segments:
            shot_id = seg.get("shot_id", "")
            if shot_id and shot_id in self.shots_by_id and not seg.get("asset_id"):
                shot = self.shots_by_id[shot_id]
                asset_id = shot["asset_id"]
                in_s = seg.get("source_in_s", shot["start_s"])
                out_s = seg.get("source_out_s", shot["end_s"])
                label = seg.get("label") or shot.get("summary", "Story beat")[:48]
                transcript = seg.get("transcript_excerpt") or shot.get("transcript_text", "")
            else:
                asset_id = seg["asset_id"]
                in_s = seg["source_in_s"]
                out_s = seg["source_out_s"]
                label = seg.get("label") or "Story beat"
                transcript = seg.get("transcript_excerpt", "")

            clamped_in, clamped_out, asset = self._clamp_source_range(asset_id, in_s, out_s)
            clip = TimelineClip(
                id=self._next_id("v1"),
                track="V1",
                asset_id=asset_id,
                asset_filename=asset["filename"],
                shot_id=shot_id,
                source_in_s=clamped_in,
                source_out_s=clamped_out,
                playback_rate=float(seg.get("playback_rate", 1.0)),
                zoom_punch=float(seg.get("zoom_punch", 1.0)),
                label=label,
                rationale=seg.get("rationale", "Selected for A-roll narrative spine."),
                transcript_excerpt=transcript,
            )
            new_v1.append(clip)

        self.timeline.v1_clips = new_v1
        self._repack_v1_positions()
        if editorial_note:
            self.timeline.editorial_notes.append(editorial_note)
        self._record_snapshot(
            "build_narrative_rough_cut",
            f"Built V1 spine with {len(new_v1)} clips ({self.timeline.total_duration_s:.2f}s).",
        )
        return {
            "v1_clip_ids": [c.id for c in self.timeline.v1_clips],
            "total_duration_s": self.timeline.total_duration_s,
        }

    def trim_clip(
        self,
        clip_id: str,
        new_source_in_s: Optional[float] = None,
        new_source_out_s: Optional[float] = None,
        rationale: str = "",
    ) -> Dict[str, Any]:
        """Tighten in/out points on an existing V1 or V2 clip."""
        for clip in self.timeline.v1_clips:
            if clip.id == clip_id:
                in_s = clip.source_in_s if new_source_in_s is None else new_source_in_s
                out_s = clip.source_out_s if new_source_out_s is None else new_source_out_s
                c_in, c_out, _ = self._clamp_source_range(clip.asset_id, in_s, out_s)
                clip.source_in_s = c_in
                clip.source_out_s = c_out
                if rationale:
                    clip.rationale = rationale
                self._repack_v1_positions()
                self._record_snapshot(
                    "trim_clip",
                    f"Trimmed {clip_id} to [{c_in:.2f}s, {c_out:.2f}s]; total={self.timeline.total_duration_s:.2f}s",
                )
                return {
                    "clip_id": clip_id,
                    "source_in_s": c_in,
                    "source_out_s": c_out,
                    "total_duration_s": self.timeline.total_duration_s,
                }

        for clip in self.timeline.v2_clips:
            if clip.id == clip_id:
                in_s = clip.source_in_s if new_source_in_s is None else new_source_in_s
                out_s = clip.source_out_s if new_source_out_s is None else new_source_out_s
                c_in, c_out, _ = self._clamp_source_range(clip.asset_id, in_s, out_s)
                clip.source_in_s = c_in
                clip.source_out_s = c_out
                clip.duration_s = round((c_out - c_in) / clip.playback_rate, 3)
                if rationale:
                    clip.rationale = rationale
                self._record_snapshot(
                    "trim_clip",
                    f"Trimmed B-roll {clip_id} to [{c_in:.2f}s, {c_out:.2f}s]",
                )
                return {"clip_id": clip_id, "source_in_s": c_in, "source_out_s": c_out}

        raise ValueError(f"Clip {clip_id} not found on timeline.")

    def insert_broll_cutaway(
        self,
        timeline_start_s: float,
        asset_id: str,
        source_in_s: float,
        source_out_s: float,
        label: str,
        rationale: str,
        shot_id: str = "",
    ) -> Dict[str, Any]:
        """Place a B-roll cutaway clip onto track V2 without displacing V1 audio."""
        if not self.timeline.v1_clips:
            raise ValueError("Build V1 rough cut before inserting B-roll cutaways.")

        c_in, c_out, asset = self._clamp_source_range(asset_id, source_in_s, source_out_s)
        dur = round(c_out - c_in, 3)
        v1_end = max(c.timeline_start_s + c.duration_s for c in self.timeline.v1_clips)
        start_s = max(0.0, round(float(timeline_start_s), 3))
        if start_s >= v1_end:
            start_s = max(0.0, round(v1_end - dur, 3))
        if start_s + dur > v1_end:
            dur = round(v1_end - start_s, 3)
            c_out = round(c_in + dur, 3)
        if dur < 0.4:
            raise ValueError("B-roll cutaway must fit at least 0.4s inside the V1 timeline.")

        # Remove overlapping V2 clips so V2 overlays remain clean and non-conflicting
        end_s = start_s + dur
        self.timeline.v2_clips = [
            existing
            for existing in self.timeline.v2_clips
            if (existing.timeline_start_s + existing.duration_s) <= start_s + 0.05
            or existing.timeline_start_s >= end_s - 0.05
        ]

        broll = TimelineClip(
            id=self._next_id("v2"),
            track="V2",
            asset_id=asset_id,
            asset_filename=asset["filename"],
            shot_id=shot_id,
            source_in_s=c_in,
            source_out_s=c_out,
            timeline_start_s=start_s,
            duration_s=dur,
            label=label,
            rationale=rationale,
        )
        self.timeline.v2_clips.append(broll)
        self.timeline.v2_clips.sort(key=lambda c: c.timeline_start_s)
        self._record_snapshot(
            "insert_broll_cutaway",
            f"Inserted B-roll {broll.id} ({asset['filename']}) at t={start_s:.2f}s..{end_s:.2f}s",
        )
        return broll.model_dump()

    def apply_jl_cut(
        self,
        clip_id: str,
        audio_lead_s: float = 0.0,
        audio_trail_s: float = 0.0,
        rationale: str = "",
    ) -> Dict[str, Any]:
        """Configure a J-cut (audio leads video) or L-cut (audio trails video) on a V1 clip."""
        for clip in self.timeline.v1_clips:
            if clip.id == clip_id:
                asset_dur = float(self.assets_by_id[clip.asset_id].get("duration_s", 0.0))
                max_lead = min(1.2, clip.source_in_s, clip.timeline_start_s)
                max_trail = min(1.2, max(0.0, asset_dur - clip.source_out_s)) if asset_dur > 0 else 1.2
                lead = round(min(max(0.0, audio_lead_s), max_lead), 3)
                trail = round(min(max(0.0, audio_trail_s), max_trail), 3)
                if lead == 0.0 and trail == 0.0:
                    # Allow small overlap crossfade even near source start by shifting slightly if requested
                    lead = round(min(max(0.0, audio_lead_s), clip.timeline_start_s, 0.35), 3)
                clip.audio_lead_s = lead
                clip.audio_trail_s = trail
                if lead > 0:
                    clip.transition_in = "j_cut"
                elif trail > 0:
                    clip.transition_in = "l_cut"
                if rationale:
                    clip.rationale = f"{clip.rationale} | J/L-cut: {rationale}".strip(" |")
                self._record_snapshot(
                    "apply_jl_cut",
                    f"Applied J/L-cut on {clip_id} (lead={lead:.2f}s, trail={trail:.2f}s)",
                )
                return {
                    "clip_id": clip_id,
                    "audio_lead_s": lead,
                    "audio_trail_s": trail,
                    "transition_in": clip.transition_in,
                }
        raise ValueError(f"V1 clip {clip_id} not found.")

    def apply_jumpcut_punch_in(
        self,
        clip_id: str,
        zoom_factor: float = 1.14,
        rationale: str = "",
    ) -> Dict[str, Any]:
        """Apply a subtle digital punch-in crop on V1 to visually mask an A-roll jump cut."""
        zoom = round(min(max(1.0, float(zoom_factor)), 1.3), 3)
        for clip in self.timeline.v1_clips:
            if clip.id == clip_id:
                clip.zoom_punch = zoom
                if rationale:
                    clip.rationale = f"{clip.rationale} | Punch-in {zoom}x: {rationale}".strip(" |")
                self._record_snapshot(
                    "apply_jumpcut_punch_in",
                    f"Applied {zoom:.2f}x punch-in on {clip_id}",
                )
                return {"clip_id": clip_id, "zoom_punch": zoom}
        raise ValueError(f"V1 clip {clip_id} not found.")

    def generate_synced_captions(self, style: str = "kinetic") -> Dict[str, Any]:
        """Build timed T1 caption segments aligned to V1 clips and their transcripts."""
        captions: List[CaptionSegment] = []
        for idx, clip in enumerate(self.timeline.v1_clips):
            text = (clip.transcript_excerpt or clip.label or "").strip()
            if not text:
                continue
            words = text.split()
            if not words:
                continue
            # Split long spoken excerpts into readable 5-7 word chunks across clip duration
            chunk_size = 6 if style == "kinetic" else 9
            chunks = [words[i : i + chunk_size] for i in range(0, len(words), chunk_size)]
            total_words = len(words)
            cursor = clip.timeline_start_s
            for c_idx, chunk in enumerate(chunks):
                frac = len(chunk) / total_words
                seg_dur = clip.duration_s * frac
                start_s = round(cursor, 3)
                end_s = round(
                    clip.timeline_start_s + clip.duration_s
                    if c_idx == len(chunks) - 1
                    else cursor + seg_dur,
                    3,
                )
                cursor = end_s
                emphasis = [w.strip(".,!?") for w in chunk if len(w.strip(".,!?")) >= 6][:2]
                captions.append(
                    CaptionSegment(
                        id=f"cap_{idx + 1}_{c_idx + 1}",
                        start_s=start_s,
                        end_s=max(start_s + 0.25, end_s),
                        text=" ".join(chunk),
                        emphasis_words=emphasis,
                    )
                )
        self.timeline.captions = captions
        self._record_snapshot(
            "generate_synced_captions",
            f"Generated {len(captions)} {style} captions across T1.",
        )
        return {"caption_count": len(captions), "style": style}

    def undo_last_edit(self, reason: str = "") -> Dict[str, Any]:
        """Restore the previous timeline snapshot."""
        if len(self.history) <= 1:
            return {"undone": False, "message": "No earlier snapshot to restore."}
        self.history.pop()
        previous = self.history[-1]
        self.timeline = TimelineProject.model_validate(copy.deepcopy(previous.timeline))
        return {
            "undone": True,
            "restored_step": previous.step,
            "reason": reason or "Reverted previous timeline edit.",
            "total_duration_s": self.timeline.total_duration_s,
        }

    def diagnose_timeline(self) -> DiagnosticReport:
        """Compute deterministic editorial craft diagnostics for the current timeline."""
        v1 = self.timeline.v1_clips
        v2 = self.timeline.v2_clips
        total_dur = self.timeline.total_duration_s
        raw_dur = round(
            sum(float(a.get("duration_s", 0.0) or 0.0) for a in self.assets_by_id.values()),
            3,
        )
        compression = round((raw_dur / total_dur), 2) if total_dur > 0 else 0.0

        broll_covered = sum(c.duration_s for c in v2)
        broll_pct = round(min(100.0, (broll_covered / total_dur) * 100.0), 1) if total_dur > 0 else 0.0

        jump_cuts = 0
        unmasked_jump_cuts = 0
        for i in range(1, len(v1)):
            prev_c, curr_c = v1[i - 1], v1[i]
            if prev_c.asset_id == curr_c.asset_id:
                jump_cuts += 1
                cut_t = curr_c.timeline_start_s
                covered_by_broll = any(
                    b.timeline_start_s - 0.15 <= cut_t <= (b.timeline_start_s + b.duration_s + 0.15)
                    for b in v2
                )
                zoom_changed = abs(curr_c.zoom_punch - prev_c.zoom_punch) >= 0.08
                if not covered_by_broll and not zoom_changed:
                    unmasked_jump_cuts += 1

        jl_cuts = sum(1 for c in v1 if c.audio_lead_s > 0.05 or c.audio_trail_s > 0.05)
        punch_ins = sum(1 for c in v1 if c.zoom_punch > 1.05)

        cap_dur = sum(max(0.0, c.end_s - c.start_s) for c in self.timeline.captions)
        cap_pct = round(min(100.0, (cap_dur / total_dur) * 100.0), 1) if total_dur > 0 else 0.0

        word_count = sum(len((c.transcript_excerpt or "").split()) for c in v1)
        wpm = round((word_count / total_dur) * 60.0, 1) if total_dur > 0 else 0.0

        warnings: List[str] = []
        errors: List[str] = []
        if not v1:
            errors.append("Timeline has no V1 primary A-roll clips.")
        if total_dur > 0 and self.timeline.target_duration_s > 0:
            diff_pct = abs(total_dur - self.timeline.target_duration_s) / self.timeline.target_duration_s
            if diff_pct > 0.25:
                warnings.append(
                    f"Edit duration {total_dur:.1f}s deviates >25% from target {self.timeline.target_duration_s:.1f}s."
                )
        if unmasked_jump_cuts > 0:
            warnings.append(
                f"{unmasked_jump_cuts} same-angle jump cut(s) on V1 lack B-roll cover or punch-in zoom."
            )
        if total_dur > 8.0 and broll_pct < 15.0:
            warnings.append("Low B-roll visual cutaway coverage (<15%). Consider adding V2 cutaways.")
        if v1 and cap_pct < 50.0:
            warnings.append("Captions cover less than 50% of the timeline.")

        return DiagnosticReport(
            total_duration_s=total_dur,
            raw_duration_s=raw_dur,
            compression_ratio=compression,
            v1_clip_count=len(v1),
            v2_broll_count=len(v2),
            broll_coverage_pct=broll_pct,
            jump_cut_count=jump_cuts,
            unmasked_jump_cuts=unmasked_jump_cuts,
            jl_cut_count=jl_cuts,
            punch_in_count=punch_ins,
            caption_coverage_pct=cap_pct,
            estimated_wpm=wpm,
            is_valid=len(errors) == 0,
            warnings=warnings,
            errors=errors,
        )
