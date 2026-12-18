"""Deterministic FFmpeg filter_complex DAG compiler and media renderer."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.media.ffmpeg_utils import get_ffmpeg_exe
from app.timeline.models import CaptionSegment, TimelineProject


@dataclass(frozen=True)
class RenderResult:
    """Rendered output artifact paths and compiled FFmpeg graph metadata."""

    video_path: Path
    srt_path: Optional[Path]
    filter_complex: str
    command: List[str]
    duration_s: float


def _format_srt_ts(seconds: float) -> str:
    ms_total = max(0, int(round(seconds * 1000)))
    hours, rem = divmod(ms_total, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def write_srt(captions: List[CaptionSegment], output_path: Path) -> Path:
    """Write timeline T1 captions to standard SubRip (.srt) format."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    lines: List[str] = []
    for idx, cap in enumerate(captions, start=1):
        lines.append(str(idx))
        lines.append(f"{_format_srt_ts(cap.start_s)} --> {_format_srt_ts(cap.end_s)}")
        lines.append(cap.text.strip())
        lines.append("")
    output_path.write_text("\n".join(lines), encoding="utf-8")
    return output_path


def resolve_dimensions(aspect_ratio: str) -> Tuple[int, int]:
    """Return clean even-numbered render dimensions."""
    if aspect_ratio == "9:16":
        return 720, 1280
    return 1280, 720


def build_filter_graph(
    timeline: TimelineProject,
    assets_by_id: Dict[str, Dict[str, Any]],
    srt_filename: Optional[str] = None,
) -> Tuple[List[Path], str]:
    """Compile a TimelineProject into deduplicated inputs and an FFmpeg filter_complex DAG."""
    if not timeline.v1_clips:
        raise ValueError("Cannot compile empty timeline (no V1 clips).")

    width, height = resolve_dimensions(timeline.aspect_ratio)
    fps = int(round(timeline.fps or 30))

    input_paths: List[Path] = []
    asset_input_idx: Dict[str, int] = {}

    for clip in [*timeline.v1_clips, *timeline.v2_clips]:
        if clip.asset_id not in asset_input_idx:
            asset = assets_by_id.get(clip.asset_id)
            if not asset:
                raise ValueError(f"Asset {clip.asset_id} missing during compilation.")
            asset_input_idx[clip.asset_id] = len(input_paths)
            input_paths.append(Path(asset["file_path"]))

    filters: List[str] = []
    v1_labels: List[str] = []
    a1_labels: List[str] = []

    for idx, clip in enumerate(timeline.v1_clips):
        in_idx = asset_input_idx[clip.asset_id]
        asset = assets_by_id[clip.asset_id]
        asset_dur = float(asset.get("duration_s", 0.0) or 0.0)

        # Video branch with optional digital punch-in zoom
        v_pts = (
            f"setpts=(PTS-STARTPTS)/{clip.playback_rate:.4f}"
            if abs(clip.playback_rate - 1.0) > 1e-3
            else "setpts=PTS-STARTPTS"
        )
        if clip.zoom_punch > 1.01:
            zw = int(round(width * clip.zoom_punch / 2.0) * 2)
            zh = int(round(height * clip.zoom_punch / 2.0) * 2)
            scale_crop = (
                f"scale={zw}:{zh}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height}"
            )
        else:
            scale_crop = (
                f"scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height}"
            )

        v_lbl = f"v1_{idx}"
        filters.append(
            f"[{in_idx}:v]trim=start={clip.source_in_s:.3f}:end={clip.source_out_s:.3f},"
            f"{v_pts},{scale_crop},fps={fps},setsar=1,format=yuv420p[{v_lbl}]"
        )
        v1_labels.append(f"[{v_lbl}]")

        # Audio branch with real J-cut / L-cut overlap offsets
        a_lbl = f"a1_{idx}"
        if not asset.get("has_audio", True):
            filters.append(
                f"anullsrc=channel_layout=stereo:sample_rate=44100,"
                f"atrim=0:{clip.duration_s:.3f}[{a_lbl}]"
            )
            delay_ms = int(round(clip.timeline_start_s * 1000))
            if delay_ms > 0:
                a_del = f"a1d_{idx}"
                filters[-1] = filters[-1].replace(f"[{a_lbl}]", f"[{a_lbl}_raw]")
                filters.append(f"[{a_lbl}_raw]adelay={delay_ms}|{delay_ms}[{a_lbl}]")
        else:
            actual_lead = min(clip.audio_lead_s, clip.source_in_s, clip.timeline_start_s)
            actual_trail = (
                min(clip.audio_trail_s, max(0.0, asset_dur - clip.source_out_s))
                if asset_dur > 0
                else clip.audio_trail_s
            )
            a_in = round(clip.source_in_s - actual_lead, 3)
            a_out = round(clip.source_out_s + actual_trail, 3)
            a_dur = max(0.15, round((a_out - a_in) / clip.playback_rate, 3))
            a_start_tl = max(0.0, round(clip.timeline_start_s - actual_lead, 3))
            delay_ms = int(round(a_start_tl * 1000))

            fade_in_d = min(0.18 if actual_lead > 0.05 else 0.03, a_dur / 3.0)
            fade_out_d = min(0.18 if actual_trail > 0.05 else 0.04, a_dur / 3.0)
            fade_out_st = max(0.0, round(a_dur - fade_out_d, 3))

            chain = [
                f"[{in_idx}:a]atrim=start={a_in:.3f}:end={a_out:.3f}",
                "asetpts=PTS-STARTPTS",
            ]
            if abs(clip.playback_rate - 1.0) > 1e-3:
                chain.append(f"atempo={clip.playback_rate:.4f}")
            chain.append("aformat=sample_rates=44100:channel_layouts=stereo")
            chain.append(f"afade=t=in:st=0:d={fade_in_d:.3f}")
            chain.append(f"afade=t=out:st={fade_out_st:.3f}:d={fade_out_d:.3f}")
            if delay_ms > 0:
                chain.append(f"adelay={delay_ms}|{delay_ms}")
            filters.append(",".join(chain) + f"[{a_lbl}]")

        a1_labels.append(f"[{a_lbl}]")

    if len(v1_labels) == 1:
        v_current = v1_labels[0].strip("[]")
    else:
        v_current = "v_base"
        filters.append(f"{''.join(v1_labels)}concat=n={len(v1_labels)}:v=1:a=0[{v_current}]")

    # Overlay V2 B-roll cutaways
    for b_idx, broll in enumerate(timeline.v2_clips):
        in_idx = asset_input_idx[broll.asset_id]
        b_pts = (
            f"setpts=(PTS-STARTPTS)/{broll.playback_rate:.4f}+{broll.timeline_start_s:.3f}/TB"
            if abs(broll.playback_rate - 1.0) > 1e-3
            else f"setpts=PTS-STARTPTS+{broll.timeline_start_s:.3f}/TB"
        )
        b_lbl = f"v2_{b_idx}"
        out_lbl = f"v_ov_{b_idx}"
        end_t = round(broll.timeline_start_s + broll.duration_s, 3)
        filters.append(
            f"[{in_idx}:v]trim=start={broll.source_in_s:.3f}:end={broll.source_out_s:.3f},"
            f"{b_pts},scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},fps={fps},setsar=1,format=yuv420p[{b_lbl}]"
        )
        filters.append(
            f"[{v_current}][{b_lbl}]overlay=0:0:enable='between(t,{broll.timeline_start_s:.3f},{end_t:.3f})':eof_action=pass[{out_lbl}]"
        )
        v_current = out_lbl

    # Burn captions if SRT filename is provided
    if srt_filename:
        style = (
            "FontName=DejaVu Sans,FontSize=18,PrimaryColour=&H00FFFFFF,"
            "OutlineColour=&H00000000,BackColour=&H90000000,BorderStyle=3,"
            "Outline=1,Shadow=0,MarginV=30"
        )
        filters.append(f"[{v_current}]subtitles={srt_filename}:force_style='{style}'[v_final]")
    else:
        filters.append(f"[{v_current}]null[v_final]")

    total_dur = max(0.2, timeline.total_duration_s)
    if len(a1_labels) == 1:
        filters.append(f"{a1_labels[0]}atrim=0:{total_dur:.3f},alimiter=limit=0.95[a_final]")
    else:
        filters.append(
            f"{''.join(a1_labels)}amix=inputs={len(a1_labels)}:duration=longest:normalize=0,"
            f"atrim=0:{total_dur:.3f},alimiter=limit=0.95[a_final]"
        )

    return input_paths, ";".join(filters)


