"""Pydantic request and response schemas for the CutMind REST & SSE API."""

from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field

from app.timeline.models import AspectRatio


class CreateProjectRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    creative_brief: str = Field(default="")
    aspect_ratio: AspectRatio = Field(default="16:9")
    target_duration_s: float = Field(default=20.0, gt=1.0, le=300.0)


class SampleProjectRequest(BaseModel):
    auto_index: bool = Field(default=False)
    mode: Literal["auto", "live", "simulated"] = Field(default="auto")


class IndexProjectRequest(BaseModel):
    mode: Literal["auto", "live", "simulated"] = Field(default="auto")
    force: bool = Field(default=False)


class EditProjectRequest(BaseModel):
    brief: Optional[str] = Field(default=None)
    aspect_ratio: Optional[AspectRatio] = Field(default=None)
    target_duration_s: Optional[float] = Field(default=None, gt=1.0, le=300.0)
    mode: Literal["auto", "live", "simulated"] = Field(default="auto")


class ChatRefinementRequest(BaseModel):
    message: str = Field(..., min_length=1)
    mode: Literal["auto", "live", "simulated"] = Field(default="auto")


class RunEvalRequest(BaseModel):
    mode: Literal["simulated", "live"] = Field(default="simulated")
