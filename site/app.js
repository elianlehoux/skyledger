// skyledger site: airport finder, airport file, country panels and sources.
// Data files are written by scripts/build_site.py. Months are keys: year * 12 + month - 1.

import { LANGS, LOCALES, T, pickLang } from "./i18n.js";

const $ = (id) => document.getElementById(id);
const lang = pickLang();
const t = T[lang];
const locale = LOCALES[lang];
const full = new Intl.NumberFormat(locale);
const compact = new Intl.NumberFormat(locale, { notation: "compact", maximumFractionDigits: 1 });
const percent = new Intl.NumberFormat(locale, {
  style: "percent", minimumFractionDigits: 1, maximumFractionDigits: 1, signDisplay: "exceptZero",
});
const regionName = new Intl.DisplayNames([locale], { type: "region" });
const countryName = (code) => (code === "EU" ? t.europe : regionName.of(code));
const monthFormat = new Intl.DateTimeFormat(locale, { month: "short", timeZone: "UTC" });
const MONTHS = Array.from({ length: 12 }, (_, m) => monthFormat.format(Date.UTC(2001, m, 15)).replace(/\.$/, ""));
const monthLabel = (k) => `${MONTHS[k % 12]} ${Math.floor(k / 12)}`;
const fromLabel = (s) => { const [y, m] = s.split("-").map(Number); return y * 12 + m - 1; };
const fold = (s) => (s || "").normalize("NFKD").replace(/\p{Mn}/gu, "").toLowerCase();
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

// What a source leaves out, said where its figures are shown.
const CAVEATS = t.caveats;

// ---------- language ----------
function translatePage() {
  document.documentElement.lang = lang === "pt" ? "pt-BR" : lang;
  document.title = t.title;
  for (const el of document.querySelectorAll("[data-i18n]")) el.textContent = t[el.dataset.i18n];
  for (const el of document.querySelectorAll("[data-i18n-html]")) el.innerHTML = t[el.dataset.i18nHtml];  // our own strings
  for (const el of document.querySelectorAll("[data-i18n-attr]")) {
    const [attr, key] = el.dataset.i18nAttr.split(":");
    el.setAttribute(attr, t[key]);
  }
  $("langs").innerHTML = Object.entries(LANGS).map(([code, name]) => {
    const url = new URL(location.href);
    url.searchParams.set("lang", code);
    const here = code === lang ? ' aria-current="true"' : "";
    return `<a href="${esc(url.pathname + url.search + url.hash)}" hreflang="${code}" lang="${code}" title="${esc(name)}" data-lang="${code}"${here}>${code.toUpperCase()}</a>`;
  }).join("");
}

document.addEventListener("click", (e) => {
  const a = e.target.closest("a[data-lang]");
  if (!a) return;
  try { localStorage.setItem("lang", a.dataset.lang); } catch { /* storage blocked */ }
  e.preventDefault();
  const url = new URL(location.href);
  url.searchParams.set("lang", a.dataset.lang);
  location.assign(url);
});

let summary, airports, current;

async function json(path) {
  const r = await fetch(path);
  if (!r.ok) throw new Error(`${path}: HTTP ${r.status}`);
  return r.json();
}

// ---------- finder ----------
const input = $("q"), list = $("results");
let matches = [], active = -1;

function search(text) {
  const t = fold(text.trim());
  if (!t) return [];
  const up = text.trim().toUpperCase();
  const scored = [];
  for (const a of airports) {
    const [icao, iata, name, city] = a;
    let s = 0;
    if (iata === up) s = 4; else if (icao === up) s = 3;
    else if (fold(city).startsWith(t)) s = 2;
    else if (fold(name).includes(t) || fold(city).includes(t)) s = 1;
    if (s) scored.push([s, a]);
  }
  return scored.sort((x, y) => y[0] - x[0] || y[1][6] - x[1][6]).slice(0, 8).map((x) => x[1]);
}

