import json
import os
import re
import uuid
import requests
from typing import Any, Dict, List, Optional

from app.services.crop_monitoring_service import crop_monitoring_service

try:
    from google import genai
    HAS_GENAI = True
except ImportError:
    HAS_GENAI = False

# ---------------------------------------------------------------------------
# Tamil & Tanglish → English crop / health / geo / intent normalization map
# ---------------------------------------------------------------------------
TAMIL_CROP_MAP = {
    "வாழை": "Banana", "வாழை பயிர்": "Banana", "வாழைப்பழம்": "Banana",
    "தேங்காய்": "Coconut", "தென்னை": "Coconut", "தென்னை பயிர்": "Coconut",
    "நெல்": "Rice (Paddy)", "நெல் பயிர்": "Rice (Paddy)", "அரிசி": "Rice (Paddy)",
    "மக்காச்சோளம்": "Maize", "சோளம்": "Maize",
    "கரும்பு": "Sugarcane",
    "கடலை": "Groundnut", "நிலக்கடலை": "Groundnut",
    "மாம்பழம்": "Mango", "மா": "Mango",
    "பருத்தி": "Diploid Cotton (Paruththi)",
    "கசாவா": "Cassava", "மரவள்ளி": "Cassava",
    "சூரியகாந்தி": "Marigold", "சாமந்தி": "Marigold",
}
TAMIL_HEALTH_MAP = {
    "நோய் பாதிக்கப்பட்ட": "Critical",
    "பாதிக்கப்பட்ட": "Critical",
    "ஆரோக்கியமற்ற": "Critical",
    "மோசமான": "Critical",
    "தீவிர": "Critical",
    "நடுத்தர": "Moderate",
    "நடுத்தரமான": "Moderate",
    "ஆரோக்கியமான": "Healthy",
    "நல்ல": "Healthy",
    "நோய் பாதிப்பு": "Critical",
    "நோய்": "Critical",
    "பூச்சி தாக்குதல்": "Critical",
    "பூச்சி": "Critical",
}
TAMIL_VERIFICATION_MAP = {
    "சரிபார்க்கப்பட்ட": "Verified",
    "சரிபார்க்கப்படாத": "Not Verified",
    "நிராகரிக்கப்பட்ட": "Rejected",
}
TAMIL_PRIORITY_MAP = {
    "அதிக முன்னுரிமை": "High",
    "அதிக ஆபத்து": "High",
    "உயர் முன்னுரிமை": "High",
    "நடுத்தர முன்னுரிமை": "Medium",
    "குறைந்த முன்னுரிமை": "Low",
}
TANGLISH_MAP = {
    "vazhai": "Banana", "valai": "Banana",
    "thennai": "Coconut", "thengai": "Coconut",
    "nel": "Rice (Paddy)", "paddy": "Rice (Paddy)",
    "karumbu": "Sugarcane",
    "kadalai": "Groundnut",
    "paruthi": "Diploid Cotton (Paruththi)", "paruththi": "Diploid Cotton (Paruththi)",
    "solam": "Maize", "makkacholam": "Maize",
    "maampazham": "Mango",
    "noi": "disease", "baadhippu": "affected", "badhippu": "affected",
    "poochi": "pest",
    "aarokiyamana": "healthy", "arokiyamana": "healthy",
    "kaattu": "show", "kattu": "show", "kaattunga": "show",
    "endha": "which", "entha": "which", "ethu": "which",
    "adhigama": "highest", "adhigam": "highest", "romba": "highest",
    "evlo": "count", "eththanai": "count",
    "kiramam": "village", "gramam": "village",
    "mattum": "only",
}

