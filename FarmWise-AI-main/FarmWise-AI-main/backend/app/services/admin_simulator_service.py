"""
Agricultural Impact Simulator Service
======================================
Deterministic, read-only simulation engine.
Uses real baseline data from crop_monitoring_service.
NEVER modifies real records. All outputs are hypothetical only.

Calculations:
  S = round(B * (1 + P/100))   — simulated count
  D = S - B                     — absolute difference
  C = (D / B) * 100             — percentage change (safe division)
"""

from __future__ import annotations

import math
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.services.crop_monitoring_service import crop_monitoring_service


# ─── Helpers ────────────────────────────────────────────────────────────────

def _ensure_init():
    crop_monitoring_service.initialize()


def _safe_pct(numerator: float, denominator: float) -> float:
    if denominator == 0:
        return 0.0
    return round((numerator / denominator) * 100, 2)


def _safe_pct_change(simulated: float, baseline: float) -> float:
    if baseline == 0:
        return 0.0
    return round(((simulated - baseline) / baseline) * 100, 2)


def _clamp_pct(val: float) -> float:
    return max(0.0, min(100.0, val))


def _simulate_count(baseline: int, change_pct: float) -> int:
    if baseline == 0:
        return 0
    raw = baseline * (1 + change_pct / 100)
    return max(0, round(raw))


# ─── Baseline Computation ────────────────────────────────────────────────────

