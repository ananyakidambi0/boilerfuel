"""BoilerFuel local server: Purdue Dining API aggregator + iOS PWA host.

Zero external dependencies — runs directly on Python 3.10+.
Binds to 0.0.0.0 so an iPhone on the same Wi-Fi network can install & use the app.
"""

from __future__ import annotations

import concurrent.futures
import datetime
import json
import mimetypes
import os
import socket
import sys
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = ROOT_DIR / "frontend"
CACHE_PATH = ROOT_DIR / "data" / "purdue_cache.sqlite3"

sys.path.insert(0, str(ROOT_DIR))

from backend.purdue_api import (  # noqa: E402
    DINING_COURT_NAMES,
    PurdueDiningClient,
    extract_allergens,
    parse_nutrition_map,
)
from backend.scoring import (  # noqa: E402
    DEFAULT_WEIGHTS,
    analyze_ingredients,
    build_optimal_plate,
    score_dish,
)

CLIENT = PurdueDiningClient(CACHE_PATH)
DEFAULT_PORT = int(os.environ.get("PORT") or os.environ.get("BOILERFUEL_PORT") or "8765")


def get_lan_ip() -> str:
    """Detect the primary LAN IPv4 address so an iPhone on the same Wi-Fi can connect."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127."):
                return ip
    except OSError:
        pass
    return "127.0.0.1"


def normalize_date_str(raw: str | None) -> str:
    """Accept YYYY-MM-DD or MM-DD-YYYY and return Purdue's MM-DD-YYYY format."""
    if not raw:
        return datetime.date.today().strftime("%m-%d-%Y")
    raw = raw.strip()
    for fmt in ("%m-%d-%Y", "%Y-%m-%d"):
        try:
            dt = datetime.datetime.strptime(raw, fmt).date()
            return dt.strftime("%m-%d-%Y")
        except ValueError:
            continue
    return datetime.date.today().strftime("%m-%d-%Y")


def choose_default_meal(available_meals: list[str], requested_meal: str | None) -> str:
    if requested_meal:
        for m in available_meals:
            if m.lower() == requested_meal.lower():
                return m
    if not available_meals:
        return "Lunch"
    hour = datetime.datetime.now().hour
    preferred_order = (
        ["Breakfast", "Brunch", "Lunch", "Late Lunch", "Dinner"]
        if hour < 10
        else ["Lunch", "Brunch", "Late Lunch", "Dinner", "Breakfast"]
        if hour < 15
        else ["Dinner", "Late Lunch", "Lunch", "Brunch", "Breakfast"]
    )
    for pref in preferred_order:
        for m in available_meals:
            if m.lower() == pref.lower():
                return m
    return available_meals[0]


def format_time_12h(hhmmss: str | None) -> str:
    if not hhmmss:
        return ""
    try:
        t = datetime.datetime.strptime(hhmmss, "%H:%M:%S")
        return t.strftime("%I:%M %p").lstrip("0")
    except ValueError:
        return hhmmss


