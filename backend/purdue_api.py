"""Purdue Dining HFS v2 API client with SQLite caching and concurrent item hydration."""

from __future__ import annotations

import concurrent.futures
import datetime
import json
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

API_BASE = "https://api.hfs.purdue.edu/menus/v2"
USER_AGENT = "BoilerFuel-iOS/1.0 (+PurdueDiningNutrition)"
DINING_COURT_NAMES = ["Earhart", "Ford", "Hillenbrand", "Wiley", "Windsor"]

# Cache TTLs (seconds)
LOCATIONS_TTL = 60 * 60 * 12        # 12 hours
MENU_TTL = 60 * 60 * 2              # 2 hours for today/future
HISTORICAL_MENU_TTL = 60 * 60 * 24 * 14  # 14 days for past dates
ITEM_TTL = 60 * 60 * 24 * 7         # 7 days (recipes rarely change)


class PurdueDiningClient:
    """Thread-safe Purdue Dining v2 API client backed by a local SQLite cache."""

    def __init__(self, cache_path: Path) -> None:
        self.cache_path = cache_path
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.cache_path), timeout=15)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS cache (
                        key TEXT PRIMARY KEY,
                        payload TEXT NOT NULL,
                        updated_at REAL NOT NULL
                    )
                    """
                )
                conn.commit()

    def _cache_get(self, key: str, ttl: float) -> Any | None:
        now = time.time()
        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT payload, updated_at FROM cache WHERE key = ?",
                    (key,),
                ).fetchone()
        if not row:
            return None
        if now - row["updated_at"] > ttl:
            return None
        try:
            return json.loads(row["payload"])
        except json.JSONDecodeError:
            return None

    def _cache_set(self, key: str, payload: Any) -> None:
        encoded = json.dumps(payload, separators=(",", ":"))
        now = time.time()
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO cache (key, payload, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        payload = excluded.payload,
                        updated_at = excluded.updated_at
                    """,
                    (key, encoded, now),
                )
                conn.commit()

    def _fetch_json(self, path: str, timeout: float = 12.0) -> Any:
        url = f"{API_BASE}/{path.lstrip('/')}"
        req = urllib.request.Request(
            url,
            headers={
                "Accept": "application/json",
                "User-Agent": USER_AGENT,
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw)

    def get_locations(self) -> list[dict[str, Any]]:
        cached = self._cache_get("locations", LOCATIONS_TTL)
        if cached is not None:
            return cached
        data = self._fetch_json("locations")
        locations = data.get("Location", []) if isinstance(data, dict) else []
        cleaned = []
        for loc in locations:
            cleaned.append(
                {
                    "id": loc.get("LocationId", ""),
                    "name": loc.get("Name", ""),
                    "formalName": loc.get("FormalName", loc.get("Name", "")),
                    "shortName": loc.get("ShortName", loc.get("Name", "")),
                    "type": loc.get("Type", ""),
                    "address": loc.get("Address", {}).get("Street", ""),
                    "imageUrl": (loc.get("ImageUrls") or [None])[0],
                    "logoUrl": loc.get("DarkModeLogoUrl") or loc.get("LogoUrl"),
                    "latitude": loc.get("Latitude"),
                    "longitude": loc.get("Longitude"),
                }
            )
        self._cache_set("locations", cleaned)
        return cleaned

    def get_raw_menu(self, location_name: str, date_str: str) -> dict[str, Any]:
        """date_str format: MM-DD-YYYY."""
        cache_key = f"menu:{location_name}:{date_str}"
        try:
            dt = datetime.datetime.strptime(date_str, "%m-%d-%Y").date()
            ttl = HISTORICAL_MENU_TTL if dt < datetime.date.today() else MENU_TTL
        except ValueError:
            ttl = MENU_TTL

        cached = self._cache_get(cache_key, ttl)
        if cached is not None:
            return cached

        encoded_loc = urllib.parse.quote(location_name, safe="")
        try:
            data = self._fetch_json(f"locations/{encoded_loc}/{date_str}")
        except urllib.error.HTTPError as exc:
            if exc.code in (400, 404):
                data = {"Location": location_name, "Date": date_str, "Meals": []}
            else:
                raise
        self._cache_set(cache_key, data)
        return data

    def get_item_detail(self, item_id: str) -> dict[str, Any] | None:
        if not item_id:
            return None
        cache_key = f"item:{item_id}"
        cached = self._cache_get(cache_key, ITEM_TTL)
        if cached is not None:
            return cached
        try:
            data = self._fetch_json(f"items/{urllib.parse.quote(item_id, safe='')}", timeout=10.0)
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            return None
        if isinstance(data, dict):
            self._cache_set(cache_key, data)
            return data
        return None

    def hydrate_items(self, item_ids: list[str], max_workers: int = 16) -> dict[str, dict[str, Any]]:
        """Fetch nutrition + ingredient details for many item IDs concurrently."""
        unique_ids = list(dict.fromkeys(i for i in item_ids if i))
        results: dict[str, dict[str, Any]] = {}
        missing: list[str] = []

        # Fast path: check SQLite cache in one batch
        now = time.time()
        if unique_ids:
            keys = [f"item:{i}" for i in unique_ids]
            with self._lock:
                with self._connect() as conn:
                    placeholders = ",".join("?" for _ in keys)
                    rows = conn.execute(
                        f"SELECT key, payload, updated_at FROM cache WHERE key IN ({placeholders})",
                        keys,
                    ).fetchall()
            found_map = {}
            for row in rows:
                if now - row["updated_at"] <= ITEM_TTL:
                    try:
                        found_map[row["key"][5:]] = json.loads(row["payload"])
                    except json.JSONDecodeError:
                        pass
            for item_id in unique_ids:
                if item_id in found_map:
                    results[item_id] = found_map[item_id]
                else:
                    missing.append(item_id)

        if not missing:
            return results

        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
            future_map = {pool.submit(self.get_item_detail, iid): iid for iid in missing}
            for fut in concurrent.futures.as_completed(future_map):
                iid = future_map[fut]
                try:
                    detail = fut.result()
                    if detail:
                        results[iid] = detail
                except Exception:
                    continue

        return results

    def find_latest_active_date(
        self,
        start_date: datetime.date | None = None,
        lookback_days: int = 35,
    ) -> str | None:
        """Concurrently locate the nearest open Purdue dining date when dining courts are on break."""
        base = start_date or datetime.date.today()
        cache_key = f"latest_active:{base.isoformat()}"
        cached = self._cache_get(cache_key, MENU_TTL)
        if isinstance(cached, str) and cached:
            return cached

        # Priority order: today, upcoming 5 days, then walk backward
        candidates: list[datetime.date] = [base]
        for offset in range(1, 6):
            candidates.append(base + datetime.timedelta(days=offset))
        for offset in range(1, lookback_days + 1):
            candidates.append(base - datetime.timedelta(days=offset))

        def check_day(day: datetime.date) -> tuple[datetime.date, str | None, int]:
            date_str = day.strftime("%m-%d-%Y")
            open_halls = 0
            for hall in ("Ford", "Wiley", "Earhart"):
                try:
                    menu = self.get_raw_menu(hall, date_str)
                except Exception:
                    continue
                for meal in menu.get("Meals") or []:
                    if any((st.get("Items") or []) for st in (meal.get("Stations") or [])):
                        open_halls += 1
                        break
            return day, (date_str if open_halls > 0 else None), open_halls

        # Check in fast parallel batches; prefer a full campus day (>=2 of 3 core halls open)
        first_any_hit: str | None = None
        for i in range(0, len(candidates), 10):
            batch = candidates[i : i + 10]
            batch_hits: dict[datetime.date, tuple[str, int]] = {}
            with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
                for day, hit, count in pool.map(check_day, batch):
                    if hit:
                        batch_hits[day] = (hit, count)
            for day in batch:
                if day in batch_hits:
                    hit_str, count = batch_hits[day]
                    if first_any_hit is None:
                        first_any_hit = hit_str
                    if count >= 2:
                        self._cache_set(cache_key, hit_str)
                        return hit_str
        if first_any_hit:
            self._cache_set(cache_key, first_any_hit)
            return first_any_hit
        return None


def parse_nutrition_map(detail: dict[str, Any] | None) -> dict[str, Any]:
    """Normalize Purdue's Nutrition array into clean numeric values + display labels."""
    if not detail:
        return {
            "servingSize": "1 serving",
            "calories": None,
            "protein": None,
            "fiber": None,
            "sodium": None,
            "totalFat": None,
            "saturatedFat": None,
            "cholesterol": None,
            "carbs": None,
            "sugar": None,
            "addedSugar": None,
            "calciumDv": None,
            "ironDv": None,
            "rawFacts": [],
        }

    facts = detail.get("Nutrition") or []
    by_name: dict[str, dict[str, Any]] = {}
    for entry in facts:
        name = (entry.get("Name") or "").strip().lower()
        if name:
            by_name[name] = entry

    def num(key: str) -> float | None:
        entry = by_name.get(key)
        if not entry:
            return None
        val = entry.get("Value")
        if isinstance(val, (int, float)):
            return round(float(val), 1)
        label = entry.get("LabelValue")
        if isinstance(label, str):
            digits = "".join(ch for ch in label if ch.isdigit() or ch == ".")
            if digits:
                try:
                    return round(float(digits), 1)
                except ValueError:
                    return None
        return None

    serving_entry = by_name.get("serving size")
    serving_size = (serving_entry.get("LabelValue") if serving_entry else None) or "1 serving"

    raw_facts = [
        {
            "name": f.get("Name", ""),
            "labelValue": f.get("LabelValue"),
            "value": round(float(f["Value"]), 1) if isinstance(f.get("Value"), (int, float)) else None,
            "dailyValue": f.get("DailyValue"),
        }
        for f in facts
    ]

    return {
        "servingSize": serving_size,
        "calories": num("calories"),
        "protein": num("protein"),
        "fiber": num("dietary fiber"),
        "sodium": num("sodium"),
        "totalFat": num("total fat"),
        "saturatedFat": num("saturated fat"),
        "cholesterol": num("cholesterol"),
        "carbs": num("total carbohydrate"),
        "sugar": num("sugar"),
        "addedSugar": num("added sugar"),
        "calciumDv": (by_name.get("calcium") or {}).get("DailyValue"),
        "ironDv": (by_name.get("iron") or {}).get("DailyValue"),
        "rawFacts": raw_facts,
    }


def extract_allergens(item_obj: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Return (active_allergens, dietary_badges) from Purdue's Allergens list."""
    allergens: list[str] = []
    dietary: list[str] = []
    dietary_keys = {"vegetarian", "vegan"}
    for entry in item_obj.get("Allergens") or []:
        name = (entry.get("Name") or "").strip()
        if not name or not entry.get("Value"):
            continue
        if name.lower() in dietary_keys:
            dietary.append(name)
        else:
            allergens.append(name)
    if item_obj.get("IsVegetarian") and "Vegetarian" not in dietary:
        dietary.append("Vegetarian")
    return sorted(set(allergens)), sorted(set(dietary))
