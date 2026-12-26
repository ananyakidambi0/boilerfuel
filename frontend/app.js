/* BoilerFuel — Purdue Dining iOS Client App */

(() => {
  "use strict";

  const ALLERGENS_LIST = [
    "Eggs",
    "Milk",
    "Wheat",
    "Gluten",
    "Soy",
    "Peanuts",
    "Tree Nuts",
    "Fish",
    "Shellfish",
    "Sesame",
    "Coconut",
  ];

  const DEFAULT_PREFS = {
    targets: {
      calories: 1850,
      protein: 145,
      fiber: 32,
      sodium: 1800,
    },
    weights: {
      protein: 32,
      fiber: 22,
      sodium: 24,
      deficit: 14,
      ingredients: 8,
    },
    dietary: [],
    excludeAllergens: [],
  };

  const STORAGE_PREFS_KEY = "boilerfuel_prefs_v1";
  const STORAGE_PLATE_KEY = "boilerfuel_plate_v1";

  const state = {
    tab: "discover",
    dateIso: "",
    effectiveDate: "",
    fallbackUsed: false,
    meal: "",
    availableMeals: [],
    selectedHall: null, // null => All Halls
    lens: "all",
    sort: "score",
    search: "",
    rawDishes: [],
    dishes: [],
    hallRankings: [],
    loading: false,
    sheetDish: null,
    sheetServings: 1,
    prefs: loadPrefs(),
    plate: loadPlate(),
    lanUrl: "",
  };

  // ==================== STORAGE ====================

  function loadPrefs() {
    try {
      const raw = localStorage.getItem(STORAGE_PREFS_KEY);
      if (!raw) return structuredClone(DEFAULT_PREFS);
      const parsed = JSON.parse(raw);
      return {
        targets: { ...DEFAULT_PREFS.targets, ...(parsed.targets || {}) },
        weights: { ...DEFAULT_PREFS.weights, ...(parsed.weights || {}) },
        dietary: Array.isArray(parsed.dietary) ? parsed.dietary : [],
        excludeAllergens: Array.isArray(parsed.excludeAllergens) ? parsed.excludeAllergens : [],
      };
    } catch {
      return structuredClone(DEFAULT_PREFS);
    }
  }

  function savePrefs() {
    try {
      localStorage.setItem(STORAGE_PREFS_KEY, JSON.stringify(state.prefs));
    } catch {
      // ignore storage quota errors
    }
  }

  function loadPlate() {
    try {
      const raw = localStorage.getItem(STORAGE_PLATE_KEY);
      if (!raw) return [];
      const parsed = JSON.parse(raw);
      return Array.isArray(parsed) ? parsed : [];
    } catch {
      return [];
    }
  }

  function savePlate() {
    try {
      localStorage.setItem(STORAGE_PLATE_KEY, JSON.stringify(state.plate));
    } catch {
      // ignore
    }
    updatePlateBadge();
  }

  // ==================== DOM HELPERS ====================

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  let toastTimer = null;
  function showToast(msg) {
    const el = $("#iosToast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), 2300);
  }

  function tierColor(score) {
    if (score === null || score === undefined) return "#667085";
    if (score >= 78) return "#2ef2a1";
    if (score >= 62) return "#e5c175";
    if (score >= 46) return "#fbbf24";
    return "#fb7185";
  }

  function formatDateNice(isoStr) {
    if (!isoStr) return "Today";
    const [y, m, d] = isoStr.split("-").map(Number);
    if (!y || !m || !d) return isoStr;
    const dt = new Date(y, m - 1, d);
    const today = new Date();
    if (
      dt.getFullYear() === today.getFullYear() &&
      dt.getMonth() === today.getMonth() &&
      dt.getDate() === today.getDate()
    ) {
      return "Today";
    }
    return dt.toLocaleDateString("en-US", { month: "short", day: "numeric" });
  }

  // ==================== CLIENT-SIDE LIVE RE-SCORING ====================

  function clamp(v, lo = 0, hi = 100) {
    return Math.max(lo, Math.min(hi, v));
  }

  function rescoreDish(dish, weights) {
    const n = dish.nutrition || {};
    const ing = dish.ingredients || {};
    if (n.calories === null || n.calories === undefined) {
      return dish;
    }

    const totalW =
      Math.max(0, weights.protein) +
        Math.max(0, weights.fiber) +
        Math.max(0, weights.sodium) +
        Math.max(0, weights.deficit) +
        Math.max(0, weights.ingredients) || 100;

    const cal = Math.max(Number(n.calories) || 1, 1);
    const prot = Math.max(Number(n.protein) || 0, 0);
    const fib = Math.max(Number(n.fiber) || 0, 0);
    const sod = Math.max(Number(n.sodium) || 0, 0);
    const bd = dish.score?.breakdown || {
      protein: 0,
      fiber: 0,
      sodium: 0,
      deficit: 0,
      ingredients: ing.cleanScore ?? 65,
    };

    const isTiny = n.calories < 25 && prot < 2 && fib < 1.5;

    let weighted =
      (bd.protein * weights.protein +
        bd.fiber * weights.fiber +
        bd.sodium * weights.sodium +
        bd.deficit * weights.deficit +
        bd.ingredients * weights.ingredients) /
      totalW;

    let synergy = 0;
    if (prot >= 14 && sod <= 350 && n.calories <= 380) synergy += 5;
    if (fib >= 4 && sod <= 300) synergy += 4;
    if (prot >= 12 && fib >= 4) synergy += 5;

    if (sod >= 850) weighted -= 10;
    else if (sod >= 650) weighted -= 5;
    if (isTiny) weighted = Math.min(weighted, 42);

    const total = Math.round(clamp(weighted + synergy, 0, 100));
    const tier =
      total >= 78 ? "elite" : total >= 62 ? "strong" : total >= 46 ? "moderate" : "caution";

    return {
      ...dish,
      score: {
        ...dish.score,
        total,
        tier,
      },
    };
  }

  function recomputeScoresAndRankings() {
    const w = state.prefs.weights;
    state.dishes = state.rawDishes.map((d) => rescoreDish(d, w));

    // Recompute Hall Arena rankings live when weights change
    const byHall = new Map();
    for (const hr of state.hallRankings) {
      byHall.set(hr.hall, { ...hr });
    }
    const updatedRankings = [];
    for (const [hall, meta] of byHall.entries()) {
      const hDishes = state.dishes
        .filter((d) => d.hall === hall && d.score?.total !== null)
        .sort((a, b) => (b.score.total ?? -1) - (a.score.total ?? -1));
      const topSlice = hDishes.slice(0, 6);
      const hallScore = topSlice.length
        ? Math.round(topSlice.reduce((acc, d) => acc + d.score.total, 0) / topSlice.length)
        : 0;
      const eliteCount = hDishes.filter((d) => d.score.total >= 75).length;
      const spotlight = hDishes[0] || null;

      updatedRankings.push({
        ...meta,
        hallScore,
        eliteCount,
        topDish: spotlight
          ? {
              id: spotlight.id,
              name: spotlight.name,
              score: spotlight.score.total,
              calories: spotlight.nutrition.calories,
              protein: spotlight.nutrition.protein,
              fiber: spotlight.nutrition.fiber,
              sodium: spotlight.nutrition.sodium,
            }
          : null,
      });
    }
    updatedRankings.sort((a, b) => {
      if (a.open !== b.open) return a.open ? -1 : 1;
      if (b.hallScore !== a.hallScore) return b.hallScore - a.hallScore;
      return b.eliteCount - a.eliteCount;
    });
    state.hallRankings = updatedRankings;
  }

  // ==================== API FETCHING ====================

  async function loadServerInfo() {
    try {
      const res = await fetch("/api/server-info");
      if (!res.ok) return;
      const info = await res.json();
      state.lanUrl = info.lanUrl || window.location.origin;
      $("#desktopLanUrl").textContent = state.lanUrl;
      $("#mobileLanUrl").textContent = state.lanUrl;
    } catch {
      $("#desktopLanUrl").textContent = window.location.origin;
      $("#mobileLanUrl").textContent = window.location.origin;
    }
  }

  async function loadMenus({ date = "", meal = "", autoFallback = true } = {}) {
    state.loading = true;
    $("#refreshBtn").classList.add("spinning");
    renderLoadingSkeletons();

    const params = new URLSearchParams();
    if (date) params.set("date", date);
    if (meal) params.set("meal", meal);
    params.set("auto_fallback", autoFallback ? "1" : "0");

    try {
      const res = await fetch(`/api/menus?${params.toString()}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();

      state.dateIso = data.effectiveDateIso || "";
      state.effectiveDate = data.effectiveDate || "";
      state.fallbackUsed = Boolean(data.fallbackUsed);
      state.meal = data.meal || "Lunch";
      state.availableMeals = data.availableMeals || [];
      state.hallRankings = data.hallRankings || [];
      state.rawDishes = data.dishes || [];

      // Sync date chip & picker
      if (state.dateIso) {
        $("#datePicker").value = state.dateIso;
        $("#dateChipLabel").textContent = formatDateNice(state.dateIso);
      }

      // Fallback banner if dining courts are closed on requested date (e.g. Winter Break)
      const fb = $("#fallbackBanner");
      if (state.fallbackUsed) {
        $("#fallbackText").textContent = `Break / closed on ${data.requestedDate} — showing live Purdue menu from ${formatDateNice(state.dateIso)}`;
        fb.classList.remove("hidden");
      } else {
        fb.classList.add("hidden");
      }

      // If previously selected hall is closed/absent, reset to All Halls
      if (state.selectedHall && !state.hallRankings.some((h) => h.hall === state.selectedHall && h.open)) {
        state.selectedHall = null;
      }

      recomputeScoresAndRankings();
      renderMealSegments();
      renderHallCarousel();
      renderDishFeed();
      updateMagicHallLabel();
    } catch (err) {
      $("#dishFeed").innerHTML = `
        <div class="empty-state">
          <div class="empty-emoji">📡</div>
          <h4>Couldn't reach Purdue Dining</h4>
          <p>${esc(err.message || "Check your internet connection and tap Refresh.")}</p>
        </div>`;
      $("#hallCarousel").innerHTML = "";
      $("#feedCount").textContent = "Connection error";
    } finally {
      state.loading = false;
      $("#refreshBtn").classList.remove("spinning");
    }
  }

  function renderLoadingSkeletons() {
    $("#hallCarousel").innerHTML = `
      <div class="hall-card skeleton"></div>
      <div class="hall-card skeleton"></div>
      <div class="hall-card skeleton"></div>`;
    $("#dishFeed").innerHTML = `
      <div class="dish-card skeleton"></div>
      <div class="dish-card skeleton"></div>
      <div class="dish-card skeleton"></div>
      <div class="dish-card skeleton"></div>`;
    $("#feedCount").textContent = "Scanning Purdue nutrition & ingredients…";
  }

  // ==================== RENDERING: HEADER & HALL ARENA ====================

  function renderMealSegments() {
    const wrap = $("#mealSegments");
    const meals = state.availableMeals.length ? state.availableMeals : ["Breakfast", "Lunch", "Dinner"];
    wrap.innerHTML = meals
      .map(
        (m) => `
        <button
          class="meal-seg-btn ${m.toLowerCase() === state.meal.toLowerCase() ? "active" : ""}"
          data-meal="${esc(m)}"
          type="button"
          role="tab"
          aria-selected="${m.toLowerCase() === state.meal.toLowerCase()}"
        >${esc(m)}</button>`
      )
      .join("");
  }

  function renderHallCarousel() {
    const container = $("#hallCarousel");
    const allBtn = $("#allHallsBtn");
    allBtn.classList.toggle("active", state.selectedHall === null);

    if (!state.hallRankings.length) {
      container.innerHTML = `<div class="empty-state" style="width:100%"><p>No open dining halls for this date.</p></div>`;
      return;
    }

    container.innerHTML = state.hallRankings
      .map((h, idx) => {
        const isBest = idx === 0 && h.open && h.hallScore > 0;
        const isSelected = state.selectedHall === h.hall;
        const scoreCol = tierColor(h.open ? h.hallScore : null);
        const rankLabel = !h.open ? "CLOSED" : isBest ? "★ #1 BEST" : `#${idx + 1} HALL`;
        return `
          <article
            class="hall-card ${isBest ? "best-hall" : ""} ${isSelected ? "selected" : ""} ${!h.open ? "closed" : ""}"
            data-hall="${esc(h.hall)}"
            tabindex="0"
          >
            <div class="hall-top-row">
              <span class="hall-rank-pill ${isBest ? "crown" : ""}">${rankLabel}</span>
              <span class="hall-score-num" style="color:${scoreCol}">${h.open ? h.hallScore : "—"}</span>
            </div>
            <div class="hall-name">${esc(h.hall)}</div>
            <div class="hall-hours">${esc(h.hours)}</div>
            <div class="hall-stats-mini">
              <span class="hall-stat-tag mint">${h.highProteinCount} High-P</span>
              <span class="hall-stat-tag cyan">${h.highFiberCount} Fiber</span>
            </div>
            <div class="hall-top-dish">
              ${h.topDish ? `Top: ${esc(h.topDish.name)}` : `${h.dishCount} items`}
            </div>
          </article>`;
      })
      .join("");
  }

  // ==================== FILTERING & SORTING DISHES ====================

  function getFilteredDishes() {
    const q = state.search.trim().toLowerCase();
    const excludeSet = new Set(state.prefs.excludeAllergens.map((a) => a.toLowerCase()));
    const requiredDiet = state.prefs.dietary;

    let list = state.dishes.filter((d) => {
      if (state.selectedHall && d.hall !== state.selectedHall) return false;

      // Dietary requirements
      if (requiredDiet.length) {
        const dDiet = new Set((d.dietary || []).map((x) => x.toLowerCase()));
        for (const req of requiredDiet) {
          if (!dDiet.has(req.toLowerCase())) return false;
        }
      }

      // Allergen exclusions
      if (excludeSet.size) {
        for (const a of d.allergens || []) {
          if (excludeSet.has(a.toLowerCase())) return false;
        }
      }

      // Goal Lenses
      const n = d.nutrition || {};
      const cal = n.calories ?? 9999;
      const prot = n.protein ?? 0;
      const fib = n.fiber ?? 0;
      const sod = n.sodium ?? 9999;
      const protPct = d.score?.metrics?.proteinCalPct ?? 0;

      if (state.lens === "protein") {
        if (!(prot >= 14 || (prot >= 10 && protPct >= 28))) return false;
      } else if (state.lens === "fiber") {
        if (fib < 3.5) return false;
      } else if (state.lens === "low-sodium") {
        if (sod > 300 || (n.calories ?? 0) < 35) return false;
      } else if (state.lens === "deficit") {
        if (cal > 250 || cal < 30 || (prot < 5 && fib < 2.5)) return false;
      } else if (state.lens === "clean") {
        if ((d.ingredients?.cleanScore ?? 0) < 80 || (d.ingredients?.redFlags?.length ?? 0) > 0) return false;
      }

      // Search query
      if (q) {
        const hay = `${d.name} ${d.hall} ${d.station} ${d.ingredients?.raw || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }

      return true;
    });

    // Sort
    list.sort((a, b) => {
      const na = a.nutrition || {};
      const nb = b.nutrition || {};
      switch (state.sort) {
        case "protein":
          return (nb.protein ?? -1) - (na.protein ?? -1);
        case "protein-ratio":
          return (b.score?.metrics?.proteinPer100Kcal ?? -1) - (a.score?.metrics?.proteinPer100Kcal ?? -1);
        case "fiber":
          return (nb.fiber ?? -1) - (na.fiber ?? -1);
        case "sodium":
          return (na.sodium ?? 99999) - (nb.sodium ?? 99999);
        case "calories":
          return (na.calories ?? 99999) - (nb.calories ?? 99999);
        case "score":
        default: {
          const sa = a.score?.total ?? -1;
          const sb = b.score?.total ?? -1;
          if (sb !== sa) return sb - sa;
          return (nb.protein ?? 0) - (na.protein ?? 0);
        }
      }
    });

    return list;
  }

  // ==================== RENDERING: DISH FEED ====================

  function buildScoreRingSvg(score, size = 52) {
    const r = size === 52 ? 21 : 24;
    const c = 2 * Math.PI * r;
    const pct = score === null || score === undefined ? 0 : clamp(score, 0, 100) / 100;
    const offset = c * (1 - pct);
    const stroke = tierColor(score);
    const center = size / 2;
    return `
      <div class="score-ring" style="width:${size}px;height:${size}px;">
        <svg viewBox="0 0 ${size} ${size}" style="width:${size}px;height:${size}px;">
          <circle class="ring-track" cx="${center}" cy="${center}" r="${r}"/>
          <circle class="ring-fill" cx="${center}" cy="${center}" r="${r}"
            stroke="${stroke}"
            stroke-dasharray="${c.toFixed(1)}"
            stroke-dashoffset="${offset.toFixed(1)}"/>
        </svg>
        <span class="score-ring-val" style="color:${stroke}">${score ?? "—"}</span>
      </div>`;
  }

  function renderDishFeed() {
    const feed = $("#dishFeed");
    const filtered = getFilteredDishes();
    const hallLabel = state.selectedHall ? state.selectedHall : "All 5 Halls";
    $("#feedCount").textContent = `${filtered.length} dishes • ${hallLabel}`;

    if (!filtered.length) {
      feed.innerHTML = `
        <div class="empty-state">
          <div class="empty-emoji">🥗</div>
          <h4>No matching dishes</h4>
          <p>Try switching the Goal Lens, clearing search, or choosing another Purdue Dining Court or active date.</p>
        </div>`;
      return;
    }

    // Render top 80 dishes cleanly for silky iOS scrolling
    const visible = filtered.slice(0, 80);
    feed.innerHTML = visible
      .map((d) => {
        const n = d.nutrition || {};
        const s = d.score || {};
        const cal = n.calories !== null && n.calories !== undefined ? Math.round(n.calories) : "—";
        const prot = n.protein !== null && n.protein !== undefined ? `${Math.round(n.protein)}g` : "—";
        const fib = n.fiber !== null && n.fiber !== undefined ? `${n.fiber}g` : "—";
        const sodVal = n.sodium !== null && n.sodium !== undefined ? Math.round(n.sodium) : null;
        const sod = sodVal !== null ? `${sodVal}mg` : "—";

        const protClass = (n.protein ?? 0) >= 15 ? "good" : "";
        const fibClass = (n.fiber ?? 0) >= 4 ? "fiber-good" : "";
        const sodClass =
          sodVal === null ? "" : sodVal <= 220 ? "good" : sodVal <= 500 ? "" : sodVal <= 700 ? "warn" : "danger";
        const calClass = n.calories !== null && n.calories <= 240 && ((n.protein ?? 0) >= 10 || (n.fiber ?? 0) >= 3) ? "good" : "";

        const badgesHtml = [
          ...(s.badges || []).map((b) => {
            const cls =
              b === "High Fiber" ? "cyan" : b === "Deficit Hero" ? "gold" : "";
            return `<span class="dish-badge ${cls}">${esc(b)}</span>`;
          }),
          ...(s.warnings || []).map(
            (w) => `<span class="dish-badge coral">⚠ ${esc(w)}</span>`
          ),
        ].join("");

        return `
          <article class="dish-card tier-${esc(s.tier || "moderate")}" data-dish-id="${esc(d.id)}" data-dish-hall="${esc(d.hall)}">
            <div class="dish-card-main">
              ${buildScoreRingSvg(s.total, 52)}
              <div class="dish-info">
                <div class="dish-title-row">
                  <h3 class="dish-name">${esc(d.name)}</h3>
                  <button
                    class="quick-add-btn"
                    type="button"
                    data-quick-add="${esc(d.id)}"
                    data-quick-hall="${esc(d.hall)}"
                    aria-label="Add ${esc(d.name)} to plate"
                    title="Add to My Plate"
                  >+</button>
                </div>
                <div class="dish-loc-line">
                  <span class="dish-hall-tag">${esc(d.hall)}</span>
                  <span>•</span>
                  <span>${esc(d.station)}</span>
                  <span>•</span>
                  <span>${esc(n.servingSize || "1 svg")}</span>
                </div>
              </div>
            </div>

            <div class="macro-strip">
              <div class="macro-cell ${calClass}">
                <span class="m-val">${cal}</span>
                <span class="m-lbl">kcal</span>
              </div>
              <div class="macro-cell ${protClass}">
                <span class="m-val">${prot}</span>
                <span class="m-lbl">Protein</span>
              </div>
              <div class="macro-cell ${fibClass}">
                <span class="m-val">${fib}</span>
                <span class="m-lbl">Fiber</span>
              </div>
              <div class="macro-cell ${sodClass}">
                <span class="m-val">${sod}</span>
                <span class="m-lbl">Sodium</span>
              </div>
            </div>

            ${badgesHtml ? `<div class="dish-badges-row">${badgesHtml}</div>` : ""}
          </article>`;
      })
      .join("");
  }

  // ==================== DISH X-RAY BOTTOM SHEET ====================

  function openDishSheet(dish) {
    state.sheetDish = dish;
    state.sheetServings = 1;
    renderDishSheet();
    $("#sheetBackdrop").classList.remove("hidden");
  }

  function closeDishSheet() {
    $("#sheetBackdrop").classList.add("hidden");
    state.sheetDish = null;
  }

  function renderDishSheet() {
    const d = state.sheetDish;
    if (!d) return;
    const n = d.nutrition || {};
    const s = d.score || {};
    const ing = d.ingredients || {};
    const mult = state.sheetServings;

    const bd = s.breakdown || {};
    const breakdownRows = [
      { label: "High Protein", val: bd.protein ?? 0, color: "#2ef2a1" },
      { label: "High Fiber", val: bd.fiber ?? 0, color: "#38bdf8" },
      { label: "Low Sodium", val: bd.sodium ?? 0, color: (bd.sodium ?? 0) < 45 ? "#fb7185" : "#2ef2a1" },
      { label: "Calorie Deficit", val: bd.deficit ?? 0, color: "#e5c175" },
      { label: "Clean Label", val: bd.ingredients ?? 0, color: "#a78bfa" },
    ];

    // Macro energy percentages
    const pCal = (n.protein || 0) * 4;
    const cCal = (n.carbs || 0) * 4;
    const fCal = (n.totalFat || 0) * 9;
    const totMacroCal = pCal + cCal + fCal || 1;
    const pPct = Math.round((pCal / totMacroCal) * 100);
    const cPct = Math.round((cCal / totMacroCal) * 100);
    const fPct = Math.max(0, 100 - pPct - cPct);

    const verdictColor =
      (ing.cleanScore ?? 65) >= 82
        ? "background:var(--mint-soft);color:var(--mint);"
        : (ing.cleanScore ?? 65) >= 62
        ? "background:var(--amber-soft);color:var(--amber);"
        : "background:var(--coral-soft);color:var(--coral);";

    const tokensHtml = (ing.tokens || []).length
      ? ing.tokens
          .map(
            (t) =>
              `<span class="ing-chip ${esc(t.status)}" title="${esc(t.note || "")}">${
                t.status === "flag" ? "⚠ " : t.status === "clean" ? "✦ " : ""
              }${esc(t.text)}</span>`
          )
          .join("")
      : `<span class="ing-chip">Ingredients not published by Purdue for this item.</span>`;

    const redFlagsHtml = (ing.redFlags || []).length
      ? `<div class="flag-reasons">
          ${ing.redFlags
            .map(
              (f) => `<div class="flag-reason-item"><strong>${esc(f.label)}:</strong> ${esc(f.reason)}</div>`
            )
            .join("")}
         </div>`
      : "";

    const scaledCal = n.calories !== null ? Math.round(n.calories * mult) : 0;
    const scaledProt = n.protein !== null ? (n.protein * mult).toFixed(1).replace(/\.0$/, "") : "0";
    const scaledFib = n.fiber !== null ? (n.fiber * mult).toFixed(1).replace(/\.0$/, "") : "0";
    const scaledSod = n.sodium !== null ? Math.round(n.sodium * mult) : 0;

    const factsRows = [
      { name: "Serving Size", val: `${n.servingSize || "1 serving"} × ${mult}`, bold: true },
      { name: "Calories", val: `${scaledCal} kcal`, bold: true },
      { name: "Protein", val: `${scaledProt}g`, bold: true },
      { name: "Dietary Fiber", val: `${scaledFib}g`, bold: true },
      { name: "Sodium", val: `${scaledSod}mg`, bold: true },
      { name: "Total Fat", val: n.totalFat !== null ? `${(n.totalFat * mult).toFixed(1)}g` : "—" },
      { name: "Saturated Fat", val: n.saturatedFat !== null ? `${(n.saturatedFat * mult).toFixed(1)}g` : "—" },
      { name: "Total Carbohydrate", val: n.carbs !== null ? `${(n.carbs * mult).toFixed(1)}g` : "—" },
      { name: "Total Sugars", val: n.sugar !== null ? `${(n.sugar * mult).toFixed(1)}g` : "—" },
      { name: "Added Sugars", val: n.addedSugar !== null ? `${(n.addedSugar * mult).toFixed(1)}g` : "—" },
      { name: "Cholesterol", val: n.cholesterol !== null ? `${Math.round(n.cholesterol * mult)}mg` : "—" },
    ];

    const allergensHtml = (d.allergens || []).length
      ? d.allergens.map((a) => `<span class="dish-badge coral">${esc(a)}</span>`).join("")
      : `<span class="dish-badge">No major allergens listed</span>`;

    const dietaryHtml = (d.dietary || [])
      .map((t) => `<span class="dish-badge cyan">${esc(t)}</span>`)
      .join("");

    $("#sheetContent").innerHTML = `
      <div class="sheet-header">
        ${buildScoreRingSvg(s.total, 58)}
        <div class="sheet-title-wrap">
          <h3 id="sheetDishTitle">${esc(d.name)}</h3>
          <div class="sheet-sub">${esc(d.hall)} Dining Court • ${esc(d.station)}</div>
        </div>
        <button class="sheet-close-btn" id="closeSheetBtn" type="button" aria-label="Close">✕</button>
      </div>

      <div class="macro-strip">
        <div class="macro-cell">
          <span class="m-val">${scaledCal}</span>
          <span class="m-lbl">kcal</span>
        </div>
        <div class="macro-cell good">
          <span class="m-val">${scaledProt}g</span>
          <span class="m-lbl">${s.metrics?.proteinCalPct ?? 0}% Cal</span>
        </div>
        <div class="macro-cell fiber-good">
          <span class="m-val">${scaledFib}g</span>
          <span class="m-lbl">Fiber</span>
        </div>
        <div class="macro-cell ${scaledSod > 550 ? "danger" : scaledSod <= 250 ? "good" : "warn"}">
          <span class="m-val">${scaledSod}mg</span>
          <span class="m-lbl">Sodium</span>
        </div>
      </div>

      <div class="sheet-section">
        <div class="sheet-sec-label">
          <span>GOAL SCORE BREAKDOWN</span>
          <span>Fuel Score ${s.total ?? "—"}/100</span>
        </div>
        <div class="breakdown-list">
          ${breakdownRows
            .map(
              (r) => `
              <div class="bd-row">
                <span>${r.label}</span>
                <div class="bd-bar-track">
                  <div class="bd-bar-fill" style="width:${r.val}%;background:${r.color};"></div>
                </div>
                <span class="bd-val" style="color:${r.color}">${r.val}</span>
              </div>`
            )
            .join("")}
        </div>
      </div>

      <div class="sheet-section">
        <div class="sheet-sec-label"><span>MACRO ENERGY SPLIT</span></div>
        <div class="energy-bar">
          <div class="energy-seg p" style="width:${pPct}%"></div>
          <div class="energy-seg c" style="width:${cPct}%"></div>
          <div class="energy-seg f" style="width:${fPct}%"></div>
        </div>
        <div class="energy-legend">
          <span class="mint-text">Protein ${pPct}%</span>
          <span class="cyan-text">Carbs ${cPct}%</span>
          <span class="gold-text">Fat ${fPct}%</span>
        </div>
      </div>

      <div class="sheet-section">
        <div class="sheet-sec-label">
          <span>INGREDIENT X-RAY (${ing.ingredientCount || 0} ITEMS)</span>
          <span class="xray-verdict" style="${verdictColor}">${esc(ing.verdict || "Unlisted")}</span>
        </div>
        <div class="xray-tokens">${tokensHtml}</div>
        ${redFlagsHtml}
      </div>

      <div class="sheet-section">
        <div class="sheet-sec-label"><span>ALLERGENS &amp; DIETARY</span></div>
        <div class="dish-badges-row">${dietaryHtml}${allergensHtml}</div>
      </div>

      <div class="sheet-section">
        <div class="sheet-sec-label"><span>NUTRITION FACTS (PURDUE HFS)</span></div>
        <div class="facts-table">
          ${factsRows
            .map(
              (r) => `
              <div class="fact-row ${r.bold ? "bold" : ""}">
                <span>${esc(r.name)}</span>
                <span>${esc(r.val)}</span>
              </div>`
            )
            .join("")}
        </div>
      </div>

      <div class="sheet-cta-bar">
        <div class="serving-picks">
          ${[0.5, 1, 1.5, 2]
            .map(
              (m) => `
              <button class="serving-pill ${mult === m ? "active" : ""}" data-mult="${m}" type="button">
                ${m}×
              </button>`
            )
            .join("")}
        </div>
        <button class="primary-cta-btn" id="sheetAddPlateBtn" type="button">
          Add to My Plate • ${scaledCal} kcal • ${scaledProt}g P
        </button>
      </div>
    `;

    $("#closeSheetBtn").addEventListener("click", closeDishSheet);
    $$(".serving-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.sheetServings = parseFloat(btn.dataset.mult);
        renderDishSheet();
      });
    });
    $("#sheetAddPlateBtn").addEventListener("click", () => {
      addToPlate(d, state.sheetServings);
      closeDishSheet();
    });
  }

  // ==================== PLATE BUILDER & TRACKER ====================

  function addToPlate(dish, servings = 1) {
    const existing = state.plate.find((item) => item.id === dish.id && item.hall === dish.hall);
    if (existing) {
      existing.servings = Math.round((existing.servings + servings) * 10) / 10;
    } else {
      state.plate.push({
        id: dish.id,
        name: dish.name,
        hall: dish.hall,
        station: dish.station,
        servings,
        score: dish.score?.total ?? null,
        nutrition: dish.nutrition || {},
      });
    }
    savePlate();
    renderPlateTab();
    showToast(`Added ${dish.name} (${servings}×) to Plate`);
  }

  function updatePlateBadge() {
    const badge = $("#plateTabBadge");
    const count = state.plate.length;
    badge.textContent = count;
    badge.classList.toggle("hidden", count === 0);
  }

  function updateMagicHallLabel() {
    const best = state.selectedHall || (state.hallRankings.find((h) => h.open)?.hall) || "Purdue Dining";
    $("#magicHallLabel").textContent = best;
  }

  function buildTelemetryRing(pct, color) {
    const r = 19;
    const c = 2 * Math.PI * r;
    const clamped = clamp(pct, 0, 100) / 100;
    const offset = c * (1 - clamped);
    return `
      <div class="tel-ring">
        <svg viewBox="0 0 48 48">
          <circle cx="24" cy="24" r="${r}" fill="none" stroke="rgba(255,255,255,0.08)" stroke-width="4.5"/>
          <circle cx="24" cy="24" r="${r}" fill="none" stroke="${color}" stroke-width="4.5"
            stroke-linecap="round" stroke-dasharray="${c.toFixed(1)}" stroke-dashoffset="${offset.toFixed(1)}"/>
        </svg>
        <span class="tel-ring-pct" style="color:${color}">${Math.round(pct)}%</span>
      </div>`;
  }

  function renderPlateTab() {
    const t = state.prefs.targets;
    let totCal = 0;
    let totProt = 0;
    let totFib = 0;
    let totSod = 0;

    for (const item of state.plate) {
      const m = item.servings || 1;
      const n = item.nutrition || {};
      totCal += (n.calories || 0) * m;
      totProt += (n.protein || 0) * m;
      totFib += (n.fiber || 0) * m;
      totSod += (n.sodium || 0) * m;
    }

    const calPct = (totCal / (t.calories || 1850)) * 100;
    const protPct = (totProt / (t.protein || 145)) * 100;
    const fibPct = (totFib / (t.fiber || 32)) * 100;
    const sodPct = (totSod / (t.sodium || 1800)) * 100;

    const calLeft = Math.round(t.calories - totCal);
    const sodOver = totSod > t.sodium;

    $("#telemetryGrid").innerHTML = `
      <div class="telemetry-card ${calLeft < 0 ? "over-cap" : ""}">
        ${buildTelemetryRing(calPct, calLeft < 0 ? "#fb7185" : "#e5c175")}
        <div class="tel-meta">
          <div class="tel-label">Calories</div>
          <div class="tel-val">${Math.round(totCal)}</div>
          <div class="tel-sub">${calLeft >= 0 ? `${calLeft} left` : `${Math.abs(calLeft)} over`}</div>
        </div>
      </div>

      <div class="telemetry-card">
        ${buildTelemetryRing(protPct, "#2ef2a1")}
        <div class="tel-meta">
          <div class="tel-label">Protein</div>
          <div class="tel-val">${totProt.toFixed(0)}g</div>
          <div class="tel-sub">Goal ${t.protein}g</div>
        </div>
      </div>

      <div class="telemetry-card">
        ${buildTelemetryRing(fibPct, "#38bdf8")}
        <div class="tel-meta">
          <div class="tel-label">Fiber</div>
          <div class="tel-val">${totFib.toFixed(1)}g</div>
          <div class="tel-sub">Goal ${t.fiber}g</div>
        </div>
      </div>

      <div class="telemetry-card ${sodOver ? "over-cap" : ""}">
        ${buildTelemetryRing(sodPct, sodPct > 85 ? "#fb7185" : sodPct > 65 ? "#fbbf24" : "#2ef2a1")}
        <div class="tel-meta">
          <div class="tel-label">Sodium</div>
          <div class="tel-val">${Math.round(totSod)}mg</div>
          <div class="tel-sub">Cap ${t.sodium}mg</div>
        </div>
      </div>`;

    $("#plateCountLabel").textContent = `${state.plate.length} ${state.plate.length === 1 ? "item" : "items"}`;
    const listEl = $("#plateList");

    if (!state.plate.length) {
      listEl.innerHTML = `
        <div class="empty-state">
          <div class="empty-emoji">🍽️</div>
          <h4>Your plate is empty</h4>
          <p>Tap <strong>+</strong> on any dish in Discover, or hit <strong>Generate Optimal Plate</strong> above to auto-build a deficit meal.</p>
        </div>`;
      return;
    }

    listEl.innerHTML = state.plate
      .map((item, idx) => {
        const m = item.servings || 1;
        const n = item.nutrition || {};
        return `
          <div class="plate-item">
            <div class="plate-item-info">
              <div class="plate-item-name">${esc(item.name)}</div>
              <div class="plate-item-macros">
                <span class="gold-text">${esc(item.hall)}</span> •
                ${Math.round((n.calories || 0) * m)} kcal •
                <span class="mint-text">${((n.protein || 0) * m).toFixed(0)}g P</span> •
                <span class="cyan-text">${((n.fiber || 0) * m).toFixed(1)}g F</span> •
                ${Math.round((n.sodium || 0) * m)}mg Na
              </div>
            </div>
            <div class="qty-stepper">
              <button class="qty-btn" data-plate-dec="${idx}" type="button">−</button>
              <span class="qty-val">${m}×</span>
              <button class="qty-btn" data-plate-inc="${idx}" type="button">+</button>
            </div>
          </div>`;
      })
      .join("");
  }

  async function generateOptimalPlate() {
    const targetHall =
      state.selectedHall || (state.hallRankings.find((h) => h.open)?.hall) || null;
    const pool = targetHall
      ? state.dishes.filter((d) => d.hall === targetHall)
      : state.dishes;

    if (!pool.length) {
      showToast("No open dishes loaded to build a plate");
      return;
    }

    const mealCalCap = Math.max(420, Math.round(state.prefs.targets.calories * 0.34));
    const mealSodCap = Math.max(450, Math.round(state.prefs.targets.sodium * 0.42));
    const mealProtMin = Math.max(25, Math.round(state.prefs.targets.protein * 0.3));
    const mealFibMin = Math.max(6, Math.round(state.prefs.targets.fiber * 0.3));

    try {
      const res = await fetch("/api/optimize-plate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          dishes: pool,
          maxCalories: mealCalCap,
          maxSodium: mealSodCap,
          minProtein: mealProtMin,
          minFiber: mealFibMin,
        }),
      });
      const result = await res.json();
      if (!result.items || !result.items.length) {
        showToast("Couldn't fit a combo under strict limits");
        return;
      }
      state.plate = result.items;
      savePlate();
      renderPlateTab();
      showToast(
        `Built ${result.totals.calories} kcal plate • ${result.totals.protein}g P • ${result.totals.fiber}g F`
      );
    } catch {
      showToast("Plate optimizer failed");
    }
  }

  // ==================== GOALS TAB ====================

  function renderGoalsControls() {
    const { targets, weights, dietary, excludeAllergens } = state.prefs;
    $("#targetCalories").value = targets.calories;
    $("#targetProtein").value = targets.protein;
    $("#targetFiber").value = targets.fiber;
    $("#targetSodium").value = targets.sodium;

    const totalW =
      weights.protein + weights.fiber + weights.sodium + weights.deficit + weights.ingredients || 100;
    const pct = (v) => `${Math.round((v / totalW) * 100)}%`;

    $("#weightProtein").value = weights.protein;
    $("#weightSodium").value = weights.sodium;
    $("#weightFiber").value = weights.fiber;
    $("#weightDeficit").value = weights.deficit;
    $("#weightIngredients").value = weights.ingredients;

    $("#valProtein").textContent = pct(weights.protein);
    $("#valSodium").textContent = pct(weights.sodium);
    $("#valFiber").textContent = pct(weights.fiber);
    $("#valDeficit").textContent = pct(weights.deficit);
    $("#valIngredients").textContent = pct(weights.ingredients);

    $$("#dietaryFilters .filter-toggle").forEach((btn) => {
      btn.classList.toggle("diet-active", dietary.includes(btn.dataset.diet));
    });

    $("#allergenFilters").innerHTML = ALLERGENS_LIST.map(
      (a) => `
      <button
        class="filter-toggle ${excludeAllergens.includes(a) ? "active" : ""}"
        data-allergen="${esc(a)}"
        type="button"
      >No ${esc(a)}</button>`
    ).join("");
  }

  // ==================== NAVIGATION & EVENTS ====================

  function switchTab(target) {
    state.tab = target;
    $$(".tab-view").forEach((el) => el.classList.toggle("active", el.dataset.tab === target));
    $$(".tab-btn").forEach((btn) => btn.classList.toggle("active", btn.dataset.target === target));
    $("#mealSegmentWrap").classList.toggle("hidden", target !== "discover");
    $("#appMain").scrollTop = 0;
    if (target === "plate") {
      updateMagicHallLabel();
      renderPlateTab();
    } else if (target === "goals") {
      renderGoalsControls();
    }
  }

  function wireEvents() {
    // Bottom tab bar
    $$(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.target));
    });

    // Desktop frame toggle
    $("#toggleFrameBtn").addEventListener("click", () => {
      const stage = $(".desktop-stage");
      const isFull = stage.classList.toggle("full-width");
      $("#toggleFrameBtn").textContent = isFull ? "Switch to iPhone Frame" : "Switch to Full-Width View";
    });

    // Copy LAN URL buttons
    const copyUrl = () => {
      const url = state.lanUrl || window.location.origin;
      navigator.clipboard?.writeText(url).then(() => showToast("iPhone URL copied!"));
    };
    $("#desktopCopyUrlBtn").addEventListener("click", copyUrl);
    $("#mobileCopyUrlBtn").addEventListener("click", copyUrl);

    // Date picker
    $("#datePicker").addEventListener("change", (e) => {
      const val = e.target.value;
      if (val) {
        loadMenus({ date: val, meal: state.meal, autoFallback: false });
      }
    });

    // Refresh
    $("#refreshBtn").addEventListener("click", () => {
      loadMenus({ date: state.dateIso, meal: state.meal, autoFallback: !state.dateIso });
    });

    // Meal period segments
    $("#mealSegments").addEventListener("click", (e) => {
      const btn = e.target.closest(".meal-seg-btn");
      if (!btn || btn.dataset.meal === state.meal) return;
      loadMenus({ date: state.dateIso, meal: btn.dataset.meal, autoFallback: false });
    });

    // Hall Arena selection
    $("#hallCarousel").addEventListener("click", (e) => {
      const card = e.target.closest(".hall-card[data-hall]");
      if (!card) return;
      const hall = card.dataset.hall;
      state.selectedHall = state.selectedHall === hall ? null : hall;
      renderHallCarousel();
      renderDishFeed();
      updateMagicHallLabel();
    });

    $("#allHallsBtn").addEventListener("click", () => {
      state.selectedHall = null;
      renderHallCarousel();
      renderDishFeed();
      updateMagicHallLabel();
    });

    // Goal lenses
    $("#lensStrip").addEventListener("click", (e) => {
      const btn = e.target.closest(".lens-chip");
      if (!btn) return;
      state.lens = btn.dataset.lens;
      $$(".lens-chip").forEach((c) => c.classList.toggle("active", c === btn));
      renderDishFeed();
    });

    // Search
    const searchInput = $("#dishSearch");
    const clearBtn = $("#clearSearchBtn");
    searchInput.addEventListener("input", () => {
      state.search = searchInput.value;
      clearBtn.classList.toggle("hidden", !state.search);
      renderDishFeed();
    });
    clearBtn.addEventListener("click", () => {
      searchInput.value = "";
      state.search = "";
      clearBtn.classList.add("hidden");
      renderDishFeed();
    });

    // Sort
    $("#sortSelect").addEventListener("change", (e) => {
      state.sort = e.target.value;
      renderDishFeed();
    });

    // Dish feed clicks (Quick Add vs Open X-Ray Sheet)
    $("#dishFeed").addEventListener("click", (e) => {
      const quickBtn = e.target.closest("[data-quick-add]");
      if (quickBtn) {
        e.stopPropagation();
        const dish = state.dishes.find(
          (d) => d.id === quickBtn.dataset.quickAdd && d.hall === quickBtn.dataset.quickHall
        );
        if (dish) addToPlate(dish, 1);
        return;
      }
      const card = e.target.closest(".dish-card[data-dish-id]");
      if (!card) return;
      const dish = state.dishes.find(
        (d) => d.id === card.dataset.dishId && d.hall === card.dataset.dishHall
      );
      if (dish) openDishSheet(dish);
    });

    // Close bottom sheet
    $("#sheetBackdrop").addEventListener("click", (e) => {
      if (e.target === $("#sheetBackdrop")) closeDishSheet();
    });
    $("#sheetHandle").addEventListener("click", closeDishSheet);

    // Plate controls
    $("#clearPlateBtn").addEventListener("click", () => {
      state.plate = [];
      savePlate();
      renderPlateTab();
      showToast("Plate cleared");
    });

    $("#autoBuildPlateBtn").addEventListener("click", generateOptimalPlate);

    $("#plateList").addEventListener("click", (e) => {
      const inc = e.target.closest("[data-plate-inc]");
      const dec = e.target.closest("[data-plate-dec]");
      if (inc) {
        const idx = Number(inc.dataset.plateInc);
        state.plate[idx].servings = Math.round((state.plate[idx].servings + 0.5) * 10) / 10;
        savePlate();
        renderPlateTab();
      } else if (dec) {
        const idx = Number(dec.dataset.plateDec);
        const next = Math.round((state.plate[idx].servings - 0.5) * 10) / 10;
        if (next <= 0) state.plate.splice(idx, 1);
        else state.plate[idx].servings = next;
        savePlate();
        renderPlateTab();
      }
    });

    // Goal target inputs
    const bindTarget = (id, key) => {
      $(id).addEventListener("change", (e) => {
        const val = Number(e.target.value);
        if (val > 0) {
          state.prefs.targets[key] = val;
          savePrefs();
          renderPlateTab();
        }
      });
    };
    bindTarget("#targetCalories", "calories");
    bindTarget("#targetProtein", "protein");
    bindTarget("#targetFiber", "fiber");
    bindTarget("#targetSodium", "sodium");

    // Weight sliders (instant live re-ranking!)
    const bindSlider = (id, key) => {
      $(id).addEventListener("input", (e) => {
        state.prefs.weights[key] = Number(e.target.value);
        savePrefs();
        renderGoalsControls();
        recomputeScoresAndRankings();
        renderHallCarousel();
        renderDishFeed();
      });
    };
    bindSlider("#weightProtein", "protein");
    bindSlider("#weightSodium", "sodium");
    bindSlider("#weightFiber", "fiber");
    bindSlider("#weightDeficit", "deficit");
    bindSlider("#weightIngredients", "ingredients");

    // Dietary toggles
    $("#dietaryFilters").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-diet]");
      if (!btn) return;
      const diet = btn.dataset.diet;
      const idx = state.prefs.dietary.indexOf(diet);
      if (idx >= 0) state.prefs.dietary.splice(idx, 1);
      else state.prefs.dietary.push(diet);
      savePrefs();
      renderGoalsControls();
      renderDishFeed();
    });

    // Allergen toggles
    $("#allergenFilters").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-allergen]");
      if (!btn) return;
      const allergen = btn.dataset.allergen;
      const idx = state.prefs.excludeAllergens.indexOf(allergen);
      if (idx >= 0) state.prefs.excludeAllergens.splice(idx, 1);
      else state.prefs.excludeAllergens.push(allergen);
      savePrefs();
      renderGoalsControls();
      renderDishFeed();
    });

    // Reset goals
    $("#resetGoalsBtn").addEventListener("click", () => {
      state.prefs = structuredClone(DEFAULT_PREFS);
      savePrefs();
      renderGoalsControls();
      recomputeScoresAndRankings();
      renderHallCarousel();
      renderDishFeed();
      renderPlateTab();
      showToast("Goals reset to Deficit + Protein + Fiber + Low Na");
    });
  }

  // ==================== BOOT ====================

  function init() {
    wireEvents();
    updatePlateBadge();
    renderGoalsControls();
    loadServerInfo();
    loadMenus({ autoFallback: true });
  }

  init();
})();
