"""
Uzhavan AI — Field Evidence Trust Engine
========================================
Production-oriented, evidence-based verification engine for agricultural survey
photos, GPS coordinates, capture sessions, EXIF forensics, duplicate/perceptual
image matching, geofence checks, movement analysis, and auditable review.

Design Principles:
  - Never trust frontend-calculated scores, statuses, or EXIF metadata alone.
  - Separate Risk Score, Trust Score, Anomaly Score, and Verification Outcome.
  - Missing evidence is recorded as INSUFFICIENT EVIDENCE / NOT_AVAILABLE, not fraud.
  - Original evidence images are stored in private storage (not public static dirs).
  - All state transitions and reviewer actions are recorded in an append-only audit log.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import os
import secrets
import time
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PIL import ExifTags, Image, UnidentifiedImageError

from app.config import BASE_DIR
from app.db.database import db
from app.db.trust_db import db_session, init_trust_db, row_to_dict, safe_json_loads
from app.services.crop_monitoring_service import crop_monitoring_service
from app.services.trust_policy import POLICY, classify_gps_accuracy, get_policy_summary

# ─── Private Evidence Storage ───────────────────────────────────────────────

def get_private_storage_dir() -> Path:
    custom = os.getenv("TRUST_PRIVATE_STORAGE_DIR")
    base = Path(custom) if custom else (BASE_DIR / "backend" / "private_evidence_storage")
    (base / "originals").mkdir(parents=True, exist_ok=True)
    (base / "previews").mkdir(parents=True, exist_ok=True)
    return base


# ─── In-Memory Sliding Window Rate Limiter ──────────────────────────────────

_RATE_BUCKETS: Dict[str, List[float]] = defaultdict(list)


def check_rate_limit(actor_key: str, max_per_minute: int) -> bool:
    now = time.time()
    bucket = _RATE_BUCKETS[actor_key]
    _RATE_BUCKETS[actor_key] = [t for t in bucket if now - t < 60.0]
    if len(_RATE_BUCKETS[actor_key]) >= max_per_minute:
        return False
    _RATE_BUCKETS[actor_key].append(now)
    return True


# ─── Time & Math Helpers ────────────────────────────────────────────────────

def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _utcnow_iso() -> str:
    return _utcnow().isoformat()


def _parse_iso(ts: Optional[str]) -> Optional[datetime]:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def haversine_meters(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Compute geodesic distance in meters using the Haversine formula."""
    r = 6_371_000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return round(r * c, 2)


def validate_coordinates(lat: Any, lng: Any) -> Tuple[bool, Optional[float], Optional[float], Optional[str]]:
    """Validate coordinate pair strictly without silent replacement."""
    if lat is None or lng is None or lat == "" or lng == "":
        return False, None, None, "COORDINATES_MISSING"
    try:
        f_lat = float(lat)
        f_lng = float(lng)
    except (TypeError, ValueError):
        return False, None, None, "COORDINATES_NON_NUMERIC"
    if math.isnan(f_lat) or math.isnan(f_lng) or math.isinf(f_lat) or math.isinf(f_lng):
        return False, None, None, "COORDINATES_MALFORMED"
    if not (-90.0 <= f_lat <= 90.0) or not (-180.0 <= f_lng <= 180.0):
        return False, None, None, "COORDINATES_OUT_OF_RANGE"
    return True, f_lat, f_lng, None


# ─── Geofence (Point-in-Polygon) ────────────────────────────────────────────

