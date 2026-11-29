"""
Agricultural Anomaly Detection Service
=======================================
Modular, transparent, evidence-based anomaly detection engine.
Uses real records from crop_monitoring_service.
No hardcoded values — all thresholds derived from actual data distributions.

Anomaly types supported:
  - disease_spike         : Unusual disease-report concentration vs village/crop baseline
  - geographic_hotspot    : Village/taluk with significantly higher critical/disease rate
  - crop_health_deviation : Crop health distribution deviating from overall dataset baseline
  - survey_volume_spike   : Unusual record count concentration in a village
  - data_quality          : Missing fields, impossible values, unverified records
  - duplicate_pattern     : Identical survey_number + sub_division combos
  - verification_anomaly  : Village with unusually low verification rate
  - statistical_outlier   : Individual health_score Z-score outlier

Priority scoring (0-100) → Critical / High / Medium / Low / Info
"""

from __future__ import annotations

import math
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from app.services.crop_monitoring_service import crop_monitoring_service


# ─── Helpers ────────────────────────────────────────────────────────────────

def _ensure_init():
    crop_monitoring_service.initialize()


def _all_records() -> List[Dict[str, Any]]:
    _ensure_init()
    return crop_monitoring_service.crop_records


def _mean_std(values: List[float]) -> Tuple[float, float]:
    if not values:
        return 0.0, 0.0
    n = len(values)
    mu = sum(values) / n
    if n < 2:
        return mu, 0.0
    var = sum((v - mu) ** 2 for v in values) / (n - 1)
    return mu, math.sqrt(var)


