#!/usr/bin/env python3
"""Refresh TCGplayer data for the sets showy tracks.

Writes app/data/prices.json with, for every card:
  p  market price per printing and condition (TCGplayer price guide)
  l  cheapest live listing per printing and condition: [item price, shipping]
  s  sales from about the last two months, plus the latest sale for every
     printing and condition seen: [condition, printing, price, date]
and saves card thumbnails into app/img/ so the app works offline.

Printings are stored by TCGplayer's own names ("Normal", "Reverse Holofoil",
"Holofoil", "1st Edition", ...). Standard library only.
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

# Fixed sets (TCGplayer set IDs).
SETS = [
    {"id": 1375, "name": "Expedition", "abbr": "EX", "tab": "Expedition", "cat": 3},
    {"id": 1397, "name": "Aquapolis", "abbr": "AQ", "tab": "Aquapolis", "cat": 3},
    {"id": 1372, "name": "Skyridge", "abbr": "SK", "tab": "Skyridge", "cat": 3},
]
# Sets found by name in TCGplayer's set list each run (3 = Pokemon, 85 = Pokemon Japan).
FIND = [
    {"cats": [3], "pattern": r"^(WoTC Promo|Wizards Black Star Promos?)$", "tab": "Promos", "abbr": "Promo"},
    {"cats": [3, 85], "pattern": r"(?i)vending|expansion sheet", "tab": "Vending", "abbr": "Vend"},
    {"cats": [85], "pattern": r"^(Pok[eé]mon |Pokemon Card )?VS$", "tab": "VS", "abbr": "VS"},
]
TAB_ORDER = ["Expedition", "Aquapolis", "Skyridge", "Promos", "Vending", "VS"]
LANG = {3: (1, "English"), 85: (7, "Japanese")}

# PROFILE picks which app the job feeds: showy (default) or kira, the Japanese-exclusives app.
PROFILE = os.environ.get("PROFILE", "showy")
if PROFILE == "kira":
    SETS = []
    FIND = [
        {"cats": [85], "pattern": r"(?i)vending|expansion sheet", "tab": "Vending", "abbr": "Vend"},
        {"cats": [85], "pattern": r"^(Pok[eé]mon |Pokemon Card )?VS$", "tab": "VS", "abbr": "VS"},
        {"cats": [85], "pattern": r"^(Pok[eé]mon |Pokemon Card )?[Ww]eb$", "tab": "Web", "abbr": "Web"},
        {"cats": [85], "pattern": r"^([PTJ] Promotional cards|Unnumbered Promotional cards|CoroCoro Promotional Cards|Pokemon Card Information Promotional cards"
                                  r"|Pokemon Card Fan Club|Japanese CD Promo|Trainer Prize Cards|Player Placement Trainer Promos|McDonald's Pok[eé]mon-e Minimum Pack)$",
         "tab": "Promos", "abbr": "Promo"},
        {"cats": [85], "pattern": r"^(Intro Pack (Neo )?\(|Quick Starter Gift Set)", "tab": "Decks", "abbr": "Deck"},
    ]
    KIRA_ABBR = {
        "P Promotional cards": "P promo", "T Promotional cards": "T promo", "J Promotional cards": "J promo",
        "Unnumbered Promotional cards": "Unnumbered", "CoroCoro Promotional Cards": "CoroCoro",
        "Pokemon Card Information Promotional cards": "Card Info", "Pokemon Card Fan Club": "Fan Club",
        "Japanese CD Promo": "CD promo", "Trainer Prize Cards": "Trophy", "Player Placement Trainer Promos": "Placement",
        "Pokemon Web": "web", "Intro Pack (Bulbasaur)": "Intro Bulbasaur", "Intro Pack (Squirtle)": "Intro Squirtle",
        "Intro Pack Neo (Chikorita)": "Intro Neo Chikorita", "Intro Pack Neo (Totodile)": "Intro Neo Totodile",
        "Quick Starter Gift Set (Green Deck)": "QSG Green", "Quick Starter Gift Set (Red Deck)": "QSG Red",
    }
    TAB_ORDER = ["Vending", "VS", "Web", "Promos", "Decks"]

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
APP_DIR = os.path.join(APP, "kira") if PROFILE == "kira" else APP
DATA_FILE = os.path.join(APP_DIR, "data", "prices.json")
IMG_DIR = os.path.join(APP_DIR, "img")

SETNAMES_URL = "https://mpapi.tcgplayer.com/v2/Catalog/SetNames?categoryId={cat}&active=true"
PRICE_URLS = [
    "https://infinite-api.tcgplayer.com/priceguide/set/{id}/cards/?rows=5000&productTypeID=1",
    "https://infinite-api.tcgplayer.com/priceguide/set/{id}/cards/?rows=5000",
]
SALES_URL = "https://mpapi.tcgplayer.com/v2/product/{id}/latestsales"
LISTINGS_URL = "https://mp-search-api.tcgplayer.com/v1/product/{id}/listings"
IMG_URL = "https://tcgplayer-cdn.tcgplayer.com/product/{id}_200w.jpg"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/128.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://www.tcgplayer.com",
    "Referer": "https://www.tcgplayer.com/",
}

CONDITIONS = [
    ("Near Mint", "NM"),
    ("Lightly Played", "LP"),
    ("Moderately Played", "MP"),
    ("Heavily Played", "HP"),
    ("Damaged", "DMG"),
]

SALES_DAYS = 61          # keep every sale from roughly the last two months
SALES_PAGE = 25          # asked for per request; the feed currently answers with 5
SALES_MAX_PAGES = 12     # deepest look back on a full refresh
SALES_KEEP = 60          # cap on stored sales per card (latest per printing/condition kept on top)
DEEP_EVERY_DAYS = 14     # redo the full two-month look back this often
COND_IDS = {"NM": 1, "LP": 2, "MP": 3, "HP": 4, "DMG": 5}   # TCGplayer condition ids
TARGET_CONDS = ("NM", "LP", "MP")                           # look these up directly when missing
TARGET_EVERY_DAYS = 3
LISTINGS_SIZE = 50       # cheapest listings checked per card
DELAY = 0.2              # seconds between requests, to stay polite
SKIP_SALES = os.environ.get("SKIP_SALES") == "1"
SKIP_LISTINGS = os.environ.get("SKIP_LISTINGS") == "1"
SKIP_IMAGES = os.environ.get("SKIP_IMAGES") == "1"

# eBay (optional). Needs a free eBay developer app's keys saved as GitHub secrets
# EBAY_CLIENT_ID and EBAY_CLIENT_SECRET. Without them the eBay step is skipped.
EBAY_ID = os.environ.get("EBAY_CLIENT_ID", "").strip() if PROFILE == "kira" else ""
EBAY_SECRET = os.environ.get("EBAY_CLIENT_SECRET", "").strip()
EBAY_EVERY_HOURS = 12    # eBay allows 5,000 searches a day; twice a day keeps well under it
EBAY_TOKEN_URL = "https://api.ebay.com/identity/v1/oauth2/token"
EBAY_SEARCH_URL = "https://api.ebay.com/buy/browse/v1/item_summary/search"
EBAY_CATEGORY = "183454"  # CCG Individual Cards
EBAY_SKIP_WORDS = re.compile(r"(?i)\b(lot|lots|proxy|custom|orica|fan ?art|digital|psa|bgs|cgc|sgc|graded|bulk|choose|pick|you pick|mystery|repack|sticker|sleeve|binder|empty|playmat|coin|code card)\b")


def log(msg):
    print(msg, flush=True)


def request(url, body=None, retries=3, raw=False):
    """GET (or POST when body is given) with retries on throttling/server errors."""
    data = None
    headers = dict(HEADERS)
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, data=data, headers=headers,
                                         method="POST" if body is not None else "GET")
            with urllib.request.urlopen(req, timeout=30) as resp:
                payload = resp.read()
                return payload if raw else json.loads(payload)
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                time.sleep(2 * (attempt + 1) ** 2)
                continue
            raise
        except (urllib.error.URLError, TimeoutError):
            if attempt < retries - 1:
                time.sleep(2 * (attempt + 1))
                continue
            raise


def describe(e):
    text = str(e)
    if isinstance(e, urllib.error.HTTPError):
        try:
            text += " " + e.read()[:300].decode("utf-8", "replace")
        except Exception:
            pass
    return text[:400]


def pick(d, *names):
    """Read a field regardless of capitalisation (productID / productId)."""
    if not isinstance(d, dict):
        return None
    lower = {k.lower(): v for k, v in d.items()}
    for n in names:
        if n.lower() in lower:
            return lower[n.lower()]
    return None


def condition_code(text):
    text = (text or "").strip()
    for name, code in CONDITIONS:
        if text.startswith(name):
            return code
    return None


def printing_name(text):
    text = (text or "").strip()
    return text or "Normal"


def clean_name(name):
    # "Alakazam (33)" -> "Alakazam", "Ampharos (H1)" -> "Ampharos", "Drowzee (74a)" -> "Drowzee"
    return re.sub(r"\s*\((?:H)?\d+[a-zA-Z]?\)\s*$", "", name or "").strip()


def clean_number(num):
    # "033/165" -> "33/165", "H01/H32" -> "H1/H32", "074a/147" -> "74a/147"
    def strip(part):
        m = re.match(r"^([A-Za-z]*)0*(\d+)([A-Za-z]?)$", part.strip())
        return f"{m.group(1)}{m.group(2)}{m.group(3)}" if m else part.strip()
    return "/".join(strip(p) for p in (num or "").split("/") if p.strip())


def clean_rarity(r):
    r = (r or "").strip()
    return "" if r.lower() in ("none", "null") else r


def money(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return round(v, 2) if v > 0 else None


def short_abbr(rule, name):
    if rule["tab"] == "Vending":
        m = re.search(r"(?:Series|Sheet)\s*(\d+)", name, re.I)
        return f"Vend {m.group(1)}" if m else "Vend"
    if PROFILE == "kira":
        if name.startswith("McDonald"):
            return "McDonald's"
        return KIRA_ABBR.get(name, rule["abbr"])
    return rule["abbr"]


JP_SCAN = []


def find_sets(previous_sets):
    """Look up the extra sets by name in TCGplayer's catalogue."""
    found, errors = [], []
    names_by_cat = {}
    for cat in sorted({c for rule in FIND for c in rule["cats"]}):
        try:
            data = request(SETNAMES_URL.format(cat=cat))
            rows = pick(data, "results") or (data if isinstance(data, list) else [])
            names_by_cat[cat] = [(pick(r, "setNameId", "groupId", "id"), pick(r, "name") or "", pick(r, "urlName", "cleanSetName") or "") for r in rows]
            log(f"Category {cat}: {len(names_by_cat[cat])} sets listed")
        except Exception as e:
            errors.append(f"category {cat}: {describe(e)}")
            log(f"Could not list sets for category {cat}: {describe(e)}")
    candidates = [f"{name} ({sid}, cat {cat})" for cat, rows in names_by_cat.items() for sid, name, _ in rows
                  if re.search(r"(?i)vend|sheet|\bvs\b|wotc|wizards", name)]
    # Japanese sets that may hold vintage exclusives (promos, web, decks), to pick from by hand
    global JP_SCAN
    JP_SCAN = [f"{name} ({sid})" for sid, name, _ in names_by_cat.get(85, [])
               if re.search(r"(?i)promo|\bweb\b|jumbo|corocoro|old back|unnumbered|intro|starter|half deck|gift|trainer|fan club|mcdonald|e-card|card e\b|\bp\b|\bt\b", name)]
    seen = {s["id"] for s in SETS}
    for rule in FIND:
        for cat in rule["cats"]:
            for sid, name, url in names_by_cat.get(cat, []):
                if sid and sid not in seen and re.search(rule["pattern"], name):
                    seen.add(sid)
                    found.append({"id": sid, "name": name, "abbr": short_abbr(rule, name), "tab": rule["tab"], "cat": cat, "url": url})
                    log(f"Found {rule['tab']}: {name} ({sid}, category {cat})")
    # If the catalogue lookup failed, fall back to sets found on an earlier run.
    if errors:
        for s in previous_sets:
            if s.get("tab") in {r["tab"] for r in FIND} and s["id"] not in seen:
                seen.add(s["id"])
                found.append({k: s[k] for k in ("id", "name", "abbr", "tab", "cat", "url") if k in s})
    return found, errors, candidates[:60]