function renderList() {
  list.innerHTML = matches.map((a, i) => `
    <li role="option" id="opt-${i}" aria-selected="${i === active}" data-icao="${a[0]}">
      <b>${esc(a[1] || a[0])}</b>
      <span>${esc(a[3] || a[2])}<br><small>${esc(a[2])}</small></span>
      <small>${esc(countryName(a[4]))}</small>
    </li>`).join("");
  list.hidden = matches.length === 0;
  input.setAttribute("aria-expanded", String(!list.hidden));
  input.setAttribute("aria-activedescendant", active >= 0 ? `opt-${active}` : "");
}

input.addEventListener("input", () => { matches = search(input.value); active = matches.length ? 0 : -1; renderList(); });
input.addEventListener("keydown", (e) => {
  if (e.key === "ArrowDown" && matches.length) { active = (active + 1) % matches.length; renderList(); e.preventDefault(); }
  else if (e.key === "ArrowUp" && matches.length) { active = (active - 1 + matches.length) % matches.length; renderList(); e.preventDefault(); }
  else if (e.key === "Enter" && active >= 0) { choose(matches[active][0]); e.preventDefault(); }
  else if (e.key === "Escape") { matches = []; renderList(); }
});
list.addEventListener("mousedown", (e) => {
  const li = e.target.closest("li");
  if (li) { e.preventDefault(); choose(li.dataset.icao); }
});
input.addEventListener("blur", () => setTimeout(() => { matches = []; renderList(); }, 100));

let stayOnMap = false;  // a pick made in the map area keeps the map in view

function choose(icao, fromMap = true) {
  matches = []; renderList(); input.value = "";
  stayOnMap = fromMap;
  if (location.hash.slice(1) === icao) showAirport(icao, !fromMap);
  else location.hash = icao;
}

// ---------- airport file ----------
async function showAirport(icao, scroll = true) {
  if (!airports.some((a) => a[0] === icao)) return;
  const d = await json(`data/airports/${icao}.json`);
  current = d;
  const last = fromLabel(d.last);
  const byK = new Map(d.months.map(([k, p, f]) => [k, [p, f]]));
  const sum = (from, to, i) => {
    let s = 0;
    for (let k = from; k <= to; k++) { const v = byK.get(k); if (!v || v[i] == null) return null; s += v[i]; }
    return s;
  };
  const prev = sum(last - 23, last - 12, 0);
  const flights = sum(last - 11, last, 1);

  flap($("a-code"), d.iata || d.icao);
  showRoutes(d);
  renderConnections(d);
  $("a-name").textContent = d.name;
  $("a-place").textContent = [d.city, countryName(d.country), d.iata ? d.icao : null].filter(Boolean).join(", ");
  const who = d.source === "CO" ? t.payingPassengers : t.passengers;
  $("a-pax-label").textContent = t.pax12(who, monthLabel(last));
  $("a-pax").textContent = full.format(d.pax12);
  const ch = $("a-change");
  if (prev) {
    const pct = (d.pax12 / prev - 1) * 100;
    ch.textContent = percent.format(pct / 100);
    ch.className = pct >= 0 ? "up" : "down";
  } else { ch.textContent = t.notPublished; ch.className = ""; }
  $("a-flights").textContent = flights == null ? t.notPublished : full.format(flights);

  $("a-chart-title").textContent = t.chartTitle(who, monthLabel(fromLabel(d.first)), monthLabel(last));
  $("airport").hidden = false;  // visible first: the chart reads its width
  drawChart($("a-chart"), d);

  const maxR = Math.max(...d.routes.map((r) => r.pax || 0), 1);
  $("a-routes").innerHTML = d.routes.slice(0, 12).map((r) => {
    const linked = airports.some((a) => a[0] === r.icao);
    const code = esc(r.iata || r.icao);
    const label = linked ? `<button type="button" data-icao="${r.icao}" aria-label="${esc(t.open(r.name))}">${code}</button>` : `<b>${code}</b>`;
    return `<li><div class="row"><span class="who">${label}${esc(r.city || r.name || "")}</span>
      <span class="num">${r.pax == null ? "–" : full.format(r.pax)}</span></div>
      <span class="fill" style="width:${((r.pax || 0) / maxR) * 100}%"></span></li>`;
  }).join("");
  const maxA = Math.max(...d.airlines.map((a) => a.pax || 0), 1);
  $("a-airlines").innerHTML = d.airlines.map((a) => `
    <li><div class="row"><span class="who">${esc(a.name || a.code)}</span>
      <span class="num">${a.pax == null ? "–" : full.format(a.pax)}</span></div>
      <span class="fill" style="width:${((a.pax || 0) / maxA) * 100}%"></span></li>`).join("");
  const note = $("a-airlines-note");
  note.hidden = d.airlines.length > 0;
  note.textContent = d.source === "EU" ? t.euNoAirlines : t.noAirlines;

  const src = summary.sources.filter((s) => s.country === d.source && s.dataset !== "br_anac_vra");
  $("a-source").innerHTML = `${esc(t.source)}: ${src.map((s) => `${esc(s.publisher)}, <a href="${esc(s.landing_page)}">${esc(s.title)}</a> (${esc(s.license)})`).join("; ")}. ${esc(CAVEATS[d.source])} ${esc(t.sameMonths)}`;

  const box = $("airport");
  document.title = t.pageTitle(d.iata || d.icao, d.name);
  if (scroll) box.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
}

