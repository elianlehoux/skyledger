// skyledger site: airport finder, airport file, country panels and sources.
// Data files are written by scripts/build_site.py. Months are keys: year * 12 + month - 1.

const $ = (id) => document.getElementById(id);
const full = new Intl.NumberFormat("en");
const compact = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 });
const countryName = new Intl.DisplayNames(["en"], { type: "region" });
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const monthLabel = (k) => `${MONTHS[k % 12]} ${Math.floor(k / 12)}`;
const fromLabel = (s) => { const [y, m] = s.split("-").map(Number); return y * 12 + m - 1; };
const fold = (s) => (s || "").normalize("NFKD").replace(/\p{Mn}/gu, "").toLowerCase();
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

// What a source leaves out, said where its figures are shown.
const CAVEATS = {
  CO: "Aerocivil publishes paying passengers only, so Colombian figures count paying passengers.",
  CL: "Before 2020 the JAC often leaves free passengers blank; those months count paying passengers.",
  EU: "Eurostat publishes about a year late, covers airports with over 150,000 passengers a year and does not publish airlines.",
  AR: "ANAC Argentina publishes no seats or cargo by route; passengers come from each landing and take-off.",
  US: "BTS T-100 covers every flight with at least one end in the United States, by U.S. and foreign airlines.",
  BR: "",
};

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
      <small>${esc(countryName.of(a[4]))}</small>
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

function choose(icao) {
  matches = []; renderList(); input.value = "";
  location.hash = icao;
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

  $("a-code").textContent = d.iata || d.icao;
  $("a-name").textContent = d.name;
  $("a-place").textContent = [d.city, countryName.of(d.country), d.iata ? d.icao : null].filter(Boolean).join(", ");
  $("a-pax-label").textContent = `${d.source === "CO" ? "Paying passengers" : "Passengers"}, 12 months to ${monthLabel(last)}`;
  $("a-pax").textContent = full.format(d.pax12);
  const ch = $("a-change");
  if (prev) {
    const pct = (d.pax12 / prev - 1) * 100;
    ch.textContent = `${pct >= 0 ? "+" : "−"}${Math.abs(pct).toFixed(1)}%`;
    ch.className = pct >= 0 ? "up" : "down";
  } else { ch.textContent = "not published"; ch.className = ""; }
  $("a-flights").textContent = flights == null ? "not published" : full.format(flights);

  $("a-chart-title").textContent = `${d.source === "CO" ? "Paying passengers" : "Passengers"} per month, arriving and departing, ${monthLabel(fromLabel(d.first))} to ${monthLabel(last)}`;
  $("airport").hidden = false;  // visible first: the chart reads its width
  drawChart($("a-chart"), d);

  const maxR = Math.max(...d.routes.map((r) => r.pax || 0), 1);
  $("a-routes").innerHTML = d.routes.map((r) => {
    const linked = airports.some((a) => a[0] === r.icao);
    const code = esc(r.iata || r.icao);
    const label = linked ? `<button type="button" data-icao="${r.icao}" aria-label="Open ${esc(r.name)}">${code}</button>` : `<b>${code}</b>`;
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
  note.textContent = d.source === "EU" ? "Eurostat does not publish airlines." : "No airline published for this airport.";

  const src = summary.sources.filter((s) => s.country === d.source && s.dataset !== "br_anac_vra");
  $("a-source").innerHTML = `Source: ${src.map((s) => `${esc(s.publisher)}, <a href="${esc(s.landing_page)}">${esc(s.title)}</a> (${esc(s.license)})`).join("; ")}. ${esc(CAVEATS[d.source])} Routes and airlines cover the same 12 months.`;

  const box = $("airport");
  document.title = `${d.iata || d.icao} ${d.name}: official traffic, skyledger`;
  if (scroll) box.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
}

document.addEventListener("click", (e) => {
  const b = e.target.closest("button[data-icao]");
  if (b) location.hash = b.dataset.icao;
});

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
    tip.innerHTML = `<b>${monthLabel(k)}</b><br>${v && v[0] != null ? full.format(v[0]) : "not published"} passengers` +
      (v && v[1] != null ? `<br>${full.format(v[1])} flights` : "");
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
  resizeTimer = setTimeout(() => { if (current) drawChart($("a-chart"), current); }, 150);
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
      delta = `<b class="${pct >= 0 ? "up" : "down"}">${pct >= 0 ? "+" : "−"}${Math.abs(pct).toFixed(1)}%</b> on the 12 months before`;
    }
    return `<section class="country" aria-labelledby="c-${c.source}">
      <header><h3 id="c-${c.source}">${esc(c.name)}</h3><span class="when">to ${monthLabel(lastK)}</span></header>
      <p class="big">${compact.format(c.pax12)} ${c.source === "CO" ? "paying passengers" : "passengers"}</p>
      <p class="delta">${delta}</p>
      ${spark(c.months, lastK)}
      <p class="delta">Monthly, ${monthLabel(Math.max(first, lastK - 12 * 8 + 1))} to ${monthLabel(lastK)}</p>
      <h4>Busiest routes</h4>
      <ol>${c.routes.slice(0, 4).map((r) => `<li><span class="pair">${codeButton(r.a, r.a_iata)} – ${codeButton(r.b, r.b_iata)}</span><span>${compact.format(r.pax)}</span></li>`).join("")}</ol>
      <h4>Busiest airports</h4>
      <ol>${c.airports.slice(0, 4).map((a) => `<li><span class="pair">${codeButton(a.icao, a.iata)} ${esc(a.city || a.name)}</span><span>${compact.format(a.pax)}</span></li>`).join("")}</ol>
    </section>`;
  }).join("");
}

function renderSources() {
  $("source-rows").innerHTML = summary.sources.map((s) => `
    <tr><td><a href="${esc(s.landing_page)}">${esc(s.title)}</a><small>${esc(s.publisher)} · ${esc(s.country_name)}</small></td>
    <td class="months">${monthLabel(fromLabel(s.first))} – ${monthLabel(fromLabel(s.last))}${s.stale ? `<small class="late">Later than usual: the newest month is ${s.months_behind} months back, usually ${s.usual_lag}</small>` : ""}</td>
    <td>${esc(s.license)}</td></tr>`).join("");
}

// ---------- start ----------
async function start() {
  try {
    [summary, airports] = await Promise.all([json("data/summary.json"), json("data/airports.json")]);
  } catch (err) {
    $("lede").textContent = `The data could not be loaded (${err.message}). Reload the page to try again.`;
    return;
  }
  const names = summary.countries.map((c) => c.name);
  $("lede").textContent = `Passengers, routes and airlines for ${full.format(summary.airports)} airports in ${names.slice(0, -1).join(", ")} and ${names.at(-1)}, from the statistics each aviation authority publishes.`;
  $("generated").textContent = `Built ${new Date(summary.generated).toUTCString().slice(5, 16)} from the latest data release.`;
  renderCountries();
  renderSources();
  const fromHash = () => {
    const h = decodeURIComponent(location.hash.slice(1)).toUpperCase();
    const a = airports.find((x) => x[0] === h || x[1] === h);
    if (a) showAirport(a[0]);
  };
  addEventListener("hashchange", fromHash);
  if (location.hash.length > 1) fromHash();
  else showAirport(airports[0][0], false);
}
start();
