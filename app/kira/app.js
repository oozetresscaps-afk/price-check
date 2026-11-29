"use strict";
/* kira: Japanese-exclusive vintage cards with TCGplayer and eBay prices.
   Data comes from data/prices.json, written every 4 hours by scripts/update_prices.py (PROFILE=kira). */

const DATA_URL = "data/prices.json";
const CONDS = [["NM", "Near Mint"], ["LP", "Lightly Played"], ["MP", "Moderately Played"], ["HP", "Heavily Played"], ["DMG", "Damaged"]];
const PRINT_ORDER = ["Normal", "Unlimited", "1st Edition", "Holofoil", "Unlimited Holofoil", "1st Edition Holofoil", "Reverse Holofoil"];
const TAB_LABEL = { Vending: "Vending", VS: "VS", Web: "web", Promos: "Promos", Decks: "Intro & decks" };
const SORTS = { num: "Sort: Number", price: "Sort: Price", deal: "Sort: Best deal" };
const DEAL_PCT = 0.02, DEAL_MIN = 0.25;   // a deal is at least 2% and 25¢ under market

const $ = (id) => document.getElementById(id);
const store = {
  get(k, d) { try { const v = localStorage.getItem("kira:" + k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem("kira:" + k, JSON.stringify(v)); } catch {} },
};
const state = {
  data: null, q: "", tab: store.get("tab", "all"), cond: store.get("cond", "NM"), sort: store.get("sort", "num"),
  deal: store.get("deal", false), cart: store.get("cart", []), credit: store.get("credit", 10), refreshing: false, fetchedOk: false, tried: false,
};

const usd = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const fmt = (v) => (v == null ? "—" : usd.format(v));
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
const norm = (s) => String(s || "").toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/[’']/g, "'");
const pOrder = (p) => { const i = PRINT_ORDER.indexOf(p); return i < 0 ? 50 : i; };
const ptag = (p) => (p === "Normal" || p === "Unlimited" ? "" : p.replace("Holofoil", "Holo"));
function shortDate(iso) {
  if (!iso) return "";
  const d = new Date(iso + (iso.length === 10 ? "T12:00:00" : ""));
  return d.toLocaleDateString("en-US", { month: "short", day: "numeric" });
}
function ago(iso) {
  if (!iso) return "never";
  const mins = Math.max(1, Math.round((Date.now() - new Date(iso).getTime()) / 60000));
  if (mins < 60) return `${mins} min ago`;
  const hrs = Math.round(mins / 60);
  if (hrs < 36) return `${hrs} hour${hrs === 1 ? "" : "s"} ago`;
  return `${Math.round(hrs / 24)} days ago`;
}

/* ---------- data ---------- */

function prepare(d) {
  const setOf = new Map(d.sets.map((s, i) => [s.id, { ...s, i }]));
  d.rows = [];
  for (const c of d.cards) {
    const s = setOf.get(c.set) || {};
    c.tab = s.tab || ""; c.abbr = s.abbr || ""; c.setName = s.name || "";
    c.p = c.p || {}; c.l = c.l || {}; c.s = c.s || []; c.e = c.e || [];
    c.key = norm(c.name);
    const n = /(\d+)/.exec(c.num || "");
    c.order = (s.i ?? 99) * 100000 + (n ? Number(n[1]) : 50000);
    const prints = new Set([...Object.keys(c.p), ...Object.keys(c.l), ...c.s.map((x) => x[1])]);
    if (!prints.size) prints.add("Normal");
    c.prints = [...prints].sort((a, b) => pOrder(a) - pOrder(b));
    for (const p of c.prints) d.rows.push({ c, p });
  }
  d.rows.sort((a, b) => a.c.order - b.c.order || a.c.key.localeCompare(b.c.key) || pOrder(a.p) - pOrder(b.p));
  d.tabs = [...new Set(d.sets.filter((s) => s.count).map((s) => s.tab))];
  d.byId = new Map(d.cards.map((c) => [String(c.id), c]));
  return d;
}

/* TCGplayer only publishes a market price for Near Mint on Japanese cards. For other conditions,
   fall back to the median of that condition's recent sales (2 or more), labeled "sold avg". */
function bench(c, p, k) {
  const m = c.p[p]?.[k];
  if (m != null) return { v: m, kind: "market" };
  const v = c.s.filter((s) => s[1] === p && s[0] === k).map((s) => s[2]).sort((a, b) => a - b);
  if (v.length < 2) return { v: null, kind: "market" };
  const mid = v.length >> 1;
  return { v: v.length % 2 ? v[mid] : (v[mid - 1] + v[mid]) / 2, kind: "sold avg", n: v.length };
}
const market = (c, p, k) => bench(c, p, k).v;
const lowest = (c, p, k) => c.l[p]?.[k] || null;            // [price, shipping]
const lastSale = (c, p, k) => c.s.find((s) => s[1] === p && s[0] === k) || null;
const anySale = (c, p) => c.s.find((s) => s[1] === p) || null;
const ebayFor = (c, p) => (c.e.length && p === c.prints[0] ? c.e : null);   // eBay listings don't say printing
function dealPct(c, p, k) {
  const m = market(c, p, k), lo = lowest(c, p, k);
  if (!m || !lo) return null;
  const t = lo[0] + lo[1];
  return t <= m * (1 - DEAL_PCT) && m - t >= DEAL_MIN ? (m - t) / m : null;
}
const tcgUrl = (c) => `https://www.tcgplayer.com/product/${c.id}`;
const ebaySoldUrl = (c) => `https://www.ebay.com/sch/i.html?LH_Sold=1&LH_Complete=1&_nkw=${encodeURIComponent(
  `${c.name.replace(/\s*[\[(][^\])]*[\])]/g, "")} ${c.tab === "Vending" ? "vending " : c.tab === "VS" ? "vs " : ""}japanese pokemon`)}`;