def _median_mad(values: List[float]) -> Tuple[float, float]:
    if not values:
        return 0.0, 0.0
    s = sorted(values)
    n = len(s)
    med = s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2
    deviations = sorted(abs(v - med) for v in s)
    mad = deviations[n // 2] if n % 2 else (deviations[n // 2 - 1] + deviations[n // 2]) / 2
    return med, mad


def _z_score(value: float, mean: float, std: float) -> float:
    if std == 0:
        return 0.0
    return (value - mean) / std


def _modified_z(value: float, median: float, mad: float) -> float:
    """Modified Z-score using MAD (robust to outliers)."""
    if mad == 0:
        return 0.0
    return 0.6745 * (value - median) / mad


def _priority_from_score(score: float) -> str:
    if score >= 80:
        return "Critical"
    if score >= 60:
        return "High"
    if score >= 40:
        return "Medium"
    if score >= 20:
        return "Low"
    return "Info"


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


# ─── Individual Detection Engines ───────────────────────────────────────────

def _detect_disease_spikes(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Per-village disease-report rate compared with global baseline.
    Method: Modified Z-score on village disease rates.
    """
    anomalies = []
    village_total: Counter = Counter()
    village_disease: Counter = Counter()

    for r in records:
        v = r.get("village_name") or "Unknown"
        village_total[v] += 1
        if r.get("disease_status") in ("Disease Detected", "Pest Detected"):
            village_disease[v] += 1

    if len(village_total) < 2:
        return anomalies

    rates = {v: (village_disease[v] / village_total[v]) for v in village_total if village_total[v] > 0}
    rate_values = list(rates.values())
    median, mad = _median_mad(rate_values)
    global_rate = sum(village_disease.values()) / max(sum(village_total.values()), 1)

    for village, rate in rates.items():
        total = village_total[village]
        disease_count = village_disease[village]
        if total < 5:
            continue  # too small a sample

        mz = _modified_z(rate, median, mad)
        if mz < 2.0:
            continue  # not anomalous

        # Score: based on deviation magnitude and affected count
        deviation_pct = ((rate - global_rate) / max(global_rate, 0.001)) * 100
        score = _clamp(30 + mz * 10 + min(disease_count / 10, 20), 0, 100)

        anomalies.append({
            "id": f"DS-{uuid.uuid4().hex[:8].upper()}",
            "type": "disease_spike",
            "type_label": "Disease Spike",
            "village": village,
            "district": next((r["district"] for r in records if r.get("village_name") == village), "Unknown"),
            "taluk": next((r["taluk"] for r in records if r.get("village_name") == village), "Unknown"),
            "crop": "All Crops",
            "disease": "Multiple",
            "observed_value": round(rate * 100, 1),
            "expected_value": round(global_rate * 100, 1),
            "observed_count": disease_count,
            "total_records": total,
            "deviation_pct": round(deviation_pct, 1),
            "modified_z_score": round(mz, 2),
            "score": round(score, 1),
            "priority": _priority_from_score(score),
            "confidence": "High" if total >= 30 else ("Medium" if total >= 10 else "Low"),
            "detection_method": "Modified Z-score on village disease rates (MAD-based)",
            "status": "New",
            "detected_at": datetime.now(timezone.utc).isoformat(),
            "explanation": (
                f"Village '{village}' has a disease/pest rate of {rate*100:.1f}% "
                f"(observed: {disease_count} of {total} records), compared with the "
                f"dataset-wide rate of {global_rate*100:.1f}%. "
                f"Modified Z-score = {mz:.2f} (threshold: 2.0). "
                f"This pattern warrants field investigation but does not independently confirm an outbreak."
            ),
            "recommended_steps": [
                f"Inspect the {disease_count} affected records in {village} for data consistency.",
                "Cross-verify disease classifications with field officer reports.",
                "Compare with adjacent villages to determine if pattern is localised.",
                "Review recent survey submission dates for clustering."
            ]
        })

    return anomalies


def _detect_crop_disease_spikes(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Per-crop disease rate vs overall crop-specific baseline."""
    anomalies = []
    crop_total: Counter = Counter()
    crop_disease: Counter = Counter()

    for r in records:
        c = r.get("crop_name") or "Unknown"
        crop_total[c] += 1
        if r.get("disease_status") in ("Disease Detected", "Pest Detected"):
            crop_disease[c] += 1

    if len(crop_total) < 2:
        return anomalies

    global_rate = sum(crop_disease.values()) / max(sum(crop_total.values()), 1)
    rates = {c: crop_disease[c] / max(crop_total[c], 1) for c in crop_total}
    rate_values = list(rates.values())
    mu, std = _mean_std(rate_values)

    for crop, rate in rates.items():
        total = crop_total[crop]
        disease_count = crop_disease[crop]
        if total < 20:
            continue

        z = _z_score(rate, mu, std)
        if z < 2.0:
            continue

        deviation_pct = ((rate - global_rate) / max(global_rate, 0.001)) * 100
        score = _clamp(25 + z * 12 + min(disease_count / 20, 15), 0, 100)

        anomalies.append({
            "id": f"CD-{uuid.uuid4().hex[:8].upper()}",
            "type": "disease_spike",
            "type_label": "Crop Disease Spike",
            "village": "Dataset-wide",
            "district": "Multiple",
            "taluk": "Multiple",
            "crop": crop,
            "disease": "Disease/Pest Detected",
            "observed_value": round(rate * 100, 1),
            "expected_value": round(mu * 100, 1),
            "observed_count": disease_count,
            "total_records": total,
            "deviation_pct": round(deviation_pct, 1),
            "z_score": round(z, 2),
            "score": round(score, 1),
            "priority": _priority_from_score(score),
            "confidence": "High" if total >= 100 else "Medium",
            "detection_method": "Z-score on per-crop disease rates",
            "status": "New",
            "detected_at": datetime.now(timezone.utc).isoformat(),
            "explanation": (
                f"Crop '{crop}' shows a disease/pest rate of {rate*100:.1f}% "
                f"({disease_count} of {total} records), vs dataset mean of {mu*100:.1f}% "
                f"(Z-score = {z:.2f}). This is statistically unusual for this crop category."
            ),
            "recommended_steps": [
                f"Review all {disease_count} affected {crop} records.",
                "Verify disease classifications through field surveys.",
                "Check if data entry patterns differ for this crop type."
            ]
        })

    return anomalies


def _detect_geographic_hotspots(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Villages with unusually high critical-health rate using IQR method."""
    anomalies = []
    village_total: Counter = Counter()
    village_critical: Counter = Counter()

    for r in records:
        v = r.get("village_name") or "Unknown"
        village_total[v] += 1
        if r.get("health_status") == "Critical":
            village_critical[v] += 1

    if len(village_total) < 3:
        return anomalies

    rates = {v: village_critical[v] / max(village_total[v], 1) for v in village_total if village_total[v] >= 5}
    if len(rates) < 3:
        return anomalies

    sorted_rates = sorted(rates.values())
    n = len(sorted_rates)
    q1 = sorted_rates[n // 4]
    q3 = sorted_rates[(3 * n) // 4]
    iqr = q3 - q1
    upper_fence = q3 + 1.5 * iqr

    for village, rate in rates.items():
        if rate <= upper_fence:
            continue

        total = village_total[village]
        critical = village_critical[village]
        deviation = ((rate - q3) / max(iqr, 0.001)) * 100
        score = _clamp(35 + (rate / max(upper_fence, 0.001)) * 30 + min(critical / 5, 20), 0, 100)

        anomalies.append({
            "id": f"GH-{uuid.uuid4().hex[:8].upper()}",
            "type": "geographic_hotspot",
            "type_label": "Geographic Hotspot",
            "village": village,
            "district": next((r["district"] for r in records if r.get("village_name") == village), "Unknown"),
            "taluk": next((r["taluk"] for r in records if r.get("village_name") == village), "Unknown"),
            "crop": "All Crops",
            "disease": "Critical Health Status",
            "observed_value": round(rate * 100, 1),
            "expected_value": round(q3 * 100, 1),
            "observed_count": critical,
            "total_records": total,
            "deviation_pct": round(deviation, 1),
            "iqr_fence": round(upper_fence * 100, 1),
            "score": round(score, 1),
            "priority": _priority_from_score(score),
            "confidence": "High" if total >= 50 else "Medium",
            "detection_method": "IQR upper fence on village critical-health rates",
            "status": "New",
            "detected_at": datetime.now(timezone.utc).isoformat(),
            "explanation": (
                f"Village '{village}' has {critical} of {total} records ({rate*100:.1f}%) "
                f"classified as Critical health, exceeding the IQR upper fence of {upper_fence*100:.1f}%. "
                f"Q3 rate across villages: {q3*100:.1f}%."
            ),
            "recommended_steps": [
                f"Prioritise field officer visit to {village}.",
                f"Review {critical} critical-health records for data accuracy.",
                "Check adjacent villages for similar patterns.",
                "Verify that survey equipment calibration is consistent."
            ]
        })

    return anomalies


def _detect_crop_health_deviations(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Crop health distributions deviating from overall dataset baseline."""
    anomalies = []
    total_records = len(records)
    if total_records < 50:
        return anomalies

    # Global baseline rates
    global_healthy = sum(1 for r in records if r.get("health_status") == "Healthy")
    global_critical = sum(1 for r in records if r.get("health_status") == "Critical")
    global_healthy_rate = global_healthy / total_records
    global_critical_rate = global_critical / total_records

    crop_groups: Dict[str, List] = defaultdict(list)
    for r in records:
        c = r.get("crop_name") or "Unknown"
        crop_groups[c].append(r)

    for crop, group in crop_groups.items():
        n = len(group)
        if n < 20:
            continue

        healthy = sum(1 for r in group if r.get("health_status") == "Healthy")
        critical = sum(1 for r in group if r.get("health_status") == "Critical")
        healthy_rate = healthy / n
        critical_rate = critical / n

        # Compare critical rate vs global
        if global_critical_rate == 0:
            continue
        ratio = critical_rate / global_critical_rate
        if ratio < 2.0:
            continue

        deviation_pct = (critical_rate - global_critical_rate) / global_critical_rate * 100
        score = _clamp(20 + min(ratio * 15, 50) + min(critical / 10, 20), 0, 100)

        anomalies.append({
            "id": f"CHD-{uuid.uuid4().hex[:8].upper()}",
            "type": "crop_health_deviation",
            "type_label": "Crop Health Deviation",
            "village": "Dataset-wide",
            "district": "Multiple",
            "taluk": "Multiple",
            "crop": crop,
            "disease": "High Critical Rate",
            "observed_value": round(critical_rate * 100, 1),
            "expected_value": round(global_critical_rate * 100, 1),
            "observed_count": critical,
            "total_records": n,
            "deviation_pct": round(deviation_pct, 1),
            "ratio_to_baseline": round(ratio, 2),
            "score": round(score, 1),
            "priority": _priority_from_score(score),
            "confidence": "High" if n >= 100 else "Medium",
            "detection_method": "Critical-health rate ratio vs dataset baseline",
            "status": "New",
            "detected_at": datetime.now(timezone.utc).isoformat(),
            "explanation": (
                f"Crop '{crop}' has a critical-health rate of {critical_rate*100:.1f}% "
                f"({critical} of {n} records), which is {ratio:.1f}x the dataset baseline "
                f"of {global_critical_rate*100:.1f}%. This may indicate crop-specific stress or data quality issues."
            ),
            "recommended_steps": [
                f"Review {critical} critical-health {crop} records for consistency.",
                "Compare health score distributions between this crop and others.",
                "Check if survey methodology differs for this crop type."
            ]
        })

    return anomalies


def _detect_data_quality(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Detect missing fields, impossible values, unverified concentration."""
    anomalies = []

    missing_village = [r for r in records if not r.get("village_name") or r["village_name"] in ("Unknown", "")]
    missing_crop = [r for r in records if not r.get("crop_name") or r["crop_name"] in ("Unknown", "nan", "")]
    missing_health = [r for r in records if r.get("health_status") == "Health Data Unavailable"]
    missing_disease = [r for r in records if not r.get("disease_status")]
    unverified_required = [r for r in records if r.get("verification_status") in ("Verification Required", "Rejected")]

    total = len(records)
    if total == 0:
        return anomalies

    checks = [
        ("missing_village",  missing_village,  "Missing Village",           "Records with no village assignment"),
        ("missing_crop",     missing_crop,     "Missing Crop Name",          "Records without a crop classification"),
        ("missing_health",   missing_health,   "Missing Health Data",        "Records with unavailable health telemetry"),
        ("missing_disease",  missing_disease,  "Missing Disease Status",     "Records without disease classification"),
        ("unverified_flag",  unverified_required, "Verification Required",   "Records flagged as rejected or requiring verification"),
    ]

    for key, affected, label, desc in checks:
        count = len(affected)
        if count == 0:
            continue
        rate = count / total
        # Score based on proportion
        score = _clamp(10 + rate * 60 + min(count / 50, 20), 0, 100)
        if score < 15:
            continue

        anomalies.append({
            "id": f"DQ-{uuid.uuid4().hex[:8].upper()}",
            "type": "data_quality",
            "type_label": f"Data Quality — {label}",
            "village": "Dataset-wide",
            "district": "Multiple",
            "taluk": "Multiple",
            "crop": "All Crops",
            "disease": "N/A",
            "observed_value": count,
            "expected_value": 0,
            "observed_count": count,
            "total_records": total,
            "deviation_pct": round(rate * 100, 1),
            "score": round(score, 1),
            "priority": _priority_from_score(score),
            "confidence": "High",
            "detection_method": "Rule-based data completeness check",
            "status": "New",
            "detected_at": datetime.now(timezone.utc).isoformat(),
            "explanation": (
                f"{count} of {total} records ({rate*100:.1f}%) have {desc.lower()}. "
                f"This affects {rate*100:.1f}% of the monitored cultivations."
            ),
            "recommended_steps": [
                f"Identify and correct the {count} records with {label.lower()}.",
                "Check data entry processes at field officer level.",
                "Implement mandatory field validation in the data collection workflow."
            ],
            "affected_record_ids": [r["id"] for r in affected[:20]]
        })

    return anomalies


def _detect_duplicates(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Detect duplicate survey_number + sub_division combinations."""
    anomalies = []
    seen: Dict[str, List[str]] = defaultdict(list)

    for r in records:
        key = f"{r.get('survey_number', '')}::{r.get('sub_division', '')}"
        seen[key].append(r["id"])

    duplicates = {k: ids for k, ids in seen.items() if len(ids) > 1}
    if not duplicates:
        return anomalies

    total_dup_records = sum(len(ids) for ids in duplicates.values())
    score = _clamp(20 + min(len(duplicates) * 2, 40) + min(total_dup_records / 10, 25), 0, 100)

    anomalies.append({
        "id": f"DUP-{uuid.uuid4().hex[:8].upper()}",
        "type": "duplicate_pattern",
        "type_label": "Duplicate Survey Records",
        "village": "Dataset-wide",
        "district": "Multiple",
        "taluk": "Multiple",
        "crop": "All Crops",
        "disease": "N/A",
        "observed_value": len(duplicates),
        "expected_value": 0,
        "observed_count": total_dup_records,
        "total_records": len(records),
        "deviation_pct": round(total_dup_records / max(len(records), 1) * 100, 1),
        "score": round(score, 1),
        "priority": _priority_from_score(score),
        "confidence": "High",
        "detection_method": "Exact match on survey_number + sub_division combination",
        "status": "New",
        "detected_at": datetime.now(timezone.utc).isoformat(),
        "explanation": (
            f"{len(duplicates)} unique survey_number+sub_division combinations appear more than once, "
            f"affecting {total_dup_records} records. This may indicate duplicate data entry or system errors."
        ),
        "recommended_steps": [
            "Review duplicate record groups for intentional vs erroneous duplication.",
            "Implement unique constraint validation on survey submission.",
            "Merge or archive confirmed duplicates after field verification."
        ],
        "duplicate_groups": {k: ids for k, ids in list(duplicates.items())[:10]}
    })

    return anomalies


def _detect_verification_anomaly(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Villages with unusually low verification rates."""
    anomalies = []
    village_total: Counter = Counter()
    village_verified: Counter = Counter()

    for r in records:
        v = r.get("village_name") or "Unknown"
        village_total[v] += 1
        if r.get("verification_status") == "Verified":
            village_verified[v] += 1

    if len(village_total) < 3:
        return anomalies

    rates = {v: village_verified[v] / max(village_total[v], 1) for v in village_total if village_total[v] >= 10}
    if not rates:
        return anomalies

    global_rate = sum(village_verified.values()) / max(sum(village_total.values()), 1)
    rate_values = list(rates.values())
    median, mad = _median_mad(rate_values)

    for village, rate in rates.items():
        total = village_total[village]
        verified = village_verified[village]
        mz = _modified_z(rate, median, mad)

        # Flag villages with anomalously LOW verification (mz strongly negative)
        if mz > -2.5:
            continue

        unverified = total - verified
        score = _clamp(25 + abs(mz) * 8 + min(unverified / 20, 20), 0, 100)

        anomalies.append({
            "id": f"VA-{uuid.uuid4().hex[:8].upper()}",
            "type": "verification_anomaly",
            "type_label": "Verification Anomaly",
            "village": village,
            "district": next((r["district"] for r in records if r.get("village_name") == village), "Unknown"),
            "taluk": next((r["taluk"] for r in records if r.get("village_name") == village), "Unknown"),
            "crop": "All Crops",
            "disease": "N/A",
            "observed_value": round(rate * 100, 1),
            "expected_value": round(global_rate * 100, 1),
            "observed_count": verified,
            "total_records": total,
            "deviation_pct": round((rate - global_rate) / max(global_rate, 0.001) * 100, 1),
            "modified_z_score": round(mz, 2),
            "score": round(score, 1),
            "priority": _priority_from_score(score),
            "confidence": "High" if total >= 50 else "Medium",
            "detection_method": "Modified Z-score on village verification rates",
            "status": "New",
            "detected_at": datetime.now(timezone.utc).isoformat(),
            "explanation": (
                f"Village '{village}' has only {rate*100:.1f}% verification rate "
                f"({verified} of {total} records verified), well below the dataset average of "
                f"{global_rate*100:.1f}% (modified Z = {mz:.2f})."
            ),
            "recommended_steps": [
                f"Prioritise verification of the {total - verified} unverified records in {village}.",
                "Check if field officers are following verification protocols.",
                "Review rejected records for recurring patterns."
            ]
        })

    return anomalies


def _detect_statistical_outliers(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Individual health_score outliers using modified Z-score per crop."""
    anomalies = []
    crop_scores: Dict[str, List[Tuple[float, str]]] = defaultdict(list)

    for r in records:
        score = r.get("health_score")
        if score is None:
            continue
        c = r.get("crop_name") or "Unknown"
        crop_scores[c].append((float(score), r["id"]))

    for crop, entries in crop_scores.items():
        if len(entries) < 10:
            continue

        values = [e[0] for e in entries]
        median, mad = _median_mad(values)

        outliers = []
        for val, rec_id in entries:
            mz = _modified_z(val, median, mad)
            if abs(mz) >= 3.5:  # strong outlier threshold
                outliers.append({"id": rec_id, "score": val, "mz": round(mz, 2)})

        if not outliers:
            continue

        score = _clamp(15 + min(len(outliers) * 3, 30) + max(abs(o["mz"]) for o in outliers) * 5, 0, 100)

        anomalies.append({
            "id": f"SO-{uuid.uuid4().hex[:8].upper()}",
            "type": "statistical_outlier",
            "type_label": "Statistical Outlier — Health Score",
            "village": "Dataset-wide",
            "district": "Multiple",
            "taluk": "Multiple",
            "crop": crop,
            "disease": "Outlier Health Scores",
            "observed_value": len(outliers),
            "expected_value": 0,
            "observed_count": len(outliers),
            "total_records": len(entries),
            "deviation_pct": round(len(outliers) / len(entries) * 100, 1),
            "median_score": round(median, 1),
            "mad": round(mad, 1),
            "score": round(score, 1),
            "priority": _priority_from_score(score),
            "confidence": "Medium",
            "detection_method": "Modified Z-score per crop health_score (threshold ≥3.5)",
            "status": "New",
            "detected_at": datetime.now(timezone.utc).isoformat(),
            "explanation": (
                f"{len(outliers)} health_score records for '{crop}' are statistical outliers "
                f"(modified |Z| ≥ 3.5). Crop median score: {median:.1f}, MAD: {mad:.1f}."
            ),
            "recommended_steps": [
                "Verify data entry accuracy for the flagged records.",
                "Check if sensor calibration or recording methodology differs.",
                "Confirm outlier scores through field re-inspection."
            ],
            "outlier_records": outliers[:10]
        })

    return anomalies


# ─── Main Orchestrator ───────────────────────────────────────────────────────

# In-memory status store (persists for server lifetime)
_anomaly_status_store: Dict[str, Dict[str, Any]] = {}


def run_full_anomaly_detection(
    district: Optional[str] = None,
    taluk: Optional[str] = None,
    village: Optional[str] = None,
    crop: Optional[str] = None,
    priority: Optional[str] = None,
    anomaly_type: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    Run all detection engines and merge results.
    Applies optional filters, merges in-memory status overrides.
    """
    records = crop_monitoring_service.filter_records(
        district=district,
        taluk=taluk,
        village=village,
        crop=crop,
    )

    all_anomalies: List[Dict[str, Any]] = []
    all_anomalies.extend(_detect_disease_spikes(records))
    all_anomalies.extend(_detect_crop_disease_spikes(records))
    all_anomalies.extend(_detect_geographic_hotspots(records))
    all_anomalies.extend(_detect_crop_health_deviations(records))
    all_anomalies.extend(_detect_data_quality(records))
    all_anomalies.extend(_detect_duplicates(records))
    all_anomalies.extend(_detect_verification_anomaly(records))
    all_anomalies.extend(_detect_statistical_outliers(records))

    # Integrate Field Evidence Trust signals (kept separate from crop disease stats)
    try:
        from app.services.field_evidence_trust_service import get_evidence_anomaly_signals
        ev_anomalies = get_evidence_anomaly_signals()
        for ea in ev_anomalies:
            if district and district != "ALL" and ea.get("district") != district:
                continue
            if village and village != "ALL" and ea.get("village") != village:
                continue
            if crop and crop != "ALL" and ea.get("crop") != crop:
                continue
            all_anomalies.append(ea)
    except Exception:
        pass

    # Apply in-memory status overrides
    for a in all_anomalies:
        override = _anomaly_status_store.get(a["id"])
        if override:
            a.update(override)

    # Filter by priority
    if priority and priority.lower() not in ("all", ""):
        all_anomalies = [a for a in all_anomalies if a["priority"].lower() == priority.lower()]

    # Filter by type
    if anomaly_type and anomaly_type.lower() not in ("all", ""):
        all_anomalies = [a for a in all_anomalies if a["type"] == anomaly_type.lower()]

    # Sort by score descending
    all_anomalies.sort(key=lambda a: -a.get("score", 0))

    return all_anomalies


def get_anomaly_summary(
    district: Optional[str] = None,
    taluk: Optional[str] = None,
    village: Optional[str] = None,
    crop: Optional[str] = None,
) -> Dict[str, Any]:
    """Aggregated summary counts for dashboard KPI cards."""
    anomalies = run_full_anomaly_detection(district=district, taluk=taluk, village=village, crop=crop)

    priority_counts: Counter = Counter(a["priority"] for a in anomalies)
    type_counts: Counter = Counter(a["type"] for a in anomalies)
    status_counts: Counter = Counter(a.get("status", "New") for a in anomalies)

    return {
        "total": len(anomalies),
        "critical": priority_counts.get("Critical", 0),
        "high": priority_counts.get("High", 0),
        "medium": priority_counts.get("Medium", 0),
        "low": priority_counts.get("Low", 0),
        "info": priority_counts.get("Info", 0),
        "new": status_counts.get("New", 0),
        "under_investigation": status_counts.get("Under Investigation", 0),
        "confirmed": status_counts.get("Confirmed", 0),
        "resolved": status_counts.get("Resolved", 0),
        "false_positive": status_counts.get("False Positive", 0),
        "data_quality_issues": type_counts.get("data_quality", 0),
        "by_type": dict(type_counts),
        "by_priority": dict(priority_counts),
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def update_anomaly_status(anomaly_id: str, new_status: str, notes: str = "") -> Dict[str, Any]:
    """
    Update investigation status for an anomaly (in-memory, non-destructive).
    Valid statuses: New, Under Investigation, Confirmed, False Positive, Resolved
    """
    valid_statuses = {"New", "Under Investigation", "Confirmed", "False Positive", "Resolved"}
    if new_status not in valid_statuses:
        raise ValueError(f"Invalid status '{new_status}'. Must be one of {valid_statuses}")

    _anomaly_status_store[anomaly_id] = {
        "status": new_status,
        "investigation_notes": notes,
        "status_updated_at": datetime.now(timezone.utc).isoformat(),
    }
    return {"anomaly_id": anomaly_id, "status": new_status, "notes": notes}
