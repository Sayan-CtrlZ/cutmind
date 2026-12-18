"""Strongly-typed Pydantic v2 Edit Decision List (EDL) & Timeline Graph schema."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field, model_validator

TrackType = Literal["V1", "V2", "A1", "T1"]
TransitionType = Literal["cut", "crossfade", "j_cut", "l_cut"]
AspectRatio = Literal["16:9", "9:16"]


class TimelineClip(BaseModel):
    """Single non-destructive clip instance on the multi-track timeline."""

    id: str = Field(..., description="Unique clip instance identifier on timeline.")
    track: TrackType = Field(..., description="Target track: V1 A-roll, V2 B-roll overlay, etc.")
    asset_id: str = Field(..., description="Source asset ID.")
    asset_filename: str = Field(default="", description="Source media filename.")
    shot_id: str = Field(default="", description="Indexed shot segment ID if linked.")
    source_in_s: float = Field(..., ge=0.0, description="Source in-point in seconds.")
    source_out_s: float = Field(..., gt=0.0, description="Source out-point in seconds.")
    timeline_start_s: float = Field(default=0.0, ge=0.0, description="Start position on timeline.")
    duration_s: float = Field(default=0.0, ge=0.0, description="Effective timeline duration.")
    playback_rate: float = Field(default=1.0, ge=0.5, le=2.5, description="Speed multiplier.")
    zoom_punch: float = Field(
        default=1.0,
        ge=1.0,
        le=1.35,
        description="Digital punch-in zoom factor (e.g. 1.12x to mask jump cuts).",
    )
    audio_lead_s: float = Field(
        default=0.0,
        ge=0.0,
        le=1.5,
        description="J-cut: audio leads video cut by this many seconds.",
    )
    audio_trail_s: float = Field(
        default=0.0,
        ge=0.0,
        le=1.5,
        description="L-cut: audio trails past video cut by this many seconds.",
    )
    transition_in: TransitionType = Field(default="cut")
    label: str = Field(default="", description="Human-readable beat label.")
    rationale: str = Field(default="", description="Editorial reasoning explaining why this clip/cut exists.")
    transcript_excerpt: str = Field(default="", description="Spoken text covered by this clip.")

    @model_validator(mode="after")
    def _validate_bounds(self) -> "TimelineClip":
        if self.source_out_s <= self.source_in_s:
            raise ValueError(
                f"Clip {self.id} has source_out_s ({self.source_out_s}) <= source_in_s ({self.source_in_s})"
            )
        expected = round((self.source_out_s - self.source_in_s) / self.playback_rate, 3)
        if self.duration_s <= 0.0:
            self.duration_s = expected
        return self


class CaptionSegment(BaseModel):
    """Synced kinetic caption segment on T1."""

    id: str
    start_s: float = Field(..., ge=0.0)
    end_s: float = Field(..., gt=0.0)
    text: str
    emphasis_words: List[str] = Field(default_factory=list)


class TimelineSnapshot(BaseModel):
    """Immutable snapshot recorded after every agent tool action for undo/diffing."""

    step: int
    action: str
    summary: str
    timeline: Dict[str, Any]


class DiagnosticReport(BaseModel):
    """Deterministic timeline quality & craft audit."""

    total_duration_s: float
    raw_duration_s: float
    compression_ratio: float
    v1_clip_count: int
    v2_broll_count: int
    broll_coverage_pct: float
    jump_cut_count: int
    unmasked_jump_cuts: int
    jl_cut_count: int
    punch_in_count: int
    caption_coverage_pct: float
    estimated_wpm: float
    is_valid: bool
    warnings: List[str] = Field(default_factory=list)
    errors: List[str] = Field(default_factory=list)


class TimelineProject(BaseModel):
    """Complete multi-track Edit Decision List (EDL) for CutMind."""

    project_id: str
    title: str = "Untitled CutMind Edit"
    creative_brief: str = ""
    aspect_ratio: AspectRatio = "16:9"
    target_duration_s: float = 22.0
    fps: float = 30.0
    v1_clips: List[TimelineClip] = Field(default_factory=list)
    v2_clips: List[TimelineClip] = Field(default_factory=list)
    captions: List[CaptionSegment] = Field(default_factory=list)
    editorial_notes: List[str] = Field(default_factory=list)

    @property
    def total_duration_s(self) -> float:
        """Total duration dictated by the contiguous V1 spine (or V2 end if longer)."""
        v1_end = max((c.timeline_start_s + c.duration_s for c in self.v1_clips), default=0.0)
        v2_end = max((c.timeline_start_s + c.duration_s for c in self.v2_clips), default=0.0)
        return round(max(v1_end, v2_end), 3)


class CriticIssue(BaseModel):
    """Single flaw or suggestion raised by the Editor Critic."""

    severity: Literal["critical", "moderate", "polish"]
    category: Literal["pacing", "jump_cut", "broll_relevance", "audio_transition", "duration", "captions"]
    timestamp_s: Optional[float] = None
    description: str
    recommended_fix: str


class CriticReview(BaseModel):
    """Structured multimodal + heuristic critique returned by the Critic pass."""

    score: int = Field(..., ge=0, le=100)
    approved: bool
    strengths: List[str] = Field(default_factory=list)
    issues: List[CriticIssue] = Field(default_factory=list)
    summary: str
