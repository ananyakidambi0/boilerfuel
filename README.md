# BoilerFuel — Purdue Dining iOS Nutrition App

A sleek, OLED dark-mode iOS web app (PWA) powered by a zero-dependency Python backend that connects live to **Purdue Dining (`api.hfs.purdue.edu/menus/v2`)**, inspects every dish's **nutrition facts, allergens, and full ingredient label**, and ranks dishes & dining courts for:

- **Calorie Deficit** (satiety & nutrient density per calorie)
- **High Protein** (grams + % of calories from protein)
- **High Fiber** (grams + fiber per 100 kcal)
- **Low Sodium** (penalizes dining-hall sodium bombs)
- **Clean Ingredients** (Ingredient X-Ray scanner highlighting whole foods vs. synthetic preservatives, refined oils, HFCS, dyes, gums)

## Quick Start

```powershell
.\start.ps1
```

Then:
- **On your PC:** Open `http://localhost:8765` (displays in a sleek iPhone 16 Pro frame).
- **On your iPhone (same Wi-Fi):** Open the printed `http://<your-lan-ip>:8765` link in **Safari** → tap **Share** → **Add to Home Screen** for a full-screen, native-feel dark iOS app.

## Project Structure

- `server.py` — Threaded Python HTTP server + REST API + iOS PWA static host.
- `backend/purdue_api.py` — Concurrent Purdue HFS v2 API client with local SQLite caching (`data/purdue_cache.sqlite3`) and automatic active-menu fallback during breaks/holidays.
- `backend/scoring.py` — Transparent 0–100 Fuel Score engine, Ingredient X-Ray analyzer, and synergistic Optimal Plate generator.
- `frontend/` — Dark glassmorphic iOS PWA (`index.html`, `styles.css`, `app.js`, `manifest.json`, `icon.svg`).