def _point_in_ring(lng: float, lat: float, ring: List[List[float]]) -> bool:
    inside = False
    n = len(ring)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if ((yi > lat) != (yj > lat)) and (lng < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _point_in_geojson_geometry(lng: float, lat: float, geom: Dict[str, Any]) -> bool:
    gtype = geom.get("type")
    coords = geom.get("coordinates") or []
    if gtype == "Polygon":
        if not coords:
            return False
        if not _point_in_ring(lng, lat, coords[0]):
            return False
        for hole in coords[1:]:
            if _point_in_ring(lng, lat, hole):
                return False
        return True
    if gtype == "MultiPolygon":
        for poly in coords:
            if poly and _point_in_ring(lng, lat, poly[0]):
                in_hole = any(_point_in_ring(lng, lat, h) for h in poly[1:])
                if not in_hole:
                    return True
    return False


def check_geofence(
    lat: Optional[float],
    lng: Optional[float],
    survey_record_id: Optional[str],
    accuracy_m: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Validate coordinates against authoritative Cadastral/FMB GeoJSON boundaries
    if available for the survey record. Returns BOUNDARY_VALIDATION_UNAVAILABLE
    when polygon data is absent — never invents boundaries.
    """
    if lat is None or lng is None:
        return {"status": "BOUNDARY_VALIDATION_UNAVAILABLE", "reason": "Capture coordinates missing"}

    db.load_data()
    s_no = str(survey_record_id or "").strip()
    feature = db.cadastral_features.get(s_no) or db.fmb_features.get(s_no)
    if not feature or not feature.get("geometry"):
        return {
            "status": "BOUNDARY_VALIDATION_UNAVAILABLE",
            "reason": "No authoritative polygon boundary dataset found for this survey parcel",
        }

    inside = _point_in_geojson_geometry(lng, lat, feature["geometry"])
    if inside:
        return {"status": "INSIDE_BOUNDARY", "reason": "Coordinates fall within authoritative parcel polygon"}

    # Check boundary edge tolerance when GPS accuracy is known
    if accuracy_m is not None and accuracy_m > 0:
        ring = None
        geom = feature["geometry"]
        if geom.get("type") == "Polygon" and geom.get("coordinates"):
            ring = geom["coordinates"][0]
        elif geom.get("type") == "MultiPolygon" and geom.get("coordinates"):
            ring = geom["coordinates"][0][0]
        if ring:
            min_edge_dist = min(haversine_meters(lat, lng, pt[1], pt[0]) for pt in ring if len(pt) >= 2)
            if min_edge_dist <= max(accuracy_m, 25.0):
                return {
                    "status": "BOUNDARY_EDGE_UNCERTAINTY",
                    "distance_to_edge_m": min_edge_dist,
                    "reason": f"Point is {min_edge_dist:.1f}m from boundary, within GPS accuracy uncertainty ({accuracy_m:.1f}m)",
                }
            return {
                "status": "OUTSIDE_BOUNDARY",
                "distance_to_edge_m": min_edge_dist,
                "reason": f"Coordinates are {min_edge_dist:.1f}m outside assigned parcel polygon",
            }

    return {"status": "OUTSIDE_BOUNDARY", "reason": "Coordinates fall outside assigned parcel polygon"}


# ─── Device Integrity Modular Provider Interface ────────────────────────────

class DeviceIntegrityProvider:
    provider_name: str = "base"

    def verify(self, attestation_payload: Optional[Dict[str, Any]], expected_challenge_id: Optional[str]) -> Dict[str, Any]:
        raise NotImplementedError


class BrowserDeviceIntegrityProvider(DeviceIntegrityProvider):
    """
    Web browsers do not provide hardware-backed Play Integrity or App Attest.
    Honest status: NOT_AVAILABLE (never fakes PASS/VERIFIED).
    """
    provider_name = "browser_web_api"

    def verify(self, attestation_payload: Optional[Dict[str, Any]], expected_challenge_id: Optional[str]) -> Dict[str, Any]:
        if attestation_payload and attestation_payload.get("provider") in ("android_play_integrity", "apple_app_attest"):
            token = attestation_payload.get("token")
            if not token:
                return {
                    "status": "FAILED",
                    "provider": attestation_payload.get("provider"),
                    "reason": "Attestation payload provided without token",
                    "verified_at": _utcnow_iso(),
                }
            # Native verification requires server-side Google/Apple credentials not configured in web stack
            return {
                "status": "NOT_CHECKED",
                "provider": attestation_payload.get("provider"),
                "reason": "Native platform attestation verifier not configured on this server",
                "verified_at": _utcnow_iso(),
            }
        return {
            "status": "NOT_AVAILABLE",
            "provider": self.provider_name,
            "reason": "Hardware/app attestation is unavailable in standard web browser capture",
            "verified_at": _utcnow_iso(),
        }


DEVICE_INTEGRITY_PROVIDER = BrowserDeviceIntegrityProvider()


# ─── Image Security, EXIF Forensics, & Hashing ──────────────────────────────

ALLOWED_SIGNATURES = {
    b"\xff\xd8\xff": ("image/jpeg", "jpg"),
    b"\x89PNG\r\n\x1a\n": ("image/png", "png"),
}


def _detect_mime_from_magic(data: bytes) -> Optional[Tuple[str, str]]:
    for sig, info in ALLOWED_SIGNATURES.items():
        if data.startswith(sig):
            return info
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ("image/webp", "webp")
    return None


def _rational_to_float(val: Any) -> Optional[float]:
    try:
        if isinstance(val, tuple) and len(val) == 2:
            return float(val[0]) / float(val[1]) if val[1] != 0 else None
        return float(val)
    except Exception:
        return None


def _dms_to_decimal(dms: Any, ref: Any) -> Optional[float]:
    try:
        if not dms or len(dms) < 3:
            return None
        d = _rational_to_float(dms[0])
        m = _rational_to_float(dms[1])
        s = _rational_to_float(dms[2])
        if d is None or m is None or s is None:
            return None
        dec = d + (m / 60.0) + (s / 3600.0)
        if str(ref).upper() in ("S", "W"):
            dec = -dec
        return round(dec, 7)
    except Exception:
        return None


def compute_dhash(img: Image.Image) -> Tuple[str, str]:
    """Compute 64-bit difference hash (dHash) using Pillow grayscale 9x8."""
    gray = img.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
    pixels = list(gray.getdata())
    bits = []
    for row in range(8):
        offset = row * 9
        for col in range(8):
            bits.append("1" if pixels[offset + col] > pixels[offset + col + 1] else "0")
    bit_str = "".join(bits)
    val = int(bit_str, 2)
    return f"{val:016x}", str(val)


def hamming_distance_64(hex_a: str, hex_b: str) -> int:
    try:
        return bin(int(hex_a, 16) ^ int(hex_b, 16)).count("1")
    except Exception:
        return 64


def inspect_and_store_image(raw_bytes: bytes, declared_mime: Optional[str] = None) -> Dict[str, Any]:
    """
    Validate file size, magic bytes, image decoding, dimensions, extract EXIF safely,
    compute SHA-256 + 64-bit dHash, and store original + sanitized preview privately.
    """
    if not raw_bytes:
        raise ValueError("Empty image payload")
    if len(raw_bytes) > POLICY.MAX_UPLOAD_BYTES:
        raise ValueError(f"File exceeds maximum allowed size of {POLICY.MAX_UPLOAD_BYTES} bytes")

    detected = _detect_mime_from_magic(raw_bytes)
    if not detected:
        raise ValueError("Unsupported or invalid image file signature (allowed: JPEG, PNG, WebP)")
    mime_type, ext = detected

    # Verify image decodes cleanly
    try:
        with Image.open(io.BytesIO(raw_bytes)) as img_check:
            img_check.verify()
    except (UnidentifiedImageError, Exception) as exc:
        raise ValueError(f"Corrupted or malformed image file: {exc}")

    with Image.open(io.BytesIO(raw_bytes)) as img:
        width, height = img.size
        img_format = img.format or ext.upper()
        if width < POLICY.MIN_IMAGE_WIDTH or height < POLICY.MIN_IMAGE_HEIGHT:
            raise ValueError(f"Image dimensions too small ({width}x{height})")
        if width > POLICY.MAX_IMAGE_WIDTH or height > POLICY.MAX_IMAGE_HEIGHT:
            raise ValueError(f"Image dimensions exceed maximum ({width}x{height})")

        # Safe EXIF extraction (read-only, untrusted)
        exif_summary: Dict[str, Any] = {
            "width": width,
            "height": height,
            "format": img_format,
            "file_size_bytes": len(raw_bytes),
            "declared_mime": declared_mime,
            "detected_mime": mime_type,
            "exif_present": False,
            "exif_gps_lat": None,
            "exif_gps_lng": None,
            "exif_timestamp": None,
            "camera_make": None,
            "camera_model": None,
            "software": None,
            "orientation": None,
        }
        try:
            exif_obj = img.getexif()
            if exif_obj and len(exif_obj) > 0:
                exif_summary["exif_present"] = True
                for tag_id, val in exif_obj.items():
                    tag_name = ExifTags.TAGS.get(tag_id, str(tag_id))
                    if tag_name == "Make":
                        exif_summary["camera_make"] = str(val)[:80]
                    elif tag_name == "Model":
                        exif_summary["camera_model"] = str(val)[:80]
                    elif tag_name == "Software":
                        exif_summary["software"] = str(val)[:80]
                    elif tag_name == "Orientation":
                        exif_summary["orientation"] = int(val) if isinstance(val, int) else str(val)
                    elif tag_name in ("DateTimeOriginal", "DateTime"):
                        if not exif_summary["exif_timestamp"]:
                            exif_summary["exif_timestamp"] = str(val)[:40]

                # Extract EXIF GPS IFD
                gps_ifd = None
                try:
                    gps_ifd = exif_obj.get_ifd(0x8825)
                except Exception:
                    gps_ifd = None
                if gps_ifd:
                    gps_named = {ExifTags.GPSTAGS.get(k, k): v for k, v in gps_ifd.items()}
                    e_lat = _dms_to_decimal(gps_named.get("GPSLatitude"), gps_named.get("GPSLatitudeRef", "N"))
                    e_lng = _dms_to_decimal(gps_named.get("GPSLongitude"), gps_named.get("GPSLongitudeRef", "E"))
                    ok, v_lat, v_lng, _ = validate_coordinates(e_lat, e_lng)
                    if ok:
                        exif_summary["exif_gps_lat"] = v_lat
                        exif_summary["exif_gps_lng"] = v_lng
        except Exception:
            exif_summary["exif_malformed"] = True

        sha256_hex = hashlib.sha256(raw_bytes).hexdigest()
        dhash_hex, dhash_int = compute_dhash(img)

        # Save original in private storage (UUID filename, never user filename)
        storage_dir = get_private_storage_dir()
        file_uuid = uuid.uuid4().hex
        orig_key = f"originals/{file_uuid}.{ext}"
        prev_key = f"previews/{file_uuid}_preview.jpg"

        (storage_dir / orig_key).write_bytes(raw_bytes)

        # Save sanitized preview (re-encoded JPEG, stripped of EXIF)
        rgb = img.convert("RGB")
        rgb.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
        rgb.save(storage_dir / prev_key, format="JPEG", quality=85)

    return {
        "mime_type": mime_type,
        "file_size_bytes": len(raw_bytes),
        "width": width,
        "height": height,
        "sha256": sha256_hex,
        "dhash_hex": dhash_hex,
        "dhash_int": dhash_int,
        "original_storage_key": orig_key,
        "preview_storage_key": prev_key,
        "exif": exif_summary,
    }


# ─── Audit Logger ───────────────────────────────────────────────────────────

def write_audit_log(
    conn,
    actor_id: str,
    actor_role: str,
    event_type: str,
    evidence_id: Optional[str] = None,
    session_id: Optional[str] = None,
    challenge_id: Optional[str] = None,
    survey_record_id: Optional[str] = None,
    previous_status: Optional[str] = None,
    new_status: Optional[str] = None,
    reason: Optional[str] = None,
    details: Optional[Dict[str, Any]] = None,
) -> str:
    event_id = f"AUD-{uuid.uuid4().hex[:12].upper()}"
    conn.execute(
        """
        INSERT INTO audit_logs (
            event_id, evidence_id, session_id, challenge_id, survey_record_id,
            actor_id, actor_role, event_type, previous_status, new_status,
            reason, details_json, server_timestamp
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            event_id,
            evidence_id,
            session_id,
            challenge_id,
            survey_record_id,
            actor_id,
            actor_role,
            event_type,
            previous_status,
            new_status,
            reason,
            json.dumps(details or {}),
            _utcnow_iso(),
        ),
    )
    return event_id


# ─── Module A & C: Capture Session & Challenge Lifecycle ────────────────────

def create_capture_session(
    user_id: str,
    capture_mode: str = "LIVE_VERIFIED_CAPTURE",
    survey_record_id: Optional[str] = None,
    field_officer_id: Optional[str] = None,
    expected_lat: Optional[float] = None,
    expected_lng: Optional[float] = None,
    district: Optional[str] = None,
    taluk: Optional[str] = None,
    village: Optional[str] = None,
    crop_context: Optional[str] = None,
) -> Dict[str, Any]:
    if capture_mode not in ("LIVE_VERIFIED_CAPTURE", "GALLERY_UPLOAD", "HIGH_ASSURANCE_CAPTURE"):
        raise ValueError("Invalid capture_mode")

    now = _utcnow()
    expires = now + timedelta(seconds=POLICY.SESSION_TTL_SECONDS)
    session_id = f"SESSION-{uuid.uuid4().hex[:12].upper()}"

    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO capture_sessions (
                session_id, survey_record_id, user_id, field_officer_id, capture_mode,
                status, expected_lat, expected_lng, district, taluk, village,
                crop_context, created_at, expires_at
            ) VALUES (?, ?, ?, ?, ?, 'ACTIVE', ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                survey_record_id,
                user_id,
                field_officer_id,
                capture_mode,
                expected_lat,
                expected_lng,
                district,
                taluk,
                village,
                crop_context,
                now.isoformat(),
                expires.isoformat(),
            ),
        )
        write_audit_log(
            conn,
            actor_id=user_id,
            actor_role="user",
            event_type="CAPTURE_SESSION_CREATED",
            session_id=session_id,
            survey_record_id=survey_record_id,
            new_status="ACTIVE",
            details={"capture_mode": capture_mode},
        )

    return {
        "session_id": session_id,
        "survey_record_id": survey_record_id,
        "user_id": user_id,
        "capture_mode": capture_mode,
        "status": "ACTIVE",
        "created_at": now.isoformat(),
        "expires_at": expires.isoformat(),
    }