document.addEventListener("click", (e) => {
  const b = e.target.closest("button[data-icao]");
  if (b) choose(b.dataset.icao, false);
});

// ---------- departure-board code ----------
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
const FLAP = "ABCDEFGHIJKLMNOPQRSTUVWXYZ";

function flap(el, text) {
  el.setAttribute("aria-label", text);
  el.innerHTML = [...text].map(() => `<span aria-hidden="true"></span>`).join("");
  const cells = [...el.children];
  if (reducedMotion.matches) { cells.forEach((c, i) => { c.textContent = text[i]; }); return; }
  const start = performance.now();
  const tick = (now) => {
    let busy = false;
    cells.forEach((c, i) => {
      if (now - start > 260 + i * 140) c.textContent = text[i];
      else { c.textContent = FLAP[Math.floor(Math.random() * FLAP.length)]; busy = true; }
    });
    if (busy) setTimeout(() => requestAnimationFrame(tick), 45);
  };
  requestAnimationFrame(tick);
}

// ---------- map ----------
// Equirectangular, cropped to the Americas and Europe; 10 units per degree.
const LON0 = -130, LON1 = 46, LAT0 = 72, LAT1 = -57, K = 10;
const MW = (LON1 - LON0) * K, MH = (LAT0 - LAT1) * K;
const SVGNS = "http://www.w3.org/2000/svg";
const project = (lat, lon) => [(lon - LON0) * K, (LAT0 - lat) * K];
const inMap = (lat, lon) => lat != null && lon != null && lon >= LON0 && lon <= LON1 && lat <= LAT0 && lat >= LAT1;
const map = $("map");

function drawMap() {
  map.setAttribute("viewBox", `0 0 ${MW} ${MH}`);
  map.setAttribute("preserveAspectRatio", "xMaxYMid meet");
  const grid = [];
  for (let lon = -120; lon <= 45; lon += 15) { const [x] = project(0, lon); grid.push(`<line x1="${x}" x2="${x}" y1="0" y2="${MH}"/>`); }
  for (let lat = -45; lat <= 60; lat += 15) { const [, y] = project(lat, 0); grid.push(`<line x1="0" x2="${MW}" y1="${y}" y2="${y}"${lat === 0 ? ' class="eq"' : ""}/>`); }
  const max = airports[0][6];
  const dots = airports.filter((a) => inMap(a[7], a[8]))
    .map((a) => {
      const [x, y] = project(a[7], a[8]);
      return `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="${(2.2 + Math.sqrt(a[6] / max) * 15).toFixed(1)}" data-icao="${a[0]}"/>`;
    });
  map.innerHTML = `<g class="graticule">${grid.join("")}</g><g class="arcs"></g><g class="dots">${dots.join("")}</g><g class="marks"></g>`;
  const dotsG = map.querySelector(".dots");
  dotsG.addEventListener("click", (e) => { const c = e.target.closest("circle"); if (c) choose(c.dataset.icao); });
  dotsG.addEventListener("pointermove", (e) => {
    const c = e.target.closest("circle");
    if (!c) return;
    const a = airports.find((x) => x[0] === c.dataset.icao);
    tip.innerHTML = `<b>${esc(a[1] || a[0])}</b> ${esc(a[3] || a[2])}<br>${esc(t.tipPassengers(compact.format(a[6])))}`;
    tip.hidden = false;
    tip.style.left = `${Math.min(e.clientX + 14, innerWidth - tip.offsetWidth - 8)}px`;
    tip.style.top = `${e.clientY + 14}px`;
  });
  dotsG.addEventListener("pointerleave", () => { tip.hidden = true; });
}