def fetch_and_score_menus(
    date_str: str,
    requested_meal: str | None,
    halls: list[str],
    auto_fallback: bool = True,
    weights: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Fetch menus across Purdue dining halls, hydrate nutrition/ingredients, and score dishes."""
    requested_date = normalize_date_str(date_str)
    effective_date = requested_date
    fallback_used = False

    def load_halls_for(d_str: str) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(halls) or 5) as pool:
            fmap = {pool.submit(CLIENT.get_raw_menu, h, d_str): h for h in halls}
            for fut in concurrent.futures.as_completed(fmap):
                h_name = fmap[fut]
                try:
                    out[h_name] = fut.result()
                except Exception:
                    out[h_name] = {"Location": h_name, "Date": d_str, "Meals": []}
        return out

    raw_by_hall = load_halls_for(effective_date)

    def has_any_items(menus_map: dict[str, dict[str, Any]]) -> bool:
        for menu in menus_map.values():
            for meal in menu.get("Meals") or []:
                for st in meal.get("Stations") or []:
                    if st.get("Items"):
                        return True
        return False

    if auto_fallback and not has_any_items(raw_by_hall):
        try:
            req_dt = datetime.datetime.strptime(requested_date, "%m-%d-%Y").date()
        except ValueError:
            req_dt = datetime.date.today()
        latest = CLIENT.find_latest_active_date(req_dt)
        if latest and latest != requested_date:
            effective_date = latest
            fallback_used = True
            raw_by_hall = load_halls_for(effective_date)

    # Collect all available meal periods across halls (preserving natural order)
    meal_order_map: dict[str, int] = {}
    for menu in raw_by_hall.values():
        for meal in menu.get("Meals") or []:
            name = (meal.get("Name") or "").strip()
            stations = meal.get("Stations") or []
            if name and any((st.get("Items") or []) for st in stations):
                order = int(meal.get("Order", 99))
                if name not in meal_order_map or order < meal_order_map[name]:
                    meal_order_map[name] = order

    available_meals = [
        name for name, _ in sorted(meal_order_map.items(), key=lambda kv: (kv[1], kv[0]))
    ]
    active_meal = choose_default_meal(available_meals, requested_meal)

    # Gather all items for the active meal across requested halls
    pending_entries: list[dict[str, Any]] = []
    hall_hours: dict[str, str] = {}
    hall_open_status: dict[str, bool] = {}

    for hall in halls:
        menu = raw_by_hall.get(hall) or {}
        matched_meal = None
        for meal in menu.get("Meals") or []:
            if (meal.get("Name") or "").strip().lower() == active_meal.lower():
                matched_meal = meal
                break

        if not matched_meal:
            hall_open_status[hall] = False
            hall_hours[hall] = "Closed"
            continue

        hours = matched_meal.get("Hours") or {}
        start_t = format_time_12h(hours.get("StartTime"))
        end_t = format_time_12h(hours.get("EndTime"))
        hall_hours[hall] = f"{start_t} – {end_t}" if start_t and end_t else matched_meal.get("Status", "Open")

        stations = matched_meal.get("Stations") or []
        hall_item_count = 0
        seen_in_hall: set[str] = set()
        for st in stations:
            st_name = (st.get("Name") or "Main Line").strip()
            for item in st.get("Items") or []:
                iid = item.get("ID") or ""
                if not iid or iid in seen_in_hall:
                    continue
                seen_in_hall.add(iid)
                hall_item_count += 1
                pending_entries.append(
                    {
                        "id": iid,
                        "name": (item.get("Name") or "Unnamed Dish").strip(),
                        "hall": hall,
                        "station": st_name,
                        "nutritionReady": bool(item.get("NutritionReady", True)),
                        "summaryObj": item,
                    }
                )
        hall_open_status[hall] = hall_item_count > 0

    # Hydrate full nutrition + ingredients concurrently (cached in SQLite)
    item_ids = [e["id"] for e in pending_entries if e["nutritionReady"]]
    details_map = CLIENT.hydrate_items(item_ids, max_workers=18)

    dishes: list[dict[str, Any]] = []
    for entry in pending_entries:
        detail = details_map.get(entry["id"])
        nutrition = parse_nutrition_map(detail)
        ingredients = analyze_ingredients(detail.get("Ingredients") if detail else "")
        allergens, dietary = extract_allergens(detail or entry["summaryObj"])
        scored = score_dish(nutrition, ingredients, weights=weights)

        dishes.append(
            {
                "id": entry["id"],
                "name": entry["name"],
                "hall": entry["hall"],
                "station": entry["station"],
                "allergens": allergens,
                "dietary": dietary,
                "nutrition": nutrition,
                "ingredients": ingredients,
                "score": scored,
            }
        )

    # Sort dishes: highest Fuel Score first, then protein, then lower sodium
    dishes.sort(
        key=lambda d: (
            d["score"]["total"] is not None,
            d["score"]["total"] if d["score"]["total"] is not None else -1,
            d["nutrition"]["protein"] or 0,
            -(d["nutrition"]["sodium"] or 9999),
        ),
        reverse=True,
    )

    # Compute Dining Hall Arena Rankings
    hall_rankings: list[dict[str, Any]] = []
    for hall in halls:
        h_dishes = [d for d in dishes if d["hall"] == hall]
        rated = [d for d in h_dishes if d["score"]["total"] is not None]
        top_slice = rated[:6]
        avg_top = round(sum(d["score"]["total"] for d in top_slice) / len(top_slice)) if top_slice else 0
        elite_count = sum(1 for d in rated if d["score"]["total"] >= 75)
        high_prot_count = sum(1 for d in rated if (d["nutrition"]["protein"] or 0) >= 15)
        high_fib_count = sum(1 for d in rated if (d["nutrition"]["fiber"] or 0) >= 4)
        low_sod_count = sum(
            1 for d in rated if (d["nutrition"]["sodium"] or 9999) <= 300 and (d["nutrition"]["calories"] or 0) >= 40
        )
        spotlight = rated[0] if rated else None

        hall_rankings.append(
            {
                "hall": hall,
                "open": hall_open_status.get(hall, False),
                "hours": hall_hours.get(hall, "Closed"),
                "dishCount": len(h_dishes),
                "hallScore": avg_top,
                "eliteCount": elite_count,
                "highProteinCount": high_prot_count,
                "highFiberCount": high_fib_count,
                "lowSodiumCount": low_sod_count,
                "topDish": {
                    "id": spotlight["id"],
                    "name": spotlight["name"],
                    "score": spotlight["score"]["total"],
                    "calories": spotlight["nutrition"]["calories"],
                    "protein": spotlight["nutrition"]["protein"],
                    "fiber": spotlight["nutrition"]["fiber"],
                    "sodium": spotlight["nutrition"]["sodium"],
                }
                if spotlight
                else None,
            }
        )

    hall_rankings.sort(key=lambda h: (h["open"], h["hallScore"], h["eliteCount"]), reverse=True)

    # Convert effectiveDate to ISO YYYY-MM-DD for HTML date input convenience
    try:
        iso_effective = datetime.datetime.strptime(effective_date, "%m-%d-%Y").strftime("%Y-%m-%d")
    except ValueError:
        iso_effective = datetime.date.today().isoformat()

    return {
        "requestedDate": requested_date,
        "effectiveDate": effective_date,
        "effectiveDateIso": iso_effective,
        "fallbackUsed": fallback_used,
        "meal": active_meal,
        "availableMeals": available_meals,
        "weights": {**DEFAULT_WEIGHTS, **(weights or {})},
        "hallRankings": hall_rankings,
        "dishes": dishes,
        "dishCount": len(dishes),
    }


class BoilerFuelHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        # Clean concise logging
        sys.stderr.write(f"[BoilerFuel] {self.address_string()} - {format % args}\n")

    def _send_json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, file_path: Path) -> None:
        if not file_path.exists() or not file_path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "File not found")
            return
        mime, _ = mimetypes.guess_type(str(file_path))
        if file_path.suffix == ".webmanifest" or file_path.name == "manifest.json":
            mime = "application/manifest+json; charset=utf-8"
        elif mime and mime.startswith("text/"):
            mime = f"{mime}; charset=utf-8"
        elif file_path.suffix == ".js":
            mime = "application/javascript; charset=utf-8"
        elif file_path.suffix == ".svg":
            mime = "image/svg+xml"
        else:
            mime = mime or "application/octet-stream"

        data = file_path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/api/health":
            self._send_json({"ok": True, "service": "BoilerFuel", "time": datetime.datetime.now().isoformat()})
            return

        if path == "/api/server-info":
            lan_ip = get_lan_ip()
            port = self.server.server_address[1]
            self._send_json(
                {
                    "lanIp": lan_ip,
                    "port": port,
                    "lanUrl": f"http://{lan_ip}:{port}",
                    "localUrl": f"http://localhost:{port}",
                }
            )
            return

        if path == "/api/locations":
            try:
                locs = CLIENT.get_locations()
                self._send_json({"locations": locs})
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=502)
            return

        if path == "/api/menus":
            date_param = (qs.get("date") or [""])[0]
            meal_param = (qs.get("meal") or [None])[0]
            halls_raw = (qs.get("halls") or [""])[0]
            halls = [h.strip() for h in halls_raw.split(",") if h.strip()] or list(DINING_COURT_NAMES)
            auto_fallback = (qs.get("auto_fallback") or ["1"])[0] != "0"

            weights: dict[str, float] = {}
            for key in DEFAULT_WEIGHTS:
                raw_w = (qs.get(f"w_{key}") or [None])[0]
                if raw_w is not None:
                    try:
                        weights[key] = float(raw_w)
                    except ValueError:
                        pass

            try:
                result = fetch_and_score_menus(
                    date_str=date_param,
                    requested_meal=meal_param,
                    halls=halls,
                    auto_fallback=auto_fallback,
                    weights=weights or None,
                )
                self._send_json(result)
            except Exception as exc:
                self._send_json({"error": f"Unable to reach Purdue Dining API: {exc}"}, status=502)
            return

        # Serve static frontend files
        rel = path.lstrip("/")
        if not rel or rel == "/":
            rel = "index.html"
        target = (FRONTEND_DIR / rel).resolve()
        if not str(target).startswith(str(FRONTEND_DIR.resolve())):
            self.send_error(HTTPStatus.FORBIDDEN, "Forbidden")
            return
        if target.exists() and target.is_file():
            self._send_file(target)
        else:
            self._send_file(FRONTEND_DIR / "index.html")

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/api/optimize-plate":
            self._send_json({"error": "Not found"}, status=404)
            return

        length = int(self.headers.get("Content-Length") or "0")
        raw_body = self.rfile.read(length) if length > 0 else b"{}"
        try:
            body = json.loads(raw_body.decode("utf-8"))
        except json.JSONDecodeError:
            self._send_json({"error": "Invalid JSON body"}, status=400)
            return

        dishes = body.get("dishes") or []
        plate = build_optimal_plate(
            dishes=dishes,
            max_calories=float(body.get("maxCalories", 600)),
            max_sodium=float(body.get("maxSodium", 750)),
            min_protein=float(body.get("minProtein", 35)),
            min_fiber=float(body.get("minFiber", 8)),
        )
        self._send_json(plate)


def run_server(port: int = DEFAULT_PORT) -> None:
    lan_ip = get_lan_ip()
    server = ThreadingHTTPServer(("0.0.0.0", port), BoilerFuelHandler)
    print("\n========================================================")
    print("  BoilerFuel — Purdue Dining iOS Nutrition App")
    print("========================================================")
    print(f"  Local Preview : http://localhost:{port}")
    print(f"  iPhone Wi-Fi  : http://{lan_ip}:{port}")
    print("  (On iPhone Safari: open the Wi-Fi URL -> Share -> Add to Home Screen)")
    print("========================================================\n", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down BoilerFuel...")
    finally:
        server.server_close()


if __name__ == "__main__":
    p = int(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_PORT
    run_server(p)