def issue_capture_challenge(session_id: str, user_id: str) -> Dict[str, Any]:
    if not check_rate_limit(f"challenge:{user_id}", POLICY.RATE_LIMIT_CHALLENGES_PER_MIN):
        raise PermissionError("Rate limit exceeded for challenge generation")

    now = _utcnow()
    expires = now + timedelta(seconds=POLICY.CHALLENGE_TTL_SECONDS)
    challenge_id = f"CHALLENGE-{uuid.uuid4().hex[:10].upper()}"
    nonce = secrets.token_urlsafe(24)
    nonce_hash = hashlib.sha256(nonce.encode("utf-8")).hexdigest()

    with db_session() as conn:
        sess = row_to_dict(
            conn.execute("SELECT * FROM capture_sessions WHERE session_id = ?", (session_id,)).fetchone()
        )
        if not sess:
            raise ValueError("Capture session not found")
        if sess["user_id"] != user_id:
            raise PermissionError("Session does not belong to authenticated user")
        if sess["status"] not in ("CREATED", "ACTIVE"):
            raise ValueError(f"Session is not active (status={sess['status']})")
        exp_dt = _parse_iso(sess["expires_at"])
        if exp_dt and exp_dt < now:
            conn.execute("UPDATE capture_sessions SET status = 'EXPIRED' WHERE session_id = ?", (session_id,))
            raise ValueError("Capture session has expired")

        conn.execute(
            """
            INSERT INTO capture_challenges (
                challenge_id, session_id, user_id, nonce_hash,
                issued_at, expires_at, used, status
            ) VALUES (?, ?, ?, ?, ?, ?, 0, 'ISSUED')
            """,
            (challenge_id, session_id, user_id, nonce_hash, now.isoformat(), expires.isoformat()),
        )
        write_audit_log(
            conn,
            actor_id=user_id,
            actor_role="user",
            event_type="CHALLENGE_ISSUED",
            session_id=session_id,
            challenge_id=challenge_id,
            survey_record_id=sess.get("survey_record_id"),
            new_status="ISSUED",
        )

    return {
        "session_id": session_id,
        "challenge_id": challenge_id,
        "nonce": nonce,
        "issued_at": now.isoformat(),
        "expires_at": expires.isoformat(),
        "user_id": user_id,
        "used": False,
    }


def get_capture_session(session_id: str) -> Optional[Dict[str, Any]]:
    with db_session() as conn:
        sess = row_to_dict(
            conn.execute("SELECT * FROM capture_sessions WHERE session_id = ?", (session_id,)).fetchone()
        )
        if not sess:
            return None
        challenges = [
            {
                "challenge_id": r["challenge_id"],
                "issued_at": r["issued_at"],
                "expires_at": r["expires_at"],
                "used": bool(r["used"]),
                "status": r["status"],
            }
            for r in conn.execute(
                "SELECT challenge_id, issued_at, expires_at, used, status FROM capture_challenges WHERE session_id = ?",
                (session_id,),
            ).fetchall()
        ]
        sess["challenges"] = challenges
        return sess


def _consume_challenge_atomic(
    conn,
    challenge_id: Optional[str],
    session_id: Optional[str],
    user_id: str,
    nonce: Optional[str],
) -> Dict[str, Any]:
    """
    Atomically validate and consume a single-use challenge inside the active transaction.
    Prevents replay, cross-user transfer, expired challenges, and concurrent races.
    """
    if not challenge_id:
        return {"valid": False, "code": "CHALLENGE_MISSING", "reason": "No challenge_id provided"}

    row = row_to_dict(
        conn.execute("SELECT * FROM capture_challenges WHERE challenge_id = ?", (challenge_id,)).fetchone()
    )
    if not row:
        return {"valid": False, "code": "CHALLENGE_NOT_FOUND", "reason": "Challenge ID does not exist"}

    if row["user_id"] != user_id:
        write_audit_log(
            conn, actor_id=user_id, actor_role="user", event_type="CHALLENGE_USER_MISMATCH",
            session_id=session_id, challenge_id=challenge_id,
            reason="Challenge belongs to a different user",
        )
        return {"valid": False, "code": "CHALLENGE_USER_MISMATCH", "reason": "Challenge belongs to another user"}

    if session_id and row["session_id"] != session_id:
        return {"valid": False, "code": "CHALLENGE_SESSION_MISMATCH", "reason": "Challenge does not match session"}

    if row["used"] == 1:
        write_audit_log(
            conn, actor_id=user_id, actor_role="user", event_type="CHALLENGE_REPLAY_DETECTED",
            session_id=session_id, challenge_id=challenge_id,
            reason="Attempted reuse of an already-consumed challenge",
        )
        return {"valid": False, "code": "CHALLENGE_REPLAY", "reason": "Challenge has already been used"}

    now = _utcnow()
    exp_dt = _parse_iso(row["expires_at"])
    if exp_dt and exp_dt < now:
        conn.execute("UPDATE capture_challenges SET status = 'EXPIRED' WHERE challenge_id = ?", (challenge_id,))
        write_audit_log(
            conn, actor_id=user_id, actor_role="user", event_type="CHALLENGE_EXPIRED",
            session_id=session_id, challenge_id=challenge_id,
            previous_status=row["status"], new_status="EXPIRED",
        )
        return {"valid": False, "code": "CHALLENGE_EXPIRED", "reason": "Challenge expired before submission"}

    if nonce:
        supplied_hash = hashlib.sha256(nonce.encode("utf-8")).hexdigest()
        if not secrets.compare_digest(supplied_hash, row["nonce_hash"]):
            return {"valid": False, "code": "CHALLENGE_NONCE_INVALID", "reason": "Challenge nonce proof invalid"}

    # Atomic single-use update
    cur = conn.execute(
        "UPDATE capture_challenges SET used = 1, used_at = ?, status = 'USED' WHERE challenge_id = ? AND used = 0",
        (now.isoformat(), challenge_id),
    )
    if cur.rowcount != 1:
        return {"valid": False, "code": "CHALLENGE_REPLAY", "reason": "Concurrent challenge consumption detected"}

    write_audit_log(
        conn, actor_id=user_id, actor_role="user", event_type="CHALLENGE_CONSUMED",
        session_id=session_id, challenge_id=challenge_id,
        previous_status=row["status"], new_status="USED",
    )
    return {"valid": True, "code": "CHALLENGE_VALID", "reason": "Valid single-use challenge verified"}


# ─── Lookup Survey Baseline Context ──────────────────────────────────────────

def _lookup_survey_context(survey_record_id: Optional[str]) -> Dict[str, Any]:
    if not survey_record_id:
        return {}
    crop_monitoring_service.initialize()
    s_str = str(survey_record_id).strip()
    for r in crop_monitoring_service.crop_records:
        if str(r.get("id")) == s_str or str(r.get("survey_number")) == s_str or str(r.get("parcel_id")) == s_str:
            return r
    return {}


# ─── Core Evaluation & Submission Pipeline ──────────────────────────────────