let mode = "direct";  // the map shows direct routes, or places one stop away

// A quadratic arc from a to b, bowed to one side like a great circle drawn flat.
function arc([x0, y0], [x1, y1]) {
  const dx = x1 - x0, dy = y1 - y0, len = Math.hypot(dx, dy) || 1;
  const bow = Math.min(len * 0.22, 260);
  const cx = (x0 + x1) / 2 + (dy / len) * bow * (dx > 0 ? -1 : 1);
  const cy = (y0 + y1) / 2 - Math.abs(dx / len) * bow;
  return `M${x0.toFixed(1)},${y0.toFixed(1)} Q${cx.toFixed(1)},${cy.toFixed(1)} ${x1.toFixed(1)},${y1.toFixed(1)}`;
}

function showRoutes(d) {
  const arcs = map.querySelector(".arcs"), marks = map.querySelector(".marks");
  if (!arcs) return;
  map.querySelectorAll(".dots .on, .dots .to, .dots .far").forEach((c) => c.classList.remove("on", "to", "far"));
  const here = airports.find((a) => a[0] === d.icao);
  if (!here || !inMap(here[7], here[8])) { arcs.innerHTML = ""; marks.innerHTML = ""; return; }
  const p0 = project(here[7], here[8]);
  let paths, labelled, to, far, key;
  if (mode === "stop") {
    // each place by its busiest hub; the first legs to those hubs drawn wider, beneath
    const stops = d.connections.filter((c) => inMap(c.lat, c.lon) && c.via.length && inMap(c.via[0][2], c.via[0][3]));
    const hubs = new Map(stops.map((c) => [c.via[0][0], c.via[0]]));
    paths = [
      ...[...hubs.values()].map((h, i) => `<path class="leg" d="${arc(p0, project(h[2], h[3]))}" pathLength="1" style="--w:2.4px;--i:${i}"/>`),
      ...stops.map((c, i) => `<path d="${arc(project(c.via[0][2], c.via[0][3]), project(c.lat, c.lon))}" pathLength="1" style="--w:1.3px;--i:${i + hubs.size}"/>`),
    ];
    labelled = stops;
    to = new Set(hubs.keys());
    far = new Set(stops.map((c) => c.icao));
    key = d.connections.length ? t.mapStops(d.iata || d.icao, stops.length, hubs.size) : t.noStops;
  } else {
    const routes = d.routes.filter((r) => r.pax && inMap(r.lat, r.lon));
    const max = Math.max(...routes.map((r) => r.pax), 1);
    paths = routes.map((r, i) => `<path d="${arc(p0, project(r.lat, r.lon))}" pathLength="1" style="--w:${(0.8 + Math.sqrt(r.pax / max) * 5.2).toFixed(2)}px;--i:${i}"/>`);
    labelled = routes;
    to = new Set(routes.map((r) => r.icao));
    far = new Set();
    key = t.mapRoutes(d.iata || d.icao, routes.length);
  }
  arcs.innerHTML = paths.join("");
  map.querySelectorAll(".dots circle").forEach((c) => {
    if (c.dataset.icao === d.icao) c.classList.add("on");
    else if (far.has(c.dataset.icao)) c.classList.add("far");
    else if (to.has(c.dataset.icao)) c.classList.add("to");
  });
  // labels at a constant screen size, for the busiest places that have room
  const box = map.getBoundingClientRect();
  const u = box.width ? Math.max(MW / box.width, MH / box.height) : 2;  // map units per pixel
  const [x0, y0] = p0;
  const placed = [[x0, y0]];
  const labels = [];
  for (const r of labelled) {
    if (labels.length === 6) break;
    const [x, y] = project(r.lat, r.lon);
    if (placed.some(([px, py]) => Math.abs(px - x) < 44 * u && Math.abs(py - y) < 20 * u)) continue;
    placed.push([x, y]);
    labels.push(`<text x="${(x + 8 * u).toFixed(1)}" y="${(y + 5 * u).toFixed(1)}" style="font-size:${(14 * u).toFixed(1)}px">${esc(r.iata || r.icao)}</text>`);
  }
  marks.innerHTML = `<circle class="ring" cx="${x0}" cy="${y0}" r="${(12 * u).toFixed(1)}"/>` +
    `<text class="here" x="${(x0 + 12 * u).toFixed(1)}" y="${(y0 - 10 * u).toFixed(1)}" style="font-size:${(22 * u).toFixed(1)}px">${esc(d.iata || d.icao)}</text>${labels.join("")}`;
  $("map-routes").textContent = key;
}