def fetch_set_prices(s):
    rows = []
    for url in PRICE_URLS:
        data = request(url.format(id=s["id"]))
        rows = pick(data, "result") or []
        if rows:
            break
    cards = {}
    for row in rows:
        pid = pick(row, "productID", "productId")
        if pid is None:
            continue
        pname = printing_name(pick(row, "printing"))
        ccode = condition_code(pick(row, "condition"))
        card = cards.setdefault(pid, {
            "id": pid,
            "set": s["id"],
            "name": clean_name(pick(row, "productName")),
            "num": clean_number(pick(row, "number")),
            "rarity": clean_rarity(pick(row, "rarity")),
            "p": {},
        })
        if ccode:
            price = money(pick(row, "marketPrice"))
            card["p"].setdefault(pname, {})
            if price is not None:
                card["p"][pname][ccode] = price
    return list(cards.values())


SEARCH_URL = "https://mp-search-api.tcgplayer.com/v1/search/request?q={q}&isList=false"
PRODUCT_LINE = {3: "pokemon", 85: "pokemon-japan"}


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")


def search_page(cat, q, set_slug, start):
    term = {"productLineName": [PRODUCT_LINE.get(cat, "pokemon")]}
    if set_slug:
        term["setName"] = [set_slug]
    body = {
        "algorithm": "sales_dismax", "from": start, "size": 50,
        "filters": {"term": term, "range": {}, "match": {}},
        "listingSearch": {"context": {"cart": {}}, "filters": {"term": {"sellerStatus": "Live", "channelId": 0},
                          "range": {"quantity": {"gte": 1}}, "exclude": {"channelExclusion": 0}}},
        "context": {"cart": {}, "shippingCountry": "US", "userProfile": {}},
        "settings": {"useFuzzySearch": False, "didYouMean": {}},
        "sort": {},
    }
    data = request(SEARCH_URL.format(q=urllib.request.quote(q)), body=body)
    outer = pick(data, "results") or []
    block = outer[0] if outer and isinstance(outer[0], dict) else {}
    return pick(block, "results") or [], pick(block, "totalResults") or 0


