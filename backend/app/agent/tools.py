"""Stateful editorial tool functions exposed to the CutMind Director Agent."""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional
from pydantic import BaseModel, Field

from app.config import Settings
from app.indexer.embeddings import cosine_similarity, embed_query_text
from app.timeline.engine import TimelineEngine
from app.timeline.models import AspectRatio


class RoughCutSegmentArg(BaseModel):
    """Typed segment specification for building the V1 narrative spine."""

    asset_id: str = Field(..., description="Source asset ID.")
    source_in_s: float = Field(..., ge=0.0, description="Clip in-point in seconds.")
    source_out_s: float = Field(..., gt=0.0, description="Clip out-point in seconds.")
    shot_id: str = Field(default="", description="Optional indexed shot ID.")
    label: str = Field(default="", description="Short story beat label (e.g. 'Hook', 'Payoff').")
    rationale: str = Field(default="", description="Why this beat belongs here.")
    transcript_excerpt: str = Field(default="", description="Spoken dialogue for this beat.")
    zoom_punch: float = Field(default=1.0, ge=1.0, le=1.3, description="Optional zoom punch-in factor.")


class EditorToolset:
    """Binds editorial tools to a project's TimelineEngine, indexed shots, and event emitter."""

    def __init__(
        self,
        engine: TimelineEngine,
        assets: List[Dict[str, Any]],
        shots: List[Dict[str, Any]],
        settings: Settings,
        api_key: Optional[str] = None,
        emit_event: Optional[Callable[[str, Dict[str, Any]], None]] = None,
    ) -> None:
        self.engine = engine
        self.assets = assets
        self.shots = shots
        self.settings = settings
        self.api_key = api_key
        self.emit_event = emit_event
        self.tool_calls_executed = 0

    def _emit(self, step_type: str, payload: Dict[str, Any]) -> None:
        if self.emit_event:
            self.emit_event(step_type, payload)

    def inspect_project_footage(self) -> Dict[str, Any]:
        """Inspect all indexed raw video assets, shots, transcripts, energy scores, and silences."""
        asset_summaries = []
        for asset in self.assets:
            analysis = asset.get("analysis", {})
            asset_shots = [s for s in self.shots if s["asset_id"] == asset["id"]]
            asset_summaries.append(
                {
                    "asset_id": asset["id"],
                    "filename": asset["filename"],
                    "duration_s": asset["duration_s"],
                    "role_hint": asset.get("role_hint", "auto"),
                    "overall_summary": analysis.get("clip_analysis", {}).get("overall_summary", ""),
                    "silences": analysis.get("silences", []),
                    "shots": [
                        {
                            "shot_id": s["id"],
                            "start_s": s["start_s"],
                            "end_s": s["end_s"],
                            "duration_s": round(s["end_s"] - s["start_s"], 2),
                            "shot_type": s["shot_type"],
                            "energy": s["energy"],
                            "is_retake": s["is_retake"],
                            "retake_group_id": s.get("retake_group_id", ""),
                            "summary": s["summary"],
                            "transcript_text": s["transcript_text"],
                            "tags": s["tags"],
                        }
                        for s in asset_shots
                    ],
                }
            )
        return {
            "project_id": self.engine.timeline.project_id,
            "target_duration_s": self.engine.timeline.target_duration_s,
            "aspect_ratio": self.engine.timeline.aspect_ratio,
            "assets": asset_summaries,
        }

    def search_shots_semantic(
        self,
        query: str,
        role_filter: str = "all",
        top_k: int = 4,
    ) -> Dict[str, Any]:
        """Search indexed shots via multimodal Gemini Embedding 2 cosine similarity + tag matching."""
        sample_dim = len(self.shots[0]["embedding"]) if self.shots and self.shots[0].get("embedding") else None
        q_vec = embed_query_text(
            query=query,
            target_dim=sample_dim,
            api_key=self.api_key,
            model=self.settings.gemini_embedding_model,
        )
        q_tokens = set(query.lower().split())

        scored: List[Dict[str, Any]] = []
        for s in self.shots:
            if role_filter == "b_roll" and not str(s["shot_type"]).startswith("b_roll"):
                continue
            if role_filter == "a_roll" and s["shot_type"] != "a_roll_talking_head":
                continue

            vec_sim = cosine_similarity(q_vec, s.get("embedding", []))
            tag_text = " ".join([s["summary"], s["transcript_text"], *s.get("tags", [])]).lower()
            lexical_hits = sum(1 for t in q_tokens if len(t) > 2 and t in tag_text)
            combined = round(vec_sim + 0.08 * lexical_hits, 4)

            scored.append(
                {
                    "shot_id": s["id"],
                    "asset_id": s["asset_id"],
                    "start_s": s["start_s"],
                    "end_s": s["end_s"],
                    "duration_s": round(s["end_s"] - s["start_s"], 2),
                    "shot_type": s["shot_type"],
                    "summary": s["summary"],
                    "tags": s["tags"],
                    "similarity_score": combined,
                }
            )

        scored.sort(key=lambda item: item["similarity_score"], reverse=True)
        return {"query": query, "results": scored[: max(1, min(top_k, 10))]}

    def detect_retakes_and_fillers(self, asset_id: str = "") -> Dict[str, Any]:
        """List all dead-air silences, stumbled takes, and superseded retakes to cut out."""
        flagged_shots = []
        for s in self.shots:
            if asset_id and s["asset_id"] != asset_id:
                continue
            if s["is_retake"] or s["shot_type"] in {"dead_air", "retake"}:
                flagged_shots.append(
                    {
                        "shot_id": s["id"],
                        "asset_id": s["asset_id"],
                        "start_s": s["start_s"],
                        "end_s": s["end_s"],
                        "reason": "retake/stumble" if s["is_retake"] else "dead_air_silence",
                        "retake_group_id": s.get("retake_group_id", ""),
                        "transcript_text": s["transcript_text"],
                    }
                )
        return {"flagged_segments": flagged_shots, "count": len(flagged_shots)}

    def set_output_format(
        self,
        aspect_ratio: AspectRatio = "16:9",
        target_duration_s: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Set timeline aspect ratio ('16:9' or '9:16') and optional target runtime."""
        res = self.engine.set_output_format(aspect_ratio=aspect_ratio, target_duration_s=target_duration_s)
        self._emit("timeline_update", {"timeline": self.engine.timeline.model_dump()})
        return res

    def build_narrative_rough_cut(
        self,
        segments: List[RoughCutSegmentArg],
        editorial_note: str = "",
    ) -> Dict[str, Any]:
        """Construct the V1 A-roll spine in narrative order (hook -> setup -> payoff)."""
        payload = [seg.model_dump() if isinstance(seg, BaseModel) else seg for seg in segments]
        res = self.engine.build_narrative_rough_cut(payload, editorial_note=editorial_note)
        self._emit("timeline_update", {"timeline": self.engine.timeline.model_dump()})
        return res

    def trim_clip(
        self,
        clip_id: str,
        new_source_in_s: Optional[float] = None,
        new_source_out_s: Optional[float] = None,
        rationale: str = "",
    ) -> Dict[str, Any]:
        """Trim source in/out bounds on an existing V1 or V2 clip to tighten pacing."""
        res = self.engine.trim_clip(
            clip_id=clip_id,
            new_source_in_s=new_source_in_s,
            new_source_out_s=new_source_out_s,
            rationale=rationale,
        )
        self._emit("timeline_update", {"timeline": self.engine.timeline.model_dump()})
        return res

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
        """Insert a visual B-roll cutaway onto track V2 while keeping V1 dialogue flowing underneath."""
        res = self.engine.insert_broll_cutaway(
            timeline_start_s=timeline_start_s,
            asset_id=asset_id,
            source_in_s=source_in_s,
            source_out_s=source_out_s,
            label=label,
            rationale=rationale,
            shot_id=shot_id,
        )
        self._emit("timeline_update", {"timeline": self.engine.timeline.model_dump()})
        return res

    def apply_jl_cut(
        self,
        clip_id: str,
        audio_lead_s: float = 0.0,
        audio_trail_s: float = 0.0,
        rationale: str = "",
    ) -> Dict[str, Any]:
        """Create a pro-editor J-cut (audio leads video) or L-cut (audio trails past video cut)."""
        res = self.engine.apply_jl_cut(
            clip_id=clip_id,
            audio_lead_s=audio_lead_s,
            audio_trail_s=audio_trail_s,
            rationale=rationale,
        )
        self._emit("timeline_update", {"timeline": self.engine.timeline.model_dump()})
        return res

    def apply_jumpcut_punch_in(
        self,
        clip_id: str,
        zoom_factor: float = 1.14,
        rationale: str = "",
    ) -> Dict[str, Any]:
        """Apply a subtle digital framing punch-in on V1 to mask an uncovered jump cut."""
        res = self.engine.apply_jumpcut_punch_in(
            clip_id=clip_id,
            zoom_factor=zoom_factor,
            rationale=rationale,
        )
        self._emit("timeline_update", {"timeline": self.engine.timeline.model_dump()})
        return res

    def generate_synced_captions(self, style: str = "kinetic") -> Dict[str, Any]:
        """Generate synced T1 captions from the active V1 dialogue clips."""
        res = self.engine.generate_synced_captions(style=style)
        self._emit("timeline_update", {"timeline": self.engine.timeline.model_dump()})
        return res

    def inspect_timeline_diagnostics(self) -> Dict[str, Any]:
        """Audit current timeline pacing, unmasked jump cuts, B-roll coverage %, J/L-cuts, and clip IDs."""
        diag = self.engine.diagnose_timeline()
        return {
            "diagnostics": diag.model_dump(),
            "v1_clips": [
                {
                    "clip_id": c.id,
                    "timeline_start_s": c.timeline_start_s,
                    "duration_s": c.duration_s,
                    "asset_id": c.asset_id,
                    "source_in_s": c.source_in_s,
                    "source_out_s": c.source_out_s,
                    "zoom_punch": c.zoom_punch,
                    "audio_lead_s": c.audio_lead_s,
                    "audio_trail_s": c.audio_trail_s,
                    "label": c.label,
                }
                for c in self.engine.timeline.v1_clips
            ],
            "v2_clips": [
                {
                    "clip_id": c.id,
                    "timeline_start_s": c.timeline_start_s,
                    "duration_s": c.duration_s,
                    "asset_id": c.asset_id,
                    "label": c.label,
                }
                for c in self.engine.timeline.v2_clips
            ],
        }

    def undo_last_edit(self, reason: str = "") -> Dict[str, Any]:
        """Revert the most recent timeline mutation if diagnostics uncover an issue."""
        res = self.engine.undo_last_edit(reason=reason)
        self._emit("timeline_update", {"timeline": self.engine.timeline.model_dump()})
        return res

    def as_callables(self) -> List[Callable[..., Dict[str, Any]]]:
        """Return ordered list of tool methods for Gemini FunctionDeclaration binding."""
        return [
            self.inspect_project_footage,
            self.search_shots_semantic,
            self.detect_retakes_and_fillers,
            self.set_output_format,
            self.build_narrative_rough_cut,
            self.trim_clip,
            self.insert_broll_cutaway,
            self.apply_jl_cut,
            self.apply_jumpcut_punch_in,
            self.generate_synced_captions,
            self.inspect_timeline_diagnostics,
            self.undo_last_edit,
        ]

    def execute_by_name(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        """Execute a tool by name with validated keyword arguments."""
        mapping = {fn.__name__: fn for fn in self.as_callables()}
        fn = mapping.get(name)
        if not fn:
            return {"error": f"Unknown tool: {name}"}
        self.tool_calls_executed += 1
        try:
            if name == "build_narrative_rough_cut" and isinstance(args.get("segments"), list):
                args = {
                    **args,
                    "segments": [
                        RoughCutSegmentArg.model_validate(s) if isinstance(s, dict) else s
                        for s in args["segments"]
                    ],
                }
            return fn(**args)
        except Exception as exc:
            return {"error": str(exc)}
