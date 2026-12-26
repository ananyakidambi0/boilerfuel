"""Goal-driven nutrition scoring, ingredient X-ray analyzer, and smart plate builder.

Tuned specifically for:
- Calorie deficit (nutrient density & satiety per calorie)
- High protein (grams + % of calories from protein)
- High fiber (grams + fiber per 100 kcal)
- Low sodium (strict penalty for dining-hall sodium bombs)
- Clean ingredients (transparent ingredient red-flag & whole-food detection)
"""

from __future__ import annotations

import re
from typing import Any

DEFAULT_WEIGHTS = {
    "protein": 32,
    "fiber": 22,
    "sodium": 24,
    "deficit": 14,
    "ingredients": 8,
}

# Curated ingredient intelligence rules
RED_FLAG_PATTERNS: list[tuple[str, str, str]] = [
    (r"\bpartially hydrogenated\b|\bhydrogenated\b", "Hydrogenated Oil", "Contains trans/hydrogenated fats."),
    (r"\bhigh fructose corn syrup\b|\bhfcs\b", "High-Fructose Corn Syrup", "Ultra-refined liquid sweetener."),
    (r"\btbhq\b|\bbht\b|\bbha\b", "Synthetic Preservative (TBHQ/BHT)", "Synthetic antioxidant preservative."),
    (r"\bdimethylpolysiloxane\b", "Anti-Foaming Silicone", "Industrial frying oil antifoaming agent."),
    (r"\bsodium nitrite\b|\bsodium nitrate\b", "Nitrites / Nitrates", "Cured-meat preservative."),
    (r"\bmonosodium glutamate\b|\bmsg\b", "MSG", "Added flavor enhancer (adds sodium)."),
    (r"\bred\s*40\b|\byellow\s*5\b|\byellow\s*6\b|\bblue\s*1\b|\bblue\s*2\b|\bcaramel color\b", "Artificial Coloring", "Synthetic food dye or caramel color."),
    (r"\bsodium benzoate\b|\bpotassium sorbate\b|\bcalcium propionate\b", "Chemical Preservative", "Shelf-life preservative."),
    (r"\baspartame\b|\bsucralose\b|\bacesulfame\b", "Artificial Sweetener", "Synthetic non-nutritive sweetener."),
    (r"\bmodified (food |corn )?starch\b|\bmaltodextrin\b", "Refined Starch / Maltodextrin", "High-glycemic processed thickener."),
    (r"\bpolysorbate\b|\bcarrageenan\b|\bcellulose gum\b|\bxanthan gum\b", "Emulsifier / Gum", "Ultra-processed texture stabilizer."),
    (r"\bsoybean oil\b|\bcorn oil\b|\bcanola oil\b|\bvegetable oil\b|\bcottonseed oil\b", "Refined Seed Oil", "Industrial refined cooking oil."),
    (r"\bcorn syrup\b|\bdextrose\b|\bfructose\b|\binvert sugar\b", "Added Refined Sugar", "Empty calories with zero fiber."),
    (r"\bshortening\b|\bmargarine\b", "Shortening / Margarine", "Processed fat blend."),
]

GREEN_FLAG_PATTERNS: list[tuple[str, str]] = [
    (r"\bchicken breast\b|\bturkey breast\b|\bsalmon\b|\btuna\b|\bcod\b|\btilapia\b|\bshrimp\b|\begg whites?\b|\btofu\b|\btempeh\b|\bedamame\b|\bgreek yogurt\b|\bcottage cheese\b", "Lean Protein"),
    (r"\blentils?\b|\bblack beans?\b|\bchickpeas?\b|\bgarbanzo\b|\bkidney beans?\b|\bpinto beans?\b|\bnavy beans?\b|\bsplit peas?\b", "High-Fiber Legume"),
    (r"\bquinoa\b|\boats?\b|\boatmeal\b|\bbrown rice\b|\bbarley\b|\bfarro\b|\bwhole wheat\b|\bwhole grain\b|\bchia\b|\bflax\b", "Whole Grain / Seed"),
    (r"\bbroccoli\b|\bspinach\b|\bkale\b|\basparagus\b|\bbrussels sprouts?\b|\bcauliflower\b|\bzucchini\b|\bavocado\b|\bsweet potato\b|\bgreen beans?\b|\bbell pepper\b|\bberries\b|\bblueberries\b|\bstrawberries\b|\bapple\b", "Whole Produce"),
    (r"\bolive oil\b|\bextra virgin olive oil\b", "Healthy Fat"),
]


def clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def analyze_ingredients(ingredients_text: str | None) -> dict[str, Any]:
    """Scan Purdue's raw ingredient string for red flags, whole foods, and cleanliness score."""
    text = (ingredients_text or "").strip()
    if not text:
        return {
            "raw": "",
            "ingredientCount": 0,
            "cleanScore": 65,
            "redFlags": [],
            "greenFlags": [],
            "tokens": [],
            "verdict": "Unlisted",
        }

    red_flags: list[dict[str, str]] = []
    seen_red: set[str] = set()
    for pattern, label, reason in RED_FLAG_PATTERNS:
        if re.search(pattern, text, flags=re.IGNORECASE):
            if label not in seen_red:
                seen_red.add(label)
                red_flags.append({"label": label, "reason": reason})

    green_flags: list[dict[str, str]] = []
    seen_green: set[str] = set()
    for pattern, label in GREEN_FLAG_PATTERNS:
        if re.search(pattern, text, flags=re.IGNORECASE):
            if label not in seen_green:
                seen_green.add(label)
                green_flags.append({"label": label})

    # Split top-level comma tokens while keeping parentheses readable
    raw_tokens = [tok.strip(" .;") for tok in re.split(r",(?![^(]*\))", text) if tok.strip(" .;")]
    tokens = []
    for tok in raw_tokens[:45]:
        status = "neutral"
        note = ""
        for pattern, label, reason in RED_FLAG_PATTERNS:
            if re.search(pattern, tok, flags=re.IGNORECASE):
                status = "flag"
                note = f"{label}: {reason}"
                break
        if status == "neutral":
            for pattern, label in GREEN_FLAG_PATTERNS:
                if re.search(pattern, tok, flags=re.IGNORECASE):
                    status = "clean"
                    note = label
                    break
        tokens.append({"text": tok, "status": status, "note": note})

    # Score ingredient cleanliness 0..100
    score = 86.0
    score -= len(red_flags) * 14.0
    score += min(len(green_flags) * 7.0, 20.0)
    if len(raw_tokens) > 18:
        score -= min((len(raw_tokens) - 18) * 1.2, 16.0)
    elif 1 <= len(raw_tokens) <= 6 and not red_flags:
        score += 8.0
    clean_score = round(clamp(score, 10.0, 100.0))

    if clean_score >= 82:
        verdict = "Whole & Clean"
    elif clean_score >= 62:
        verdict = "Moderately Processed"
    else:
        verdict = "Ultra-Processed"

    return {
        "raw": text,
        "ingredientCount": len(raw_tokens),
        "cleanScore": clean_score,
        "redFlags": red_flags,
        "greenFlags": green_flags,
        "tokens": tokens,
        "verdict": verdict,
    }