def fetch_set_from_search(s, debug):
    """List a set's cards through TCGplayer's search when the price guide has nothing."""
    cat = s.get("cat", 3)
    attempts = [("", s.get("url") or slug(s["name"])), ("", slug(s["name"])), (s["name"], None)]
    for q, set_slug in attempts:
        cards, start, total = {}, 0, None
        try:
            while start < 1000:
                rows, total = search_page(cat, q, set_slug, start)
                if not debug.get(s["name"]):
                    debug[s["name"]] = f"q={q!r} set={set_slug!r} total={total} first={sorted(rows[0].keys())[:25] if rows else None}"
                for r in rows:
                    pid = pick(r, "productId", "productID")
                    sid = pick(r, "setId", "groupId")
                    if pid is None or (sid is not None and int(sid) != int(s["id"])):
                        continue
                    if pick(r, "sealed") or str(pick(r, "productTypeName") or "Cards") not in ("Cards", "Singles"):
                        continue
                    attrs = pick(r, "customAttributes") or {}
                    debug.setdefault("attrsSample", {k: attrs[k] for k in list(attrs)[:12]} if isinstance(attrs, dict) else str(attrs)[:200])
                    cards[pid] = {
                        "id": int(pid), "set": s["id"],
                        "name": clean_name(pick(r, "productName")),
                        "num": clean_number(pick(attrs, "number") or ""),
                        "rarity": clean_rarity(pick(r, "rarityName")),
                        "p": {}, "mkt": money(pick(r, "marketPrice")),
                    }
                start += 50
                if not rows or start >= (total or 0):
                    break
                time.sleep(DELAY)
        except Exception as e:
            debug[s["name"]] = f"q={q!r} set={set_slug!r} error={describe(e)}"
            continue
        if cards:
            return list(cards.values())
    return []