async function load(fresh) {
  const r = await fetch(fresh ? `${DATA_URL}?fresh=${Date.now()}` : DATA_URL, fresh ? { cache: "no-store" } : {});
  if (!r.ok) throw new Error(r.status);
  return prepare(await r.json());
}

async function refresh(manual) {
  if (state.refreshing) return;
  state.refreshing = true; $("refresh").classList.add("spinning"); renderStatus();
  try {
    const d = await load(true);
    const changed = !state.data || d.updated !== state.data.updated || d.listingsUpdated !== state.data.listingsUpdated || d.ebayUpdated !== state.data.ebayUpdated;
    state.data = d; state.fetchedOk = true;
    if (changed || manual) { renderChips(); renderList(); renderCartCount(); }
    navigator.serviceWorker?.controller?.postMessage({ type: "cache-images", urls: d.cards.filter((c) => c.img).map((c) => `img/${c.id}.jpg`) });
  } catch { state.fetchedOk = false; }
  finally { state.refreshing = false; state.tried = true; $("refresh").classList.remove("spinning"); renderStatus(); }
}

/* ---------- header + controls ---------- */

function renderStatus() {
  const d = state.data;
  let t;
  if (state.refreshing) t = "Checking for new prices…";
  else if (!d) t = "Needs internet once to load prices.";
  else {
    t = `${!navigator.onLine || (state.tried && !state.fetchedOk) ? "Offline. " : ""}TCGplayer prices from ${ago(d.updated)}`;
    t += d.ebayUpdated ? `, eBay from ${ago(d.ebayUpdated)}` : ", eBay not set up yet";
  }
  $("status").textContent = t;
}

function renderChips() {
  const tabs = ["all", ...(state.data?.tabs || [])];
  if (!tabs.includes(state.tab)) state.tab = "all";
  $("chips").innerHTML = `<button class="chip deal" type="button" data-deal aria-pressed="${state.deal}">🔥 Deals</button><span class="gap" aria-hidden="true"></span>`
    + tabs.map((t) => `<button class="chip" type="button" data-tab="${esc(t)}" aria-pressed="${t === state.tab}">${t === "all" ? "All" : esc(TAB_LABEL[t] || t)}</button>`).join("");
  $("cond").innerHTML = CONDS.map(([k, l]) => `<button type="button" data-cond="${k}" aria-label="${l}" aria-pressed="${k === state.cond}">${k}</button>`).join("");
  $("sort").textContent = SORTS[state.sort];
}