def score_dish(
    nutrition: dict[str, Any],
    ingredients_analysis: dict[str, Any],
    weights: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Compute a transparent 0-100 Fuel Score for Calorie Deficit + High Protein + High Fiber + Low Sodium."""
    w = {**DEFAULT_WEIGHTS, **(weights or {})}
    total_w = sum(max(0.0, float(v)) for v in w.values()) or 100.0

    calories = nutrition.get("calories")
    protein = nutrition.get("protein")
    fiber = nutrition.get("fiber")
    sodium = nutrition.get("sodium")
    sugar = nutrition.get("sugar") or 0.0
    added_sugar = nutrition.get("addedSugar") or 0.0
    sat_fat = nutrition.get("saturatedFat") or 0.0

    if calories is None:
        return {
            "total": None,
            "tier": "unrated",
            "breakdown": {
                "protein": 0,
                "fiber": 0,
                "sodium": 0,
                "deficit": 0,
                "ingredients": ingredients_analysis.get("cleanScore", 65),
            },
            "metrics": {
                "proteinCalPct": 0.0,
                "proteinPer100Kcal": 0.0,
                "fiberPer100Kcal": 0.0,
                "sodiumPer100Kcal": 0.0,
            },
            "badges": [],
            "warnings": ["Nutrition pending"],
        }

    cal = max(float(calories), 1.0)
    prot = max(float(protein or 0.0), 0.0)
    fib = max(float(fiber or 0.0), 0.0)
    sod = max(float(sodium or 0.0), 0.0)

    # Zero/ultra-low-cal items like plain water, lettuce, seasonings shouldn't falsely top "High Protein" rankings
    is_tiny_condiment = calories < 25 and prot < 2 and fib < 1.5

    protein_cal_pct = min(100.0, (prot * 4.0 / cal) * 100.0) if calories > 0 else 0.0
    protein_per_100 = (prot / cal) * 100.0 if calories > 0 else 0.0
    fiber_per_100 = (fib / cal) * 100.0 if calories > 0 else 0.0
    sodium_per_100 = (sod / cal) * 100.0 if calories > 0 else 0.0

    # 1) Protein Score (combines protein density % of calories + absolute grams)
    # 10g protein per 100kcal (40% cal from protein) + 25g serving = elite 100
    prot_density_score = clamp((protein_cal_pct / 40.0) * 100.0)
    prot_abs_score = clamp((prot / 26.0) * 100.0)
    protein_score = 0.62 * prot_density_score + 0.38 * prot_abs_score
    if is_tiny_condiment:
        protein_score = min(protein_score, 20.0)

    # 2) Fiber Score (combines fiber density per 100 kcal + absolute grams)
    # 3g fiber per 100kcal + 7g per serving = elite 100
    fib_density_score = clamp((fiber_per_100 / 3.2) * 100.0)
    fib_abs_score = clamp((fib / 7.0) * 100.0)
    fiber_score = 0.58 * fib_density_score + 0.42 * fib_abs_score

    # 3) Low Sodium Score (strict against dining hall salt bombs)
    # <= 120mg ideal (100), 300mg good (~80), 600mg cautionary (~45), >= 1000mg severe (<12)
    if sod <= 120:
        abs_sod_score = 100.0
    elif sod <= 400:
        abs_sod_score = 100.0 - ((sod - 120.0) / 280.0) * 32.0
    elif sod <= 850:
        abs_sod_score = 68.0 - ((sod - 400.0) / 450.0) * 53.0
    else:
        abs_sod_score = max(0.0, 15.0 - ((sod - 850.0) / 400.0) * 15.0)

    # Also evaluate sodium density (mg per 100 kcal)
    if calories >= 40:
        if sodium_per_100 <= 120:
            dens_sod_score = 100.0
        elif sodium_per_100 <= 350:
            dens_sod_score = 100.0 - ((sodium_per_100 - 120.0) / 230.0) * 45.0
        else:
            dens_sod_score = max(0.0, 55.0 - ((sodium_per_100 - 350.0) / 350.0) * 55.0)
    else:
        dens_sod_score = abs_sod_score
    sodium_score = 0.65 * abs_sod_score + 0.35 * dens_sod_score

    # 4) Calorie Deficit / Satiety Score
    # Rewards substantial satiety (protein + fiber per calorie), manageable serving kcal, low added sugar & sat fat
    satiety_index = (prot * 1.4 + fib * 2.8) / (cal / 100.0) if calories >= 25 else 0.0
    satiety_score = clamp((satiety_index / 16.0) * 100.0)
    portion_penalty = 0.0
    if calories > 480:
        portion_penalty = min(35.0, (calories - 480.0) / 10.0)
    sugar_penalty = min(32.0, added_sugar * 2.4 + max(0.0, sugar - 12.0) * 1.2)
    sat_fat_penalty = min(22.0, max(0.0, sat_fat - 4.0) * 3.0)
    deficit_score = clamp(satiety_score + 20.0 - portion_penalty - sugar_penalty - sat_fat_penalty)
    if is_tiny_condiment:
        deficit_score = min(deficit_score, 35.0)

    # 5) Ingredient Cleanliness Score
    ing_score = float(ingredients_analysis.get("cleanScore", 65))

    weighted_sum = (
        protein_score * float(w["protein"])
        + fiber_score * float(w["fiber"])
        + sodium_score * float(w["sodium"])
        + deficit_score * float(w["deficit"])
        + ing_score * float(w["ingredients"])
    ) / total_w

    # Synergy bonus: dishes that actually nail MULTIPLE of the user's goals at once stand out!
    synergy = 0.0
    if prot >= 14 and sod <= 350 and calories <= 380:
        synergy += 5.0
    if fib >= 4 and sod <= 300:
        synergy += 4.0
    if prot >= 12 and fib >= 4:
        synergy += 5.0

    # Extra penalty for extreme sodium bombs (>800mg) so they can't sneak into top picks
    if sod >= 850:
        weighted_sum -= 10.0
    elif sod >= 650:
        weighted_sum -= 5.0

    if is_tiny_condiment:
        weighted_sum = min(weighted_sum, 42.0)

    total = round(clamp(weighted_sum + synergy, 0.0, 100.0))

    if total >= 78:
        tier = "elite"
    elif total >= 62:
        tier = "strong"
    elif total >= 46:
        tier = "moderate"
    else:
        tier = "caution"

    badges: list[str] = []
    if prot >= 20 or (prot >= 12 and protein_cal_pct >= 32):
        badges.append("High Protein")
    if fib >= 5 or (fib >= 3 and fiber_per_100 >= 2.0):
        badges.append("High Fiber")
    if sod <= 200 and calories >= 40:
        badges.append("Low Sodium")
    if calories <= 260 and (prot >= 10 or fib >= 3.5):
        badges.append("Deficit Hero")
    if ingredients_analysis.get("cleanScore", 0) >= 85 and ingredients_analysis.get("ingredientCount", 0) > 0:
        badges.append("Clean Label")

    warnings: list[str] = []
    if sod >= 700:
        warnings.append(f"High Sodium ({int(round(sod))}mg)")
    elif sod >= 500:
        warnings.append(f"Elevated Sodium ({int(round(sod))}mg)")
    if added_sugar >= 10:
        warnings.append(f"Added Sugar ({int(round(added_sugar))}g)")
    if calories >= 550:
        warnings.append(f"Calorie Dense ({int(round(calories))} kcal)")
    if len(ingredients_analysis.get("redFlags") or []) >= 3:
        warnings.append("Ultra-Processed")

    return {
        "total": total,
        "tier": tier,
        "breakdown": {
            "protein": round(protein_score),
            "fiber": round(fiber_score),
            "sodium": round(sodium_score),
            "deficit": round(deficit_score),
            "ingredients": round(ing_score),
        },
        "metrics": {
            "proteinCalPct": round(protein_cal_pct, 1),
            "proteinPer100Kcal": round(protein_per_100, 1),
            "fiberPer100Kcal": round(fiber_per_100, 1),
            "sodiumPer100Kcal": round(sodium_per_100, 0),
        },
        "badges": badges[:3],
        "warnings": warnings[:2],
    }


def build_optimal_plate(
    dishes: list[dict[str, Any]],
    max_calories: float = 600.0,
    max_sodium: float = 750.0,
    min_protein: float = 35.0,
    min_fiber: float = 8.0,
) -> dict[str, Any]:
    """Select a synergistic 3-to-4 item meal plate from a hall's dishes fitting deficit, protein, fiber & low-Na goals."""
    viable = [
        d
        for d in dishes
        if d.get("nutrition", {}).get("calories") is not None
        and 35 <= (d["nutrition"]["calories"] or 0) <= max_calories * 0.72
        and (d.get("score", {}).get("total") or 0) >= 48
        and (d["nutrition"].get("sodium") or 0) <= max_sodium * 0.75
    ]

    if not viable:
        return {"items": [], "totals": {"calories": 0, "protein": 0, "fiber": 0, "sodium": 0}}

    chosen: list[dict[str, Any]] = []
    chosen_ids: set[str] = set()
    cur_cal = 0.0
    cur_prot = 0.0
    cur_fib = 0.0
    cur_sod = 0.0

    def try_pick(candidates: list[dict[str, Any]]) -> bool:
        nonlocal cur_cal, cur_prot, cur_fib, cur_sod
        for d in candidates:
            if d["id"] in chosen_ids:
                continue
            n = d["nutrition"]
            c = float(n.get("calories") or 0)
            p = float(n.get("protein") or 0)
            f = float(n.get("fiber") or 0)
            s = float(n.get("sodium") or 0)
            if cur_cal + c <= max_calories and cur_sod + s <= max_sodium:
                chosen.append(d)
                chosen_ids.add(d["id"])
                cur_cal += c
                cur_prot += p
                cur_fib += f
                cur_sod += s
                return True
        return False

    # Slot 1: Lean protein anchor (highest protein efficiency + low sodium)
    protein_anchors = sorted(
        viable,
        key=lambda d: (
            (d["nutrition"].get("protein") or 0) * 3.0
            + (d["score"]["breakdown"]["sodium"]) * 0.45
            - (d["nutrition"].get("calories") or 0) * 0.05
        ),
        reverse=True,
    )
    try_pick(protein_anchors)

    # Slot 2: High-fiber powerhouse (legumes, veggies, whole grains)
    fiber_anchors = sorted(
        viable,
        key=lambda d: (
            (d["nutrition"].get("fiber") or 0) * 8.0
            + (d["score"]["breakdown"]["sodium"]) * 0.35
            + (d["score"]["total"] or 0) * 0.3
        ),
        reverse=True,
    )
    try_pick(fiber_anchors)

    # Slot 3 & 4: Fill remaining protein/fiber gap with highest overall Fuel Score dishes
    for _ in range(2):
        need_prot = max(0.0, min_protein - cur_prot)
        need_fib = max(0.0, min_fiber - cur_fib)
        fillers = sorted(
            viable,
            key=lambda d: (
                (d["score"]["total"] or 0)
                + (d["nutrition"].get("protein") or 0) * (1.8 if need_prot > 5 else 0.4)
                + (d["nutrition"].get("fiber") or 0) * (4.0 if need_fib > 2 else 0.8)
            ),
            reverse=True,
        )
        if not try_pick(fillers):
            break

    return {
        "items": [
            {
                "id": d["id"],
                "name": d["name"],
                "hall": d["hall"],
                "station": d["station"],
                "servings": 1,
                "score": d["score"]["total"],
                "nutrition": d["nutrition"],
            }
            for d in chosen
        ],
        "totals": {
            "calories": round(cur_cal),
            "protein": round(cur_prot, 1),
            "fiber": round(cur_fib, 1),
            "sodium": round(cur_sod),
        },
    }
