"""Multimodal shot embeddings via Gemini Embedding 2 with deterministic fallback."""

from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple

import numpy as np
from google import genai
from google.genai import types


def _deterministic_text_embedding(text: str, dim: int = 256) -> List[float]:
    """Build a normalized token + bigram hashed semantic vector for offline/eval runs."""
    vec = np.zeros(dim, dtype=np.float32)
    tokens = re.findall(r"[a-z0-9_]+", (text or "").lower())
    if not tokens:
        return vec.tolist()

    # Light domain synonym expansion so offline semantic matching mirrors concept overlap
    synonyms = {
        "timeline": ["edit", "track", "v1", "v2", "cut", "cutaway", "playhead"],
        "broll": ["cutaway", "visual", "product", "screen", "metrics"],
        "metrics": ["evals", "telemetry", "analytics", "score", "recall", "export", "seconds"],
        "dead_air": ["silence", "pause", "trim", "cut"],
        "export": ["render", "output", "seconds", "telemetry", "analytics"],
        "story": ["narrative", "hook", "pipeline", "timeline"],
    }
    expanded: List[str] = list(tokens)
    for tok in tokens:
        if tok in synonyms:
            expanded.extend(synonyms[tok])

    features: List[str] = list(expanded)
    for i in range(len(tokens) - 1):
        features.append(f"{tokens[i]}_{tokens[i + 1]}")

    for feat in features:
        h = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        val = int.from_bytes(h, "little")
        idx = val % dim
        sign = 1.0 if ((val >> 11) & 1) == 0 else -1.0
        vec[idx] += sign

    norm = float(np.linalg.norm(vec))
    if norm > 0:
        vec /= norm
    return [round(float(x), 6) for x in vec]


def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    """Compute cosine similarity between two vectors, handling mismatched lengths safely."""
    if not a or not b or len(a) != len(b):
        return 0.0
    va = np.asarray(a, dtype=np.float32)
    vb = np.asarray(b, dtype=np.float32)
    denom = float(np.linalg.norm(va) * np.linalg.norm(vb))
    if denom <= 1e-8:
        return 0.0
    return round(float(np.dot(va, vb) / denom), 4)


def embed_shot_multimodal(
    summary: str,
    transcript_text: str = "",
    tags: Iterable[str] = (),
    thumbnail_path: Optional[Path] = None,
    api_key: Optional[str] = None,
    model: str = "gemini-embedding-2",
) -> Tuple[List[float], str]:
    """Generate a multimodal shot embedding using Gemini Embedding 2 or deterministic fallback."""
    joined_text = " | ".join(
        part
        for part in [
            summary.strip(),
            f"transcript: {transcript_text.strip()}" if transcript_text.strip() else "",
            f"tags: {', '.join(tags)}" if tags else "",
        ]
        if part
    )

    if not api_key:
        return _deterministic_text_embedding(joined_text), "deterministic_hash"

    try:
        client = genai.Client(api_key=api_key)
        contents: List[object] = [joined_text]
        if thumbnail_path and Path(thumbnail_path).exists():
            img_bytes = Path(thumbnail_path).read_bytes()
            contents.append(types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"))

        res = client.models.embed_content(
            model=model,
            contents=contents,
        )
        if res.embeddings and res.embeddings[0].values:
            vec = [round(float(v), 6) for v in res.embeddings[0].values]
            return vec, model
    except Exception:
        pass

    return _deterministic_text_embedding(joined_text), "deterministic_fallback"


def embed_query_text(
    query: str,
    target_dim: Optional[int] = None,
    api_key: Optional[str] = None,
    model: str = "gemini-embedding-2",
) -> List[float]:
    """Embed a natural-language semantic search query."""
    if api_key and (target_dim is None or target_dim != 256):
        try:
            client = genai.Client(api_key=api_key)
            res = client.models.embed_content(model=model, contents=query)
            if res.embeddings and res.embeddings[0].values:
                vec = [float(v) for v in res.embeddings[0].values]
                if target_dim is None or len(vec) == target_dim:
                    return vec
        except Exception:
            pass
    return _deterministic_text_embedding(query, dim=target_dim or 256)
