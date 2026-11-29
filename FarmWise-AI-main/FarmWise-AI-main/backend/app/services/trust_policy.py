"""
Field Evidence Trust Engine — Centralized Policy & Configuration
=================================================================
All thresholds, weights, retention limits, and tolerances are centralized here
and overridable via environment variables. No scattered magic numbers.
"""

import os
from dataclasses import dataclass
from typing import Dict


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


@dataclass(frozen=True)
class TrustPolicyConfig:
    POLICY_VERSION: str = os.getenv("TRUST_POLICY_VERSION", "2026.11.v1")

    # Challenge & Session Lifecycle
    CHALLENGE_TTL_SECONDS: int = _env_int("TRUST_CHALLENGE_TTL_SECONDS", 300)  # 5 minutes
    SESSION_TTL_SECONDS: int = _env_int("TRUST_SESSION_TTL_SECONDS", 900)      # 15 minutes

    # Upload & Image Validation
    MAX_UPLOAD_BYTES: int = _env_int("TRUST_MAX_UPLOAD_BYTES", 10 * 1024 * 1024)  # 10 MB
    MIN_IMAGE_WIDTH: int = _env_int("TRUST_MIN_IMAGE_WIDTH", 64)
    MIN_IMAGE_HEIGHT: int = _env_int("TRUST_MIN_IMAGE_HEIGHT", 64)
    MAX_IMAGE_WIDTH: int = _env_int("TRUST_MAX_IMAGE_WIDTH", 12000)
    MAX_IMAGE_HEIGHT: int = _env_int("TRUST_MAX_IMAGE_HEIGHT", 12000)

    # Perceptual Hashing (64-bit dHash Hamming distance)
    PHASH_SIMILARITY_THRESHOLD_BITS: int = _env_int("TRUST_PHASH_THRESHOLD_BITS", 8)  # <= 8/64 bits = >= 87.5% similar

    # GPS Accuracy Policy Tiers (meters)
    GPS_ACCURACY_EXCELLENT_M: float = _env_float("TRUST_GPS_ACC_EXCELLENT_M", 10.0)
    GPS_ACCURACY_GOOD_M: float = _env_float("TRUST_GPS_ACC_GOOD_M", 30.0)
    GPS_ACCURACY_LOW_M: float = _env_float("TRUST_GPS_ACC_LOW_M", 100.0)

    # GPS Mismatch & Movement Thresholds
    GPS_EXIF_DEVICE_TOLERANCE_M: float = _env_float("TRUST_GPS_EXIF_TOLERANCE_M", 150.0)
    GPS_SURVEY_CAPTURE_TOLERANCE_M: float = _env_float("TRUST_GPS_SURVEY_TOLERANCE_M", 500.0)
    GPS_VILLAGE_CENTROID_TOLERANCE_M: float = _env_float("TRUST_GPS_VILLAGE_TOLERANCE_M", 5000.0)
    GPS_CLUSTER_RADIUS_M: float = _env_float("TRUST_GPS_CLUSTER_RADIUS_M", 5.0)
    MAX_PLAUSIBLE_SPEED_KMH: float = _env_float("TRUST_MAX_SPEED_KMH", 120.0)

    # Timestamp Tolerance (seconds)
    TIMESTAMP_DRIFT_TOLERANCE_SEC: int = _env_int("TRUST_TS_DRIFT_SEC", 900)  # 15 min

    # Risk Score Thresholds (0-100)
    RISK_LOW_MAX: int = _env_int("TRUST_RISK_LOW_MAX", 24)
    RISK_MEDIUM_MAX: int = _env_int("TRUST_RISK_MEDIUM_MAX", 54)
    RISK_HIGH_MIN: int = _env_int("TRUST_RISK_HIGH_MIN", 55)

    # Trust Score Minimum for Auto-Verification
    TRUST_VERIFIED_MIN: int = _env_int("TRUST_VERIFIED_MIN", 70)

    # Rate Limiting (per user per minute)
    RATE_LIMIT_CHALLENGES_PER_MIN: int = _env_int("TRUST_RATE_LIMIT_CHALLENGES", 20)
    RATE_LIMIT_SUBMISSIONS_PER_MIN: int = _env_int("TRUST_RATE_LIMIT_SUBMISSIONS", 15)


POLICY = TrustPolicyConfig()


def classify_gps_accuracy(accuracy_m: float | None) -> str:
    """Categorize GPS accuracy radius into policy tiers."""
    if accuracy_m is None:
        return "UNKNOWN"
    if accuracy_m <= POLICY.GPS_ACCURACY_EXCELLENT_M:
        return "EXCELLENT"
    if accuracy_m <= POLICY.GPS_ACCURACY_GOOD_M:
        return "GOOD"
    if accuracy_m <= POLICY.GPS_ACCURACY_LOW_M:
        return "LOW_CONFIDENCE"
    return "POOR"


def get_policy_summary() -> Dict[str, object]:
    """Return human-readable policy configuration for transparency."""
    return {
        "policy_version": POLICY.POLICY_VERSION,
        "challenge_ttl_seconds": POLICY.CHALLENGE_TTL_SECONDS,
        "session_ttl_seconds": POLICY.SESSION_TTL_SECONDS,
        "max_upload_bytes": POLICY.MAX_UPLOAD_BYTES,
        "phash_similarity_threshold_bits": POLICY.PHASH_SIMILARITY_THRESHOLD_BITS,
        "gps_accuracy_tiers_m": {
            "excellent": POLICY.GPS_ACCURACY_EXCELLENT_M,
            "good": POLICY.GPS_ACCURACY_GOOD_M,
            "low_confidence": POLICY.GPS_ACCURACY_LOW_M,
        },
        "gps_exif_device_tolerance_m": POLICY.GPS_EXIF_DEVICE_TOLERANCE_M,
        "gps_survey_capture_tolerance_m": POLICY.GPS_SURVEY_CAPTURE_TOLERANCE_M,
        "max_plausible_speed_kmh": POLICY.MAX_PLAUSIBLE_SPEED_KMH,
        "risk_thresholds": {
            "low_max": POLICY.RISK_LOW_MAX,
            "medium_max": POLICY.RISK_MEDIUM_MAX,
            "high_min": POLICY.RISK_HIGH_MIN,
        },
        "trust_verified_min": POLICY.TRUST_VERIFIED_MIN,
    }
