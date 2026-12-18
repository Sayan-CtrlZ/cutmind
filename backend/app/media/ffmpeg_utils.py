"""Portable FFmpeg/FFprobe media inspection, silence/scene detection, and thumbnailing."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

import imageio_ffmpeg
from PIL import Image, ImageDraw


@dataclass(frozen=True)
class MediaMetadata:
    """Probed media stream properties."""

    duration_s: float
    width: int
    height: int
    fps: float
    has_audio: bool
    audio_sample_rate: int = 44100


@dataclass(frozen=True)
class SilenceInterval:
    """Detected audio silence range."""

    start_s: float
    end_s: float
    duration_s: float


def get_ffmpeg_exe() -> str:
    """Return system ffmpeg if available, otherwise imageio-ffmpeg's bundled binary."""
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def compute_sha256(file_path: Path) -> str:
    """Compute SHA-256 hash of a media file in streaming chunks."""
    digest = hashlib.sha256()
    with Path(file_path).open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _parse_hms_to_seconds(hms: str) -> float:
    parts = hms.strip().split(":")
    if len(parts) != 3:
        return 0.0
    hours, minutes, seconds = parts
    return int(hours) * 3600.0 + int(minutes) * 60.0 + float(seconds)


def probe_video(file_path: Path) -> MediaMetadata:
    """Probe duration, resolution, fps, and audio presence without requiring ffprobe."""
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"Media file not found: {path}")

    ffprobe = shutil.which("ffprobe")
    if ffprobe:
        proc = subprocess.run(
            [
                ffprobe,
                "-v",
                "quiet",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                str(path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout)
            duration_s = float(data.get("format", {}).get("duration") or 0.0)
            video_stream = next(
                (s for s in data.get("streams", []) if s.get("codec_type") == "video"),
                None,
            )
            audio_stream = next(
                (s for s in data.get("streams", []) if s.get("codec_type") == "audio"),
                None,
            )
            width = int(video_stream.get("width", 1280)) if video_stream else 1280
            height = int(video_stream.get("height", 720)) if video_stream else 720
            fps = 30.0
            if video_stream and video_stream.get("avg_frame_rate"):
                num, _, den = str(video_stream["avg_frame_rate"]).partition("/")
                if den and float(den) > 0:
                    fps = round(float(num) / float(den), 3)
            has_audio = audio_stream is not None
            sample_rate = (
                int(audio_stream.get("sample_rate", 44100)) if audio_stream else 44100
            )
            if duration_s <= 0 and video_stream and video_stream.get("duration"):
                duration_s = float(video_stream["duration"])
            return MediaMetadata(
                duration_s=round(duration_s, 3),
                width=width,
                height=height,
                fps=fps,
                has_audio=has_audio,
                audio_sample_rate=sample_rate,
            )

    ffmpeg = get_ffmpeg_exe()
    proc = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(path)],
        capture_output=True,
        text=True,
        check=False,
    )
    stderr = proc.stderr or ""
    dur_match = re.search(r"Duration:\s*(\d+:\d+:\d+(?:\.\d+)?)", stderr)
    duration_s = _parse_hms_to_seconds(dur_match.group(1)) if dur_match else 0.0

    video_match = re.search(r"Video:.*?,\s*(\d{2,5})x(\d{2,5})", stderr)
    width = int(video_match.group(1)) if video_match else 1280
    height = int(video_match.group(2)) if video_match else 720

    fps_match = re.search(r"(\d+(?:\.\d+)?)\s*fps", stderr)
    fps = float(fps_match.group(1)) if fps_match else 30.0

    audio_match = re.search(r"Audio:.*?(\d+)\s*Hz", stderr)
    has_audio = "Audio:" in stderr
    sample_rate = int(audio_match.group(1)) if audio_match else 44100

    return MediaMetadata(
        duration_s=round(duration_s, 3),
        width=width,
        height=height,
        fps=fps,
        has_audio=has_audio,
        audio_sample_rate=sample_rate,
    )