def _normalize_tamil(query: str) -> str:
    """Replace known Tamil & Tanglish keywords with English equivalents for downstream parsing."""
    normalized = query
    for tamil, english in {**TAMIL_CROP_MAP, **TAMIL_HEALTH_MAP, **TAMIL_VERIFICATION_MAP, **TAMIL_PRIORITY_MAP}.items():
        normalized = normalized.replace(tamil, f" {english} ")
    for tanglish, english in TANGLISH_MAP.items():
        normalized = re.sub(rf"\b{re.escape(tanglish)}\b", english, normalized, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", normalized).strip()


DEFAULT_FILTERS = {
    "district": "ALL",
    "taluk": "ALL",
    "village": "ALL",
    "crop": "ALL",
    "season": "ALL",
    "stage": "ALL",
    "health": "ALL",
    "verification": "ALL",
    "disease": "ALL",
    "priority": "ALL",
}


class AdminVoiceGISService:
    """Natural-language GIS query parser and analytics engine for Admin View only."""

    def _match_option(self, text: str, options: List[str]) -> Optional[str]:
        text_lower = text.lower()
        # Sort longest first to avoid partial matches
        for opt in sorted(options, key=len, reverse=True):
            if opt and opt.lower() != "all" and re.search(rf"\b{re.escape(opt.lower())}\b", text_lower):
                return opt
        return None

    def _deterministic_parse(
        self,
        query: str,
        current_filters: Dict[str, str],
        filter_options: Dict[str, Any],
    ) -> Dict[str, Any]:
        q = query.lower().strip()

        # Check for remove filter
        if any(kw in q for kw in ["remove ", "clear the ", "without "]):
            new_filters = dict(current_filters or DEFAULT_FILTERS)
            if "health" in q or "unhealthy" in q or "critical" in q:
                new_filters["health"] = "ALL"
            if "crop" in q:
                new_filters["crop"] = "ALL"
            if "district" in q:
                new_filters["district"] = "ALL"
            if "village" in q:
                new_filters["village"] = "ALL"
            if "priority" in q or "alert" in q:
                new_filters["priority"] = "ALL"
            if "verification" in q or "verified" in q:
                new_filters["verification"] = "ALL"
            return {
                "intent": "REMOVE_FILTER",
                "filters": new_filters,
                "reset": False,
                "zoom_to_results": True,
                "compare_crops": [],
            }

        # Check for reset / clear
        if any(kw in q for kw in ["reset filter", "clear filter", "show all crops", "show everything", "reset map"]):
            return {
                "intent": "reset",
                "filters": dict(DEFAULT_FILTERS),
                "reset": True,
                "zoom_to_results": True,
                "compare_crops": [],
            }

        # Start from current_filters for conversational follow-up, unless user says "only" or "switch to" or starts fresh with "show <crop>"
        new_filters = dict(DEFAULT_FILTERS)
        is_followup = any(
            kw in q
            for kw in ["also", "and ", "with ", "in ", "only", "filter by", "narrow", "those", "them", "now show"]
        )
        if is_followup and current_filters:
            new_filters.update({k: v for k, v in current_filters.items() if k in DEFAULT_FILTERS})

        # Match geographic & agronomic options from real dataset options
        districts = filter_options.get("districts", [])
        taluks = filter_options.get("taluks", [])
        villages = filter_options.get("villages", [])
        crops = filter_options.get("crops", [])
        seasons = filter_options.get("seasons", [])
        stages = filter_options.get("stages", [])
        diseases = filter_options.get("diseases", [])

        if d := self._match_option(q, districts):
            new_filters["district"] = d
        if t := self._match_option(q, taluks):
            new_filters["taluk"] = t
        if v := self._match_option(q, villages):
            new_filters["village"] = v
        if c := self._match_option(q, crops):
            new_filters["crop"] = c
        if s := self._match_option(q, seasons):
            new_filters["season"] = s
        if st := self._match_option(q, stages):
            new_filters["stage"] = st
        if dis := self._match_option(q, diseases):
            new_filters["disease"] = dis

        # Health status keywords
        if "unhealthy" in q or "affected" in q or "poor" in q:
            new_filters["health"] = "Critical" if "critical" in q else "Critical"
        elif "critical" in q:
            new_filters["health"] = "Critical"
        elif "moderate" in q or "warning" in q:
            new_filters["health"] = "Moderate"
        elif "healthy" in q or "good" in q:
            new_filters["health"] = "Healthy"

        # Verification status keywords
        if "unverified" in q or "not verified" in q or "pending verification" in q:
            new_filters["verification"] = "Not Verified"
        elif "verified" in q:
            new_filters["verification"] = "Verified"

        # Priority keywords
        if "high priority" in q or "urgent" in q or "high alert" in q:
            new_filters["priority"] = "High"
        elif "medium priority" in q:
            new_filters["priority"] = "Medium"
        elif "low priority" in q:
            new_filters["priority"] = "Low"

        # Intent detection
        intent = "filter"
        compare_crops: List[str] = []
        if "compare" in q:
            intent = "compare"
            for opt in crops:
                if opt and opt.lower() != "all" and re.search(rf"\b{re.escape(opt.lower())}\b", q):
                    compare_crops.append(opt)
        elif any(kw in q for kw in ["highest", "most affected", "worst village", "top village", "which village", "which district", "அதிக", "எந்த"]):
            intent = "analytics"
        elif any(kw in q for kw in ["zoom", "focus", "fly to", "locate"]):
            intent = "zoom"

        return {
            "intent": intent,
            "filters": new_filters,
            "reset": False,
            "zoom_to_results": True,
            "compare_crops": compare_crops,
        }

    def _llm_parse(
        self,
        query: str,
        current_filters: Dict[str, str],
        filter_options: Dict[str, Any],
        history: List[Dict[str, str]],
    ) -> Optional[Dict[str, Any]]:
        api_key = os.getenv("GEMINI_API_KEY")
        if not HAS_GENAI or not api_key:
            return None

        try:
            client = genai.Client(api_key=api_key)
            prompt = f"""You are an Agricultural GIS Assistant for an Admin Crop Monitoring Dashboard.
Parse the administrator's natural language query into a JSON object.

Available filter options:
- districts: {filter_options.get('districts', [])[:30]}
- taluks: {filter_options.get('taluks', [])[:30]}
- villages: {filter_options.get('villages', [])[:40]}
- crops: {filter_options.get('crops', [])}
- health: ["ALL", "Healthy", "Moderate", "Critical"]
- verification: ["ALL", "Verified", "Not Verified"]
- priority: ["ALL", "High", "Medium", "Low"]

Current active filters: {json.dumps(current_filters)}
Recent conversation: {json.dumps(history[-4:] if history else [])}
User query: "{query}"

Return ONLY valid JSON with this exact schema:
{{
  "intent": "filter" | "analytics" | "compare" | "zoom" | "reset",
  "filters": {{
    "district": "ALL or exact match",
    "taluk": "ALL or exact match",
    "village": "ALL or exact match",
    "crop": "ALL or exact match",
    "season": "ALL or exact match",
    "stage": "ALL or exact match",
    "health": "ALL | Healthy | Moderate | Critical",
    "verification": "ALL | Verified | Not Verified",
    "disease": "ALL or exact match",
    "priority": "ALL | High | Medium | Low"
  }},
  "reset": false,
  "zoom_to_results": true,
  "compare_crops": []
}}"""
            resp = client.models.generate_content(
                model="gemini-2.0-flash",
                contents=prompt,
                config=genai.types.GenerateContentConfig(
                    temperature=0.0,
                    max_output_tokens=400,
                    response_mime_type="application/json",
                ),
            )
            parsed = json.loads(resp.text.strip())
            if isinstance(parsed, dict) and "filters" in parsed:
                merged = dict(DEFAULT_FILTERS)
                merged.update({k: v for k, v in parsed["filters"].items() if k in DEFAULT_FILTERS})
                parsed["filters"] = merged
                return parsed
        except Exception:
            return None
        return None

    def process_query(
        self,
        query: str,
        current_filters: Optional[Dict[str, str]] = None,
        history: Optional[List[Dict[str, str]]] = None,
        language: str = "en",
    ) -> Dict[str, Any]:
        crop_monitoring_service.initialize()
        filter_options = crop_monitoring_service.get_filter_options()
        curr = dict(DEFAULT_FILTERS)
        if current_filters:
            curr.update({k: v for k, v in current_filters.items() if k in DEFAULT_FILTERS})

        has_tamil_script = any("\u0b80" <= ch <= "\u0bff" for ch in query)
        is_tamil = (language or "en").strip().lower().startswith("ta") or has_tamil_script

        # Normalize Tamil keywords before parsing
        normalized_query = _normalize_tamil(query)

        parsed = self._llm_parse(normalized_query, curr, filter_options, history or [])
        if not parsed:
            parsed = self._deterministic_parse(normalized_query, curr, filter_options)

        filters = parsed["filters"]
        intent = parsed.get("intent", "filter")

        # Query real backend data using the exact same service as Admin Dashboard
        filtered_records = crop_monitoring_service.filter_records(
            district=filters["district"],
            taluk=filters["taluk"],
            village=filters["village"],
            crop=filters["crop"],
            season=filters["season"],
            stage=filters["stage"],
            health=filters["health"],
            verification=filters["verification"],
            disease=filters["disease"],
            priority=filters["priority"],
        )

        total_matches = len(filtered_records)
        zoom_target = None
        analytics_summary = None

        # Compute centroid for map zoom if records exist
        valid_coords = [
            (r["latitude"], r["longitude"])
            for r in filtered_records
            if r.get("latitude") and r.get("longitude")
        ]
        if valid_coords and parsed.get("zoom_to_results", True):
            avg_lat = sum(c[0] for c in valid_coords) / len(valid_coords)
            avg_lng = sum(c[1] for c in valid_coords) / len(valid_coords)
            zoom_target = {
                "center": [round(avg_lat, 6), round(avg_lng, 6)],
                "zoom": 13 if filters["village"] != "ALL" else 11,
                "label": filters["village"] if filters["village"] != "ALL" else (filters["district"] if filters["district"] != "ALL" else "Filtered Region"),
            }

        # Handle analytical / comparison queries
        if intent == "analytics":
            village_counts: Dict[str, Dict[str, Any]] = {}
            for r in filtered_records:
                v = r.get("village_name") or "Unknown"
                if v not in village_counts:
                    village_counts[v] = {"total": 0, "affected": 0, "lats": [], "lngs": []}
                village_counts[v]["total"] += 1
                is_affected = (
                    r.get("health_status") in ("Critical", "Moderate")
                    or (r.get("disease_status") and r.get("disease_status") != "Healthy")
                )
                if is_affected:
                    village_counts[v]["affected"] += 1
                if r.get("latitude") and r.get("longitude"):
                    village_counts[v]["lats"].append(r["latitude"])
                    village_counts[v]["lngs"].append(r["longitude"])

            if village_counts:
                top_village, stats = max(village_counts.items(), key=lambda x: x[1]["affected"])
                if stats["lats"] and stats["lngs"]:
                    zoom_target = {
                        "center": [
                            round(sum(stats["lats"]) / len(stats["lats"]), 6),
                            round(sum(stats["lngs"]) / len(stats["lngs"]), 6),
                        ],
                        "zoom": 14,
                        "label": top_village,
                    }
                filters["village"] = top_village
                analytics_summary = {
                    "type": "top_affected_village",
                    "village": top_village,
                    "affected_count": stats["affected"],
                    "total_count": stats["total"],
                }
                if is_tamil:
                    spoken_response = (
                        f"{top_village} கிராமத்தில் அதிகபட்சமாக {stats['total']} பண்ணைகளில் "
                        f"{stats['affected']} பண்ணைகள் நோய் அல்லது பாதிப்பில் உள்ளன. "
                        f"வரைபடம் {top_village} பகுதிக்கு பெரிதாக்கப்பட்டுள்ளது."
                    )
                else:
                    spoken_response = (
                        f"{top_village} has the highest affected count with {stats['affected']} "
                        f"diseased or stressed farms out of {stats['total']} total farms. "
                        f"I have zoomed the admin map into {top_village}."
                    )
            else:
                spoken_response = (
                    "பொருந்தும் பண்ணை பதிவுகள் எதுவும் கிடைக்கவில்லை."
                    if is_tamil
                    else "No matching farm records were found to analyze."
                )

        elif intent == "compare":
            crops_to_compare = parsed.get("compare_crops") or []
            if len(crops_to_compare) < 2:
                crops_to_compare = ["Banana", "Cotton"]
            comp_stats = {}
            for c_name in crops_to_compare[:3]:
                c_recs = [r for r in filtered_records if (r.get("crop_name") or "").lower() == c_name.lower()]
                healthy = sum(1 for r in c_recs if r.get("health_status") == "Healthy")
                critical = sum(1 for r in c_recs if r.get("health_status") == "Critical")
                comp_stats[c_name] = {"total": len(c_recs), "healthy": healthy, "critical": critical}

            analytics_summary = {"type": "crop_comparison", "crops": comp_stats}
            if is_tamil:
                parts = [
                    f"{name}: மொத்தம் {st['total']} பண்ணைகள் ({st['healthy']} ஆரோக்கியமானவை, {st['critical']} தீவிரமானவை)"
                    for name, st in comp_stats.items()
                ]
                spoken_response = "பயிர் ஆரோக்கிய ஒப்பீடு: " + "; ".join(parts) + "."
            else:
                parts = [
                    f"{name}: {st['total']} farms ({st['healthy']} healthy, {st['critical']} critical)"
                    for name, st in comp_stats.items()
                ]
                spoken_response = "Crop health comparison: " + "; ".join(parts) + "."

        elif parsed.get("reset"):
            spoken_response = (
                f"அனைத்து வரைபட வடிப்பான்களும் மீட்டமைக்கப்பட்டன. மொத்தம் {total_matches} பண்ணைகள் காட்டப்படுகின்றன."
                if is_tamil
                else f"All admin map filters have been reset. Showing all {total_matches} farm records."
            )

        else:
            active_desc = [f"{k}: {v}" for k, v in filters.items() if v != "ALL"]
            filter_text = ", ".join(active_desc) if active_desc else "all regions and crops"
            critical_count = sum(1 for r in filtered_records if r.get("health_status") == "Critical")
            if is_tamil:
                if total_matches == 0:
                    spoken_response = "தேர்ந்தெடுக்கப்பட்ட வடிப்பான்களுக்கு பொருந்தும் பண்ணைகள் எதுவும் இல்லை."
                else:
                    spoken_response = (
                        f"மொத்தம் {total_matches} பண்ணைகள் கண்டறியப்பட்டு வரைபடத்தில் காட்டப்படுகின்றன. "
                        f"இதில் {critical_count} பண்ணைகள் தீவிர நிலையில் உள்ளன."
                    )
            else:
                spoken_response = (
                    f"Showing {total_matches} farms matching {filter_text}. "
                    f"{critical_count} of these are in critical condition."
                )

        return {
            "answer_id": str(uuid.uuid4()),
            "language": "ta" if is_tamil else "en",
            "display_text": spoken_response,
            "speech_text": spoken_response,
            "spoken_response": spoken_response,
            "intent": intent,
            "filters": filters,
            "zoom_target": zoom_target,
            "analytics_summary": analytics_summary,
            "total_matches": total_matches,
            "tools_executed": ["get_available_filters", "filter_farms", "apply_admin_map_filters"] + (["get_village_statistics", "zoom_to_results"] if intent == "analytics" else []),
        }


admin_voice_gis_service = AdminVoiceGISService()
