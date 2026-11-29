"""
Admin Analytics Service — real data from crop_monitoring_service.
No static/hardcoded values. All figures from actual dataset.
"""
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from collections import defaultdict, Counter

from app.services.crop_monitoring_service import crop_monitoring_service


def _ensure_init():
    crop_monitoring_service.initialize()


def _get_records() -> List[Dict[str, Any]]:
    _ensure_init()
    return crop_monitoring_service.filter_records()


def get_farm_statistics() -> Dict[str, Any]:
    records = _get_records()
    total = len(records)
    verified = sum(1 for r in records if r.get("verification_status") == "Verified")
    not_verified = sum(1 for r in records if r.get("verification_status") == "Not Verified")
    rejected = sum(1 for r in records if r.get("verification_status") == "Rejected")
    return {
        "total_farms": total,
        "verified_farms": verified,
        "unverified_farms": not_verified,
        "rejected_farms": rejected,
        "pending_review": not_verified,
    }


def get_crop_distribution() -> List[Dict[str, Any]]:
    counter: Counter = Counter()
    for r in _get_records():
        crop = r.get("crop_name") or "Unknown"
        counter[crop] += 1
    return [{"crop": c, "count": n} for c, n in counter.most_common()]


def get_health_distribution() -> Dict[str, int]:
    dist: Dict[str, int] = defaultdict(int)
    for r in _get_records():
        h = r.get("health_status") or "Unknown"
        dist[h] += 1
    return dict(dist)


def get_verification_distribution() -> Dict[str, int]:
    dist: Dict[str, int] = defaultdict(int)
    for r in _get_records():
        v = r.get("verification_status") or "Unknown"
        dist[v] += 1
    return dict(dist)


def get_priority_distribution() -> Dict[str, int]:
    dist: Dict[str, int] = defaultdict(int)
    for r in _get_records():
        p = r.get("priority") or "LOW"
        dist[p] += 1
    return dict(dist)


def get_geographic_distribution(group_by: str = "village") -> List[Dict[str, Any]]:
    """group_by: 'village' | 'district' | 'taluk'"""
    field_map = {"village": "village_name", "district": "district_name", "taluk": "taluk_name"}
    field = field_map.get(group_by, "village_name")
    counter: Counter = Counter()
    critical_counter: Counter = Counter()
    for r in _get_records():
        key = r.get(field) or "Unknown"
        counter[key] += 1
        if r.get("health_status") == "Critical":
            critical_counter[key] += 1
    return [
        {"name": k, "total": counter[k], "critical": critical_counter.get(k, 0)}
        for k in sorted(counter, key=lambda x: -counter[x])[:30]
    ]


def get_disease_distribution() -> List[Dict[str, Any]]:
    counter: Counter = Counter()
    for r in _get_records():
        d = r.get("disease_status")
        if d and d.lower() != "healthy":
            counter[d] += 1
    return [{"disease": d, "count": n} for d, n in counter.most_common(10)]


def get_top_critical_villages(limit: int = 5) -> List[Dict[str, Any]]:
    village_stats: Dict[str, Dict[str, int]] = defaultdict(lambda: {"total": 0, "critical": 0, "unhealthy": 0})
    for r in _get_records():
        v = r.get("village_name") or "Unknown"
        village_stats[v]["total"] += 1
        if r.get("health_status") == "Critical":
            village_stats[v]["critical"] += 1
        elif r.get("health_status") in ("Moderate", "Critical"):
            village_stats[v]["unhealthy"] += 1
    ranked = sorted(village_stats.items(), key=lambda x: -x[1]["critical"])
    return [{"village": v, **s} for v, s in ranked[:limit]]


def get_crop_health_matrix() -> List[Dict[str, Any]]:
    """Per-crop breakdown of health statuses."""
    matrix: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for r in _get_records():
        crop = r.get("crop_name") or "Unknown"
        health = r.get("health_status") or "Unknown"
        matrix[crop][health] += 1
    result = []
    for crop, health_map in sorted(matrix.items(), key=lambda x: -sum(x[1].values())):
        result.append({
            "crop": crop,
            "total": sum(health_map.values()),
            **health_map
        })
    return result


def get_full_analytics_summary(filters: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Master analytics endpoint — driven by real records."""
    _ensure_init()
    farms = get_farm_statistics()
    crops = get_crop_distribution()
    health = get_health_distribution()
    verification = get_verification_distribution()
    priority = get_priority_distribution()
    geo_village = get_geographic_distribution("village")
    geo_district = get_geographic_distribution("district")
    diseases = get_disease_distribution()
    critical_villages = get_top_critical_villages(10)
    crop_health = get_crop_health_matrix()

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "farm_statistics": farms,
        "crop_distribution": crops,
        "health_distribution": health,
        "verification_distribution": verification,
        "priority_distribution": priority,
        "geographic_distribution": {
            "by_village": geo_village,
            "by_district": geo_district,
        },
        "disease_distribution": diseases,
        "top_critical_villages": critical_villages,
        "crop_health_matrix": crop_health,
    }
