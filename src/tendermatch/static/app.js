// Tender Match front end. Plain JS, no build step.
// All server data is inserted with textContent, never innerHTML.
"use strict";

(() => {
  const STORE_CURRENT = "otm:v1:current";
  const STORE_SAVED = "otm:v1:searches";
  const $ = (id) => document.getElementById(id);

  let meta = null;
  let state = { cpv_codes: [], countries: [], keywords: [], certifications: [], days: 14 };
  let results = null;
  let filter = "all";
  let mapCountry = null;  // results filtered to one country from the map
  let dots = null;  // dot-matrix map of Europe
  let coverage = null;  // /api/coverage
  let activeSaved = null;
  let suggestIndex = -1;

  // ---------- small helpers ----------
  function el(tag, attrs = {}, ...children) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = v;
      else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
      else node.setAttribute(k, v === true ? "" : v);
    }
    for (const c of children.flat()) {
      if (c === null || c === undefined || c === false) continue;
      node.append(c instanceof Node ? c : document.createTextNode(String(c)));
    }
    return node;
  }

  function toast(message) {
    const t = $("toast");
    t.textContent = message;
    t.hidden = false;
    clearTimeout(toast.timer);
    toast.timer = setTimeout(() => { t.hidden = true; }, 2400);
  }

  function readJSON(key, fallback) {
    try { return JSON.parse(localStorage.getItem(key)) ?? fallback; } catch { return fallback; }
  }
  function writeJSON(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* private mode */ }
  }

  function encodeShare(obj) {
    const bytes = new TextEncoder().encode(JSON.stringify(obj));
    let bin = "";
    bytes.forEach((b) => { bin += String.fromCharCode(b); });
    return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }
  function decodeShare(s) {
    const bin = atob(s.replace(/-/g, "+").replace(/_/g, "/"));
    const bytes = Uint8Array.from(bin, (c) => c.charCodeAt(0));
    return JSON.parse(new TextDecoder().decode(bytes));
  }

  function sanitize(s) {
    const list = (v) => (Array.isArray(v) ? v.filter((x) => typeof x === "string") : []);
    return {
      name: typeof s.name === "string" ? s.name.slice(0, 60) : undefined,
      cpv_codes: list(s.cpv_codes).filter((c) => /^\d{8}$/.test(c)).slice(0, 30),
      countries: list(s.countries).filter((c) => c in meta.countries),
      keywords: list(s.keywords).map((k) => k.slice(0, 60)).slice(0, 30),
      certifications: list(s.certifications).filter((c) => meta.certifications.some((r) => r.id === c)),
      days: meta.days.includes(s.days) ? s.days : 14,
    };
  }

  function persist() {
    writeJSON(STORE_CURRENT, state);
  }

  // ---------- form rendering ----------
  let cpvExpanded = false;
  const CPV_FOLD = 4;

  function renderCpvChips() {
    const box = $("cpv-chips");
    const codes = state.cpv_codes;
    const visible = cpvExpanded || codes.length <= CPV_FOLD + 1 ? codes : codes.slice(0, CPV_FOLD);
    const chips = visible.map((code) =>
      el("span", { class: "chip" },
        el("span", { class: "code", text: code }),
        meta.cpv[code] ? el("span", { class: "label", text: meta.cpv[code] }) : null,
        el("button", {
          type: "button", "aria-label": `Remove ${code}`, text: "×",
          onclick: () => { state.cpv_codes = state.cpv_codes.filter((c) => c !== code); changed(); },
        })));
    if (codes.length > CPV_FOLD + 1) {
      chips.push(el("button", {
        type: "button", class: "chip more-chip", "aria-expanded": String(cpvExpanded),
        text: cpvExpanded ? "Show less" : `+${codes.length - CPV_FOLD} more`,
        onclick: () => { cpvExpanded = !cpvExpanded; renderCpvChips(); },
      }));
    }
    box.replaceChildren(...chips);
  }

  function renderKeywordChips() {
    $("kw-chips").replaceChildren(...state.keywords.map((k) =>
      el("span", { class: "chip" },
        el("span", { text: k }),
        el("button", {
          type: "button", "aria-label": `Remove ${k}`, text: "×",
          onclick: () => { state.keywords = state.keywords.filter((x) => x !== k); changed(); },
        }))));
    $("kw-count").textContent = state.keywords.length ? String(state.keywords.length) : "";
  }

  function renderToggles(containerId, items, selected, countId, allLabel) {
    const box = $(containerId);
    box.replaceChildren(...items.map(([id, label]) =>
      el("button", {
        type: "button", class: "toggle", "aria-pressed": String(selected.includes(id)), text: label,
        onclick: () => {
          const i = selected.indexOf(id);
          if (i >= 0) selected.splice(i, 1); else selected.push(id);
          changed();
        },
      })));
    $(countId).textContent = selected.length ? String(selected.length) : allLabel;
  }

  function renderDays() {
    $("days").replaceChildren(
      ...meta.days.map((d) => el("button", {
        type: "button", role: "radio", "aria-checked": String(state.days === d),
        text: `${d} days`,
        onclick: () => { state.days = d; changed(); },
      })));
  }

  function renderSaved() {
    const saved = readJSON(STORE_SAVED, []);
    $("saved").hidden = saved.length === 0;
    $("saved-list").replaceChildren(...saved.map((s, i) =>
      el("span", { class: "saved-pill" + (activeSaved === i ? " active" : "") },
        el("button", {
          type: "button", class: "load", text: s.name || `Search ${i + 1}`,
          onclick: () => { state = sanitize(s); activeSaved = i; changed(); runSearch(); },
        }),
        el("button", {
          type: "button", class: "remove", "aria-label": `Delete ${s.name}`, text: "×",
          onclick: () => {
            const list = readJSON(STORE_SAVED, []);
            list.splice(i, 1);
            writeJSON(STORE_SAVED, list);
            activeSaved = null;
            renderSaved();
          },
        }))));
  }

  function renderForm() {
    renderCpvChips();
    renderKeywordChips();
    renderToggles("country-toggles", Object.entries(meta.countries), state.countries, "country-count", "All");
    renderToggles("cert-toggles", meta.certifications.map((r) => [r.id, r.label]),
      state.certifications, "cert-count", "");
    renderDays();
    renderSaved();
  }

  function changed() {
    persist();
    renderForm();
    renderMap();
  }

  // ---------- CPV autocomplete ----------
  function cpvMatches(query) {
    const q = query.trim().toLowerCase();
    if (!q) return [];
    const digits = q.replace(/[^0-9]/g, "");
    const words = q.split(/\s+/).filter(Boolean);
    const out = Object.entries(meta.cpv).filter(([code, label]) => {
      if (state.cpv_codes.includes(code)) return false;
      if (/^\d+$/.test(q.replace(/[\s-]/g, ""))) return code.startsWith(digits);
      const l = label.toLowerCase();
      return words.every((w) => l.includes(w));
    }).slice(0, 8);
    const raw = digits.slice(0, 8);
    if (raw.length === 8 && !meta.cpv[raw] && !state.cpv_codes.includes(raw)) out.unshift([raw, "Add this code"]);
    return out;
  }

  function renderSuggest() {
    const list = $("cpv-suggest");
    const items = cpvMatches($("cpv-input").value);
    if (!items.length) { list.hidden = true; list.replaceChildren(); return; }
    if (suggestIndex >= items.length) suggestIndex = items.length - 1;
    list.replaceChildren(...items.map(([code, label], i) =>
      el("li", {
        role: "option", "aria-selected": String(i === suggestIndex), "data-code": code,
        onmousedown: (e) => { e.preventDefault(); addCpv(code); },
      }, el("span", { class: "code", text: code }), el("span", { class: "label", text: label }))));
    list.hidden = false;
  }

  function addCpv(code) {
    if (!/^\d{8}$/.test(code)) { toast("CPV codes have 8 digits"); return; }
    if (state.cpv_codes.length >= 30) { toast("Up to 30 CPV codes"); return; }
    if (!state.cpv_codes.includes(code)) state.cpv_codes.push(code);
    $("cpv-input").value = "";
    suggestIndex = -1;
    renderSuggest();
    changed();
  }

  function onCpvKey(e) {
    const items = [...$("cpv-suggest").querySelectorAll("li")];
    if (e.key === "ArrowDown") { suggestIndex = Math.min(items.length - 1, suggestIndex + 1); renderSuggest(); e.preventDefault(); }
    else if (e.key === "ArrowUp") { suggestIndex = Math.max(0, suggestIndex - 1); renderSuggest(); e.preventDefault(); }
    else if (e.key === "Escape") { $("cpv-suggest").hidden = true; }
    else if (e.key === "Enter") {
      e.preventDefault();
      if (suggestIndex >= 0 && items[suggestIndex]) addCpv(items[suggestIndex].dataset.code);
      else if (items.length === 1) addCpv(items[0].dataset.code);
      else {
        const digits = $("cpv-input").value.replace(/[^0-9]/g, "").slice(0, 8);
        if (digits.length === 8) addCpv(digits); else if (items[0]) addCpv(items[0].dataset.code);
      }
    }
  }

  // ---------- results ----------
  function daysLeft(iso) {
    if (!iso) return null;
    const ms = new Date(iso + "T23:59:59").getTime() - Date.now();
    return Math.ceil(ms / 86400000);
  }

  function money(v) {
    if (!v) return null;
    if (v >= 1e6) return `€${(v / 1e6).toFixed(v >= 1e7 ? 0 : 1)}M`;
    if (v >= 1e3) return `€${Math.round(v / 1e3)}k`;
    return `€${Math.round(v)}`;
  }

  function card(m) {
    const n = m.notice;
    const left = daysLeft(n.deadline);
    const detail = el("div", { class: "detail", hidden: true },
      el("h3", { text: "Why it matched" }),
      el("ul", {}, m.reasons.filter((r) => !r.startsWith("Possible gaps")).map((r) => el("li", { text: r }))),
      m.gaps.length ? el("h3", { text: "Check before bidding" }) : null,
      m.gaps.length ? el("ul", {}, m.gaps.map((g) => el("li", { class: "gap", text: g }))) : null,
      n.cpv_codes.length ? el("h3", { text: "CPV codes" }) : null,
      n.cpv_codes.length ? el("ul", {}, n.cpv_codes.map((c) =>
        el("li", { text: meta.cpv[c] ? `${c} · ${meta.cpv[c]}` : c }))) : null,
      /^https?:\/\//.test(n.url || "")
        ? el("a", { class: "open-link", href: n.url, target: "_blank", rel: "noopener noreferrer", text: "Open tender ↗" })
        : null);

    const head = el("button", {
      type: "button", class: "head", "aria-expanded": "false",
      onclick: () => {
        const open = detail.hidden;
        detail.hidden = !open;
        head.setAttribute("aria-expanded", String(open));
      },
    },
    el("div", { class: "line1" },
      el("span", { class: `pill ${m.verdict}`, text: m.verdict === "no-go" ? "NO-GO" : m.verdict.toUpperCase() }),
      el("span", { class: "score", text: `${Math.round(m.score * 100)}%` })),
    el("p", { class: "title", text: n.title || "Untitled notice" }),
    el("div", { class: "meta" },
      n.buyer ? el("span", { text: n.buyer }) : null,
      n.country ? el("span", { text: meta.countries[n.country] || n.country }) : null,
      left !== null ? el("span", { class: "due" + (left <= 7 ? " soon" : ""), text: left <= 0 ? "Due today" : `${left} days left` }) : null,
      money(n.value_eur) ? el("span", { text: money(n.value_eur) }) : null,
      meta.sources[n.source] ? el("span", { text: meta.sources[n.source].label }) : null));

    const bar = el("div", { class: "bar" }, el("span"));
    bar.firstChild.style.width = `${Math.round(m.score * 100)}%`;
    return el("article", { class: "card" }, head, bar, detail);
  }

  function renderResults() {
    const box = $("results");
    if (!results) return;
    const counts = { all: results.matches.length, go: 0, review: 0 };
    results.matches.forEach((m) => { if (m.verdict in counts) counts[m.verdict] += 1; });
    $("results-head").hidden = false;
    $("results-count").textContent =
      `${results.total_matches} of ${results.fetched} tenders` + (mapCountry ? ` · ${meta.countries[mapCountry] || mapCountry}` : "");
    $("filter-tabs").replaceChildren(...[["all", "All"], ["go", "Go"], ["review", "Review"]].map(([k, label]) =>
      el("button", {
        type: "button", role: "tab", "aria-selected": String(filter === k), text: `${label} ${counts[k]}`,
        onclick: () => { filter = k; renderResults(); },
      })));
    const shown = results.matches.filter((m) => (filter === "all" || m.verdict === filter)
      && (!mapCountry || m.notice.country === mapCountry));
    if (!shown.length) {
      box.replaceChildren(el("p", { class: "empty", text: results.matches.length
        ? "Nothing in this tab." : "No open tenders match yet. Try more CPV codes, more countries or a longer period." }));
      return;
    }
    box.replaceChildren(...shown.map(card));
  }

  function showError(msg) {
    const e = $("form-error");
    e.textContent = msg || "";
    e.hidden = !msg;
  }

  async function runSearch() {
    showError("");
    if (!state.cpv_codes.length) { showError("Add at least one CPV code."); return; }
    const btn = $("search-btn");
    btn.disabled = true;
    btn.textContent = "Searching…";
    $("results-head").hidden = true;
    $("results").replaceChildren(...[0, 1, 2].map(() => el("div", { class: "skeleton" })));
    try {
      const resp = await fetch("/api/search", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          cpv_codes: state.cpv_codes, countries: state.countries, keywords: state.keywords,
          certifications: state.certifications, days: state.days,
        }),
      });
      let data = await resp.json();
      if (!resp.ok) throw new Error(data.error || "Search failed.");
      const started = Date.now();
      while (data.status === "running") {
        if (Date.now() - started > 150000) throw new Error("This search is taking too long. Please try again.");
        btn.textContent = `Searching… ${Math.round((Date.now() - started) / 1000) + 4}s`;
        await new Promise((r) => setTimeout(r, 1500));
        const poll = await fetch(`/api/search/${encodeURIComponent(data.job)}`);
        data = await poll.json();
        if (!poll.ok) throw new Error(data.error || "Search failed.");
      }
      results = data;
      filter = "all";
      renderResults();
      renderMap();
      loadCoverage();
      if (data.source_errors && data.source_errors.length) showError(`${data.source_errors.join(". ")}. Showing the rest.`);
    } catch (err) {
      $("results").replaceChildren();
      const offline = err instanceof TypeError;  // fetch() network failure
      showError(offline ? "Connection lost. Check your network and try again." : (err.message || "Search failed."));
    } finally {
      btn.disabled = false;
      btn.textContent = "Search";
    }
  }

  // ---------- save & share ----------
  function saveSearch() {
    if (!state.cpv_codes.length) { showError("Add at least one CPV code before saving."); return; }
    const name = (window.prompt("Name this search", state.name || "") || "").trim().slice(0, 60);
    if (!name) return;
    const list = readJSON(STORE_SAVED, []);
    const entry = { ...state, name };
    const existing = list.findIndex((s) => s.name === name);
    if (existing >= 0) list[existing] = entry; else list.push(entry);
    writeJSON(STORE_SAVED, list);
    state = sanitize(entry);
    activeSaved = existing >= 0 ? existing : list.length - 1;
    persist();
    renderSaved();
    toast("Saved on this device");
  }

  async function shareSearch() {
    const url = `${location.origin}${location.pathname}#s=${encodeShare(state)}`;
    try {
      if (navigator.share) { await navigator.share({ title: "Tender search", url }); return; }
      await navigator.clipboard.writeText(url);
      toast("Link copied");
    } catch (err) {
      if (err && err.name === "AbortError") return;
      window.prompt("Copy this link", url);
    }
  }


  // ---------- coverage map ----------
  const SVG = "http://www.w3.org/2000/svg";
  function svg(tag, attrs = {}) {
    const node = document.createElementNS(SVG, tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    return node;
  }

  function sourcesFor(cc) { return (coverage && coverage.countries[cc]) || []; }

  function matchCounts() {
    const counts = {};
    (results ? results.matches : []).forEach((m) => { counts[m.notice.country] = (counts[m.notice.country] || 0) + 1; });
    return counts;
  }

  function countryClass(cc) {
    const names = sourcesFor(cc);
    let cls = !names.length ? "off" : names.some((n) => n !== "ted") ? "nat" : "ted";
    if (names.length && state.countries.length && !state.countries.includes(cc)) cls += " dim";
    if (cc === mapCountry) cls += " sel";
    return cls;
  }

  function renderMap() {
    if (!dots || !coverage) return;
    const map = $("map");
    const S = 10;  // svg units per grid cell
    map.setAttribute("viewBox", `0 0 ${dots.cols * S} ${dots.rows * S}`);
    const counts = matchCounts();
    const groups = [];
    const labels = [];
    for (const [cc, flat] of Object.entries(dots.dots)) {
      const covered = sourcesFor(cc).length > 0;
      const g = svg("g", { class: `c ${countryClass(cc)}` });
      let sx = 0, sy = 0;
      for (let i = 0; i < flat.length; i += 2) {
        const x = flat[i] * S + S / 2, y = flat[i + 1] * S + S / 2;
        sx += x; sy += y;
        g.append(svg("circle", { cx: x, cy: y, r: 3.4 }));
      }
      const n = flat.length / 2;
      const cx = sx / n, cy = sy / n;
      if (covered) {
        if (n < 4) g.append(svg("circle", { class: "hit", cx, cy, r: 14 }));  // easier to tap tiny states
        const name = meta.countries[cc] || cc;
        g.setAttribute("tabindex", "0");
        g.setAttribute("role", "button");
        g.setAttribute("aria-label", `${name}: ${counts[cc] || 0} matches`);
        g.setAttribute("aria-pressed", String(cc === mapCountry));
        const pick = () => selectCountry(cc === mapCountry ? null : cc);
        g.addEventListener("click", pick);
        g.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(); } });
        const title = svg("title"); title.textContent = name; g.append(title);
      }
      groups.push(g);
      if (counts[cc]) {
        const t = svg("text", { x: cx, y: cy, class: "count" });
        t.textContent = String(counts[cc]);
        labels.push(t);
      }
    }
    map.replaceChildren(...groups, ...labels);
    $("legend-dim").hidden = !state.countries.length;
    $("map-card").hidden = false;
    renderCountryPanel();
  }

  function selectCountry(cc) {
    mapCountry = cc;
    renderMap();
    renderResults();
  }

  function sourceLine(name) {
    const info = meta.sources[name] || { label: name, scope: "" };
    const st = (coverage && coverage.sources[name]) || {};
    let status = "";
    if (st.state === "live") status = "Searched live";
    else if (st.state === "ok") status = `${st.notices.toLocaleString()} open tenders loaded`;
    else if (st.state === "loading") status = "Loading…";
    else if (st.state === "failed") status = "Unavailable right now";
    return el("li", {},
      el("a", { href: info.site, target: "_blank", rel: "noopener noreferrer", text: info.label }),
      el("span", { class: "scope", text: info.scope }),
      el("span", { class: `status ${st.state || ""}`, text: status }));
  }

  function renderCountryPanel() {
    const panel = $("country-panel");
    if (!mapCountry) { panel.hidden = true; return; }
    const names = sourcesFor(mapCountry);
    const count = matchCounts()[mapCountry] || 0;
    const outside = state.countries.length && !state.countries.includes(mapCountry);
    panel.replaceChildren(...[
      el("div", { class: "cp-head" },
        el("strong", { text: meta.countries[mapCountry] || mapCountry }),
        el("span", { class: "muted", text: results ? `${count} match${count === 1 ? "" : "es"}` : "" }),
        el("button", { type: "button", class: "link", text: "Show all countries", onclick: () => selectCountry(null) })),
      outside ? el("p", { class: "hint", text: "Not in this search. Add it under Countries to include it." }) : null,
      el("ul", { class: "portals" }, names.map(sourceLine)),
    ].filter(Boolean));
    panel.hidden = false;
  }

  async function loadCoverage() {
    try {
      coverage = await (await fetch("/api/coverage")).json();
      renderMap();
    } catch { /* the map is optional */ }
  }

  async function initMap() {
    try {
      dots = await (await fetch("/static/europe-dots.json")).json();
    } catch { return; }
    await loadCoverage();
  }

  // ---------- start ----------
  async function init() {
    meta = await (await fetch("/api/meta")).json();
    const hash = location.hash.match(/^#s=([A-Za-z0-9_-]+)$/);
    let initial = null;
    if (hash) {
      try { initial = decodeShare(hash[1]); } catch { initial = null; }
      history.replaceState(null, "", location.pathname);
    }
    state = sanitize(initial || readJSON(STORE_CURRENT, null) || meta.default_search);
    persist();
    renderForm();

    $("cpv-input").addEventListener("input", () => { suggestIndex = -1; renderSuggest(); });
    $("cpv-input").addEventListener("keydown", onCpvKey);
    $("cpv-input").addEventListener("blur", () => { setTimeout(() => { $("cpv-suggest").hidden = true; }, 120); });
    $("kw-input").addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      e.preventDefault();
      const v = e.target.value.trim().slice(0, 60);
      if (v && !state.keywords.includes(v) && state.keywords.length < 30) state.keywords.push(v);
      e.target.value = "";
      changed();
    });
    $("search-btn").addEventListener("click", runSearch);
    $("save-btn").addEventListener("click", saveSearch);
    $("share-btn").addEventListener("click", shareSearch);

    initMap();
    if (state.cpv_codes.length) runSearch();
  }

  init().catch(() => showError("Couldn't load the app. Please refresh."));
})();