def detect_silences(
    file_path: Path,
    noise_db: float = -34.0,
    min_duration_s: float = 0.35,
) -> List[SilenceInterval]:
    """Detect silent spans via FFmpeg silencedetect filter."""
    meta = probe_video(file_path)
    if not meta.has_audio:
        return []

    ffmpeg = get_ffmpeg_exe()
    proc = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-i",
            str(file_path),
            "-af",
            f"silencedetect=noise={noise_db}dB:d={min_duration_s}",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    stderr = proc.stderr or ""
    intervals: List[SilenceInterval] = []
    current_start: Optional[float] = None
    for line in stderr.splitlines():
        start_m = re.search(r"silence_start:\s*([0-9.]+)", line)
        if start_m:
            current_start = float(start_m.group(1))
            continue
        end_m = re.search(
            r"silence_end:\s*([0-9.]+)\s*\|\s*silence_duration:\s*([0-9.]+)",
            line,
        )
        if end_m:
            end_s = float(end_m.group(1))
            dur_s = float(end_m.group(2))
            start_s = current_start if current_start is not None else max(0.0, end_s - dur_s)
            intervals.append(
                SilenceInterval(
                    start_s=round(start_s, 3),
                    end_s=round(end_s, 3),
                    duration_s=round(dur_s, 3),
                )
            )
            current_start = None
    if current_start is not None and meta.duration_s - current_start >= min_duration_s:
        intervals.append(
            SilenceInterval(
                start_s=round(current_start, 3),
                end_s=round(meta.duration_s, 3),
                duration_s=round(meta.duration_s - current_start, 3),
            )
        )
    return intervals


def detect_visual_cuts(file_path: Path, threshold: float = 0.25) -> List[float]:
    """Return optical scene cut timestamps using FFmpeg scene score detection."""
    ffmpeg = get_ffmpeg_exe()
    proc = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-i",
            str(file_path),
            "-vf",
            f"select='gt(scene,{threshold})',showinfo",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    cuts: List[float] = []
    for line in (proc.stderr or "").splitlines():
        m = re.search(r"pts_time:\s*([0-9.]+)", line)
        if m:
            ts = round(float(m.group(1)), 3)
            if not cuts or ts - cuts[-1] >= 0.4:
                cuts.append(ts)
    return cuts


def extract_thumbnail(
    file_path: Path,
    timestamp_s: float,
    output_path: Path,
    width: int = 480,
) -> Path:
    """Extract a single JPEG frame at timestamp_s."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = get_ffmpeg_exe()
    ts = max(0.0, timestamp_s)
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            f"{ts:.3f}",
            "-i",
            str(file_path),
            "-frames:v",
            "1",
            "-vf",
            f"scale={width}:-2",
            str(output_path),
        ],
        check=True,
    )
    return output_path


def extract_storyboard_grid(
    file_path: Path,
    timestamps_s: List[float],
    output_path: Path,
    cols: int = 3,
    tile_width: int = 420,
) -> Path:
    """Render a labeled multi-frame storyboard JPEG for multimodal Critic verification."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if not timestamps_s:
        timestamps_s = [0.0]

    temp_frames: List[tuple[float, Image.Image]] = []
    for idx, ts in enumerate(timestamps_s):
        frame_path = output_path.parent / f"{output_path.stem}_tile_{idx}.jpg"
        try:
            extract_thumbnail(file_path, ts, frame_path, width=tile_width)
            with Image.open(frame_path) as im:
                temp_frames.append((ts, im.convert("RGB")))
        finally:
            frame_path.unlink(missing_ok=True)

    if not temp_frames:
        raise RuntimeError(f"Failed to extract storyboard frames from {file_path}")

    tile_w, tile_h = temp_frames[0][1].size
    rows = (len(temp_frames) + cols - 1) // cols
    grid = Image.new("RGB", (cols * tile_w, rows * tile_h), color=(15, 17, 23))
    draw = ImageDraw.Draw(grid)

    for idx, (ts, frame) in enumerate(temp_frames):
        r, c = divmod(idx, cols)
        x, y = c * tile_w, r * tile_h
        grid.paste(frame, (x, y))
        draw.rectangle((x + 8, y + 8, x + 96, y + 32), fill=(0, 0, 0))
        draw.text((x + 14, y + 13), f"t={ts:.2f}s", fill=(255, 255, 255))

    grid.save(output_path, quality=88)
    return output_path