def sales_page(pid, langs, offset, conditions=()):
    body = {
        "conditions": list(conditions), "languages": langs, "variants": [],
        "listingType": "All", "offset": offset, "limit": SALES_PAGE,
        "time": int(time.time() * 1000),
    }
    data = request(SALES_URL.format(id=pid), body=body)
    out = []
    for sale in pick(data, "data") or []:
        ccode = condition_code(pick(sale, "condition"))
        pname = printing_name(pick(sale, "variant"))
        price = money(pick(sale, "purchasePrice"))
        date = (pick(sale, "orderDate") or "")[:10]
        if ccode and price is not None and date:
            out.append([ccode, pname, price, date])
    more = pick(data, "nextPage")
    return out, len(pick(data, "data") or []), (more is None or bool(more))


def fetch_sales(card, lang_id, stats):
    """Recent sales, built up across runs.

    TCGplayer's sales feed only ever returns the latest 5 sales (paging is
    ignored), so history is kept between runs, and for any version and
    condition that still has no sale, the latest sales in that condition are
    asked for directly. Sales from about the last two months are kept, plus
    the most recent one for every version and condition seen.
    """
    today = datetime.now(timezone.utc)
    cutoff = (today - timedelta(days=SALES_DAYS)).strftime("%Y-%m-%d")
    meta = card.get("sm") or {}
    prev = [list(x) for x in card.get("s", [])]
    langs = [lang_id]
    rows, raw, _ = sales_page(card["id"], langs, 0)
    stats["salesRequests"] += 1
    if raw == 0 and not prev:
        langs = [7 if lang_id == 1 else 1]   # card sits in the other language's catalogue
        rows, raw, _ = sales_page(card["id"], langs, 0)
        stats["salesRequests"] += 1
    known = {tuple(x) for x in prev}
    merged = [r for r in rows if tuple(r) not in known] + prev

    # Which version + condition pairs actually trade but have no sale yet?
    prints = set(card.get("p", {})) | set(card.get("l", {})) | {r[1] for r in merged} or {"Normal"}
    have = {(r[1], r[0]) for r in merged}
    def trades(p, code):
        return card.get("p", {}).get(p, {}).get(code) is not None or code in card.get("l", {}).get(p, {})
    missing = {code for p in prints for code in COND_IDS if (p, code) not in have and (trades(p, code) or code == "NM")}
    tried = meta.setdefault("t2", {})
    recent = (today - timedelta(days=TARGET_EVERY_DAYS)).strftime("%Y-%m-%d")
    for code in [c for c in COND_IDS if c in missing]:
        if tried.get(code, "") >= recent:
            continue
        tried[code] = today.strftime("%Y-%m-%d")
        time.sleep(DELAY)
        try:
            hits, _, _ = sales_page(card["id"], langs, 0, conditions=[COND_IDS[code]])
            stats["salesRequests"] += 1
            hits = [r for r in hits if r[0] == code and tuple(r) not in known]   # ignore if the filter wasn't honoured
            if hits:
                stats["targetedHits"] += 1
                merged.extend(hits)
                known.update(tuple(r) for r in hits)
        except Exception:
            pass
    meta.pop("t", None); meta.pop("deep", None); meta.pop("deep2", None)

    merged.sort(key=lambda r: r[3], reverse=True)
    keep = [r for r in merged if r[3] >= cutoff][:SALES_KEEP]
    seen = {(r[1], r[0]) for r in keep}
    for r in merged:   # never leave a version/condition blank if an older sale exists
        if (r[1], r[0]) not in seen:
            keep.append(r)
            seen.add((r[1], r[0]))
    keep.sort(key=lambda r: r[3], reverse=True)
    card["sm"] = meta
    return keep