function setMode(next) {
  mode = next;
  for (const b of document.querySelectorAll("#modes button")) b.setAttribute("aria-pressed", String(b.dataset.mode === mode));
  if (current) showRoutes(current);
}
$("modes").addEventListener("click", (e) => { const b = e.target.closest("button[data-mode]"); if (b) setMode(b.dataset.mode); });

// ---------- one stop away ----------
function renderConnections(d) {
  const hubCode = (h) => {
    const text = esc(h[1] || h[0]) + (h[4] ? "*" : "");
    return airports.some((a) => a[0] === h[0])
      ? `<button type="button" data-icao="${h[0]}" aria-label="${esc(t.open(h[1] || h[0]))}">${text}</button>` : `<b>${text}</b>`;
  };
  $("a-connections").innerHTML = d.connections.map((c) => {
    const code = esc(c.iata || c.icao);
    const label = airports.some((a) => a[0] === c.icao)
      ? `<button type="button" data-icao="${c.icao}" aria-label="${esc(t.open(c.city || c.icao))}">${code}</button>` : `<b>${code}</b>`;
    const shown = c.via.slice(0, 3);
    return `<li><span class="who">${label}${esc(c.city || "")}<small>${esc(countryName(c.country))}</small></span>
      <span class="via">${t.via(shown.map(hubCode).join(" "), c.hubs - shown.length)}</span></li>`;
  }).join("");
  const partial = d.connections.some((c) => c.via.slice(0, 3).some((h) => h[4]));
  $("a-connections-empty").hidden = d.connections.length > 0;
  $("a-connections-partial").hidden = !partial;
}

// ---------- chart ----------
const tip = $("tip");