/* ---------- list ---------- */

function filtered() {
  const d = state.data; if (!d) return [];
  const q = norm(state.q.trim());
  let list = d.rows.filter(({ c }) => state.tab === "all" || c.tab === state.tab);
  if (q) list = list.filter(({ c }) => c.key.includes(q) || norm(c.num).startsWith(q) || norm(c.setName).includes(q));
  if (state.deal) list = list.filter(({ c, p }) => dealPct(c, p, state.cond) != null);
  const k = state.cond;
  if (state.sort === "price") list = [...list].sort((a, b) => (market(b.c, b.p, k) ?? -1) - (market(a.c, a.p, k) ?? -1));
  if (state.sort === "deal") list = [...list].sort((a, b) => (dealPct(b.c, b.p, k) ?? -1) - (dealPct(a.c, a.p, k) ?? -1));
  return list;
}

function rowHTML({ c, p }) {
  const k = state.cond;
  const m = market(c, p, k), lo = lowest(c, p, k), s = lastSale(c, p, k) || anySale(c, p);
  const dp = dealPct(c, p, k);
  const eb = ebayFor(c, p)?.[0];
  const loT = lo ? lo[0] + lo[1] : null, ebT = eb ? eb[0] + eb[1] : null;
  const tcgWins = loT != null && ebT != null && loT < ebT - 0.004, ebWins = loT != null && ebT != null && ebT < loT - 0.004;
  const tag = ptag(p);
  return `<button class="row${dp != null ? " deal" : ""}" type="button" data-id="${c.id}" data-p="${esc(p)}">
    ${c.img ? `<img class="thumb" src="img/${c.id}.jpg" alt="" loading="lazy" decoding="async" width="64" height="89">` : `<span class="thumb"></span>`}
    <span class="who"><span class="name">${esc(c.name)}</span><span class="meta">${esc([c.abbr, c.num].filter(Boolean).join(" "))}${c.rarity ? `, ${esc(c.rarity)}` : ""}</span>${tag ? `<span class="ptag">${esc(tag)}</span>` : ""}</span>
    <span class="val"><span class="price${m == null ? " none" : ""}">${fmt(m)}</span><small>${k} ${bench(c, p, k).kind}</small></span>
    <span class="stats">
      ${dp != null ? `<span class="dealtag">🔥 ${Math.round(dp * 100)}% under market</span>` : ""}
      <span class="stat${tcgWins ? " win" : ""}">TCGplayer <b>${lo ? fmt(loT) : "none"}</b>${lo ? " shipped" : ` in ${k}`}</span>
      <span class="stat">Sold <b>${s ? fmt(s[2]) : "—"}</b>${s ? ` ${s[0] !== k ? s[0] + ", " : ""}${shortDate(s[3])}` : ""}</span>
      ${eb ? `<span class="stat${ebWins ? " win" : ""}">eBay <b>${fmt(ebT)}</b> shipped</span>` : ""}
    </span>
  </button>`;
}

let token = 0;
function renderList() {
  const el = $("list");
  if (!state.data) { el.innerHTML = `<div class="empty"><strong>No prices yet</strong>Connect to the internet and tap ↻. After that kira works offline too.</div>`; $("count").textContent = ""; return; }
  const rows = filtered();
  $("count").textContent = `${rows.length.toLocaleString()} ${rows.length === 1 ? "card" : "cards"}${state.deal ? (state.cond === "NM" ? " under market" : " under market or sold avg") : ""}, ${state.cond}`;
  if (!rows.length) {
    el.innerHTML = state.deal
      ? `<div class="empty"><strong>No deals right now</strong>Nothing in ${state.cond} is listed under market on TCGplayer here. Try another condition or set.</div>`
      : `<div class="empty"><strong>Nothing matches</strong>Try a different name, number or set.</div>`;
    return;
  }
  const t = ++token;
  el.innerHTML = rows.slice(0, 40).map(rowHTML).join("");
  if (rows.length > 40) setTimeout(() => { if (t === token) el.insertAdjacentHTML("beforeend", rows.slice(40).map(rowHTML).join("")); }, 30);
}

