"""Procedural realistic multi-take A-roll + B-roll raw footage studio generator."""

from __future__ import annotations

import json
import math
import platform
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np
from PIL import Image, ImageDraw

from app.media.ffmpeg_utils import get_ffmpeg_exe


def _synthesize_speech_wav(text: str, out_wav: Path, sample_rate: int = 22050, rate: int = 1) -> float:
    """Generate intelligible speech WAV via Windows SAPI when available, else harmonic formant tone."""
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    if platform.system() == "Windows":
        ps_script = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            f"$s.Rate = {int(rate)}; "
            f"$s.SetOutputToWaveFile('{str(out_wav).replace(chr(39), chr(39)*2)}'); "
            f"$s.Speak('{text.replace(chr(39), chr(39)*2)}'); "
            "$s.Dispose();"
        )
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0 and out_wav.exists() and out_wav.stat().st_size > 1000:
            with wave.open(str(out_wav), "rb") as wf:
                return round(wf.getnframes() / float(wf.getframerate()), 3)

    # Portable Linux/Docker fallback: syllabic speech-cadence harmonic envelope
    words = max(2, len(text.split()))
    dur_s = round(max(1.4, words * 0.28), 3)
    n_samples = int(dur_s * sample_rate)
    t = np.linspace(0.0, dur_s, n_samples, endpoint=False)
    syllable_env = np.maximum(0.0, np.sin(2 * np.pi * 3.8 * t)) ** 0.7
    f0 = 145.0 + 18.0 * np.sin(2 * np.pi * 0.9 * t)
    sig = (
        0.45 * np.sin(2 * np.pi * f0 * t)
        + 0.25 * np.sin(2 * np.pi * 2.1 * f0 * t)
        + 0.12 * np.sin(2 * np.pi * 3.4 * f0 * t)
    ) * syllable_env
    pcm = (np.clip(sig, -0.9, 0.9) * 24000).astype(np.int16)
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return dur_s


def _read_wav_resampled(wav_path: Path, target_sr: int = 22050) -> np.ndarray:
    """Load mono int16 PCM samples and linearly resample if needed."""
    with wave.open(str(wav_path), "rb") as wf:
        n_ch = wf.getnchannels()
        sr = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
    if n_ch > 1:
        samples = samples.reshape(-1, n_ch).mean(axis=1)
    if sr != target_sr and len(samples) > 1:
        new_len = int(round(len(samples) * target_sr / float(sr)))
        x_old = np.linspace(0.0, 1.0, len(samples))
        x_new = np.linspace(0.0, 1.0, new_len)
        samples = np.interp(x_new, x_old, samples)
    return samples


def _write_wav(samples: np.ndarray, out_wav: Path, sr: int = 22050) -> None:
    pcm = np.clip(samples, -32767, 32767).astype(np.int16)
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def _mux_frames_and_audio(
    frames_dir: Path,
    wav_path: Path,
    output_mp4: Path,
    fps: int = 15,
) -> None:
    ffmpeg = get_ffmpeg_exe()
    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-framerate",
            str(fps),
            "-i",
            str(frames_dir / "frame_%05d.png"),
            "-i",
            str(wav_path),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-r",
            "30",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-shortest",
            "-movflags",
            "+faststart",
            str(output_mp4),
        ],
        check=True,
    )


