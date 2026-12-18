"""SQLite persistence layer for CutMind projects, assets, shots, timelines, and evals."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp."""
    return datetime.now(timezone.utc).isoformat()


class Database:
    """Lightweight thread-safe SQLite store with JSON document helpers."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = sqlite3.connect(self.db_path, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            try:
                yield conn
                conn.commit()
            finally:
                conn.close()

    def _init_schema(self) -> None:
        with self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    creative_brief TEXT NOT NULL DEFAULT '',
                    aspect_ratio TEXT NOT NULL DEFAULT '16:9',
                    target_duration_s REAL NOT NULL DEFAULT 22.0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS assets (
                    id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                    filename TEXT NOT NULL,
                    file_path TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    role_hint TEXT NOT NULL DEFAULT 'auto',
                    duration_s REAL NOT NULL DEFAULT 0.0,
                    width INTEGER NOT NULL DEFAULT 1280,
                    height INTEGER NOT NULL DEFAULT 720,
                    fps REAL NOT NULL DEFAULT 30.0,
                    has_audio INTEGER NOT NULL DEFAULT 1,
                    status TEXT NOT NULL DEFAULT 'uploaded',
                    analysis_json TEXT NOT NULL DEFAULT '{}',
                    thumbnail_path TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS shots (
                    id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                    asset_id TEXT NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
                    start_s REAL NOT NULL,
                    end_s REAL NOT NULL,
                    shot_type TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    transcript_text TEXT NOT NULL DEFAULT '',
                    energy INTEGER NOT NULL DEFAULT 5,
                    is_retake INTEGER NOT NULL DEFAULT 0,
                    retake_group_id TEXT NOT NULL DEFAULT '',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    embedding_json TEXT NOT NULL DEFAULT '[]',
                    thumbnail_path TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS timeline_runs (
                    id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                    version INTEGER NOT NULL,
                    mode TEXT NOT NULL,
                    brief TEXT NOT NULL,
                    timeline_json TEXT NOT NULL,
                    diagnostics_json TEXT NOT NULL DEFAULT '{}',
                    critic_json TEXT NOT NULL DEFAULT '{}',
                    render_path TEXT NOT NULL DEFAULT '',
                    telemetry_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS trace_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL REFERENCES timeline_runs(id) ON DELETE CASCADE,
                    seq INTEGER NOT NULL,
                    step_type TEXT NOT NULL,
                    tool_name TEXT NOT NULL DEFAULT '',
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS eval_runs (
                    id TEXT PRIMARY KEY,
                    mode TEXT NOT NULL,
                    overall_score REAL NOT NULL,
                    summary_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_assets_project ON assets(project_id);
                CREATE INDEX IF NOT EXISTS idx_assets_sha ON assets(sha256);
                CREATE INDEX IF NOT EXISTS idx_shots_project ON shots(project_id);
                CREATE INDEX IF NOT EXISTS idx_runs_project ON timeline_runs(project_id, version DESC);
                CREATE INDEX IF NOT EXISTS idx_trace_run ON trace_events(run_id, seq);
                """
            )

    def upsert_project(
        self,
        project_id: str,
        name: str,
        creative_brief: str = "",
        aspect_ratio: str = "16:9",
        target_duration_s: float = 22.0,
    ) -> Dict[str, Any]:
        now = utc_now_iso()
        with self._conn() as conn:
            existing = conn.execute(
                "SELECT id, created_at FROM projects WHERE id = ?",
                (project_id,),
            ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE projects
                    SET name = ?, creative_brief = ?, aspect_ratio = ?, target_duration_s = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (name, creative_brief, aspect_ratio, target_duration_s, now, project_id),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO projects (id, name, creative_brief, aspect_ratio, target_duration_s, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (project_id, name, creative_brief, aspect_ratio, target_duration_s, now, now),
                )
            row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        return dict(row)

    def get_project(self, project_id: str) -> Optional[Dict[str, Any]]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
            return dict(row) if row else None

    def list_projects(self) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM projects ORDER BY updated_at DESC").fetchall()
            return [dict(r) for r in rows]

    def find_cached_asset_analysis(self, sha256: str) -> Optional[Dict[str, Any]]:
        """Return previously indexed analysis JSON for identical media content."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT analysis_json FROM assets WHERE sha256 = ? AND status = 'indexed' LIMIT 1",
                (sha256,),
            ).fetchone()
            if not row:
                return None
            parsed = json.loads(row["analysis_json"])
            return parsed if parsed else None

    def upsert_asset(self, asset: Dict[str, Any]) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO assets (
                    id, project_id, filename, file_path, sha256, role_hint,
                    duration_s, width, height, fps, has_audio, status,
                    analysis_json, thumbnail_path, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    status = excluded.status,
                    duration_s = excluded.duration_s,
                    width = excluded.width,
                    height = excluded.height,
                    fps = excluded.fps,
                    has_audio = excluded.has_audio,
                    analysis_json = excluded.analysis_json,
                    thumbnail_path = excluded.thumbnail_path
                """,
                (
                    asset["id"],
                    asset["project_id"],
                    asset["filename"],
                    str(asset["file_path"]),
                    asset["sha256"],
                    asset.get("role_hint", "auto"),
                    float(asset.get("duration_s", 0.0)),
                    int(asset.get("width", 1280)),
                    int(asset.get("height", 720)),
                    float(asset.get("fps", 30.0)),
                    1 if asset.get("has_audio", True) else 0,
                    asset.get("status", "uploaded"),
                    json.dumps(asset.get("analysis", {})),
                    str(asset.get("thumbnail_path", "")),
                    asset.get("created_at", utc_now_iso()),
                ),
            )

    def get_asset(self, asset_id: str) -> Optional[Dict[str, Any]]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
            return self._decode_asset(row) if row else None

    def list_assets(self, project_id: str) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM assets WHERE project_id = ? ORDER BY created_at ASC",
                (project_id,),
            ).fetchall()
            return [self._decode_asset(r) for r in rows]

    @staticmethod
    def _decode_asset(row: sqlite3.Row) -> Dict[str, Any]:
        item = dict(row)
        item["has_audio"] = bool(item["has_audio"])
        item["analysis"] = json.loads(item.pop("analysis_json") or "{}")
        return item

    def replace_asset_shots(self, project_id: str, asset_id: str, shots: List[Dict[str, Any]]) -> None:
        with self._conn() as conn:
            conn.execute("DELETE FROM shots WHERE asset_id = ?", (asset_id,))
            for s in shots:
                conn.execute(
                    """
                    INSERT INTO shots (
                        id, project_id, asset_id, start_s, end_s, shot_type,
                        summary, transcript_text, energy, is_retake, retake_group_id,
                        tags_json, embedding_json, thumbnail_path
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        s["id"],
                        project_id,
                        asset_id,
                        float(s["start_s"]),
                        float(s["end_s"]),
                        s["shot_type"],
                        s["summary"],
                        s.get("transcript_text", ""),
                        int(s.get("energy", 5)),
                        1 if s.get("is_retake", False) else 0,
                        s.get("retake_group_id", ""),
                        json.dumps(s.get("tags", [])),
                        json.dumps(s.get("embedding", [])),
                        str(s.get("thumbnail_path", "")),
                    ),
                )

    def list_shots(self, project_id: str) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM shots WHERE project_id = ? ORDER BY asset_id, start_s ASC",
                (project_id,),
            ).fetchall()
            result: List[Dict[str, Any]] = []
            for r in rows:
                item = dict(r)
                item["is_retake"] = bool(item["is_retake"])
                item["tags"] = json.loads(item.pop("tags_json") or "[]")
                item["embedding"] = json.loads(item.pop("embedding_json") or "[]")
                result.append(item)
            return result

    def save_timeline_run(
        self,
        run_id: str,
        project_id: str,
        mode: str,
        brief: str,
        timeline: Dict[str, Any],
        diagnostics: Dict[str, Any],
        critic: Dict[str, Any],
        telemetry: Dict[str, Any],
        render_path: str = "",
    ) -> int:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(version), 0) AS max_v FROM timeline_runs WHERE project_id = ?",
                (project_id,),
            ).fetchone()
            version = int(row["max_v"]) + 1
            conn.execute(
                """
                INSERT INTO timeline_runs (
                    id, project_id, version, mode, brief, timeline_json,
                    diagnostics_json, critic_json, render_path, telemetry_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    project_id,
                    version,
                    mode,
                    brief,
                    json.dumps(timeline),
                    json.dumps(diagnostics),
                    json.dumps(critic),
                    render_path,
                    json.dumps(telemetry),
                    utc_now_iso(),
                ),
            )
            return version

    def update_timeline_render_path(self, run_id: str, render_path: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE timeline_runs SET render_path = ? WHERE id = ?",
                (render_path, run_id),
            )

    def get_latest_timeline_run(self, project_id: str) -> Optional[Dict[str, Any]]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM timeline_runs WHERE project_id = ? ORDER BY version DESC LIMIT 1",
                (project_id,),
            ).fetchone()
            return self._decode_run(row) if row else None

    def get_timeline_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM timeline_runs WHERE id = ?", (run_id,)).fetchone()
            return self._decode_run(row) if row else None

    @staticmethod
    def _decode_run(row: sqlite3.Row) -> Dict[str, Any]:
        item = dict(row)
        item["timeline"] = json.loads(item.pop("timeline_json"))
        item["diagnostics"] = json.loads(item.pop("diagnostics_json") or "{}")
        item["critic"] = json.loads(item.pop("critic_json") or "{}")
        item["telemetry"] = json.loads(item.pop("telemetry_json") or "{}")
        return item

    def append_trace_events(self, run_id: str, events: List[Dict[str, Any]]) -> None:
        with self._conn() as conn:
            for idx, ev in enumerate(events):
                conn.execute(
                    """
                    INSERT INTO trace_events (run_id, seq, step_type, tool_name, payload_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        idx,
                        ev.get("step_type", "log"),
                        ev.get("tool_name", ""),
                        json.dumps(ev),
                        ev.get("timestamp", utc_now_iso()),
                    ),
                )

    def list_trace_events(self, run_id: str) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT payload_json FROM trace_events WHERE run_id = ? ORDER BY seq ASC",
                (run_id,),
            ).fetchall()
            return [json.loads(r["payload_json"]) for r in rows]

    def save_eval_run(self, eval_id: str, mode: str, overall_score: float, summary: Dict[str, Any]) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO eval_runs (id, mode, overall_score, summary_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (eval_id, mode, overall_score, json.dumps(summary), utc_now_iso()),
            )

    def get_latest_eval_run(self) -> Optional[Dict[str, Any]]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM eval_runs ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
            if not row:
                return None
            item = dict(row)
            item["summary"] = json.loads(item.pop("summary_json"))
            return item
