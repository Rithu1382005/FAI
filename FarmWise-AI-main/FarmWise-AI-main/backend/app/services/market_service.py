from datetime import date
from typing import Dict, Any, List, Optional
import requests
from app.config import settings

# Authoritative Tamil Nadu APMC & Govt MSP/FRP Baseline
BASE_MANDI_COMMODITIES: List[Dict[str, Any]] = [
    {
        "crop": "Rice (Paddy)",
        "agmarknet_aliases": ["paddy", "rice"],
        "variety": "Ponni / IR20 / Samba",
        "market": "Tenkasi APMC",
        "base_modal": 2380,
        "min_val": 2250,
        "max_val": 2490,
        "unit": "/ Qtl",
        "msp": "₹2,300 / Qtl (Govt MSP)",
        "trend": "+3.2% Weekly",
    },
    {
        "crop": "Coconut",
        "agmarknet_aliases": ["coconut", "copra"],
        "variety": "West Coast Tall / Pollachi",
        "market": "Rajapalayam Regulated",
        "base_modal": 24,
        "min_val": 20,
        "max_val": 28,
        "unit": "/ Nut (₹3,400/Qtl)",
        "msp": "Copra MSP ₹11,160/Qtl",
        "trend": "High Demand",
    },
    {
        "crop": "Maize",
        "agmarknet_aliases": ["maize"],
        "variety": "Yellow Feed Grade",
        "market": "Kovilpatti Mandi",
        "base_modal": 2280,
        "min_val": 2160,
        "max_val": 2360,
        "unit": "/ Qtl",
        "msp": "₹2,225 / Qtl (Govt MSP)",
        "trend": "+1.8% Weekly",
    },
    {
        "crop": "Banana",
        "agmarknet_aliases": ["banana"],
        "variety": "Grand Naine / Poovan",
        "market": "Tirunelveli Fruit Mandi",
        "base_modal": 3400,
        "min_val": 3100,
        "max_val": 3750,
        "unit": "/ Qtl",
        "msp": "Open Auction (Market Driven)",
        "trend": "Stable",
    },
    {
        "crop": "Sugarcane",
        "agmarknet_aliases": ["sugarcane"],
        "variety": "Co 86032",
        "market": "Dharani Sugar Mills",
        "base_modal": 3150,
        "min_val": 3050,
        "max_val": 3400,
        "unit": "/ Tonne",
        "msp": "Statutory FRP ₹3,400 / T",
        "trend": "FRP Benchmark",
    },
    {
        "crop": "Cotton",
        "agmarknet_aliases": ["cotton"],
        "variety": "MCU-5 Medium Staple",
        "market": "Sankarankovil Market",
        "base_modal": 7150,
        "min_val": 6850,
        "max_val": 7450,
        "unit": "/ Qtl",
        "msp": "₹7,121 / Qtl (Govt MSP)",
        "trend": "+2.5% Weekly",
    },
]

PREFERRED_TN_MARKETS = (
    "tenkasi",
    "tirunelveli",
    "thoothukudi",
    "tuticorin",
    "rajapalayam",
    "kovilpatti",
    "sankarankovil",
    "virudhunagar",
    "madurai",
)