/* ---------- card sheet ---------- */

const sheet = $("sheet");
const view = { mode: null, c: null, p: null };

function inCart(c, p, k) { return state.cart.some((it) => String(it.id) === String(c.id) && it.p === p && it.k === k); }

function renderCard() {
  const { c, p } = view, k = state.cond;
  const eb = ebayFor(c, p);
  const rows = CONDS.map(([ck]) => {
    const b = bench(c, p, ck), m = b.v, lo = lowest(c, p, ck), s = lastSale(c, p, ck);
    const cls = [ck === k ? "cur" : "", dealPct(c, p, ck) != null ? "deal" : ""].filter(Boolean).join(" ");
    return `<tr${cls ? ` class="${cls}"` : ""}><td>${ck}</td><td>${fmt(m)}${m != null && b.kind !== "market" ? `<small>sold avg of ${b.n}</small>` : ""}</td>
      <td>${lo ? `${fmt(lo[0])}<small>${lo[1] ? `+${fmt(lo[1])} ship` : "free ship"}</small>` : "—"}</td>
      <td>${s ? `${fmt(s[2])}<small>${shortDate(s[3])}</small>` : "—"}</td></tr>`;
  }).join("");
  const sales = c.s.filter((s) => s[1] === p).slice(0, 10);
  const added = inCart(c, p, k);
  sheet.innerHTML = `<div class="sin">
    <button class="close" type="button" data-close aria-label="Close">✕</button>
    <div class="head">
      ${c.img ? `<img src="img/${c.id}.jpg" alt="${esc(c.name)} card">` : `<span class="noimg"></span>`}
      <div><h2 id="sheet-title">${esc(c.name)}</h2><p>${esc(c.setName)} ${esc(c.num)}</p>${c.rarity ? `<p>${esc(c.rarity)}</p>` : ""}${ptag(p) ? `<span class="ptag">${esc(ptag(p))}</span>` : ""}</div>
    </div>
    ${c.prints.length > 1 ? `<div class="segp">${c.prints.map((x) => `<button class="chip" type="button" data-print="${esc(x)}" aria-pressed="${x === p}">${esc(ptag(x) || "Normal")}</button>`).join("")}</div>` : ""}
    <table><thead><tr><th>Cond.</th><th>Market</th><th>TCGplayer low</th><th>Last sold</th></tr></thead><tbody>${rows}</tbody></table>
    <p class="fine">Green rows are under market right now. TCGplayer only gives Near Mint market prices for Japanese cards, so other conditions use the middle of their recent sales ("sold avg") when there are at least two. TCGplayer low is the cheapest copy listed in that condition, shipping to the US.</p>
    <div class="btns">
      <button class="btn pri${added ? " on" : ""}" type="button" data-addcart>${added ? `✓ In compare cart (${k})` : `Add to compare cart (${k})`}</button>
      <a class="btn" href="${tcgUrl(c)}" target="_blank" rel="noopener">Open on TCGplayer</a>
      <a class="btn" href="${ebaySoldUrl(c)}" target="_blank" rel="noopener">eBay sold prices</a>
    </div>
    <h3>eBay right now</h3>
    ${eb ? `<ul class="listings">${eb.map((x) => `<li><a href="${esc(x[2])}" target="_blank" rel="noopener"><span class="t">${esc(x[3])}</span><span class="p">${fmt(x[0] + x[1])}<small>${x[1] ? `incl. ${fmt(x[1])} ship` : "free ship"}</small></span></a></li>`).join("")}</ul>
      <p class="fine">Cheapest ungraded Buy It Now listings that look like this card, checked ${ago(state.data.ebayUpdated)}. eBay doesn't say printing or condition, so check the photos.</p>`
      : `<p class="none">${c.e.length ? `eBay listings show on the ${esc(ptag(c.prints[0]) || "Normal")} version.` : state.data.ebayUpdated ? "No matching eBay listing found." : "eBay prices turn on once the eBay keys are added (see the README)."}</p>`}
    <h3>Recent TCGplayer sales</h3>
    ${sales.length ? `<ul class="listings">${sales.map((s) => `<li><span class="r"><span class="t">${shortDate(s[3])}, ${s[0]}</span><span class="p">${fmt(s[2])}</span></span></li>`).join("")}</ul>` : `<p class="none">No recent sales of this version.</p>`}
  </div>`;
}

/* ---------- compare cart ---------- */

function cartItems() {
  return state.cart.map((it) => ({ it, c: state.data?.byId.get(String(it.id)) })).filter((x) => x.c);
}
function renderCartCount() {
  const n = state.data ? cartItems().length : state.cart.length;
  $("cartn").hidden = !n; $("cartn").textContent = n;
}
function renderCart() {
  const items = cartItems(), cr = Math.min(Math.max(Number(state.credit) || 0, 0), 50) / 100;
  let tcg = 0, tcgN = 0, eb = 0, ebN = 0, mix = 0, mixN = 0, mk = 0, mkN = 0;
  const lines = items.map(({ it, c }) => {
    const lo = lowest(c, it.p, it.k), e = ebayFor(c, it.p)?.[0], m = market(c, it.p, it.k);
    const tT = lo ? lo[0] + lo[1] : null, eT = e ? e[0] + e[1] : null, tNet = tT != null ? tT * (1 - cr) : null;
    if (tT != null) { tcg += tT; tcgN++; }
    if (eT != null) { eb += eT; ebN++; }
    if (m != null) { mk += m; mkN++; }
    const best = [tNet, eT].filter((v) => v != null);
    if (best.length) { mix += Math.min(...best); mixN++; }
    const where = tNet != null && eT != null ? (tNet <= eT ? "TCGplayer" : "eBay") : tNet != null ? "TCGplayer" : eT != null ? "eBay" : "";
    return `<div class="citem">
      ${c.img ? `<img src="img/${c.id}.jpg" alt="">` : `<span class="noimg"></span>`}
      <span class="nm">${esc(c.name)} <small>${esc([[c.abbr, c.num].filter(Boolean).join(" "), ptag(it.p), it.k].filter(Boolean).join(", "))}</small></span>
      <button class="rm" type="button" data-rm="${esc(it.id)}|${esc(it.p)}|${it.k}" aria-label="Remove ${esc(c.name)}">✕</button>
      <span class="sub"><span>Market ${fmt(m)}</span><span>TCGplayer ${fmt(tT)}${tT != null && cr ? ` (${fmt(tNet)} after credit)` : ""}</span><span>eBay ${fmt(eT)}</span>${where ? `<span class="w">Cheaper on ${where}</span>` : ""}
        <a href="${tcgUrl(c)}" target="_blank" rel="noopener">TCGplayer ↗</a>${e ? `<a href="${esc(e[2])}" target="_blank" rel="noopener">eBay ↗</a>` : ""}</span>
    </div>`;
  }).join("");
  const n = items.length;
  const miss = (k) => (k < n ? `, ${n - k} not listed` : "");
  const tNetTot = tcg * (1 - cr);
  const best = Math.min(...[tcgN === n && n ? tNetTot : Infinity, ebN === n && n ? eb : Infinity]);
  sheet.innerHTML = `<div class="sin">
    <button class="close" type="button" data-close aria-label="Close">✕</button>
    <h2 id="sheet-title" style="font:800 26px/1.1 var(--fun);margin:8px 0 4px">Compare cart</h2>
    <p class="fine" style="margin-top:0">Add the cards you're eyeing on TCGplayer, then see where each is cheapest.</p>
    ${n ? `<label class="credit">TCGplayer store credit back <input id="credit" inputmode="decimal" value="${esc(state.credit)}" aria-label="Store credit percent">%</label>
    <div class="totals">
      <div class="trow"><span>Market total<small>${n} card${n > 1 ? "s" : ""}${miss(mkN)}</small></span><b>${fmt(mkN ? mk : null)}</b></div>
      <div class="trow${tcgN === n && tNetTot === best ? " best" : ""}"><span>TCGplayer, cheapest of each<small>${fmt(tcg)} shipped${cr ? `, after ${Math.round(cr * 100)}% back` : ""}${miss(tcgN)}</small></span><b>${fmt(tcgN ? tNetTot : null)}</b></div>
      <div class="trow${ebN === n && eb === best ? " best" : ""}"><span>eBay, cheapest of each<small>Buy It Now, shipped${miss(ebN)}</small></span><b>${fmt(ebN ? eb : null)}</b></div>
      <div class="trow"><span>Best of both<small>each card where it's cheapest${miss(mixN)}</small></span><b>${fmt(mixN ? mix : null)}</b></div>
    </div>
    <p class="fine">Shipping is counted per card, so buying several from one TCGplayer seller usually costs less than shown.</p>
    ${lines}
    <div class="btns"><button class="btn" type="button" data-clear style="grid-column:1/-1">Empty the cart</button></div>`
    : `<p class="none">Nothing here yet. Open any card and tap <b>Add to compare cart</b>.</p>`}
  </div>`;
}

function show(mode) {
  view.mode = mode;
  mode === "cart" ? renderCart() : renderCard();
  if (!sheet.open) sheet.showModal();
  sheet.scrollTop = 0;
}

/* ---------- events ---------- */

$("chips").addEventListener("click", (e) => {
  const d = e.target.closest("[data-deal]"), t = e.target.closest("[data-tab]");
  if (d) { state.deal = !state.deal; store.set("deal", state.deal); }
  else if (t) { state.tab = t.dataset.tab; store.set("tab", state.tab); }
  else return;
  renderChips(); renderList();
});
$("cond").addEventListener("click", (e) => {
  const b = e.target.closest("[data-cond]"); if (!b) return;
  state.cond = b.dataset.cond; store.set("cond", state.cond); renderChips(); renderList();
});
$("sort").addEventListener("click", () => {
  state.sort = { num: "price", price: "deal", deal: "num" }[state.sort] || "num"; store.set("sort", state.sort); renderChips(); renderList();
});
let qt;
$("q").addEventListener("input", (e) => { clearTimeout(qt); qt = setTimeout(() => { state.q = e.target.value; renderList(); }, 120); });
$("list").addEventListener("click", (e) => {
  const r = e.target.closest(".row"); if (!r) return;
  view.c = state.data.byId.get(r.dataset.id); view.p = r.dataset.p; show("card");
});
$("cartbtn").addEventListener("click", () => { if (state.data) show("cart"); });
$("refresh").addEventListener("click", () => refresh(true));
sheet.addEventListener("click", (e) => {
  if (e.target === sheet || e.target.closest("[data-close]")) { sheet.close(); return; }
  const pr = e.target.closest("[data-print]");
  if (pr) { view.p = pr.dataset.print; renderCard(); return; }
  if (e.target.closest("[data-addcart]")) {
    const { c, p } = view, k = state.cond;
    state.cart = inCart(c, p, k) ? state.cart.filter((it) => !(String(it.id) === String(c.id) && it.p === p && it.k === k)) : [...state.cart, { id: c.id, p, k }];
    store.set("cart", state.cart); renderCartCount(); renderCard(); return;
  }
  const rm = e.target.closest("[data-rm]");
  if (rm) {
    const [id, p, k] = rm.dataset.rm.split("|");
    state.cart = state.cart.filter((it) => !(String(it.id) === id && it.p === p && it.k === k));
    store.set("cart", state.cart); renderCartCount(); renderCart(); return;
  }
  if (e.target.closest("[data-clear]")) { state.cart = []; store.set("cart", state.cart); renderCartCount(); renderCart(); }
});
sheet.addEventListener("change", (e) => {
  if (e.target.id === "credit") { state.credit = Number(e.target.value) || 0; store.set("credit", state.credit); renderCart(); }
});
window.addEventListener("online", () => refresh(false));
window.addEventListener("offline", renderStatus);

/* ---------- start ---------- */

renderChips();
(async () => {
  try { state.data = await load(false); } catch {}
  renderChips(); renderList(); renderStatus(); renderCartCount();
  if (navigator.onLine) refresh(false);
})();
if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {});