def listing_rows(data):
    """The listings API nests results: {"results": [{"results": [listing, ...]}]}."""
    outer = pick(data, "results")
    if isinstance(outer, list) and outer and isinstance(outer[0], dict) and "results" in {k.lower() for k in outer[0]}:
        inner = pick(outer[0], "results")
        return inner if isinstance(inner, list) else []
    return outer if isinstance(outer, list) else []


def fetch_listings(pid, language):
    best, count = _fetch_listings(pid, language)
    if not best:   # retry without a language filter for cards listed under the other language
        best, count = _fetch_listings(pid, None)
    return best, count


def _fetch_listings(pid, language):
    term = {"sellerStatus": "Live", "channelId": 0}
    if language:
        term["language"] = [language]
    body = {
        "filters": {
            "term": term,
            "range": {"quantity": {"gte": 1}},
            "exclude": {"channelExclusion": 0},
        },
        "from": 0,
        "size": LISTINGS_SIZE,
        "sort": {"field": "price+shipping", "order": "asc"},
        "context": {"shippingCountry": "US", "cart": {}},
        "aggregations": ["listingType"],
    }
    data = request(LISTINGS_URL.format(id=pid), body=body)
    best, count = {}, {}
    for row in listing_rows(data):
        pname = printing_name(pick(row, "printing"))
        ccode = condition_code(pick(row, "condition"))
        price = money(pick(row, "price"))
        if not (ccode and price is not None):
            continue
        ship = pick(row, "shippingPrice", "sellerShippingPrice", "rankedShippingPrice")
        try:
            ship = round(max(float(ship or 0), 0), 2)
        except (TypeError, ValueError):
            ship = 0.0
        count[pname] = count.get(pname, 0) + 1
        cur = best.setdefault(pname, {}).get(ccode)
        if cur is None or price + ship < cur[0] + cur[1]:
            best[pname][ccode] = [price, ship]
    return best, count