class MarketService:
    """Fetches daily Tamil Nadu APMC prices from data.gov.in Agmarknet API with daily caching and baseline fallback."""

    def __init__(self):
        self._cache_date: Optional[str] = None
        self._cached_payload: Optional[Dict[str, Any]] = None

    @staticmethod
    def _format_inr(amount: float) -> str:
        return f"₹{int(round(amount)):,}"

    def _build_baseline_entry(self, item: Dict[str, Any], day_seed: int, idx: int) -> Dict[str, Any]:
        jitter = ((day_seed + idx * 17) % 7 - 3) * 0.005
        modal = round(item["base_modal"] * (1 + jitter))
        min_p = round(item["min_val"] * (1 + jitter * 0.5))
        max_p = round(item["max_val"] * (1 + jitter * 0.5))
        return {
            "crop": item["crop"],
            "variety": item["variety"],
            "market": item["market"],
            "modal_price": f"{self._format_inr(modal)} {item['unit']}",
            "min_price": self._format_inr(min_p),
            "max_price": self._format_inr(max_p),
            "daily_range": f"{self._format_inr(min_p)} – {self._format_inr(max_p)}",
            "msp": item["msp"],
            "trend": item["trend"],
            "source": "TNAMB / MSP Baseline",
        }

    def _fetch_agmarknet_records(self) -> List[Dict[str, Any]]:
        api_key = settings.DATA_GOV_API_KEY
        if not api_key:
            return []

        url = f"https://api.data.gov.in/resource/{settings.AGMARKNET_RESOURCE_ID}"
        params = {
            "api-key": api_key,
            "format": "json",
            "filters[state]": "Tamil Nadu",
            "limit": 150,
        }
        try:
            resp = requests.get(url, params=params, timeout=15.0)
            resp.raise_for_status()
            data = resp.json()
            return data.get("records", []) or []
        except Exception as exc:
            print(f"[WARN] Agmarknet API fetch failed ({exc}); using TNAMB baseline.")
            return []

    @staticmethod
    def _pick_best_record(records: List[Dict[str, Any]], aliases: List[str]) -> Optional[Dict[str, Any]]:
        matches = []
        for rec in records:
            comm = str(rec.get("commodity", "")).lower()
            if any(alias in comm for alias in aliases):
                matches.append(rec)
        if not matches:
            return None

        for rec in matches:
            market_str = f"{rec.get('district', '')} {rec.get('market', '')}".lower()
            if any(pref in market_str for pref in PREFERRED_TN_MARKETS):
                return rec
        return matches[0]

    def get_all_prices(self, force_refresh: bool = False) -> Dict[str, Any]:
        today_str = date.today().isoformat()
        if not force_refresh and self._cache_date == today_str and self._cached_payload:
            return self._cached_payload

        today = date.today()
        day_seed = (today.year * 372 + today.month * 31 + today.day) % 100
        live_records = self._fetch_agmarknet_records()
        live_hits = 0

        commodities: List[Dict[str, Any]] = []
        for idx, base in enumerate(BASE_MANDI_COMMODITIES):
            entry = self._build_baseline_entry(base, day_seed, idx)
            rec = self._pick_best_record(live_records, base["agmarknet_aliases"]) if live_records else None
            if rec:
                try:
                    modal_val = float(rec.get("modal_price") or 0)
                    min_val = float(rec.get("min_price") or modal_val)
                    max_val = float(rec.get("max_price") or modal_val)
                    if modal_val > 0:
                        live_hits += 1
                        market_name = rec.get("market") or base["market"]
                        district_name = rec.get("district")
                        full_market = f"{market_name} ({district_name})" if district_name else market_name
                        entry.update({
                            "variety": rec.get("variety") or base["variety"],
                            "market": full_market,
                            "modal_price": f"{self._format_inr(modal_val)} / Qtl",
                            "min_price": self._format_inr(min_val),
                            "max_price": self._format_inr(max_val),
                            "daily_range": f"{self._format_inr(min_val)} – {self._format_inr(max_val)}",
                            "arrival_date": rec.get("arrival_date", today_str),
                            "source": "Agmarknet Live (data.gov.in)",
                        })
                except (TypeError, ValueError):
                    pass
            commodities.append(entry)

        is_live = live_hits > 0
        payload = {
            "is_live": is_live,
            "source": "Agmarknet Live (data.gov.in)" if is_live else "TNAMB / MSP Baseline",
            "updated_at": today_str,
            "live_matches": live_hits,
            "commodities": commodities,
        }
        self._cache_date = today_str
        self._cached_payload = payload
        return payload

    def get_crop_price(self, crop_name: str) -> Optional[Dict[str, Any]]:
        data = self.get_all_prices()
        target = crop_name.strip().lower()
        for item in data["commodities"]:
            if target in item["crop"].lower() or item["crop"].lower() in target:
                return item
        return None


market_service = MarketService()