function drawChart(el, d) {
  const W = Math.max(Math.round(el.clientWidth), 300), H = W < 600 ? 220 : 300;
  const L = 48, R = 8, T = 12, B = 30;
  const first = fromLabel(d.first), last = fromLabel(d.last);
  const byK = new Map(d.months.map(([k, p, f]) => [k, [p, f]]));
  const ks = []; for (let k = first; k <= last; k++) ks.push(k);
  const vals = ks.map((k) => byK.get(k)?.[0] ?? null);
  const max = Math.max(...vals.filter((v) => v != null), 1);
  const step = niceStep(max / 4);
  const top = Math.ceil(max / step) * step;
  const x = (k) => L + ((k - first) / Math.max(last - first, 1)) * (W - L - R);
  const y = (v) => T + (1 - v / top) * (H - T - B);

  let line = "", area = "", run = [];
  const flush = () => {
    if (!run.length) return;
    line += run.map(([k, v], i) => `${i ? "L" : "M"}${x(k).toFixed(1)},${y(v).toFixed(1)}`).join("");
    area += `M${x(run[0][0]).toFixed(1)},${y(0)}` + run.map(([k, v]) => `L${x(k).toFixed(1)},${y(v).toFixed(1)}`).join("") + `L${x(run.at(-1)[0]).toFixed(1)},${y(0)}Z`;
    run = [];
  };
  ks.forEach((k, i) => { if (vals[i] == null) flush(); else run.push([k, vals[i]]); });
  flush();

  const grid = [];
  for (let v = 0; v <= top; v += step) {
    grid.push(`<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/>`);
  }
  const ylab = [];
  for (let v = 0; v <= top; v += step) ylab.push(`<text x="${L - 8}" y="${y(v) + 4}" text-anchor="end">${compact.format(v)}</text>`);
  const years = [];
  const span = Math.floor(last / 12) - Math.floor(first / 12);
  const room = Math.max(1, Math.floor((W - L - R) / 56));  // years that fit as labels
  const every = [1, 2, 4, 5, 10].find((n) => span / n <= room) || 10;
  for (let yr = Math.ceil(first / 12); yr * 12 <= last; yr++) {
    if (yr % every) continue;
    years.push(`<text x="${x(yr * 12)}" y="${H - 8}" text-anchor="middle">${yr}</text>`);
    years.push(`<line class="tick" x1="${x(yr * 12)}" x2="${x(yr * 12)}" y1="${y(0)}" y2="${y(0) + 5}" stroke="currentColor"/>`);
  }
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="${esc($("a-chart-title").textContent)}">
    <g class="grid">${grid.join("")}</g>
    <path class="area" d="${area}"/><path class="line" d="${line}"/>
    <g class="axis">${ylab.join("")}${years.join("")}</g>
    <line class="cross" y1="${T}" y2="${y(0)}" visibility="hidden"/>
    <circle class="dot" r="4.5" visibility="hidden"/>
    <rect class="hit" x="${L}" y="${T}" width="${W - L - R}" height="${H - T - B}"/>
  </svg>`;
  const svg = el.querySelector("svg"), cross = svg.querySelector(".cross"), dot = svg.querySelector(".dot");
  const hit = svg.querySelector(".hit");
  const move = (clientX) => {
    const r = svg.getBoundingClientRect();
    const sx = ((clientX - r.left) / r.width) * W;
    const k = Math.round(first + ((sx - L) / (W - L - R)) * (last - first));
    if (k < first || k > last) return hide();
    const v = byK.get(k);
    cross.setAttribute("x1", x(k)); cross.setAttribute("x2", x(k)); cross.setAttribute("visibility", "visible");
    if (v && v[0] != null) { dot.setAttribute("cx", x(k)); dot.setAttribute("cy", y(v[0])); dot.setAttribute("visibility", "visible"); }
    else dot.setAttribute("visibility", "hidden");
    tip.innerHTML = `<b>${monthLabel(k)}</b><br>${esc(v && v[0] != null ? t.tipPassengers(full.format(v[0])) : t.notPublished)}` +
      (v && v[1] != null ? `<br>${esc(t.tipFlights(full.format(v[1])))}` : "");
    tip.hidden = false;
    const px = r.left + (x(k) / W) * r.width;
    tip.style.left = `${Math.min(px + 12, innerWidth - tip.offsetWidth - 8)}px`;
    tip.style.top = `${r.top + 8}px`;
  };
  const hide = () => { tip.hidden = true; cross.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); };
  hit.addEventListener("pointermove", (e) => move(e.clientX));
  hit.addEventListener("pointerleave", hide);
  addEventListener("scroll", hide, { passive: true });
}

let resizeTimer;
addEventListener("resize", () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => { if (current) { drawChart($("a-chart"), current); showRoutes(current); } }, 150);
});

function niceStep(raw) {
  const p = 10 ** Math.floor(Math.log10(raw));
  for (const m of [1, 2, 2.5, 5, 10]) if (m * p >= raw) return m * p;
  return 10 * p;
}

// ---------- countries ----------
function spark(months, lastK) {
  const pts = months.filter(([k]) => k > lastK - 12 * 8);
  if (pts.length < 2) return "";
  const k0 = pts[0][0], k1 = pts.at(-1)[0];
  const max = Math.max(...pts.map((p) => p[1] || 0), 1);
  const W = 300, H = 56;
  let d = "", pen = false;
  for (const [k, v] of pts) {
    if (v == null) { pen = false; continue; }
    d += `${pen ? "L" : "M"}${(((k - k0) / (k1 - k0)) * W).toFixed(1)},${(H - 3 - (v / max) * (H - 6)).toFixed(1)}`;
    pen = true;
  }
  return `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true"><path d="${d}" vector-effect="non-scaling-stroke"/></svg>`;
}