def save_image(pid):
    path = os.path.join(IMG_DIR, f"{pid}.jpg")
    if os.path.exists(path) and os.path.getsize(path) > 0:
        return True
    try:
        payload = request(IMG_URL.format(id=pid), raw=True, retries=2)
    except Exception:
        return False
    if not payload or payload[:3] != b"\xff\xd8\xff":
        return False
    with open(path, "wb") as f:
        f.write(payload)
    return True


def ebay_token():
    import base64
    auth = base64.b64encode(f"{EBAY_ID}:{EBAY_SECRET}".encode()).decode()
    body = urllib.parse.urlencode({"grant_type": "client_credentials",
                                   "scope": "https://api.ebay.com/oauth/api_scope"}).encode()
    req = urllib.request.Request(EBAY_TOKEN_URL, data=body, method="POST", headers={
        "Authorization": f"Basic {auth}", "Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())["access_token"]


EBAY_HINT = {"Vending": "vending", "VS": "vs"}   # word a Japanese listing title must also have


def ebay_query(card, japanese, hint=None):
    name = re.sub(r"\s*\[[^\]]*\]|\s*\([^)]*\)", "", card["name"]).strip()
    num = (card.get("num") or "").split("/")[0].lstrip("0")
    parts = [name]
    if num and not japanese:
        parts.append(num)
    if hint:
        parts.append(hint)
    parts.append("japanese" if japanese else "pokemon")
    return " ".join(parts), name


def fetch_ebay(card, japanese, token, hint=None, set_name=""):
    """Cheapest ungraded Buy It Now listings on eBay US that look like this card: [[price, ship, url, title], ...]."""
    q, name = ebay_query(card, japanese, hint)
    params = {"q": q, "category_ids": EBAY_CATEGORY, "sort": "price", "limit": "50",
              "filter": "buyingOptions:{FIXED_PRICE},deliveryCountry:US,priceCurrency:USD,price:[0.5..]"}
    req = urllib.request.Request(f"{EBAY_SEARCH_URL}?{urllib.parse.urlencode(params)}", headers={
        "Authorization": f"Bearer {token}", "X-EBAY-C-MARKETPLACE-ID": "EBAY_US",
        "X-EBAY-C-ENDUSERCTX": "contextualLocation=country=US"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read())
    words = [w for w in re.findall(r"[a-z0-9]+", name.lower()) if len(w) > 1 and w not in {"s", "the", "of"}]
    num = (card.get("num") or "").split("/")[0].lstrip("0")
    found = []
    for it in data.get("itemSummaries", []) or []:
        title = it.get("title") or ""
        low = title.lower()
        if EBAY_SKIP_WORDS.search(title):
            continue
        if not all(w in re.sub(r"[^a-z0-9]+", " ", low) for w in words):
            continue
        if japanese and not re.search(r"(?i)japan|jp\b|jpn|japanese", title):
            continue
        if hint and not re.search(rf"(?i)\b{hint}\b", title):
            continue
        if num and not japanese:
            if not re.search(rf"(?<!\d)0*{re.escape(num)}(?!\d)", title):
                continue
            total = (card.get("num") or "").partition("/")[2]
            set_word = (set_name.split() or [""])[0].lower()
            if total and total not in low and not (set_word and set_word in low) and "promo" not in low:
                continue
        try:
            price = round(float(it["price"]["value"]), 2)
        except (KeyError, TypeError, ValueError):
            continue
        ship = 0.0
        for opt in it.get("shippingOptions") or []:
            try:
                ship = round(float(opt["shippingCost"]["value"]), 2)
                break
            except (KeyError, TypeError, ValueError):
                pass
        found.append([price, ship, it.get("itemWebUrl") or "", title[:90]])
    found.sort(key=lambda x: x[0] + x[1])
    return found[:3]


def due(stamp, hours):
    if not stamp:
        return True
    try:
        then = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return True
    return datetime.now(timezone.utc) - then >= timedelta(hours=hours) - timedelta(minutes=30)


def upgrade_old(card):
    """Data from before printing names were stored used N/R/H codes."""
    names = {"N": "Normal", "R": "Reverse Holofoil", "H": "Holofoil"}
    for key in ("p", "l", "lc"):
        if isinstance(card.get(key), dict):
            card[key] = {names.get(k, k): v for k, v in card[key].items()}
    card["s"] = [[s[0], names.get(s[1], s[1]), s[2], s[3]] for s in card.get("s", [])]
    return card


def main():
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    previous, old = {}, {}
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE) as f:
            old = json.load(f)
        previous = {c["id"]: upgrade_old(c) for c in old.get("cards", [])}

    extra, set_errors, candidates = find_sets(old.get("sets", []))
    all_sets = sorted(SETS + extra, key=lambda s: (TAB_ORDER.index(s["tab"]) if s["tab"] in TAB_ORDER else 99, s["name"]))
    cat_of = {s["id"]: s.get("cat", 3) for s in all_sets}
    set_of = {s["id"]: s for s in all_sets}

    cards, sets_out, price_failures, search_debug = [], [], 0, {}
    for s in all_sets:
        try:
            set_cards = fetch_set_prices(s)
            log(f"{s['name']}: {len(set_cards)} cards from the price guide")
            if not set_cards:
                set_cards = fetch_set_from_search(s, search_debug)
                log(f"{s['name']}: {len(set_cards)} cards from TCGplayer search ({search_debug.get(s['name'])})")
        except Exception as e:
            price_failures += 1
            set_cards = [c for c in previous.values() if c.get("set") == s["id"]]
            log(f"{s['name']}: price guide failed ({describe(e)}); kept {len(set_cards)} saved cards")
        cards.extend(set_cards)
        sets_out.append({**s, "count": len(set_cards)})

    if price_failures == len(all_sets) and not previous:
        log("Could not reach the TCGplayer price guide for any set. Nothing written.")
        sys.exit(1)

    diag = {"salesRequests": 0, "salesPagedDeeper": 0, "targetedHits": 0, "salesOk": 0, "salesFailed": 0, "listingsOk": 0, "listingsFailed": 0, "listingsEmpty": 0,
            "salesError": None, "listingsError": None, "setLookupErrors": set_errors,
            "setsFound": [f"{s['name']} ({s['id']})" for s in extra], "setCandidates": candidates,
            "emptySets": [s["name"] for s in sets_out if not s["count"]], "searchDebug": search_debug}
    for i, card in enumerate(cards):
        lang_id, language = LANG.get(cat_of.get(card["set"], 3), LANG[3])
        prev = previous.get(card["id"], {})
        card["s"] = prev.get("s", [])
        card["sm"] = prev.get("sm", {})
        card["l"] = prev.get("l", {})
        if not SKIP_SALES:
            try:
                card["s"] = fetch_sales(card, lang_id, diag)
                diag["salesOk"] += 1
            except Exception as e:
                diag["salesFailed"] += 1
                if diag["salesFailed"] <= 3:
                    diag["salesError"] = describe(e)
                    log(f"Last sold failed for {card['name']} ({card['id']}): {diag['salesError']}")
            time.sleep(DELAY)
        if not SKIP_LISTINGS:
            try:
                best, count = fetch_listings(card["id"], language)
                card["l"] = best
                card["lc"] = count
                diag["listingsOk"] += 1
                if not best:
                    diag["listingsEmpty"] += 1
            except Exception as e:
                diag["listingsFailed"] += 1
                if diag["listingsFailed"] <= 3:
                    diag["listingsError"] = describe(e)
                    log(f"Listings failed for {card['name']} ({card['id']}): {diag['listingsError']}")
            time.sleep(DELAY)
        if (i + 1) % 100 == 0:
            log(f"{i + 1}/{len(cards)} cards checked")
    for card in cards:
        mkt = card.pop("mkt", None)
        if mkt and not any(card["p"].values()):
            seen = {}
            for v in card.get("lc", {}) or {}:
                seen[v] = seen.get(v, 0) + card["lc"][v]
            for sale in card.get("s", []):
                seen[sale[1]] = seen.get(sale[1], 0) + 1
            main_print = max(seen, key=seen.get) if seen else "Normal"
            card["p"] = {main_print: {"NM": mkt}}
    log(f"Sales: {diag['salesOk']} updated, {diag['salesFailed']} kept from before")
    log(f"Lowest listed: {diag['listingsOk']} updated ({diag['listingsEmpty']} with no listings), "
        f"{diag['listingsFailed']} kept from before")

    ebay_updated = old.get("ebayUpdated")
    diag["ebay"] = "skipped: no EBAY_CLIENT_ID / EBAY_CLIENT_SECRET secrets" if not (EBAY_ID and EBAY_SECRET) else None
    for card in cards:
        card["e"] = previous.get(card["id"], {}).get("e", [])
    if EBAY_ID and EBAY_SECRET and due(ebay_updated, EBAY_EVERY_HOURS):
        try:
            token = ebay_token()
            ok = failed = hits = 0
            for card in cards:
                try:
                    sset = set_of.get(card["set"], {})
                    card["e"] = fetch_ebay(card, cat_of.get(card["set"], 3) == 85, token,
                                           EBAY_HINT.get(sset.get("tab")), sset.get("name", ""))
                    ok += 1
                    hits += bool(card["e"])
                except Exception as e:
                    failed += 1
                    if failed <= 3:
                        log(f"eBay failed for {card['name']} ({card['id']}): {describe(e)}")
                time.sleep(DELAY)
            if ok:
                ebay_updated = now
            diag["ebay"] = f"{ok} searched, {hits} with a match, {failed} failed"
        except Exception as e:
            diag["ebay"] = f"sign-in failed: {describe(e)}"
        log(f"eBay: {diag['ebay']}")
    elif EBAY_ID and EBAY_SECRET:
        diag["ebay"] = f"kept from {ebay_updated} (checks every {EBAY_EVERY_HOURS} hours)"
    diag["jpSetScan"] = JP_SCAN[:200]

    images = 0
    os.makedirs(IMG_DIR, exist_ok=True)
    for card in cards:
        card["img"] = False if SKIP_IMAGES else save_image(card["id"])
        if not card["img"] and os.path.exists(os.path.join(IMG_DIR, f"{card['id']}.jpg")):
            card["img"] = True
        images += card["img"]
    log(f"Images: {images}/{len(cards)} saved")

    out = {
        "version": 2,
        "updated": now if price_failures < len(all_sets) else old.get("updated", now),
        "salesUpdated": now if diag["salesOk"] else old.get("salesUpdated"),
        "listingsUpdated": now if diag["listingsOk"] else old.get("listingsUpdated"),
        "ebayUpdated": ebay_updated,
        "source": "TCGplayer",
        "diag": diag,
        "sets": sets_out,
        "cards": cards,
    }
    os.makedirs(os.path.dirname(DATA_FILE), exist_ok=True)
    with open(DATA_FILE, "w") as f:
        json.dump(out, f, separators=(",", ":"), ensure_ascii=False)
    log(f"Wrote {len(cards)} cards to {os.path.relpath(DATA_FILE, ROOT)}")


if __name__ == "__main__":
    main()
