"""Unit tests for TimelineEngine non-destructive mutations, undo, and diagnostics."""

from __future__ import annotations

from app.timeline.engine import TimelineEngine


def _make_engine() -> TimelineEngine:
    assets = {
        "a1": {"id": "a1", "filename": "aroll.mp4", "duration_s": 20.0, "has_audio": True},
        "b1": {"id": "b1", "filename": "broll.mp4", "duration_s": 8.0, "has_audio": True},
    }
    shots = {}
    return TimelineEngine(
        project_id="p1",
        title="Test",
        creative_brief="Test brief",
        assets_by_id=assets,
        shots_by_id=shots,
        aspect_ratio="16:9",
        target_duration_s=10.0,
    )


def test_rough_cut_repacks_positions_and_detects_unmasked_jump_cuts() -> None:
    eng = _make_engine()
    eng.build_narrative_rough_cut(
        [
            {"asset_id": "a1", "source_in_s": 2.0, "source_out_s": 6.0, "label": "Hook", "transcript_excerpt": "Hello world this is a test."},
            {"asset_id": "a1", "source_in_s": 9.0, "source_out_s": 14.0, "label": "Body", "transcript_excerpt": "Second beat after jump cut."},
        ]
    )
    assert len(eng.timeline.v1_clips) == 2
    assert eng.timeline.v1_clips[0].timeline_start_s == 0.0
    assert eng.timeline.v1_clips[1].timeline_start_s == 4.0
    assert eng.timeline.total_duration_s == 9.0

    diag_before = eng.diagnose_timeline()
    assert diag_before.jump_cut_count == 1
    assert diag_before.unmasked_jump_cuts == 1

    # Mask jump cut with B-roll cutaway + add J-cut + captions
    eng.insert_broll_cutaway(
        timeline_start_s=3.5,
        asset_id="b1",
        source_in_s=0.0,
        source_out_s=2.2,
        label="UI Cutaway",
        rationale="Cover jump cut at 4.0s.",
    )
    eng.apply_jl_cut("v1_002", audio_lead_s=0.4)
    eng.generate_synced_captions("kinetic")

    diag_after = eng.diagnose_timeline()
    assert diag_after.unmasked_jump_cuts == 0
    assert diag_after.jl_cut_count == 1
    assert diag_after.caption_coverage_pct >= 95.0
    assert diag_after.is_valid


def test_punch_in_and_undo_snapshot() -> None:
    eng = _make_engine()
    eng.build_narrative_rough_cut(
        [
            {"asset_id": "a1", "source_in_s": 0.0, "source_out_s": 4.0, "label": "One"},
            {"asset_id": "a1", "source_in_s": 6.0, "source_out_s": 10.0, "label": "Two"},
        ]
    )
    eng.apply_jumpcut_punch_in("v1_002", zoom_factor=1.15)
    assert eng.diagnose_timeline().unmasked_jump_cuts == 0
    assert eng.timeline.v1_clips[1].zoom_punch == 1.15

    res = eng.undo_last_edit("Revert zoom")
    assert res["undone"] is True
    assert eng.timeline.v1_clips[1].zoom_punch == 1.0