def render_timeline(
    timeline: TimelineProject,
    assets_by_id: Dict[str, Dict[str, Any]],
    output_video_path: Path,
    burn_captions: bool = True,
) -> RenderResult:
    """Compile and execute FFmpeg render for the timeline project."""
    output_video_path = Path(output_video_path).resolve()
    output_video_path.parent.mkdir(parents=True, exist_ok=True)

    srt_path: Optional[Path] = None
    srt_filename: Optional[str] = None
    if burn_captions and timeline.captions:
        srt_path = output_video_path.with_suffix(".srt")
        write_srt(timeline.captions, srt_path)
        srt_filename = srt_path.name

    input_paths, filter_complex = build_filter_graph(
        timeline=timeline,
        assets_by_id=assets_by_id,
        srt_filename=srt_filename,
    )

    ffmpeg = get_ffmpeg_exe()
    cmd: List[str] = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
    for p in input_paths:
        cmd.extend(["-i", str(Path(p).resolve())])
    cmd.extend(
        [
            "-filter_complex",
            filter_complex,
            "-map",
            "[v_final]",
            "-map",
            "[a_final]",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "21",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-movflags",
            "+faststart",
            str(output_video_path),
        ]
    )

    proc = subprocess.run(
        cmd,
        cwd=str(output_video_path.parent),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0 and srt_filename:
        # Fallback cleanly without burned captions if fontconfig/libass fails in restricted container
        _, fallback_graph = build_filter_graph(
            timeline=timeline,
            assets_by_id=assets_by_id,
            srt_filename=None,
        )
        fallback_cmd = cmd.copy()
        fc_idx = fallback_cmd.index("-filter_complex") + 1
        fallback_cmd[fc_idx] = fallback_graph
        proc = subprocess.run(
            fallback_cmd,
            cwd=str(output_video_path.parent),
            capture_output=True,
            text=True,
            check=False,
        )
        cmd = fallback_cmd
        filter_complex = fallback_graph

    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg render failed: {proc.stderr.strip()}")

    return RenderResult(
        video_path=output_video_path,
        srt_path=srt_path,
        filter_complex=filter_complex,
        command=cmd,
        duration_s=timeline.total_duration_s,
    )