def submit_and_evaluate_evidence(
    raw_image_bytes: bytes,
    user_id: str,
    capture_mode: str = "GALLERY_UPLOAD",
    session_id: Optional[str] = None,
    challenge_id: Optional[str] = None,
    nonce: Optional[str] = None,
    survey_record_id: Optional[str] = None,
    field_officer_id: Optional[str] = None,
    capture_lat: Optional[float] = None,
    capture_lng: Optional[float] = None,
    capture_accuracy_m: Optional[float] = None,
    capture_timestamp: Optional[str] = None,
    district: Optional[str] = None,
    taluk: Optional[str] = None,
    village: Optional[str] = None,
    crop_name: Optional[str] = None,
    disease_status: Optional[str] = None,
    declared_mime: Optional[str] = None,
    device_attestation: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    End-to-end backend validation, forensics, duplicate search, geospatial check,
    movement check, risk/trust/anomaly scoring, and SQLite persistence.
    """
    if capture_mode not in ("LIVE_VERIFIED_CAPTURE", "GALLERY_UPLOAD", "HIGH_ASSURANCE_CAPTURE"):
        raise ValueError("Unsupported capture_mode")

    if not check_rate_limit(f"submit:{user_id}", POLICY.RATE_LIMIT_SUBMISSIONS_PER_MIN):
        raise PermissionError("Rate limit exceeded for evidence submissions")

    server_now = _utcnow()
    server_now_iso = server_now.isoformat()
    evidence_id = f"EVD-{uuid.uuid4().hex[:12].upper()}"

    # 1. Image security validation + EXIF + SHA-256 + dHash + private storage
    img_info = inspect_and_store_image(raw_image_bytes, declared_mime=declared_mime)
    exif = img_info["exif"]

    # 2. Resolve survey baseline context (if survey_record_id exists)
    survey_ctx = _lookup_survey_context(survey_record_id)
    survey_lat = survey_ctx.get("latitude")
    survey_lng = survey_ctx.get("longitude")
    resolved_district = district or survey_ctx.get("district")
    resolved_taluk = taluk or survey_ctx.get("taluk")
    resolved_village = village or survey_ctx.get("village_name")
    resolved_crop = crop_name or survey_ctx.get("crop_name")
    resolved_disease = disease_status or survey_ctx.get("disease_status")

    checks: List[Dict[str, Any]] = []
    hard_failures: List[str] = []
    reasons: List[str] = []

    with db_session() as conn:
        # 3. Challenge & Session validation
        challenge_res: Dict[str, Any] = {"valid": False, "code": "NOT_APPLICABLE", "reason": "Gallery upload mode"}
        if capture_mode in ("LIVE_VERIFIED_CAPTURE", "HIGH_ASSURANCE_CAPTURE"):
            challenge_res = _consume_challenge_atomic(conn, challenge_id, session_id, user_id, nonce)
            if challenge_res["valid"]:
                checks.append({
                    "check_id": "CAPTURE_CHALLENGE",
                    "status": "PASS",
                    "risk_points": 0,
                    "confidence": 0.95,
                    "observed_value": challenge_id,
                    "expected_value": "valid_single_use_challenge",
                    "unit": "status",
                    "reason": "Single-use server challenge validated and consumed",
                    "evidence": {"session_id": session_id, "challenge_id": challenge_id},
                })
                if session_id:
                    conn.execute(
                        "UPDATE capture_sessions SET status = 'SUBMITTED', completed_at = ? WHERE session_id = ?",
                        (server_now_iso, session_id),
                    )
            else:
                code = challenge_res["code"]
                is_hard = code in ("CHALLENGE_REPLAY", "CHALLENGE_USER_MISMATCH", "CHALLENGE_SESSION_MISMATCH", "CHALLENGE_NONCE_INVALID")
                if is_hard:
                    hard_failures.append(code)
                checks.append({
                    "check_id": "CAPTURE_CHALLENGE",
                    "status": "FAIL" if is_hard else "WARNING",
                    "risk_points": 45 if is_hard else 25,
                    "confidence": 0.95,
                    "observed_value": code,
                    "expected_value": "CHALLENGE_VALID",
                    "unit": "status",
                    "reason": challenge_res["reason"],
                    "evidence": {"session_id": session_id, "challenge_id": challenge_id, "code": code},
                })
                reasons.append(challenge_res["reason"])
        else:
            checks.append({
                "check_id": "CAPTURE_MODE_GALLERY",
                "status": "INFO",
                "risk_points": 12,
                "confidence": 0.9,
                "observed_value": "GALLERY_UPLOAD",
                "expected_value": "LIVE_VERIFIED_CAPTURE",
                "unit": "mode",
                "reason": "Gallery upload mode: capture time and live device context are uncorroborated",
                "evidence": {"capture_mode": capture_mode},
            })
            reasons.append("Submitted as gallery upload; trust level is limited unless independently corroborated")

        # 4. Coordinate Validation
        coord_ok, v_lat, v_lng, coord_err = validate_coordinates(capture_lat, capture_lng)
        if capture_lat is None and capture_lng is None:
            checks.append({
                "check_id": "GPS_AVAILABILITY",
                "status": "INFO",
                "risk_points": 10 if capture_mode != "GALLERY_UPLOAD" else 5,
                "confidence": 0.85,
                "observed_value": "MISSING",
                "expected_value": "PRESENT",
                "unit": "status",
                "reason": "Capture-time GPS coordinates were not provided",
                "evidence": {"gps_present": False},
            })
        elif not coord_ok:
            hard_failures.append(coord_err or "INVALID_COORDINATES")
            checks.append({
                "check_id": "GPS_COORDINATE_VALIDITY",
                "status": "FAIL",
                "risk_points": 40,
                "confidence": 0.98,
                "observed_value": f"{capture_lat},{capture_lng}",
                "expected_value": "lat[-90,90],lng[-180,180]",
                "unit": "degrees",
                "reason": f"Invalid GPS coordinates ({coord_err})",
                "evidence": {"error": coord_err},
            })
            reasons.append(f"Invalid capture coordinates: {coord_err}")
        elif v_lat == 0.0 and v_lng == 0.0:
            checks.append({
                "check_id": "GPS_ZERO_COORDINATE",
                "status": "WARNING",
                "risk_points": 25,
                "confidence": 0.85,
                "observed_value": "0.0,0.0",
                "expected_value": "agricultural_region",
                "unit": "degrees",
                "reason": "Coordinates are exactly (0,0), typical of uninitialized GPS",
                "evidence": {"lat": v_lat, "lng": v_lng},
            })
            reasons.append("Capture GPS is (0, 0), indicating likely uninitialized location")

        # 5. GPS Accuracy Tier
        acc_val = float(capture_accuracy_m) if capture_accuracy_m is not None else None
        acc_tier = classify_gps_accuracy(acc_val)
        if acc_tier == "POOR":
            checks.append({
                "check_id": "GPS_ACCURACY",
                "status": "WARNING",
                "risk_points": 15,
                "confidence": 0.8,
                "observed_value": acc_val,
                "expected_value": POLICY.GPS_ACCURACY_LOW_M,
                "unit": "meters",
                "reason": f"Poor GPS accuracy ({acc_val:.1f}m > {POLICY.GPS_ACCURACY_LOW_M}m)",
                "evidence": {"accuracy_m": acc_val, "tier": acc_tier},
            })
            reasons.append(f"Low GPS accuracy ({acc_val:.1f}m)")
        elif acc_tier in ("EXCELLENT", "GOOD"):
            checks.append({
                "check_id": "GPS_ACCURACY",
                "status": "PASS",
                "risk_points": 0,
                "confidence": 0.85,
                "observed_value": acc_val,
                "expected_value": POLICY.GPS_ACCURACY_GOOD_M,
                "unit": "meters",
                "reason": f"GPS accuracy is {acc_tier.lower()} ({acc_val:.1f}m)",
                "evidence": {"accuracy_m": acc_val, "tier": acc_tier},
            })

        # 6. EXIF vs Device GPS Distance (Accuracy-Aware, Non-Double-Counted)
        exif_lat = exif.get("exif_gps_lat")
        exif_lng = exif.get("exif_gps_lng")
        exif_device_dist: Optional[float] = None
        if coord_ok and v_lat is not None and exif_lat is not None and exif_lng is not None:
            exif_device_dist = haversine_meters(v_lat, v_lng, exif_lat, exif_lng)
            effective_tol = max(POLICY.GPS_EXIF_DEVICE_TOLERANCE_M, (acc_val or 0.0) * 2.0)
            if exif_device_dist > effective_tol:
                checks.append({
                    "check_id": "GPS_EXIF_DEVICE_MATCH",
                    "status": "WARNING",
                    "risk_points": 22,
                    "confidence": 0.82,
                    "observed_value": exif_device_dist,
                    "expected_value": effective_tol,
                    "unit": "meters",
                    "reason": f"EXIF GPS and capture-time GPS differ by {exif_device_dist:.1f}m (tolerance {effective_tol:.1f}m)",
                    "evidence": {
                        "exif_coordinates_present": True,
                        "live_coordinates_present": True,
                        "distance_meters": exif_device_dist,
                        "gps_accuracy_meters": acc_val,
                    },
                })
                reasons.append(f"EXIF GPS and capture GPS differ by {exif_device_dist:.1f}m")
            else:
                checks.append({
                    "check_id": "GPS_EXIF_DEVICE_MATCH",
                    "status": "PASS",
                    "risk_points": 0,
                    "confidence": 0.85,
                    "observed_value": exif_device_dist,
                    "expected_value": effective_tol,
                    "unit": "meters",
                    "reason": f"EXIF and capture GPS are consistent ({exif_device_dist:.1f}m apart)",
                    "evidence": {"distance_meters": exif_device_dist, "gps_accuracy_meters": acc_val},
                })

        # 7. Survey-to-Capture Distance & Geofence Check
        survey_capture_dist: Optional[float] = None
        if coord_ok and v_lat is not None and survey_lat is not None and survey_lng is not None:
            survey_capture_dist = haversine_meters(v_lat, v_lng, float(survey_lat), float(survey_lng))
            tol = max(POLICY.GPS_SURVEY_CAPTURE_TOLERANCE_M, (acc_val or 0.0) * 2.0)
            if survey_capture_dist > tol:
                checks.append({
                    "check_id": "GPS_SURVEY_PROXIMITY",
                    "status": "WARNING",
                    "risk_points": 20,
                    "confidence": 0.85,
                    "observed_value": survey_capture_dist,
                    "expected_value": tol,
                    "unit": "meters",
                    "reason": f"Capture GPS is {survey_capture_dist:.1f}m from assigned survey parcel location",
                    "evidence": {"distance_meters": survey_capture_dist, "survey_record_id": survey_record_id},
                })
                reasons.append(f"Capture location is {survey_capture_dist:.1f}m from assigned parcel")
            else:
                checks.append({
                    "check_id": "GPS_SURVEY_PROXIMITY",
                    "status": "PASS",
                    "risk_points": 0,
                    "confidence": 0.88,
                    "observed_value": survey_capture_dist,
                    "expected_value": tol,
                    "unit": "meters",
                    "reason": f"Capture location is within {survey_capture_dist:.1f}m of assigned parcel",
                    "evidence": {"distance_meters": survey_capture_dist},
                })

        geofence_res = check_geofence(v_lat if coord_ok else None, v_lng if coord_ok else None, survey_record_id, acc_val)
        boundary_status = geofence_res["status"]
        if boundary_status == "OUTSIDE_BOUNDARY":
            checks.append({
                "check_id": "GEOFENCE_BOUNDARY",
                "status": "WARNING",
                "risk_points": 22,
                "confidence": 0.88,
                "observed_value": geofence_res.get("distance_to_edge_m"),
                "expected_value": 0,
                "unit": "meters",
                "reason": geofence_res["reason"],
                "evidence": geofence_res,
            })
            reasons.append(geofence_res["reason"])
        elif boundary_status == "INSIDE_BOUNDARY":
            checks.append({
                "check_id": "GEOFENCE_BOUNDARY",
                "status": "PASS",
                "risk_points": 0,
                "confidence": 0.92,
                "observed_value": "INSIDE",
                "expected_value": "INSIDE",
                "unit": "status",
                "reason": geofence_res["reason"],
                "evidence": geofence_res,
            })
        else:
            checks.append({
                "check_id": "GEOFENCE_BOUNDARY",
                "status": "INFO",
                "risk_points": 0,
                "confidence": 0.5,
                "observed_value": boundary_status,
                "expected_value": "INSIDE_BOUNDARY",
                "unit": "status",
                "reason": geofence_res["reason"],
                "evidence": geofence_res,
            })

        # 8. Exact SHA-256 & Perceptual dHash Duplicate Detection
        duplicate_matches: List[Dict[str, Any]] = []
        exact_rows = conn.execute(
            """
            SELECT h.evidence_id, h.sha256, h.dhash_hex, e.survey_record_id, e.user_id,
                   e.village, e.district, e.created_at, l.capture_lat, l.capture_lng
            FROM image_hashes h
            JOIN evidence_records e ON e.evidence_id = h.evidence_id
            LEFT JOIN location_evidence l ON l.evidence_id = h.evidence_id
            WHERE h.sha256 = ?
            ORDER BY e.created_at DESC LIMIT 20
            """,
            (img_info["sha256"],),
        ).fetchall()

        seen_ids = set()
        for r in exact_rows:
            rd = row_to_dict(r)
            seen_ids.add(rd["evidence_id"])
            dist_m = None
            if coord_ok and v_lat is not None and rd.get("capture_lat") is not None and rd.get("capture_lng") is not None:
                dist_m = haversine_meters(v_lat, v_lng, rd["capture_lat"], rd["capture_lng"])
            duplicate_matches.append({
                "matched_evidence_id": rd["evidence_id"],
                "match_type": "EXACT_SHA256",
                "similarity_pct": 100.0,
                "hamming_distance_bits": 0,
                "previous_survey_id": rd.get("survey_record_id"),
                "previous_user_id": rd.get("user_id"),
                "previous_village": rd.get("village"),
                "previous_district": rd.get("district"),
                "previous_created_at": rd.get("created_at"),
                "distance_between_locations_m": dist_m,
            })

        # Perceptual similarity scan (bounded recent window for scalability)
        recent_hashes = conn.execute(
            """
            SELECT h.evidence_id, h.sha256, h.dhash_hex, e.survey_record_id, e.user_id,
                   e.village, e.district, e.created_at, l.capture_lat, l.capture_lng
            FROM image_hashes h
            JOIN evidence_records e ON e.evidence_id = h.evidence_id
            LEFT JOIN location_evidence l ON l.evidence_id = h.evidence_id
            ORDER BY e.created_at DESC LIMIT 500
            """
        ).fetchall()
        for r in recent_hashes:
            rd = row_to_dict(r)
            if rd["evidence_id"] in seen_ids:
                continue
            hd = hamming_distance_64(img_info["dhash_hex"], rd["dhash_hex"])
            if hd <= POLICY.PHASH_SIMILARITY_THRESHOLD_BITS:
                sim_pct = round(((64 - hd) / 64.0) * 100.0, 1)
                dist_m = None
                if coord_ok and v_lat is not None and rd.get("capture_lat") is not None and rd.get("capture_lng") is not None:
                    dist_m = haversine_meters(v_lat, v_lng, rd["capture_lat"], rd["capture_lng"])
                duplicate_matches.append({
                    "matched_evidence_id": rd["evidence_id"],
                    "match_type": "PERCEPTUAL_DHASH",
                    "similarity_pct": sim_pct,
                    "hamming_distance_bits": hd,
                    "previous_survey_id": rd.get("survey_record_id"),
                    "previous_user_id": rd.get("user_id"),
                    "previous_village": rd.get("village"),
                    "previous_district": rd.get("district"),
                    "previous_created_at": rd.get("created_at"),
                    "distance_between_locations_m": dist_m,
                })

        if any(m["match_type"] == "EXACT_SHA256" for m in duplicate_matches):
            checks.append({
                "check_id": "IMAGE_EXACT_DUPLICATE",
                "status": "FAIL",
                "risk_points": 35,
                "confidence": 0.99,
                "observed_value": len([m for m in duplicate_matches if m["match_type"] == "EXACT_SHA256"]),
                "expected_value": 0,
                "unit": "matches",
                "reason": "Exact SHA-256 hash matches previously submitted image(s)",
                "evidence": {"sha256": img_info["sha256"], "matches": duplicate_matches[:5]},
            })
            reasons.append("Exact duplicate image detected via SHA-256")
        elif duplicate_matches:
            checks.append({
                "check_id": "IMAGE_PERCEPTUAL_SIMILARITY",
                "status": "WARNING",
                "risk_points": 22,
                "confidence": 0.85,
                "observed_value": duplicate_matches[0]["similarity_pct"],
                "expected_value": 87.5,
                "unit": "percent",
                "reason": f"Visually similar image detected ({duplicate_matches[0]['similarity_pct']}% dHash similarity)",
                "evidence": {"dhash": img_info["dhash_hex"], "matches": duplicate_matches[:5]},
            })
            reasons.append(f"Visually similar image detected ({duplicate_matches[0]['similarity_pct']}% similarity)")
        else:
            checks.append({
                "check_id": "IMAGE_UNIQUENESS",
                "status": "PASS",
                "risk_points": 0,
                "confidence": 0.92,
                "observed_value": 0,
                "expected_value": 0,
                "unit": "matches",
                "reason": "SHA-256 and perceptual dHash match no previously submitted evidence",
                "evidence": {"sha256": img_info["sha256"], "dhash": img_info["dhash_hex"]},
            })

        # 9. Movement Speed & Coordinate Clustering Check
        movement_speed_kmh: Optional[float] = None
        movement_status = "INSUFFICIENT_HISTORY"
        if coord_ok and v_lat is not None:
            prev_sub = row_to_dict(
                conn.execute(
                    """
                    SELECT e.evidence_id, e.server_received_at, l.capture_lat, l.capture_lng
                    FROM evidence_records e
                    JOIN location_evidence l ON l.evidence_id = e.evidence_id
                    WHERE e.user_id = ? AND l.capture_lat IS NOT NULL AND l.capture_lng IS NOT NULL
                    ORDER BY e.server_received_at DESC LIMIT 1
                    """,
                    (user_id,),
                ).fetchone()
            )
            if prev_sub:
                prev_dt = _parse_iso(prev_sub["server_received_at"])
                if prev_dt:
                    elapsed_h = (server_now - prev_dt).total_seconds() / 3600.0
                    dist_m = haversine_meters(prev_sub["capture_lat"], prev_sub["capture_lng"], v_lat, v_lng)
                    if elapsed_h > 0.001:
                        movement_speed_kmh = round((dist_m / 1000.0) / elapsed_h, 2)
                        if movement_speed_kmh > POLICY.MAX_PLAUSIBLE_SPEED_KMH and dist_m > 1000.0:
                            movement_status = "IMPOSSIBLE_TRAVEL_SIGNAL"
                            checks.append({
                                "check_id": "MOVEMENT_VELOCITY",
                                "status": "WARNING",
                                "risk_points": 25,
                                "confidence": 0.82,
                                "observed_value": movement_speed_kmh,
                                "expected_value": POLICY.MAX_PLAUSIBLE_SPEED_KMH,
                                "unit": "km/h",
                                "reason": f"Implied travel speed {movement_speed_kmh} km/h over {dist_m/1000:.2f} km since previous submission",
                                "evidence": {"previous_evidence_id": prev_sub["evidence_id"], "distance_m": dist_m, "speed_kmh": movement_speed_kmh},
                            })
                            reasons.append(f"Suspicious travel speed ({movement_speed_kmh} km/h) between submissions")
                        else:
                            movement_status = "PLAUSIBLE"

            # Check tight coordinate clustering across distinct surveys
            cluster_count_row = conn.execute(
                """
                SELECT COUNT(*) as cnt FROM location_evidence l
                JOIN evidence_records e ON e.evidence_id = l.evidence_id
                WHERE l.capture_lat BETWEEN ? AND ? AND l.capture_lng BETWEEN ? AND ?
                  AND (e.survey_record_id IS NULL OR e.survey_record_id != ?)
                """,
                (v_lat - 0.00005, v_lat + 0.00005, v_lng - 0.00005, v_lng + 0.00005, survey_record_id or ""),
            ).fetchone()
            cluster_cnt = cluster_count_row["cnt"] if cluster_count_row else 0
            if cluster_cnt >= 3:
                checks.append({
                    "check_id": "LOCATION_CLUSTERING",
                    "status": "WARNING",
                    "risk_points": 15,
                    "confidence": 0.75,
                    "observed_value": cluster_cnt,
                    "expected_value": 2,
                    "unit": "surveys",
                    "reason": f"{cluster_cnt} other surveys share nearly identical coordinates (~5m radius)",
                    "evidence": {"nearby_distinct_surveys": cluster_cnt},
                })
                reasons.append(f"Multiple surveys ({cluster_cnt}) clustered at nearly identical GPS coordinates")

        # 10. Timestamp Consistency
        cap_dt = _parse_iso(capture_timestamp)
        if cap_dt:
            drift = abs((server_now - cap_dt).total_seconds())
            if drift > POLICY.TIMESTAMP_DRIFT_TOLERANCE_SEC:
                checks.append({
                    "check_id": "TIMESTAMP_CONSISTENCY",
                    "status": "WARNING",
                    "risk_points": 12,
                    "confidence": 0.78,
                    "observed_value": round(drift),
                    "expected_value": POLICY.TIMESTAMP_DRIFT_TOLERANCE_SEC,
                    "unit": "seconds",
                    "reason": f"Client capture timestamp differs from server receipt by {int(drift)}s",
                    "evidence": {"capture_timestamp": capture_timestamp, "server_received_at": server_now_iso},
                })
                reasons.append(f"Capture timestamp drift of {int(drift)}s detected")

        # 11. Device Integrity Check
        dev_res = DEVICE_INTEGRITY_PROVIDER.verify(device_attestation, challenge_id)
        checks.append({
            "check_id": "DEVICE_INTEGRITY",
            "status": "INFO" if dev_res["status"] in ("NOT_AVAILABLE", "NOT_CHECKED") else ("PASS" if dev_res["status"] == "VERIFIED" else "FAIL"),
            "risk_points": 30 if dev_res["status"] == "FAILED" else 0,
            "confidence": 0.9 if dev_res["status"] in ("VERIFIED", "FAILED") else 0.3,
            "observed_value": dev_res["status"],
            "expected_value": "VERIFIED",
            "unit": "status",
            "reason": dev_res["reason"],
            "evidence": dev_res,
        })

        # 12. Compute Separate Scores: Risk Score, Trust Score, Anomaly Score, Confidence
        risk_score = min(100, sum(c["risk_points"] for c in checks))

        # Trust Score (0-100): measures strength & consistency of available evidence
        trust_pts = 0
        if capture_mode == "LIVE_VERIFIED_CAPTURE" and challenge_res["valid"]:
            trust_pts += 30
        elif capture_mode == "HIGH_ASSURANCE_CAPTURE" and challenge_res["valid"]:
            trust_pts += 35
        elif capture_mode == "GALLERY_UPLOAD":
            trust_pts += 10

        if coord_ok and v_lat is not None:
            trust_pts += 15
            if acc_tier == "EXCELLENT":
                trust_pts += 15
            elif acc_tier == "GOOD":
                trust_pts += 10
            elif acc_tier == "LOW_CONFIDENCE":
                trust_pts += 4

        if boundary_status == "INSIDE_BOUNDARY":
            trust_pts += 15
        if not duplicate_matches:
            trust_pts += 15
        if exif_device_dist is not None and exif_device_dist <= POLICY.GPS_EXIF_DEVICE_TOLERANCE_M:
            trust_pts += 10
        if dev_res["status"] == "VERIFIED":
            trust_pts += 10

        # Penalize trust on active contradictions
        for c in checks:
            if c["status"] == "FAIL":
                trust_pts -= 25
            elif c["status"] == "WARNING":
                trust_pts -= 10
        trust_score = max(0, min(100, trust_pts))

        # Anomaly Score (0-100): unusualness across duplicate, velocity, clustering, EXIF mismatch
        anomaly_signals = [c for c in checks if c["check_id"] in ("IMAGE_EXACT_DUPLICATE", "IMAGE_PERCEPTUAL_SIMILARITY", "MOVEMENT_VELOCITY", "LOCATION_CLUSTERING", "GPS_EXIF_DEVICE_MATCH", "GEOFENCE_BOUNDARY") and c["status"] in ("WARNING", "FAIL")]
        anomaly_score = min(100, sum(c["risk_points"] for c in anomaly_signals) + (15 if len(anomaly_signals) >= 2 else 0))

        # Evidence Confidence (0.0 - 1.0): completeness of corroborating signals
        available_dims = sum([
            1 if capture_mode != "GALLERY_UPLOAD" else 0,
            1 if (coord_ok and v_lat is not None) else 0,
            1 if acc_val is not None else 0,
            1 if boundary_status in ("INSIDE_BOUNDARY", "OUTSIDE_BOUNDARY", "BOUNDARY_EDGE_UNCERTAINTY") else 0,
            1 if exif.get("exif_present") else 0,
            1 if dev_res["status"] in ("VERIFIED", "FAILED") else 0,
        ])
        evidence_confidence = round(available_dims / 6.0, 2)

        # 13. Determine Final Verification Outcome (Hard Rules Separate From Score)
        if hard_failures:
            verification_outcome = "REJECTED"
            reviewer_status = "PENDING"
        elif risk_score >= POLICY.RISK_HIGH_MIN or any(c["status"] == "FAIL" for c in checks):
            verification_outcome = "NEEDS_REVIEW"
            reviewer_status = "NEEDS_REVIEW"
        elif risk_score > POLICY.RISK_LOW_MAX:
            verification_outcome = "NEEDS_REVIEW"
            reviewer_status = "NEEDS_REVIEW"
        elif capture_mode == "GALLERY_UPLOAD" or not (coord_ok and v_lat is not None) or trust_score < POLICY.TRUST_VERIFIED_MIN:
            verification_outcome = "UNVERIFIED"
            reviewer_status = "PENDING"
        else:
            verification_outcome = "VERIFIED"
            reviewer_status = "VERIFIED"

        # 14. Build Transparent, Evidence-Based Explanation
        expl_parts = []
        if boundary_status == "INSIDE_BOUNDARY":
            expl_parts.append("Location evidence falls within the assigned parcel boundary.")
        elif boundary_status == "OUTSIDE_BOUNDARY":
            expl_parts.append("Location mismatch detected against the assigned parcel boundary.")
        else:
            expl_parts.append("Parcel boundary data was unavailable for automated geofence verification.")

        if exif_device_dist is not None:
            expl_parts.append(f"Live capture GPS and EXIF coordinates differ by {exif_device_dist:.1f} meters.")
        elif coord_ok and v_lat is not None:
            expl_parts.append("Capture-time GPS recorded; EXIF GPS metadata was absent.")
        else:
            expl_parts.append("Capture-time GPS coordinates were not available.")

        if duplicate_matches:
            expl_parts.append(f"Image hash matched {len(duplicate_matches)} prior submission(s) ({duplicate_matches[0]['match_type']}).")
        else:
            expl_parts.append("Image hash matches no previously submitted image.")

        if dev_res["status"] != "VERIFIED":
            expl_parts.append("Device attestation was unavailable, so hardware/app integrity could not be independently verified.")
        trust_explanation = " ".join(expl_parts)

        # 15. Persist Everything Transactionally
        conn.execute(
            """
            INSERT INTO evidence_records (
                evidence_id, session_id, challenge_id, survey_record_id, user_id, field_officer_id,
                capture_mode, original_storage_key, preview_storage_key, mime_type, file_size_bytes,
                image_width, image_height, district, taluk, village, crop_name, disease_status,
                capture_timestamp, server_received_at, device_integrity_status, device_integrity_provider,
                verification_outcome, reviewer_status, risk_score, trust_score, anomaly_score,
                evidence_confidence, policy_version, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                evidence_id, session_id, challenge_id, survey_record_id, user_id, field_officer_id,
                capture_mode, img_info["original_storage_key"], img_info["preview_storage_key"],
                img_info["mime_type"], img_info["file_size_bytes"], img_info["width"], img_info["height"],
                resolved_district, resolved_taluk, resolved_village, resolved_crop, resolved_disease,
                capture_timestamp, server_now_iso, dev_res["status"], dev_res["provider"],
                verification_outcome, reviewer_status, risk_score, trust_score, anomaly_score,
                evidence_confidence, POLICY.POLICY_VERSION, server_now_iso, server_now_iso,
            ),
        )

        conn.execute(
            """
            INSERT INTO image_hashes (hash_id, evidence_id, sha256, dhash_hex, dhash_int, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (f"HSH-{uuid.uuid4().hex[:10].upper()}", evidence_id, img_info["sha256"], img_info["dhash_hex"], img_info["dhash_int"], server_now_iso),
        )

        conn.execute(
            """
            INSERT INTO location_evidence (
                location_id, evidence_id, capture_lat, capture_lng, capture_accuracy_m, accuracy_tier,
                exif_lat, exif_lng, survey_lat, survey_lng, exif_device_distance_m,
                survey_capture_distance_m, boundary_status, movement_speed_kmh, movement_status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"LOC-{uuid.uuid4().hex[:10].upper()}",
                evidence_id,
                v_lat if coord_ok else None,
                v_lng if coord_ok else None,
                acc_val,
                acc_tier,
                exif_lat,
                exif_lng,
                float(survey_lat) if survey_lat is not None else None,
                float(survey_lng) if survey_lng is not None else None,
                exif_device_dist,
                survey_capture_dist,
                boundary_status,
                movement_speed_kmh,
                movement_status,
                server_now_iso,
            ),
        )

        conn.execute(
            """
            INSERT INTO validation_results (
                validation_id, evidence_id, checks_json, exif_metadata_json,
                duplicate_matches_json, reasons_json, trust_explanation, hard_failures_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"VAL-{uuid.uuid4().hex[:10].upper()}",
                evidence_id,
                json.dumps(checks),
                json.dumps(exif),
                json.dumps(duplicate_matches),
                json.dumps(reasons),
                trust_explanation,
                json.dumps(hard_failures),
                server_now_iso,
            ),
        )

        write_audit_log(
            conn,
            actor_id=user_id,
            actor_role="user",
            event_type="EVIDENCE_SUBMITTED_AND_EVALUATED",
            evidence_id=evidence_id,
            session_id=session_id,
            challenge_id=challenge_id,
            survey_record_id=survey_record_id,
            new_status=verification_outcome,
            reason="; ".join(reasons) if reasons else "Automated evaluation completed",
            details={"risk_score": risk_score, "trust_score": trust_score, "anomaly_score": anomaly_score},
        )

    return get_evidence_detail(evidence_id)  # type: ignore[return-value]


# ─── Retrieval, Dashboard, Map, Review Workflow ─────────────────────────────

def get_evidence_detail(evidence_id: str) -> Optional[Dict[str, Any]]:
    with db_session() as conn:
        ev = row_to_dict(conn.execute("SELECT * FROM evidence_records WHERE evidence_id = ?", (evidence_id,)).fetchone())
        if not ev:
            return None
        loc = row_to_dict(conn.execute("SELECT * FROM location_evidence WHERE evidence_id = ?", (evidence_id,)).fetchone())
        val = row_to_dict(conn.execute("SELECT * FROM validation_results WHERE evidence_id = ?", (evidence_id,)).fetchone())
        hsh = row_to_dict(conn.execute("SELECT sha256, dhash_hex FROM image_hashes WHERE evidence_id = ?", (evidence_id,)).fetchone())
        notes = [row_to_dict(r) for r in conn.execute("SELECT * FROM reviewer_notes WHERE evidence_id = ? ORDER BY created_at DESC", (evidence_id,)).fetchall()]
        audit = [row_to_dict(r) for r in conn.execute("SELECT * FROM audit_logs WHERE evidence_id = ? ORDER BY server_timestamp DESC", (evidence_id,)).fetchall()]

        return {
            **ev,
            "sha256": hsh["sha256"] if hsh else None,
            "dhash_hex": hsh["dhash_hex"] if hsh else None,
            "location": loc,
            "checks": safe_json_loads(val["checks_json"], []) if val else [],
            "exif_metadata": safe_json_loads(val["exif_metadata_json"], {}) if val else {},
            "duplicate_matches": safe_json_loads(val["duplicate_matches_json"], []) if val else [],
            "reasons": safe_json_loads(val["reasons_json"], []) if val else [],
            "hard_failures": safe_json_loads(val["hard_failures_json"], []) if val else [],
            "trust_explanation": val["trust_explanation"] if val else "",
            "reviewer_notes": notes,
            "audit_trail": audit,
        }


def list_evidence_records(
    district: Optional[str] = None,
    village: Optional[str] = None,
    crop: Optional[str] = None,
    capture_mode: Optional[str] = None,
    verification_outcome: Optional[str] = None,
    reviewer_status: Optional[str] = None,
    min_risk: Optional[int] = None,
    page: int = 1,
    page_size: int = 25,
) -> Dict[str, Any]:
    clauses = []
    params: List[Any] = []
    if district and district != "ALL":
        clauses.append("e.district = ?")
        params.append(district)
    if village and village != "ALL":
        clauses.append("e.village = ?")
        params.append(village)
    if crop and crop != "ALL":
        clauses.append("e.crop_name = ?")
        params.append(crop)
    if capture_mode and capture_mode != "ALL":
        clauses.append("e.capture_mode = ?")
        params.append(capture_mode)
    if verification_outcome and verification_outcome != "ALL":
        clauses.append("e.verification_outcome = ?")
        params.append(verification_outcome)
    if reviewer_status and reviewer_status != "ALL":
        clauses.append("e.reviewer_status = ?")
        params.append(reviewer_status)
    if min_risk is not None:
        clauses.append("e.risk_score >= ?")
        params.append(min_risk)

    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    offset = max(0, (page - 1) * page_size)

    with db_session() as conn:
        total = conn.execute(f"SELECT COUNT(*) as c FROM evidence_records e {where_sql}", params).fetchone()["c"]
        rows = conn.execute(
            f"""
            SELECT e.*, l.capture_lat, l.capture_lng, l.capture_accuracy_m, l.accuracy_tier,
                   l.exif_lat, l.exif_lng, l.exif_device_distance_m, l.boundary_status,
                   v.duplicate_matches_json, v.reasons_json
            FROM evidence_records e
            LEFT JOIN location_evidence l ON l.evidence_id = e.evidence_id
            LEFT JOIN validation_results v ON v.evidence_id = e.evidence_id
            {where_sql}
            ORDER BY e.created_at DESC
            LIMIT ? OFFSET ?
            """,
            [*params, page_size, offset],
        ).fetchall()

        items = []
        for r in rows:
            d = row_to_dict(r)
            dups = safe_json_loads(d.pop("duplicate_matches_json", "[]"), [])
            d["duplicate_count"] = len(dups)
            d["reasons"] = safe_json_loads(d.pop("reasons_json", "[]"), [])
            items.append(d)

        return {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": max(1, (total + page_size - 1) // page_size),
        }


def get_trust_dashboard_metrics() -> Dict[str, Any]:
    with db_session() as conn:
        rows = [
            row_to_dict(r)
            for r in conn.execute(
                """
                SELECT e.evidence_id, e.capture_mode, e.verification_outcome, e.reviewer_status,
                       e.risk_score, e.trust_score, e.district, e.user_id, e.device_integrity_status,
                       l.exif_device_distance_m, l.boundary_status, v.duplicate_matches_json, v.checks_json
                FROM evidence_records e
                LEFT JOIN location_evidence l ON l.evidence_id = e.evidence_id
                LEFT JOIN validation_results v ON v.evidence_id = e.evidence_id
                """
            ).fetchall()
        ]

        challenge_alerts = conn.execute(
            "SELECT COUNT(*) as c FROM audit_logs WHERE event_type IN ('CHALLENGE_REPLAY_DETECTED', 'CHALLENGE_EXPIRED', 'CHALLENGE_USER_MISMATCH')"
        ).fetchone()["c"]

    total = len(rows)
    outcome_counts = Counter(r["verification_outcome"] for r in rows)
    mode_counts = Counter(r["capture_mode"] for r in rows)
    district_suspicious = Counter()
    risk_buckets = {"Low (0-24)": 0, "Medium (25-54)": 0, "High (55-100)": 0}
    trust_buckets = {"Low (0-39)": 0, "Moderate (40-69)": 0, "High (70-100)": 0}
    dup_alerts = 0
    gps_mismatch_alerts = 0
    boundary_alerts = 0

    for r in rows:
        rs = r["risk_score"]
        if rs <= POLICY.RISK_LOW_MAX:
            risk_buckets["Low (0-24)"] += 1
        elif rs <= POLICY.RISK_MEDIUM_MAX:
            risk_buckets["Medium (25-54)"] += 1
        else:
            risk_buckets["High (55-100)"] += 1

        ts = r["trust_score"]
        if ts < 40:
            trust_buckets["Low (0-39)"] += 1
        elif ts < POLICY.TRUST_VERIFIED_MIN:
            trust_buckets["Moderate (40-69)"] += 1
        else:
            trust_buckets["High (70-100)"] += 1

        dups = safe_json_loads(r.get("duplicate_matches_json"), [])
        if dups:
            dup_alerts += 1
        if r.get("exif_device_distance_m") is not None and r["exif_device_distance_m"] > POLICY.GPS_EXIF_DEVICE_TOLERANCE_M:
            gps_mismatch_alerts += 1
        if r.get("boundary_status") == "OUTSIDE_BOUNDARY":
            boundary_alerts += 1
        if r["verification_outcome"] in ("NEEDS_REVIEW", "REJECTED") and r.get("district"):
            district_suspicious[r["district"]] += 1

    return {
        "kpis": {
            "total_submissions": total,
            "live_captures": mode_counts.get("LIVE_VERIFIED_CAPTURE", 0) + mode_counts.get("HIGH_ASSURANCE_CAPTURE", 0),
            "gallery_uploads": mode_counts.get("GALLERY_UPLOAD", 0),
            "verified_submissions": outcome_counts.get("VERIFIED", 0),
            "unverified_submissions": outcome_counts.get("UNVERIFIED", 0),
            "needs_review_submissions": outcome_counts.get("NEEDS_REVIEW", 0),
            "rejected_submissions": outcome_counts.get("REJECTED", 0),
            "high_risk_submissions": risk_buckets["High (55-100)"],
            "duplicate_image_alerts": dup_alerts,
            "gps_mismatch_alerts": gps_mismatch_alerts,
            "invalid_boundary_alerts": boundary_alerts,
            "challenge_alerts": challenge_alerts,
            "device_integrity_unavailable": sum(1 for r in rows if r["device_integrity_status"] in ("NOT_AVAILABLE", "NOT_CHECKED")),
            "pending_investigations": sum(1 for r in rows if r["reviewer_status"] in ("NEEDS_REVIEW", "UNDER_INVESTIGATION")),
        },
        "charts": {
            "outcome_distribution": [{"name": k, "value": v} for k, v in outcome_counts.items()],
            "risk_distribution": [{"name": k, "value": v} for k, v in risk_buckets.items()],
            "capture_mode_split": [{"name": k, "value": v} for k, v in mode_counts.items()],
            "trust_distribution": [{"name": k, "value": v} for k, v in trust_buckets.items()],
            "suspicious_by_district": [{"district": k, "count": v} for k, v in district_suspicious.most_common(10)],
        },
        "policy": get_policy_summary(),
        "generated_at": _utcnow_iso(),
    }


def get_trust_map_markers(
    district: Optional[str] = None,
    verification_outcome: Optional[str] = None,
    capture_mode: Optional[str] = None,
) -> Dict[str, Any]:
    clauses = ["l.capture_lat IS NOT NULL", "l.capture_lng IS NOT NULL"]
    params: List[Any] = []
    if district and district != "ALL":
        clauses.append("e.district = ?")
        params.append(district)
    if verification_outcome and verification_outcome != "ALL":
        clauses.append("e.verification_outcome = ?")
        params.append(verification_outcome)
    if capture_mode and capture_mode != "ALL":
        clauses.append("e.capture_mode = ?")
        params.append(capture_mode)

    where_sql = "WHERE " + " AND ".join(clauses)
    with db_session() as conn:
        rows = conn.execute(
            f"""
            SELECT e.evidence_id, e.survey_record_id, e.capture_mode, e.verification_outcome,
                   e.reviewer_status, e.risk_score, e.trust_score, e.district, e.village,
                   e.crop_name, e.device_integrity_status, e.created_at,
                   l.capture_lat, l.capture_lng, l.capture_accuracy_m, l.exif_lat, l.exif_lng,
                   l.survey_lat, l.survey_lng, l.exif_device_distance_m, l.boundary_status,
                   v.duplicate_matches_json
            FROM evidence_records e
            JOIN location_evidence l ON l.evidence_id = e.evidence_id
            LEFT JOIN validation_results v ON v.evidence_id = e.evidence_id
            {where_sql}
            ORDER BY e.created_at DESC LIMIT 1000
            """,
            params,
        ).fetchall()

    markers = []
    for r in rows:
        d = row_to_dict(r)
        dups = safe_json_loads(d.pop("duplicate_matches_json", "[]"), [])
        d["duplicate_count"] = len(dups)
        if d["reviewer_status"] == "UNDER_INVESTIGATION":
            pin_color = "#2563eb"  # Blue
        elif d["risk_score"] >= POLICY.RISK_HIGH_MIN or d["verification_outcome"] == "REJECTED":
            pin_color = "#dc2626"  # Red
        elif d["verification_outcome"] == "VERIFIED":
            pin_color = "#16a34a"  # Green
        elif d["verification_outcome"] == "NEEDS_REVIEW":
            pin_color = "#eab308"  # Yellow
        else:
            pin_color = "#64748b"  # Gray (UNVERIFIED)
        d["pin_color"] = pin_color
        markers.append(d)

    return {"markers": markers, "total": len(markers)}


REVIEWER_ACTIONS = {
    "VERIFY": ("VERIFIED", "VERIFIED"),
    "REQUEST_RETAKE": ("NEEDS_REVIEW", "RETAKE_REQUIRED"),
    "INVESTIGATE": ("NEEDS_REVIEW", "UNDER_INVESTIGATION"),
    "ESCALATE": ("NEEDS_REVIEW", "UNDER_INVESTIGATION"),
    "REJECT": ("REJECTED", "REJECTED"),
    "RESOLVE": ("VERIFIED", "RESOLVED"),
}


def apply_reviewer_action(
    evidence_id: str,
    reviewer_id: str,
    action: str,
    note: str = "",
) -> Dict[str, Any]:
    action_upper = action.strip().upper()
    if action_upper not in REVIEWER_ACTIONS:
        raise ValueError(f"Unsupported reviewer action: {action}")
    if action_upper == "REJECT" and not note.strip():
        raise ValueError("A documented reason is required when rejecting evidence")

    new_outcome, new_reviewer_status = REVIEWER_ACTIONS[action_upper]
    now_iso = _utcnow_iso()

    with db_session() as conn:
        ev = row_to_dict(conn.execute("SELECT * FROM evidence_records WHERE evidence_id = ?", (evidence_id,)).fetchone())
        if not ev:
            raise ValueError("Evidence record not found")

        prev_status = ev["reviewer_status"]
        conn.execute(
            """
            UPDATE evidence_records
            SET verification_outcome = ?, reviewer_status = ?, updated_at = ?
            WHERE evidence_id = ?
            """,
            (new_outcome, new_reviewer_status, now_iso, evidence_id),
        )
        conn.execute(
            """
            INSERT INTO reviewer_notes (note_id, evidence_id, reviewer_id, action, note, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (f"NTE-{uuid.uuid4().hex[:10].upper()}", evidence_id, reviewer_id, action_upper, note.strip(), now_iso),
        )
        write_audit_log(
            conn,
            actor_id=reviewer_id,
            actor_role="admin",
            event_type=f"REVIEWER_{action_upper}",
            evidence_id=evidence_id,
            survey_record_id=ev.get("survey_record_id"),
            previous_status=prev_status,
            new_status=new_reviewer_status,
            reason=note.strip() or f"Reviewer action: {action_upper}",
        )

    return get_evidence_detail(evidence_id)  # type: ignore[return-value]


def get_private_evidence_file_path(evidence_id: str, kind: str = "preview") -> Optional[Tuple[Path, str]]:
    with db_session() as conn:
        ev = row_to_dict(
            conn.execute(
                "SELECT original_storage_key, preview_storage_key, mime_type FROM evidence_records WHERE evidence_id = ?",
                (evidence_id,),
            ).fetchone()
        )
    if not ev:
        return None
    storage_dir = get_private_storage_dir()
    if kind == "original":
        p = storage_dir / ev["original_storage_key"]
        return (p, ev["mime_type"]) if p.exists() else None
    p = storage_dir / (ev["preview_storage_key"] or ev["original_storage_key"])
    return (p, "image/jpeg" if ev.get("preview_storage_key") else ev["mime_type"]) if p.exists() else None


def get_evidence_anomaly_signals() -> List[Dict[str, Any]]:
    """
    Export Field Evidence Trust anomaly signals for the Agricultural Anomaly Detector
    without altering crop health/disease statistics.
    """
    anomalies: List[Dict[str, Any]] = []
    with db_session() as conn:
        rows = [
            row_to_dict(r)
            for r in conn.execute(
                """
                SELECT e.evidence_id, e.survey_record_id, e.user_id, e.district, e.village,
                       e.crop_name, e.risk_score, e.trust_score, e.verification_outcome,
                       e.created_at, v.checks_json, v.duplicate_matches_json
                FROM evidence_records e
                LEFT JOIN validation_results v ON v.evidence_id = e.evidence_id
                ORDER BY e.created_at DESC LIMIT 500
                """
            ).fetchall()
        ]

    check_to_category = {
        "GPS_EXIF_DEVICE_MATCH": "GPS_MISMATCH",
        "GPS_SURVEY_PROXIMITY": "GPS_MISMATCH",
        "GEOFENCE_BOUNDARY": "OUTSIDE_VILLAGE_BOUNDARY",
        "IMAGE_EXACT_DUPLICATE": "DUPLICATE_IMAGE",
        "IMAGE_PERCEPTUAL_SIMILARITY": "REUSED_IMAGE",
        "GPS_ACCURACY": "GPS_ACCURACY_ANOMALY",
        "MOVEMENT_VELOCITY": "IMPOSSIBLE_TRAVEL",
        "TIMESTAMP_CONSISTENCY": "TIMESTAMP_ANOMALY",
        "CAPTURE_CHALLENGE": "CHALLENGE_REPLAY",
        "GPS_AVAILABILITY": "CAPTURE_EVIDENCE_MISSING",
        "LOCATION_CLUSTERING": "LOCATION_CLUSTER_ANOMALY",
    }

    for r in rows:
        checks = safe_json_loads(r.get("checks_json"), [])
        for chk in checks:
            if chk.get("status") in ("WARNING", "FAIL") and chk.get("check_id") in check_to_category:
                cat = check_to_category[chk["check_id"]]
                score = min(100, max(25, r["risk_score"]))
                priority = "Critical" if score >= 80 else ("High" if score >= 60 else ("Medium" if score >= 40 else "Low"))
                anomalies.append({
                    "id": f"EVD-ANOM-{r['evidence_id']}-{chk['check_id']}",
                    "type": cat.lower(),
                    "type_label": f"Evidence Trust: {cat.replace('_', ' ').title()}",
                    "village": r.get("village") or "Unknown",
                    "district": r.get("district") or "Unknown",
                    "taluk": "Unknown",
                    "crop": r.get("crop_name") or "Unknown",
                    "disease": "N/A (Field Evidence)",
                    "observed_value": chk.get("observed_value"),
                    "expected_value": chk.get("expected_value"),
                    "observed_count": 1,
                    "total_records": 1,
                    "score": score,
                    "priority": priority,
                    "confidence": "High" if r["risk_score"] >= 55 else "Medium",
                    "detection_method": "Field Evidence Trust Engine (cross-signal verification)",
                    "status": "New",
                    "detected_at": r.get("created_at"),
                    "explanation": chk.get("reason", ""),
                    "recommended_steps": [
                        f"Inspect Evidence ID {r['evidence_id']} in the Field Evidence Trust Workspace.",
                        "Compare EXIF GPS, capture-time GPS, and assigned parcel boundaries.",
                    ],
                    "evidence_id": r["evidence_id"],
                    "survey_record_id": r.get("survey_record_id"),
                    "domain": "field_evidence_trust",
                    "evidence": chk.get("evidence", {}),
                })
    return anomalies