function codeButton(icao, iata) {
  const known = airports.some((a) => a[0] === icao);
  const text = esc(iata || icao);
  return known ? `<button type="button" data-icao="${icao}">${text}</button>` : `<b>${text}</b>`;
}

function renderCountries() {
  $("country-grid").innerHTML = summary.countries.map((c) => {
    const lastK = fromLabel(c.last);
    const first = c.months.length ? c.months[0][0] : lastK;
    let delta = "";
    if (c.pax_prev12) {
      const pct = (c.pax12 / c.pax_prev12 - 1) * 100;
      delta = `<b class="${pct >= 0 ? "up" : "down"}">${percent.format(pct / 100)}</b> ${esc(t.onBefore)}`;
    }
    return `<section class="country" aria-labelledby="c-${c.source}">
      <header><h3 id="c-${c.source}">${esc(countryName(c.source))}</h3><span class="when">${esc(t.to(monthLabel(lastK)))}</span></header>
      <p class="big">${compact.format(c.pax12)} ${c.source === "CO" ? t.payingLower : t.passengersLower}</p>
      <p class="delta">${delta}</p>
      ${spark(c.months, lastK)}
      <p class="delta">${esc(t.monthly(monthLabel(Math.max(first, lastK - 12 * 8 + 1)), monthLabel(lastK)))}</p>
      <h4>${esc(t.busiestRoutes)}</h4>
      <ol>${c.routes.slice(0, 4).map((r) => `<li><span class="pair">${codeButton(r.a, r.a_iata)} – ${codeButton(r.b, r.b_iata)}</span><span>${compact.format(r.pax)}</span></li>`).join("")}</ol>
      <h4>${esc(t.busiestAirports)}</h4>
      <ol>${c.airports.slice(0, 4).map((a) => `<li><span class="pair">${codeButton(a.icao, a.iata)} ${esc(a.city || a.name)}</span><span>${compact.format(a.pax)}</span></li>`).join("")}</ol>
    </section>`;
  }).join("");
}

function renderSources() {
  $("source-rows").innerHTML = summary.sources.map((s) => `
    <tr><td><a href="${esc(s.landing_page)}">${esc(s.title)}</a><small>${esc(s.publisher)} · ${esc(countryName(s.country))}</small></td>
    <td class="months">${monthLabel(fromLabel(s.first))} – ${monthLabel(fromLabel(s.last))}${s.stale ? `<small class="late">${esc(t.late(s.months_behind, s.usual_lag))}</small>` : ""}</td>
    <td>${esc(s.license)}</td></tr>`).join("");
}

// ---------- start ----------
async function start() {
  translatePage();
  try {
    [summary, airports] = await Promise.all([json("data/summary.json"), json("data/airports.json")]);
  } catch (err) {
    $("lede").textContent = t.loadError(err.message);
    return;
  }
  const names = summary.countries.map((c) => countryName(c.source));
  const places = new Intl.ListFormat(locale, { type: "conjunction" }).format(names);
  $("lede").textContent = t.lede(full.format(summary.airports), places);
  const built = new Date(summary.generated).toLocaleDateString(locale, { dateStyle: "long", timeZone: "UTC" });
  $("generated").textContent = t.built(built);
  renderCountries();
  renderSources();
  drawMap();
  const fromHash = () => {
    const h = decodeURIComponent(location.hash.slice(1)).toUpperCase();
    const a = airports.find((x) => x[0] === h || x[1] === h);
    if (a) showAirport(a[0], !stayOnMap);
    stayOnMap = false;
  };
  addEventListener("hashchange", fromHash);
  if (location.hash.length > 1 && airports.some((x) => [x[0], x[1]].includes(location.hash.slice(1).toUpperCase()))) fromHash();
  else {
    // open on the busiest airport of the reader's part of the map
    const near = { en: ["US", "EU"], es: ["CO", "AR", "CL"], pt: ["BR"] }[lang];
    showAirport((airports.find((a) => near.includes(a[5])) || airports[0])[0], false);
  }
}
start();