def get_baseline(
    district: Optional[str] = None,
    taluk: Optional[str] = None,
    village: Optional[str] = None,
    crop: Optional[str] = None,
    disease: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Compute read-only baseline metrics from actual records.
    Filters applied: district, taluk, village, crop, disease status.
    Returns aggregated metrics — never returns individual PII records.
    """
    _ensure_init()

    records = crop_monitoring_service.filter_records(
        district=district if district not in (None, "ALL", "") else None,
        taluk=taluk if taluk not in (None, "ALL", "") else None,
        village=village if village not in (None, "ALL", "") else None,
        crop=crop if crop not in (None, "ALL", "") else None,
        disease=disease if disease not in (None, "ALL", "", "All") else None,
    )

    total = len(records)
    if total == 0:
        return {
            "total_records": 0,
            "healthy_records": 0,
            "moderate_records": 0,
            "critical_records": 0,
            "health_data_unavailable": 0,
            "disease_detected": 0,
            "pest_detected": 0,
            "no_disease": 0,
            "diagnosis_pending": 0,
            "verified_records": 0,
            "not_verified": 0,
            "rejected": 0,
            "verification_required": 0,
            "healthy_pct": 0.0,
            "critical_pct": 0.0,
            "disease_pct": 0.0,
            "verified_pct": 0.0,
            "avg_health_score": 0.0,
            "affected_villages": 0,
            "crop_distribution": {},
            "district_distribution": {},
            "scope": {"district": district, "taluk": taluk, "village": village, "crop": crop, "disease": disease},
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "is_empty": True,
        }

    healthy = sum(1 for r in records if r.get("health_status") == "Healthy")
    moderate = sum(1 for r in records if r.get("health_status") == "Moderate")
    critical = sum(1 for r in records if r.get("health_status") == "Critical")
    health_unavail = sum(1 for r in records if r.get("health_status") == "Health Data Unavailable")

    disease_detected = sum(1 for r in records if r.get("disease_status") == "Disease Detected")
    pest_detected = sum(1 for r in records if r.get("disease_status") == "Pest Detected")
    no_disease = sum(1 for r in records if r.get("disease_status") == "No Disease Detected")
    diag_pending = sum(1 for r in records if r.get("disease_status") == "Diagnosis Pending")

    verified = sum(1 for r in records if r.get("verification_status") == "Verified")
    not_verified = sum(1 for r in records if r.get("verification_status") == "Not Verified")
    rejected = sum(1 for r in records if r.get("verification_status") == "Rejected")
    verification_req = sum(1 for r in records if r.get("verification_status") == "Verification Required")

    health_scores = [r["health_score"] for r in records if r.get("health_score") is not None]
    avg_score = round(sum(health_scores) / len(health_scores), 1) if health_scores else 0.0

    affected_villages = len(set(r.get("village_name") for r in records if r.get("village_name")))

    crop_dist = dict(Counter(r.get("crop_name", "Unknown") for r in records).most_common(10))
    district_dist = dict(Counter(r.get("district", "Unknown") for r in records).most_common(5))

    return {
        "total_records": total,
        "healthy_records": healthy,
        "moderate_records": moderate,
        "critical_records": critical,
        "health_data_unavailable": health_unavail,
        "disease_detected": disease_detected,
        "pest_detected": pest_detected,
        "no_disease": no_disease,
        "diagnosis_pending": diag_pending,
        "affected_records": disease_detected + pest_detected + critical,
        "verified_records": verified,
        "not_verified": not_verified,
        "rejected": rejected,
        "verification_required": verification_req,
        "healthy_pct": _safe_pct(healthy, total),
        "moderate_pct": _safe_pct(moderate, total),
        "critical_pct": _safe_pct(critical, total),
        "disease_pct": _safe_pct(disease_detected + pest_detected, total),
        "verified_pct": _safe_pct(verified, total),
        "avg_health_score": avg_score,
        "affected_villages": affected_villages,
        "crop_distribution": crop_dist,
        "district_distribution": district_dist,
        "scope": {"district": district, "taluk": taluk, "village": village, "crop": crop, "disease": disease},
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "is_empty": False,
    }


# ─── Simulation Engine ───────────────────────────────────────────────────────

def run_simulation(
    baseline: Dict[str, Any],
    disease_change_pct: float = 0.0,
    health_change_pct: float = 0.0,
    survey_change_pct: float = 0.0,
    verification_change_pct: float = 0.0,
    scenario_name: str = "Custom Scenario",
    scenario_description: str = "",
) -> Dict[str, Any]:
    """
    Apply deterministic parameter transformations to baseline metrics.
    Returns simulated metrics — NEVER writes to any database.

    Calculation order (to avoid double-counting):
    1. Simulate total survey volume (survey_change_pct)
    2. Simulate disease counts (disease_change_pct)
    3. Simulate health distribution (health_change_pct)
    4. Simulate verification coverage (verification_change_pct)
    5. Recalculate derived percentages

    All values clamped to valid ranges. Baseline remains immutable.
    """
    if baseline.get("is_empty"):
        return {
            "is_simulation": True,
            "simulation_label": "SIMULATION — NOT REAL AGRICULTURAL DATA",
            "scenario_name": scenario_name,
            "error": "Baseline is empty — no records match the selected filters.",
            "parameters": {
                "disease_change_pct": disease_change_pct,
                "health_change_pct": health_change_pct,
                "survey_change_pct": survey_change_pct,
                "verification_change_pct": verification_change_pct,
            }
        }

    B = baseline  # read-only reference

    # ── 1. Survey volume ──────────────────────────────────────────────────
    sim_total = _simulate_count(B["total_records"], survey_change_pct)
    # Keep proportions from baseline when scaling total
    scale = sim_total / max(B["total_records"], 1)

    # ── 2. Disease counts ─────────────────────────────────────────────────
    sim_disease = _simulate_count(B["disease_detected"], disease_change_pct)
    sim_pest = _simulate_count(B["pest_detected"], disease_change_pct)
    # Clamp: simulated disease+pest cannot exceed simulated total
    sim_disease_total = min(sim_disease + sim_pest, sim_total)
    if sim_disease + sim_pest > 0:
        ratio = sim_disease_total / (sim_disease + sim_pest)
        sim_disease = round(sim_disease * ratio)
        sim_pest = sim_disease_total - sim_disease

    # ── 3. Health distribution ────────────────────────────────────────────
    # health_change_pct applied to critical count (positive = more critical)
    sim_critical = _simulate_count(B["critical_records"], health_change_pct)
    sim_critical = min(sim_critical, sim_total)
    # Scale healthy proportionally inverse
    healthy_budget = max(sim_total - sim_critical - round(B["moderate_records"] * scale), 0)
    sim_healthy = max(0, healthy_budget)
    sim_moderate = max(0, sim_total - sim_critical - sim_healthy - round(B["health_data_unavailable"] * scale))

    # ── 4. Verification ───────────────────────────────────────────────────
    sim_verified = _simulate_count(B["verified_records"], verification_change_pct)
    sim_verified = min(sim_verified, sim_total)

    # ── 5. Derived percentages ────────────────────────────────────────────
    sim_disease_pct = _clamp_pct(_safe_pct(sim_disease + sim_pest, sim_total))
    sim_critical_pct = _clamp_pct(_safe_pct(sim_critical, sim_total))
    sim_healthy_pct = _clamp_pct(_safe_pct(sim_healthy, sim_total))
    sim_verified_pct = _clamp_pct(_safe_pct(sim_verified, sim_total))

    # ── 6. Changes ────────────────────────────────────────────────────────
    delta_total = sim_total - B["total_records"]
    delta_disease = (sim_disease + sim_pest) - (B["disease_detected"] + B["pest_detected"])
    delta_critical = sim_critical - B["critical_records"]
    delta_healthy = sim_healthy - B["healthy_records"]
    delta_verified = sim_verified - B["verified_records"]

    # ── 7. Assumptions summary ────────────────────────────────────────────
    assumptions = []
    if survey_change_pct != 0:
        assumptions.append(f"Survey volume changed by {survey_change_pct:+.1f}% — all health/disease proportions scaled accordingly.")
    if disease_change_pct != 0:
        assumptions.append(f"Disease+pest counts changed by {disease_change_pct:+.1f}% — applied to baseline disease and pest counts independently.")
    if health_change_pct != 0:
        assumptions.append(f"Critical-health count changed by {health_change_pct:+.1f}% — healthy count adjusted inversely within total.")
    if verification_change_pct != 0:
        assumptions.append(f"Verified records changed by {verification_change_pct:+.1f}% — clamped at total record count.")
    if not assumptions:
        assumptions.append("No parameters changed — simulation matches baseline exactly.")

    formula_notes = [
        "S = round(B × (1 + P/100)) — simulated count from baseline B and change percentage P",
        "D = S - B — absolute difference",
        "C = (D / B) × 100 — percentage change (zero-division safe)",
        "All counts clamped to [0, simulated_total]. Percentages clamped to [0, 100].",
    ]

    return {
        "is_simulation": True,
        "simulation_label": "SIMULATION — NOT REAL AGRICULTURAL DATA",
        "scenario_name": scenario_name,
        "scenario_description": scenario_description,
        "simulated_at": datetime.now(timezone.utc).isoformat(),

        # Survey volume
        "total_records": {"baseline": B["total_records"], "simulated": sim_total, "delta": delta_total,
                          "change_pct": _safe_pct_change(sim_total, B["total_records"])},

        # Disease
        "disease_detected": {"baseline": B["disease_detected"], "simulated": sim_disease, "delta": sim_disease - B["disease_detected"],
                              "change_pct": _safe_pct_change(sim_disease, B["disease_detected"])},
        "pest_detected": {"baseline": B["pest_detected"], "simulated": sim_pest, "delta": sim_pest - B["pest_detected"],
                          "change_pct": _safe_pct_change(sim_pest, B["pest_detected"])},
        "disease_total": {"baseline": B["disease_detected"] + B["pest_detected"],
                          "simulated": sim_disease + sim_pest,
                          "delta": delta_disease,
                          "change_pct": _safe_pct_change(sim_disease + sim_pest, B["disease_detected"] + B["pest_detected"])},
        "disease_pct": {"baseline": B["disease_pct"], "simulated": sim_disease_pct,
                        "delta": round(sim_disease_pct - B["disease_pct"], 2)},

        # Health
        "healthy_records": {"baseline": B["healthy_records"], "simulated": sim_healthy, "delta": delta_healthy,
                             "change_pct": _safe_pct_change(sim_healthy, B["healthy_records"])},
        "critical_records": {"baseline": B["critical_records"], "simulated": sim_critical, "delta": delta_critical,
                              "change_pct": _safe_pct_change(sim_critical, B["critical_records"])},
        "moderate_records": {"baseline": B["moderate_records"], "simulated": sim_moderate,
                              "delta": sim_moderate - B["moderate_records"],
                              "change_pct": _safe_pct_change(sim_moderate, B["moderate_records"])},
        "healthy_pct": {"baseline": B["healthy_pct"], "simulated": sim_healthy_pct,
                        "delta": round(sim_healthy_pct - B["healthy_pct"], 2)},
        "critical_pct": {"baseline": B["critical_pct"], "simulated": sim_critical_pct,
                         "delta": round(sim_critical_pct - B["critical_pct"], 2)},

        # Verification
        "verified_records": {"baseline": B["verified_records"], "simulated": sim_verified, "delta": delta_verified,
                              "change_pct": _safe_pct_change(sim_verified, B["verified_records"])},
        "verified_pct": {"baseline": B["verified_pct"], "simulated": sim_verified_pct,
                         "delta": round(sim_verified_pct - B["verified_pct"], 2)},

        # Parameters applied
        "parameters": {
            "disease_change_pct": disease_change_pct,
            "health_change_pct": health_change_pct,
            "survey_change_pct": survey_change_pct,
            "verification_change_pct": verification_change_pct,
        },

        # Explanation
        "assumptions": assumptions,
        "formula_notes": formula_notes,
        "interpretation": (
            f"This simulation applies hypothetical parameter changes to the baseline of "
            f"{B['total_records']:,} records. Simulated results show {sim_total:,} records "
            f"with {sim_disease_pct:.1f}% disease rate and {sim_critical_pct:.1f}% critical health. "
            f"These are analytical projections only — not real survey data."
        ),
        "limitations": [
            "Simulation assumes uniform distribution of changes across all records.",
            "Actual outcomes depend on many real-world factors not captured in this model.",
            "Geographic and crop-specific heterogeneity is not modelled in this simulation.",
            "This tool is for analytical planning only, not operational decision-making.",
        ],

        # Carry baseline scope for reference
        "baseline_scope": B.get("scope", {}),
        "baseline_total": B["total_records"],
    }


def compare_scenarios(scenarios: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Compare multiple simulation results against the same baseline.
    Each scenario dict must contain: scenario_name + simulation result fields.
    Returns a comparison table structure.
    """
    if not scenarios:
        return {"comparison": [], "generated_at": datetime.now(timezone.utc).isoformat()}

    comparison = []
    for s in scenarios:
        row = {
            "scenario_name": s.get("scenario_name", "Unnamed"),
            "total_records": s.get("total_records", {}),
            "disease_total": s.get("disease_total", {}),
            "disease_pct": s.get("disease_pct", {}),
            "critical_records": s.get("critical_records", {}),
            "critical_pct": s.get("critical_pct", {}),
            "healthy_records": s.get("healthy_records", {}),
            "healthy_pct": s.get("healthy_pct", {}),
            "verified_records": s.get("verified_records", {}),
            "verified_pct": s.get("verified_pct", {}),
            "parameters": s.get("parameters", {}),
            "is_simulation": s.get("is_simulation", True),
        }
        comparison.append(row)

    return {
        "comparison": comparison,
        "scenario_count": len(comparison),
        "simulation_label": "SIMULATION — NOT REAL AGRICULTURAL DATA",
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
