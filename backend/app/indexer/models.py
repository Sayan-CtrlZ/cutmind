"""Pydantic schemas for Gemini multimodal video indexing and shot retrieval."""

from __future__ import annotations

from typing import List, Literal, Optional
from pydantic import BaseModel, Field

ShotRole = Literal[
    "a_roll_talking_head",
    "b_roll_product",
    "b_roll_metrics",
    "b_roll_action",
    "establishing",
    "dead_air",
    "retake",
]


class ExtractedShot(BaseModel):
    """Single semantic shot/beat returned by Gemini multimodal analysis."""

    start_s: float = Field(..., ge=0.0, description="Shot start time in seconds.")
    end_s: float = Field(..., gt=0.0, description="Shot end time in seconds.")
    shot_type: ShotRole = Field(..., description="Editorial classification of this segment.")
    summary: str = Field(..., description="Concise visual + narrative description of what happens.")
    transcript_text: str = Field(
        default="",
        description="Verbatim spoken words during this segment (empty for pure B-roll/silence).",
    )
    energy: int = Field(default=6, ge=1, le=10, description="Delivery/visual energy from 1 to 10.")
    is_retake: bool = Field(
        default=False,
        description="True if speaker stumbles, restarts, or this take is superseded by a cleaner repeat.",
    )
    retake_group_id: str = Field(
        default="",
        description="Shared group identifier linking repeated takes of the same line.",
    )
    tags: List[str] = Field(
        default_factory=list,
        description="3-6 searchable visual/semantic keywords (e.g. 'timeline', 'founder', 'code').",
    )


class ClipAnalysisSchema(BaseModel):
    """Structured multimodal analysis schema enforced via Gemini Structured Outputs."""

    overall_role: Literal["a_roll", "b_roll", "mixed"] = Field(
        ..., description="Primary editorial role of this clip."
    )
    overall_summary: str = Field(
        ..., description="One-sentence summary of the full clip and its narrative value."
    )
    shots: List[ExtractedShot] = Field(
        ..., description="Chronological ordered list of non-overlapping shots/beats."
    )
    best_hook_shot_index: Optional[int] = Field(
        default=None,
        description="0-based index in shots of the strongest opening hook, if A-roll is present.",
    )
    retake_notes: List[str] = Field(
        default_factory=list,
        description="Editorial observations about false starts, dead air, or usable clean takes.",
    )