def _render_aroll_clip(out_mp4: Path) -> List[Dict[str, Any]]:
    """Create Clip 1: Multi-take founder talking-head with stumble, 1.8s dead air, and 3 clean beats."""
    sr = 22050
    fps = 15
    beats_spec = [
        {
            "shot_type": "retake",
            "is_retake": True,
            "retake_group_id": "hook_take",
            "energy": 4,
            "label": "TAKE 01 (STUMBLE)",
            "text": "Hey everyone, uh, welcome back. Today I want to show... wait, sorry, let me restart that.",
            "tags": ["take1", "stumble", "filler", "retake", "talking_head"],
            "accent": (239, 68, 68),
            "silence_after_s": 1.8,
        },
        {
            "shot_type": "a_roll_talking_head",
            "is_retake": False,
            "retake_group_id": "hook_take",
            "energy": 9,
            "label": "TAKE 02 (HOOK)",
            "text": "Most video editors force you to scrub timelines for hours. CutMind thinks like a human editor.",
            "tags": ["hook", "problem", "agentic_editor", "talking_head"],
            "accent": (34, 211, 238),
            "silence_after_s": 0.25,
        },
        {
            "shot_type": "a_roll_talking_head",
            "is_retake": False,
            "retake_group_id": "",
            "energy": 8,
            "label": "CORE PIPELINE",
            "text": "It indexes every shot, trims dead air and retakes, and places matching B-roll automatically.",
            "tags": ["indexing", "broll", "dead_air", "pipeline", "talking_head"],
            "accent": (99, 102, 241),
            "silence_after_s": 0.25,
        },
        {
            "shot_type": "a_roll_talking_head",
            "is_retake": False,
            "retake_group_id": "",
            "energy": 9,
            "label": "PAYOFF & EXPORT",
            "text": "Describe the story you want, inspect every decision, and export cleanly in seconds.",
            "tags": ["cta", "story", "export", "rationale", "talking_head"],
            "accent": (16, 185, 129),
            "silence_after_s": 0.15,
        },
    ]

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        frames_dir = tmp_dir / "frames"
        frames_dir.mkdir(parents=True, exist_ok=True)

        audio_parts: List[np.ndarray] = []
        timeline_beats: List[Dict[str, Any]] = []
        cursor_s = 0.0

        for idx, b in enumerate(beats_spec):
            wav_p = tmp_dir / f"beat_{idx}.wav"
            _synthesize_speech_wav(b["text"], wav_p, sample_rate=sr, rate=1)
            samples = _read_wav_resampled(wav_p, target_sr=sr)
            dur_s = round(len(samples) / float(sr), 3)
            audio_parts.append(samples)

            timeline_beats.append(
                {
                    "start_s": round(cursor_s, 3),
                    "end_s": round(cursor_s + dur_s, 3),
                    "shot_type": b["shot_type"],
                    "summary": f"Founder A-roll studio shot — {b['label']}: {b['text']}",
                    "transcript_text": b["text"],
                    "energy": b["energy"],
                    "is_retake": b["is_retake"],
                    "retake_group_id": b["retake_group_id"],
                    "tags": b["tags"],
                    "accent": b["accent"],
                    "label": b["label"],
                }
            )
            cursor_s += dur_s

            sil_s = float(b["silence_after_s"])
            if sil_s > 0.0:
                sil_samples = np.zeros(int(round(sil_s * sr)), dtype=np.float32)
                audio_parts.append(sil_samples)
                if sil_s >= 0.8:
                    timeline_beats.append(
                        {
                            "start_s": round(cursor_s, 3),
                            "end_s": round(cursor_s + sil_s, 3),
                            "shot_type": "dead_air",
                            "summary": "Awkward silence pause between take 1 and take 2.",
                            "transcript_text": "",
                            "energy": 1,
                            "is_retake": False,
                            "retake_group_id": "",
                            "tags": ["silence", "dead_air", "pause"],
                            "accent": (100, 116, 139),
                            "label": "DEAD AIR SILENCE",
                        }
                    )
                cursor_s += sil_s

        full_audio = np.concatenate(audio_parts)
        full_wav = tmp_dir / "full_aroll.wav"
        _write_wav(full_audio, full_wav, sr=sr)

        total_dur_s = len(full_audio) / float(sr)
        total_frames = int(math.ceil(total_dur_s * fps))
        w, h = 1280, 720

        for f_idx in range(total_frames):
            t = f_idx / float(fps)
            active = timeline_beats[-1]
            for beat in timeline_beats:
                if beat["start_s"] <= t < beat["end_s"]:
                    active = beat
                    break

            sample_idx = min(len(full_audio) - 1, int(t * sr))
            win = full_audio[max(0, sample_idx - 400) : min(len(full_audio), sample_idx + 400)]
            amp = float(np.sqrt(np.mean(win**2)) / 9000.0) if len(win) else 0.0
            amp = min(1.0, amp)

            img = Image.new("RGB", (w, h), (11, 14, 22))
            draw = ImageDraw.Draw(img)

            # Subtle studio backdrop grid & warm rim glow
            accent = tuple(active["accent"])
            for gx in range(0, w, 64):
                draw.line([(gx, 0), (gx, h)], fill=(20, 25, 38), width=1)
            for gy in range(0, h, 64):
                draw.line([(0, gy), (w, gy)], fill=(20, 25, 38), width=1)

            # Studio speaker card & stylized silhouette
            draw.rounded_rectangle((70, 56, w - 70, h - 56), radius=24, fill=(17, 22, 34), outline=(45, 55, 78), width=2)
            # REC pill
            draw.rounded_rectangle((105, 86, 238, 122), radius=16, fill=(38, 22, 28))
            draw.ellipse((120, 97, 134, 111), fill=(239, 68, 68) if (f_idx % 12 < 8) else (120, 30, 30))
            draw.text((144, 96), "CAM A • RAW", fill=(248, 250, 252))

            # Beat status pill
            draw.rounded_rectangle((w - 350, 86, w - 105, 122), radius=16, fill=accent)
            draw.text((w - 332, 96), active["label"], fill=(10, 12, 18))

            # Stylized presenter avatar reacting to audio amplitude
            cx, cy = 360, 355
            pulse = int(12 * amp)
            draw.ellipse((cx - 110 - pulse, cy - 110 - pulse, cx + 110 + pulse, cy + 110 + pulse), outline=accent, width=3)
            draw.ellipse((cx - 88, cy - 88, cx + 88, cy + 88), fill=(30, 41, 59), outline=(148, 163, 184), width=2)
            # Shoulders
            draw.pieslice((cx - 135, cy + 60, cx + 135, cy + 250), 180, 360, fill=(30, 41, 59))
            # Eyes & reactive mouth
            draw.ellipse((cx - 34, cy - 26, cx - 18, cy - 10), fill=(226, 232, 240))
            draw.ellipse((cx + 18, cy - 26, cx + 34, cy - 10), fill=(226, 232, 240))
            mouth_h = 4 + int(18 * amp)
            draw.rounded_rectangle((cx - 28, cy + 18, cx + 28, cy + 18 + mouth_h), radius=6, fill=accent)

            # Right panel: live waveform + teleprompter text
            draw.text((570, 190), "FOUNDER STUDIO MIC • TELEPROMPTER", fill=(148, 163, 184))
            for bar_i in range(26):
                bx = 570 + bar_i * 22
                wave_val = abs(math.sin(t * 7.5 + bar_i * 0.45)) * (0.2 + 0.8 * amp)
                bh = max(6, int(wave_val * 95))
                draw.rounded_rectangle((bx, 290 - bh // 2, bx + 12, 290 + bh // 2), radius=4, fill=accent)

            txt = active["transcript_text"] or "[ ... 1.8s awkward silence / dead air ... ]"
            words = txt.split()
            lines: List[str] = []
            cur = ""
            for wd in words:
                if len(cur) + len(wd) + 1 <= 44:
                    cur = f"{cur} {wd}".strip()
                else:
                    lines.append(cur)
                    cur = wd
            if cur:
                lines.append(cur)
            for l_i, line in enumerate(lines[:4]):
                draw.text((570, 385 + l_i * 34), line, fill=(241, 245, 249))

            # Timecode footer
            draw.text((105, h - 98), f"TC 00:00:{t:05.2f}  |  24fps/30fps RAW", fill=(148, 163, 184))
            img.save(frames_dir / f"frame_{f_idx:05d}.png")

        _mux_frames_and_audio(frames_dir, full_wav, out_mp4, fps=fps)

    # Return clean serializable beat metadata (without PIL tuple extras)
    for b in timeline_beats:
        b.pop("accent", None)
        b.pop("label", None)
    return timeline_beats


def _render_broll_clip(
    out_mp4: Path,
    kind: str,
    duration_s: float = 5.5,
) -> List[Dict[str, Any]]:
    """Create crisp animated B-roll clips (timeline UI or AI eval telemetry)."""
    sr = 22050
    fps = 15
    w, h = 1280, 720
    total_frames = int(round(duration_s * fps))
    n_samples = int(round(duration_s * sr))

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        frames_dir = tmp_dir / "frames"
        frames_dir.mkdir(parents=True, exist_ok=True)

        # Gentle quiet room-tone bed so B-roll has clean audio stream metadata
        t_arr = np.linspace(0.0, duration_s, n_samples, endpoint=False)
        bed = 120.0 * np.sin(2 * np.pi * 110.0 * t_arr)
        wav_path = tmp_dir / "broll.wav"
        _write_wav(bed, wav_path, sr=sr)

        for f_idx in range(total_frames):
            t = f_idx / float(fps)
            prog = t / max(0.1, duration_s)
            img = Image.new("RGB", (w, h), (9, 13, 21))
            draw = ImageDraw.Draw(img)

            if kind == "timeline":
                draw.rounded_rectangle((60, 50, w - 60, h - 50), radius=20, fill=(15, 21, 34), outline=(51, 65, 85), width=2)
                draw.text((95, 82), "B-ROLL • MULTI-TRACK AGENT TIMELINE & CUTAWAY ENGINE", fill=(56, 189, 248))

                # Animated tracks V2, V1, A1
                tracks = [
                    ("V2  B-ROLL", 170, (99, 102, 241), [(280, 510), (740, 960)]),
                    ("V1  A-ROLL", 285, (16, 185, 129), [(140, 420), (430, 760), (770, 1120)]),
                    ("A1  J/L-AUDIO", 400, (34, 211, 238), [(120, 445), (415, 785), (755, 1120)]),
                    ("T1  CAPTIONS", 515, (245, 158, 11), [(150, 390), (440, 740), (780, 1100)]),
                ]
                for label, y0, col, blocks in tracks:
                    draw.text((95, y0 + 26), label, fill=(148, 163, 184))
                    draw.rounded_rectangle((240, y0, 1160, y0 + 78), radius=10, fill=(22, 30, 48))
                    for x0, x1 in blocks:
                        draw.rounded_rectangle((x0, y0 + 10, x1, y0 + 68), radius=8, fill=col)

                # Sweeping playhead
                px = int(160 + prog * 960)
                draw.line([(px, 145), (px, 610)], fill=(248, 113, 113), width=4)
                draw.polygon([(px - 10, 138), (px + 10, 138), (px, 154)], fill=(248, 113, 113))
            else:
                draw.rounded_rectangle((60, 50, w - 60, h - 50), radius=20, fill=(14, 19, 31), outline=(51, 65, 85), width=2)
                draw.text((95, 82), "B-ROLL • MULTIMODAL EVALS & CRITIC TELEMETRY", fill=(52, 211, 153))

                cards = [
                    ("DEAD-AIR RECALL", "98.4%", (16, 185, 129), 95),
                    ("B-ROLL ALIGNMENT", "0.91 cos", (56, 189, 248), 475),
                    ("CRITIC SCORE", "94 / 100", (168, 85, 247), 855),
                ]
                for title, val, col, cx0 in cards:
                    draw.rounded_rectangle((cx0, 145, cx0 + 330, 290), radius=16, fill=(23, 31, 48), outline=col, width=2)
                    draw.text((cx0 + 24, 174), title, fill=(148, 163, 184))
                    draw.text((cx0 + 24, 220), val, fill=(248, 250, 252))

                # Animated bar chart
                for i in range(14):
                    bx = 115 + i * 76
                    bh = int(90 + 130 * abs(math.sin(prog * 3.5 + i * 0.55)))
                    draw.rounded_rectangle((bx, 600 - bh, bx + 44, 600), radius=8, fill=(56, 189, 248) if i % 2 == 0 else (16, 185, 129))

            img.save(frames_dir / f"frame_{f_idx:05d}.png")

        _mux_frames_and_audio(frames_dir, wav_path, out_mp4, fps=fps)

    if kind == "timeline":
        return [
            {
                "start_s": 0.0,
                "end_s": round(duration_s, 3),
                "shot_type": "b_roll_product",
                "summary": "Animated multi-track timeline showing V1 A-roll, V2 B-roll cutaways, J/L-cut audio overlaps, and moving playhead.",
                "transcript_text": "",
                "energy": 8,
                "is_retake": False,
                "retake_group_id": "",
                "tags": ["timeline", "broll", "tracks", "editing", "j_cut", "product_ui"],
            }
        ]
    return [
        {
            "start_s": 0.0,
            "end_s": round(duration_s, 3),
            "shot_type": "b_roll_metrics",
            "summary": "Animated AI evaluation dashboard showing dead-air recall, B-roll semantic alignment, critic score, and export telemetry.",
            "transcript_text": "",
            "energy": 8,
            "is_retake": False,
            "retake_group_id": "",
            "tags": ["metrics", "evals", "critic", "telemetry", "export", "analytics"],
        }
    ]


def ensure_sample_footage_pack(samples_dir: Path) -> Dict[str, Any]:
    """Generate (or return cached) 3-clip multi-take + B-roll studio pack."""
    samples_dir = Path(samples_dir)
    samples_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = samples_dir / "sample_manifest.json"

    clip1 = samples_dir / "01_founder_aroll_takes.mp4"
    clip2 = samples_dir / "02_broll_timeline_ui.mp4"
    clip3 = samples_dir / "03_broll_eval_telemetry.mp4"

    if manifest_path.exists() and clip1.exists() and clip2.exists() and clip3.exists():
        return json.loads(manifest_path.read_text(encoding="utf-8"))

    beats_1 = _render_aroll_clip(clip1)
    beats_2 = _render_broll_clip(clip2, kind="timeline", duration_s=5.5)
    beats_3 = _render_broll_clip(clip3, kind="metrics", duration_s=5.5)

    manifest = {
        "project_name": "CutMind Launch Reel (Multi-Take Sample)",
        "default_brief": (
            "Create a punchy 16s founder product launch cut: cut the stumbled Take 1 and 1.8s dead air, "
            "open strong on the Take 2 hook, cover jump cuts with matching B-roll cutaways from the timeline "
            "and metrics clips, add smooth J-cuts across A-roll transitions, and sync captions."
        ),
        "target_duration_s": 16.0,
        "aspect_ratio": "16:9",
        "clips": [
            {
                "filename": clip1.name,
                "path": str(clip1),
                "role_hint": "a_roll",
                "overall_role": "a_roll",
                "overall_summary": "Founder studio recording with a stumbled Take 1, 1.8s dead-air silence, and three clean Take 2 narrative beats.",
                "shots": beats_1,
            },
            {
                "filename": clip2.name,
                "path": str(clip2),
                "role_hint": "b_roll",
                "overall_role": "b_roll",
                "overall_summary": "Screen/UI B-roll showing multi-track V1/V2/A1/T1 timeline editing and playhead scrub.",
                "shots": beats_2,
            },
            {
                "filename": clip3.name,
                "path": str(clip3),
                "role_hint": "b_roll",
                "overall_role": "b_roll",
                "overall_summary": "Telemetry B-roll showing Dead-Air Recall, B-roll Semantic Alignment, and Critic Quality Score.",
                "shots": beats_3,
            },
        ],
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest
