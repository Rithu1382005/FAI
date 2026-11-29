"""
Admin Anti-Fraud & Verification Service
GPS validation, image duplicate detection, risk scoring, verification sessions.
Admin-only. Never auto-bans. All signals are advisory, not conclusive proof.
"""
import hashlib
import hmac
import json
import math
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

try:
    from PIL import Image
    import io
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

# ---------------------------------------------------------------------------
# In-memory session store (replace with Redis/DB in production)
# ---------------------------------------------------------------------------
_SESSIONS: Dict[str, Dict[str, Any]] = {}
_IMAGE_HASHES: Dict[str, List[str]] = {}  # sha256 -> list of farm_ids
_PHASH_STORE: List[Tuple[str, str, int]] = []  # (farm_id, hex_phash, int_phash)

REGISTERED_FARMS: Dict[str, Dict[str, Any]] = {}  # farm_id -> {lat, lng, crop}

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
GPS_MAX_DISTANCE_METERS = 500
GPS_MAX_AGE_SECONDS = 300
GPS_MIN_ACCURACY = 100  # metres; above this is flagged
PHASH_HAMMING_THRESHOLD = 10  # bits

# Risk thresholds
RISK_LOW = 25
RISK_MEDIUM = 50
RISK_HIGH = 75

# ---------------------------------------------------------------------------
# Haversine distance
# ---------------------------------------------------------------------------
def _haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    R = 6_371_000
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))

# ---------------------------------------------------------------------------
# pHash (8x8 DCT-based)
# ---------------------------------------------------------------------------
def _compute_phash(image_bytes: bytes) -> Optional[int]:
    if not HAS_PIL:
        return None
    try:
        img = Image.open(io.BytesIO(image_bytes)).convert("L").resize((32, 32))
        pixels = list(img.getdata())
        mean = sum(pixels) / len(pixels)
        bits = "".join("1" if p >= mean else "0" for p in pixels[:64])
        return int(bits, 2)
    except Exception:
        return None

def _hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")

def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

# ---------------------------------------------------------------------------
# Verification Session
# ---------------------------------------------------------------------------
def create_verification_session(farm_id: str, user_id: str) -> Dict[str, Any]:
    nonce = secrets.token_hex(32)
    session_id = secrets.token_hex(16)
    expires_at = (datetime.now(timezone.utc) + timedelta(minutes=15)).isoformat()
    session = {
        "session_id": session_id,
        "farm_id": farm_id,
        "user_id": user_id,
        "nonce": nonce,
        "expires_at": expires_at,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "used": False,
        "gps_evidence": None,
        "image_evidence": None,
        "risk_result": None,
    }
    _SESSIONS[session_id] = session
    return {"session_id": session_id, "nonce": nonce, "expires_at": expires_at}

def _get_session(session_id: str) -> Optional[Dict[str, Any]]:
    s = _SESSIONS.get(session_id)
    if not s:
        return None
    if datetime.fromisoformat(s["expires_at"]) < datetime.now(timezone.utc):
        return None
    if s["used"]:
        return None
    return s

# ---------------------------------------------------------------------------
# GPS Validation
# ---------------------------------------------------------------------------
def validate_gps(
    session_id: str,
    lat: float,
    lng: float,
    accuracy: float,
    client_timestamp: float,
    farm_id: str,
) -> Dict[str, Any]:
    signals: List[Dict[str, Any]] = []
    score = 0

    s = _get_session(session_id)
    if not s:
        return {"valid": False, "error": "Session invalid, expired, or already used.", "signals": [], "risk_score": 100}
    if s["farm_id"] != farm_id:
        return {"valid": False, "error": "Session farm_id mismatch.", "signals": [], "risk_score": 100}

    # Accuracy check
    if accuracy > GPS_MIN_ACCURACY:
        score += 20
        signals.append({"id": "GPS_POOR_ACCURACY", "severity": "medium", "weight": 20,
                         "evidence": f"GPS accuracy: {accuracy:.0f}m (threshold: {GPS_MIN_ACCURACY}m)",
                         "explanation": "Poor GPS accuracy increases uncertainty."})

    # Stale timestamp check
    age = abs(time.time() - client_timestamp)
    if age > GPS_MAX_AGE_SECONDS:
        score += 25
        signals.append({"id": "GPS_STALE", "severity": "high", "weight": 25,
                         "evidence": f"Location age: {age:.0f}s (max: {GPS_MAX_AGE_SECONDS}s)",
                         "explanation": "Stale GPS reading may not reflect current position."})

    # Coordinate range check
    if not (-90 <= lat <= 90) or not (-180 <= lng <= 180):
        return {"valid": False, "error": "Invalid coordinates.", "signals": [], "risk_score": 100}

    # Distance from registered farm
    reg = REGISTERED_FARMS.get(farm_id)
    dist_m = None
    if reg:
        dist_m = _haversine_m(lat, lng, reg["lat"], reg["lng"])
        if dist_m > GPS_MAX_DISTANCE_METERS:
            penalty = min(40, int(dist_m / GPS_MAX_DISTANCE_METERS * 20))
            score += penalty
            signals.append({
                "id": "GPS_LOCATION_MISMATCH",
                "severity": "high" if dist_m > 1000 else "medium",
                "weight": penalty,
                "evidence": f"Distance from registered farm: {dist_m:.0f}m",
                "explanation": "Captured location differs significantly from registered farm location.",
            })

    # Coordinate reuse check (same exact lat/lng used by >1 farm)
    coord_key = f"{lat:.5f},{lng:.5f}"
    if _SESSIONS:
        reuses = sum(
            1 for sid, sess in _SESSIONS.items()
            if sess.get("gps_evidence") and
            sess["gps_evidence"].get("coord_key") == coord_key and
            sess["farm_id"] != farm_id
        )
        if reuses > 0:
            score += 30
            signals.append({"id": "GPS_COORDINATE_REUSE", "severity": "high", "weight": 30,
                             "evidence": f"Same coordinates used in {reuses} other farm(s).",
                             "explanation": "Coordinate reuse may indicate copy-paste GPS submission."})

    gps_evidence = {
        "lat": lat, "lng": lng, "accuracy": accuracy,
        "client_timestamp": client_timestamp,
        "server_timestamp": time.time(),
        "distance_from_farm_m": dist_m,
        "coord_key": coord_key,
    }
    s["gps_evidence"] = gps_evidence

    return {
        "valid": True,
        "signals": signals,
        "risk_score": min(100, score),
        "distance_m": dist_m,
        "accuracy_m": accuracy,
    }

# ---------------------------------------------------------------------------
# Image Verification
# ---------------------------------------------------------------------------
def verify_image(
    session_id: str,
    image_bytes: bytes,
    farm_id: str,
    declared_crop: Optional[str] = None,
) -> Dict[str, Any]:
    signals: List[Dict[str, Any]] = []
    score = 0

    s = _get_session(session_id)
    if not s:
        return {"valid": False, "error": "Session invalid or expired.", "signals": [], "risk_score": 100}

    sha = _sha256(image_bytes)

    # Exact duplicate
    if sha in _IMAGE_HASHES:
        existing_farms = _IMAGE_HASHES[sha]
        if farm_id not in existing_farms:
            score += 50
            signals.append({
                "id": "IMAGE_EXACT_DUPLICATE",
                "severity": "critical",
                "weight": 50,
                "evidence": f"SHA-256 matches farms: {existing_farms}",
                "explanation": "Identical image was previously submitted by another farm.",
            })
        _IMAGE_HASHES[sha].append(farm_id)
    else:
        _IMAGE_HASHES[sha] = [farm_id]

    # Perceptual duplicate
    phash_int = _compute_phash(image_bytes)
    if phash_int is not None:
        for other_farm, _, other_hash in _PHASH_STORE:
            if other_farm == farm_id:
                continue
            hamming = _hamming(phash_int, other_hash)
            if hamming <= PHASH_HAMMING_THRESHOLD:
                score += 35
                signals.append({
                    "id": "IMAGE_PERCEPTUAL_DUPLICATE",
                    "severity": "high",
                    "weight": 35,
                    "evidence": f"Hamming distance {hamming} from farm {other_farm} (threshold: {PHASH_HAMMING_THRESHOLD})",
                    "explanation": "Image appears visually similar to another farm's submission.",
                })
                break
        _PHASH_STORE.append((farm_id, format(phash_int, 'x'), phash_int))

    # File size sanity (screenshots often <30KB)
    if len(image_bytes) < 30_000:
        score += 10
        signals.append({
            "id": "IMAGE_LOW_FILE_SIZE",
            "severity": "low",
            "weight": 10,
            "evidence": f"File size: {len(image_bytes)} bytes",
            "explanation": "Very small image may be a screenshot or compressed web image.",
        })

    image_evidence = {
        "sha256": sha,
        "phash": format(phash_int, 'x') if phash_int is not None else None,
        "size_bytes": len(image_bytes),
        "server_timestamp": time.time(),
    }
    s["image_evidence"] = image_evidence

    return {
        "valid": True,
        "sha256": sha,
        "signals": signals,
        "risk_score": min(100, score),
    }

# ---------------------------------------------------------------------------
# Combined Risk Score
# ---------------------------------------------------------------------------
def compute_combined_risk(
    gps_result: Optional[Dict[str, Any]],
    image_result: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    all_signals: List[Dict[str, Any]] = []
    total_score = 0

    if gps_result:
        all_signals.extend(gps_result.get("signals", []))
        total_score += gps_result.get("risk_score", 0) * 0.5

    if image_result:
        all_signals.extend(image_result.get("signals", []))
        total_score += image_result.get("risk_score", 0) * 0.5

    total_score = int(min(100, total_score))

    if total_score < RISK_LOW:
        risk_level, action = "Low", "proceed"
    elif total_score < RISK_MEDIUM:
        risk_level, action = "Medium", "request_additional_evidence"
    elif total_score < RISK_HIGH:
        risk_level, action = "High", "admin_review"
    else:
        risk_level, action = "Critical", "hold_for_investigation"

    return {
        "risk_score": total_score,
        "risk_level": risk_level,
        "recommended_action": action,
        "signals": all_signals,
        "signal_count": len(all_signals),
    }

# ---------------------------------------------------------------------------
# Admin Analytics helpers (over in-memory sessions)
# ---------------------------------------------------------------------------
def get_fraud_analytics() -> Dict[str, Any]:
    total = len(_SESSIONS)
    if total == 0:
        return {
            "total_sessions": 0,
            "gps_mismatch_count": 0,
            "duplicate_image_count": 0,
            "high_risk_count": 0,
            "critical_risk_count": 0,
            "risk_distribution": {"Low": 0, "Medium": 0, "High": 0, "Critical": 0},
        }

    gps_mismatch = sum(
        1 for s in _SESSIONS.values()
        if s.get("gps_evidence") and
        (s["gps_evidence"].get("distance_from_farm_m") or 0) > GPS_MAX_DISTANCE_METERS
    )
    dup_img = sum(
        1 for s in _SESSIONS.values()
        if s.get("image_evidence") and s["image_evidence"].get("sha256") in _IMAGE_HASHES and
        len(_IMAGE_HASHES.get(s["image_evidence"]["sha256"], [])) > 1
    )
    dist: Dict[str, int] = {"Low": 0, "Medium": 0, "High": 0, "Critical": 0}
    for s in _SESSIONS.values():
        r = s.get("risk_result")
        if r:
            dist[r.get("risk_level", "Low")] = dist.get(r.get("risk_level", "Low"), 0) + 1

    return {
        "total_sessions": total,
        "gps_mismatch_count": gps_mismatch,
        "duplicate_image_count": dup_img,
        "high_risk_count": dist["High"],
        "critical_risk_count": dist["Critical"],
        "risk_distribution": dist,
    }
