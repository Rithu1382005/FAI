"""
Field Evidence Trust Engine — SQLite Persistence Layer
======================================================
Provides relational, indexed, transactional storage for:
  - capture_sessions
  - capture_challenges (single-use atomic consumption)
  - evidence_records
  - image_hashes (SHA-256 + 64-bit dHash)
  - location_evidence
  - validation_results (risk_score, trust_score, anomaly_score, signals)
  - investigations & reviewer_notes
  - audit_logs (append-only)
"""

import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Generator, Optional

from app.config import BASE_DIR

DEFAULT_TRUST_DB_PATH = Path(
    os.getenv("TRUST_DB_PATH", str(BASE_DIR / "backend" / "farmwise_trust.db"))
)

_INIT_LOCK = threading.Lock()
_INITIALIZED_PATHS: set[str] = set()


def get_db_path() -> Path:
    return Path(os.getenv("TRUST_DB_PATH", str(DEFAULT_TRUST_DB_PATH)))


def _connect(db_path: Optional[Path] = None) -> sqlite3.Connection:
    path = db_path or get_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


def init_trust_db(db_path: Optional[Path] = None) -> None:
    path = db_path or get_db_path()
    key = str(path.resolve())
    with _INIT_LOCK:
        if key in _INITIALIZED_PATHS:
            return
        conn = _connect(path)
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS capture_sessions (
                    session_id TEXT PRIMARY KEY,
                    survey_record_id TEXT,
                    user_id TEXT NOT NULL,
                    field_officer_id TEXT,
                    capture_mode TEXT NOT NULL,
                    status TEXT NOT NULL,
                    expected_lat REAL,
                    expected_lng REAL,
                    district TEXT,
                    taluk TEXT,
                    village TEXT,
                    crop_context TEXT,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    completed_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_sessions_user ON capture_sessions(user_id);
                CREATE INDEX IF NOT EXISTS idx_sessions_survey ON capture_sessions(survey_record_id);

                CREATE TABLE IF NOT EXISTS capture_challenges (
                    challenge_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    nonce_hash TEXT NOT NULL,
                    issued_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    used INTEGER NOT NULL DEFAULT 0,
                    used_at TEXT,
                    status TEXT NOT NULL,
                    FOREIGN KEY (session_id) REFERENCES capture_sessions(session_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_challenges_session ON capture_challenges(session_id);
                CREATE INDEX IF NOT EXISTS idx_challenges_user ON capture_challenges(user_id);

                CREATE TABLE IF NOT EXISTS evidence_records (
                    evidence_id TEXT PRIMARY KEY,
                    session_id TEXT,
                    challenge_id TEXT,
                    survey_record_id TEXT,
                    user_id TEXT NOT NULL,
                    field_officer_id TEXT,
                    capture_mode TEXT NOT NULL,
                    original_storage_key TEXT NOT NULL,
                    preview_storage_key TEXT,
                    mime_type TEXT NOT NULL,
                    file_size_bytes INTEGER NOT NULL,
                    image_width INTEGER,
                    image_height INTEGER,
                    district TEXT,
                    taluk TEXT,
                    village TEXT,
                    crop_name TEXT,
                    disease_status TEXT,
                    capture_timestamp TEXT,
                    server_received_at TEXT NOT NULL,
                    device_integrity_status TEXT NOT NULL,
                    device_integrity_provider TEXT,
                    verification_outcome TEXT NOT NULL,
                    reviewer_status TEXT NOT NULL,
                    risk_score INTEGER NOT NULL,
                    trust_score INTEGER NOT NULL,
                    anomaly_score INTEGER NOT NULL,
                    evidence_confidence REAL NOT NULL,
                    policy_version TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_evidence_survey ON evidence_records(survey_record_id);
                CREATE INDEX IF NOT EXISTS idx_evidence_user ON evidence_records(user_id);
                CREATE INDEX IF NOT EXISTS idx_evidence_outcome ON evidence_records(verification_outcome);
                CREATE INDEX IF NOT EXISTS idx_evidence_reviewer_status ON evidence_records(reviewer_status);
                CREATE INDEX IF NOT EXISTS idx_evidence_district ON evidence_records(district);

                CREATE TABLE IF NOT EXISTS image_hashes (
                    hash_id TEXT PRIMARY KEY,
                    evidence_id TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    dhash_hex TEXT NOT NULL,
                    dhash_int TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (evidence_id) REFERENCES evidence_records(evidence_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_hashes_sha256 ON image_hashes(sha256);
                CREATE INDEX IF NOT EXISTS idx_hashes_evidence ON image_hashes(evidence_id);

                CREATE TABLE IF NOT EXISTS location_evidence (
                    location_id TEXT PRIMARY KEY,
                    evidence_id TEXT NOT NULL UNIQUE,
                    capture_lat REAL,
                    capture_lng REAL,
                    capture_accuracy_m REAL,
                    accuracy_tier TEXT,
                    exif_lat REAL,
                    exif_lng REAL,
                    survey_lat REAL,
                    survey_lng REAL,
                    exif_device_distance_m REAL,
                    survey_capture_distance_m REAL,
                    village_distance_m REAL,
                    boundary_status TEXT NOT NULL,
                    movement_speed_kmh REAL,
                    movement_status TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (evidence_id) REFERENCES evidence_records(evidence_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_loc_coords ON location_evidence(capture_lat, capture_lng);

                CREATE TABLE IF NOT EXISTS validation_results (
                    validation_id TEXT PRIMARY KEY,
                    evidence_id TEXT NOT NULL UNIQUE,
                    checks_json TEXT NOT NULL,
                    exif_metadata_json TEXT NOT NULL,
                    duplicate_matches_json TEXT NOT NULL,
                    reasons_json TEXT NOT NULL,
                    trust_explanation TEXT NOT NULL,
                    hard_failures_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (evidence_id) REFERENCES evidence_records(evidence_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS reviewer_notes (
                    note_id TEXT PRIMARY KEY,
                    evidence_id TEXT NOT NULL,
                    reviewer_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    note TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (evidence_id) REFERENCES evidence_records(evidence_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_notes_evidence ON reviewer_notes(evidence_id);

                CREATE TABLE IF NOT EXISTS audit_logs (
                    event_id TEXT PRIMARY KEY,
                    evidence_id TEXT,
                    session_id TEXT,
                    challenge_id TEXT,
                    survey_record_id TEXT,
                    actor_id TEXT NOT NULL,
                    actor_role TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    previous_status TEXT,
                    new_status TEXT,
                    reason TEXT,
                    details_json TEXT,
                    server_timestamp TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_audit_evidence ON audit_logs(evidence_id);
                CREATE INDEX IF NOT EXISTS idx_audit_event_type ON audit_logs(event_type);
                CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_logs(server_timestamp);
                """
            )
            conn.commit()
            _INITIALIZED_PATHS.add(key)
        finally:
            conn.close()


@contextmanager
def db_session(db_path: Optional[Path] = None) -> Generator[sqlite3.Connection, None, None]:
    init_trust_db(db_path)
    conn = _connect(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def reset_db_cache_for_tests() -> None:
    """Allow test suites to point TRUST_DB_PATH to a temporary file."""
    with _INIT_LOCK:
        _INITIALIZED_PATHS.clear()


def row_to_dict(row: Optional[sqlite3.Row]) -> Optional[Dict[str, Any]]:
    if row is None:
        return None
    return {k: row[k] for k in row.keys()}


def safe_json_loads(raw: Optional[str], default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default
