"""Build gift-guide pages, brand/retailer pages, product pages, go/ pages and sitemap.xml for underaton.co.uk from deals.json.
Usage: python3 guides.py /home/claude/underaton-site      (daily order: seo.py first, then guides.py)

Data files (kept in the repo so a workspace reset can't lose them): <repo>/tools/data/
  price-history.json  every price observation per deal id (appended when a deal's "checked" time is newer)
  checks.json         "Real deal check" text per live deal (derived from price-history.json)
  pages.json          deal id -> p/<slug>.html
  retailers.json      delivery/returns facts per retailer (product-page comparison tables)
  books.json          book gift picks (guides/book-gifts-under-20.html)
Legacy copies in /home/claude/underaton/ are read if the repo copy is missing and are kept in sync.
OG images need playwright + the Rethink Sans font (/home/claude/fonts/RethinkSans.ttf or <repo>/tools/RethinkSans.ttf).
"""
import json, os, sys, html, datetime, re

ROOT = os.path.abspath(sys.argv[1])
DATA = os.path.join(ROOT, "tools", "data")
LEGACY = "" if os.environ.get("UAT_NO_LEGACY") else "/home/claude/underaton"
def data_path(name):
    p = os.path.join(DATA, name)
    if os.path.exists(p) or not LEGACY or not os.path.exists(os.path.join(LEGACY, name)): return p
    return os.path.join(LEGACY, name)
def data_load(name, default):
    try: return json.load(open(data_path(name), encoding="utf-8"))
    except Exception: return default
def data_save(name, obj):
    os.makedirs(DATA, exist_ok=True)
    for dd in (DATA, LEGACY):
        if dd == LEGACY and (not LEGACY or not os.path.isdir(LEGACY)): continue
        with open(os.path.join(dd, name), "w", encoding="utf-8") as f: json.dump(obj, f, ensure_ascii=False)
# ---- private files (outside the repo; a copy is kept in the second folder) ----
PRIVATE_DIRS = [d for d in (os.environ.get("UAT_PRIVATE", "/home/claude/tools/private"), "/home/claude/underaton") if d]
def private_load(name, default):
    for dd in PRIVATE_DIRS:
        try: return json.load(open(os.path.join(dd, name), encoding="utf-8"))
        except Exception: pass
    return default
def private_save(name, obj):
    for i, dd in enumerate(PRIVATE_DIRS):
        try:
            if i == 0: os.makedirs(dd, exist_ok=True)
            if not os.path.isdir(dd): continue
            with open(os.path.join(dd, name), "w", encoding="utf-8") as f: json.dump(obj, f, ensure_ascii=False, indent=1)
        except Exception as e: print("private save skipped:", dd, e)
# deals.json: public fields only (seo.py does the same; repeated here so guides.py is safe on its own)
PUBLIC_FIELDS = ("id", "title", "retailer", "url", "price", "was", "ends", "checked", "added", "category", "for", "occasions", "image", "sv")
_dp = os.path.join(ROOT, "deals.json")
_raw = json.load(open(_dp, encoding="utf-8"))
_extras = private_load("deal-extras.json", {}); _xch = False
for _x in _raw.get("deals", []):
    _ex = {k: v for k, v in _x.items() if k not in PUBLIC_FIELDS}
    if _ex and _x.get("id") and any(_extras.get(_x["id"], {}).get(k) != v for k, v in _ex.items()): _extras.setdefault(_x["id"], {}).update(_ex); _xch = True
if _xch: private_save("deal-extras.json", _extras)
d = {"updated": _raw.get("updated", ""), "deals": [{k: x[k] for k in PUBLIC_FIELDS if k in x} for x in _raw.get("deals", [])]}
if d != _raw: open(_dp, "w", encoding="utf-8").write(json.dumps(d, ensure_ascii=False, indent=1) + "\n")
now = datetime.datetime.now(datetime.timezone.utc)

def live(x):
    if x.get("ends"):
        try:
            return datetime.datetime.fromisoformat(x["ends"].replace("Z", "+00:00")) > now
        except Exception:
            return True
    return True

deals = [x for x in d.get("deals", []) if live(x) and 0 < float(x.get("price", 0)) <= 100]
updated = d.get("updated", "")

def _load_settings():
    try: pub = json.load(open(os.path.join(ROOT, "settings.json"), encoding="utf-8"))
    except Exception: pub = {}
    full = private_load("settings_full.json", None)
    if not isinstance(full, dict): return {"retailers": [dict(r, approved=True) for r in pub.get("retailers", []) if r.get("name")]}
    names = {r.get("name") for r in full.get("retailers", [])}
    for r in pub.get("retailers", []):
        if r.get("name") and r["name"] not in names and r.get("template"): full.setdefault("retailers", []).append(dict(r, approved=True))
    return full
settings = _load_settings()
from urllib.parse import quote
def _rslug(name): return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
_GO_HOSTS = {}
def go_link(retailer, url):
    """Non-affiliate shop links go via /go/<shop>/ so Cloudflare counts the visits we send."""
    if not url.startswith("https://") or "awin1.com/" in url: return url
    from urllib.parse import urlparse
    h = urlparse(url).hostname
    if not h: return url
    _GO_HOSTS.setdefault(retailer, set()).add(h)
    return f"/go/{_rslug(retailer)}/#" + quote(url, safe="")
def partner(name): return next((r for r in settings.get("retailers", []) if r.get("name") == name and r.get("approved") and r.get("template")), None)
def aff(x):
    if (x.get("sv") or "").startswith("https://sovrn.co/"): return x["sv"]  # Sovrn Commerce short link (affiliate)
    if (x.get("aw") or "").startswith("https://www.awin1.com/"): return x["aw"]  # feed picks: the feed's own Awin deep link
    url = x["url"]
    if not url.startswith(("https://", "http://")):
        return "#"
    r = partner(x.get("retailer"))
    if not r:
        return go_link(x["retailer"], url)
    t = r["template"]
    if "{awin}" in t:
        if not settings.get("awinPublisherId"):
            return url
        t = t.replace("{awin}", quote(str(settings["awinPublisherId"]), safe=""))
    return t.replace("{url}", quote(url, safe=""))

# ---- Stale partner prices (pure function of deals.json + build date; same rule in seo.py and index.html JS) ----
# Partner shops whose prices we check by hand on the shop's own website: once a deal's last check ("checked") is more than
# STALE_DAYS calendar days (Europe/London) before the build date, we show no price, was-price, % saving, price history
# or Offer price for it, only "See today's price at <Shop>" with the same link.
# Build date = today (Europe/London) or $UAT_BUILD_DATE (YYYY-MM-DD, for tests).
from zoneinfo import ZoneInfo
LONDON = ZoneInfo("Europe/London")
NOCHECK_PARTNERS = {"Goldsmiths", "TG Jones", "TGJones", "Lucy & Yak"}
STALE_DAYS = 3
BUILD_DATE = datetime.date.fromisoformat(os.environ["UAT_BUILD_DATE"]) if os.environ.get("UAT_BUILD_DATE") else datetime.datetime.now(LONDON).date()
def ldate(s):
    try: return datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00")).astimezone(LONDON).date()
    except Exception: return None
FEED_STALE_DAYS = 14  # feed picks (normal-price partners): price shown from the shop's own product feed for this many days; after that the item stays, without a price ("See today's price at <shop>"), like the stale partner rule
def stale(x):
    if x.get("src") == "feed":
        try: return (BUILD_DATE - datetime.date.fromisoformat(x["feed_date"])).days > FEED_STALE_DAYS
        except Exception: return True
    if x.get("retailer") not in NOCHECK_PARTNERS and not x.get("sv"): return False  # 20 Dec 2026: Sovrn-linked deals ("sv") follow the same 3-day rule
    c = ldate(x.get("checked"))
    return True if c is None else (BUILD_DATE - c).days > STALE_DAYS
def priced(x): return not stale(x)
def see_price(x): return f"See today's price at {x['retailer']}"
def cta_text(x, link): return (see_price(x) if stale(x) else f"See it at {x['retailer']}") + ("*" if ("awin1.com" in link or "sovrn.co/" in link) else "")
def dshort(iso):
    c = ldate(iso); return f"{c.day} {c.strftime('%b')}" if c else ""
def dlong(dt): return f"{dt.day} {dt.strftime('%B %Y')}"
upd_txt = dlong(BUILD_DATE)
def check_line(x):
    """One clean line per card, exactly one check date: 'Was £77 at Lucy & Yak · checked 16 Dec'."""
    dd = dshort(x.get("checked")); r = html.escape(x["retailer"])
    if x.get("src") == "feed": return feed_line(x)
    if stale(x): return f"At {r} · last checked {dd}" if dd else f"At {r}"
    if pct(x): return f"Was {money(x['was'])} at {r} · checked {dd}"
    return f"At {r} · checked {dd}" if dd else f"At {r}"
def feed_line(x):
    """Feed picks: 'Price from Bunches, 14 Dec · Delivery £4.99, tracked delivery in 1–2 working days'. Stale: 'At Bunches' (no price, no delivery cost)."""
    fd = datetime.date.fromisoformat(x["feed_date"]); r = html.escape(x["retailer"])
    src = f"Price from {r}, {fd.day} {fd.strftime('%b')}"
    if stale(x): return f"At {r}"
    return src + (f" · {html.escape(x['delivery'])}" if x.get("delivery") else "")
def pill(x): return f'<span class="pill">{pct(x)}% off</span>' if pct(x) else ""
def bk_price(x, save_suffix=False):
    """Price block for card-style guides: price + neutral pill, then the one-line check record."""
    return ((f'<p class="bkp"><strong>{money(x["price"])}</strong> {pill(x)}</p>' if priced(x) else "")
            + f'<p class="ckl">{check_line(x)}</p>')
def bk_off(x): return ""

def pct(x):
    if stale(x): return 0
    w, p = float(x.get("was") or 0), float(x["price"])
    return int((1 - p / w) * 100 + 1e-6) if w > p > 0 else 0  # discounts are always rounded DOWN

def money(v):
    v = float(v)
    return "£%d" % v if v == int(v) else "£%.2f" % v
def _ideas(n): return f"{n} gift idea" + ("" if n == 1 else "s")
def feed_img(x):
    """A real product photo: only from an approved partner's feed (never copied or hotlinked from other shops)."""
    im = x.get("image") or ""
    return im if (im.startswith("https://") and partner(x["retailer"])) else ""
def pf(items):
    """Photo-first within the curated order: gifts with a real feed photo lead the grid, the rest keep their order after them."""
    items = list(items)
    return [x for x in items if feed_img(x)] + [x for x in items if not feed_img(x)]

# ---- curated order (same rule as seo.py): partner gifts with a photo first, best-known brands first ----
BRAND_ORDER = ["boss", "michael kors", "swarovski", "emporio armani", "tommy hilfiger", "thomas sabo", "ted baker", "guess", "rotary", "casio", "timex",
               "lucy & yak", "lego botanicals", "lego", "charlotte tilbury", "bobbi brown", "benefit", "laneige", "maria nila", "olay"]
def brand_rank(x):
    t = " " + x["title"].lower() + " "
    for i, b in enumerate(BRAND_ORDER):
        if t.startswith(" " + b + " ") or (" " + b + " ") in t: return i
    return len(BRAND_ORDER)
def curated_key(x): return (not feed_img(x), stale(x), brand_rank(x), float(x["price"]), x["title"])
_JWK = re.compile(r"\b(necklace|pendant|bracelet|earrings?|studs?|rings?|watch|bangle|charm|locket|hoops?)\b", re.I)
def kind(x):
    if x.get("category") == "fashion" and _JWK.search(x["title"]): return "jewellery"
    if "LEGO" in x["title"]: return "lego"
    return x.get("category") or "other"
def curated_mix(items):
    """Photo-first, then brand-first and mixed across kinds of gift (same rule as the homepage in seo.py)."""
    items = list(items)
    if any(feed_img(x) for x in items) and not all(feed_img(x) for x in items):
        return curated_mix([x for x in items if feed_img(x)]) + curated_mix([x for x in items if not feed_img(x)])
    groups = {}
    for x in sorted(items, key=curated_key): groups.setdefault(kind(x), []).append(x)
    order = sorted(groups, key=lambda k: curated_key(groups[k][0]))
    out = []
    while any(groups.values()):
        for k in order:
            if groups[k]: out.append(groups[k].pop(0))
    return out

# ---- content dates: "Page updated", dateModified and sitemap lastmod change only when a page's items or prices change ----
import hashlib
CDATES = data_load("content-dates.json", {})
_CD_USED = set()
def content_date(key, parts):
    h = hashlib.sha1(json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()
    e = CDATES.get(key)
    if not e or e.get("h") != h:
        e = {"h": h, "d": BUILD_DATE.isoformat()}; CDATES[key] = e
    _CD_USED.add(key)
    return datetime.date.fromisoformat(e["d"])
def item_sig(items): return [[x.get("id") or x.get("title"), x.get("price"), x.get("was"), stale(x)] for x in items]

AD_LINE = ('<p class="adline"><strong>Ad:</strong> buttons marked * are affiliate links. If you buy through one, we earn a commission at no extra cost to you. '
           '<a href="/affiliate-disclosure.html">More</a></p>')
CHECK_CLAIM = "We re-check prices regularly, and every gift shows the date we last checked it."

def has(x, key, val):
    return val in (x.get(key) or [])

from urllib.parse import quote as _q
# ---- price history + check record text (same logic as seo.py; idempotent, so running both is safe) ----
def _pt(s): return datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
def check_text(obs):
    d0 = _pt(obs[0][0]).strftime("%-d %b")
    if len(obs) == 1: return f"First spotted {d0}."
    ps = [float(o[1]) for o in obs]; n = len(obs)
    if len(set(ps)) == 1: return f"Checked {n} times since {d0}. Same price at every check."
    i = n - 1
    while i > 0 and ps[i - 1] == ps[-1]: i -= 1
    if ps[i - 1] > ps[-1]: return f"Checked {n} times since {d0}. Dropped from {money(ps[i - 1])} on {_pt(obs[i][0]).strftime('%-d %b')}."
    return f"Checked {n} times since {d0}. Our lowest seen: {money(min(ps))}."
def update_history(all_deals):
    H = data_load("price-history.json", {})
    for x in all_deals:
        if not x.get("id") or not x.get("checked"): continue
        try: t = _pt(x["checked"]); p = float(x["price"])
        except Exception: continue
        obs = H.setdefault(x["id"], {"obs": []})["obs"]
        if not obs or t > _pt(obs[-1][0]): obs.append([x["checked"], p])
    ids = {x.get("id") for x in all_deals if x.get("id")}
    checks = {k: check_text(v["obs"]) for k, v in H.items() if k in ids and v.get("obs")}
    data_save("price-history.json", H); data_save("checks.json", checks)
    return H, checks
_HIST_ALL, CHECKS = update_history(d.get("deals", []))
today_d = BUILD_DATE
def is_new(x): return ldate(x.get("added")) == BUILD_DATE  # "New today" only if first listed today (Europe/London)
def ends_soon(x):
    try: return 0 < (datetime.datetime.fromisoformat(x["ends"].replace("Z", "+00:00")) - now).total_seconds() < 48 * 3600
    except Exception: return False
def wa_link(x, page_url):
    t = f"{x['title']}" + ("" if stale(x) else f" for {money(x['price'])}") + (f" (was {money(x['was'])})" if pct(x) else "") + f" at {x['retailer']}. Found on Under a Ton: {page_url}"
    return "https://wa.me/?text=" + _q(t)

# ---- gift notes (tools/data/why.json, keyed by deal id) ----
def _load_why():
    w = data_load("why.json", {})
    if isinstance(w, dict) and isinstance(w.get("notes") or w.get("why"), dict): w = w.get("notes") or w.get("why")
    out = {}
    if isinstance(w, dict):
        for k, v in w.items():
            if isinstance(v, dict): v = v.get("why") or v.get("note") or v.get("text") or ""
            if isinstance(v, str) and v.strip(): out[k] = v.strip()
    elif isinstance(w, list):
        for o in w:
            if isinstance(o, dict) and o.get("id") and isinstance(o.get("why") or o.get("note"), str): out[o["id"]] = (o.get("why") or o.get("note")).strip()
    return out
WHY = _load_why()
# ---- feed picks (tools/data/feed-picks.json): products from our normal-price partners' Awin feeds (Bunches, Scottish Fine Soaps,
# Social Stories Club, Tenth Muse, Sentier). Shop's own listed price, no saving; the price is hidden FEED_STALE_DAYS after the feed date ----
def _load_feed_picks():
    out = []
    for o in data_load("feed-picks.json", {}).get("items", []):
        try: x = dict(o, src="feed", was=0, price=float(o["price"]), delivery=re.sub(r"(\d)\s*-\s*(\d)", r"\1–\2", o.get("delivery") or ""))
        except Exception: continue
        if not (x.get("id") and x.get("title") and x.get("retailer") and x["price"] > 0): continue
        if x.get("why"): WHY.setdefault(x["id"], x["why"])
        out.append(x)
    return out
FEED_PICKS = _load_feed_picks()
def why_html(x, tag="p"):
    t = WHY.get(x.get("id") or "")
    return f'<{tag} class="why">{html.escape(t)}</{tag}>' if t else ""
def has_history(x):
    """The /p/ page draws a price-history chart only for priced deals with 2+ observations (hist_svg)."""
    return priced(x) and len((_HIST_ALL.get(x.get("id") or "") or {}).get("obs", [])) >= 2
def more_label(x): return "Price history" if has_history(x) else "More about this gift"

# ---- SEO helpers: meta title < 60 chars, meta description < 155 chars, answer paragraph, quick picks, checked line ----
SUFFIX = " – Under a Ton"
def meta_title(t):
    t = re.sub(r"\s+", " ", t).strip()
    if len(t + SUFFIX) < 60: return t + SUFFIX
    if len(t) < 60: return t
    w = t[:58].rsplit(" ", 1)[0].rstrip(",:;–- ")
    return w
def meta_desc(d):
    d = re.sub(r"\s+", " ", d).strip()
    if len(d) < 155: return d
    cut = d[:153]
    k = max(cut.rfind(". "), cut.rfind("! "))
    if k > 80: return cut[:k + 1]
    return cut.rsplit(" ", 1)[0].rstrip(",:;–- ") + "…"
def _poss(name): return name + ("’" if name.endswith("s") else "’s")
def _and(xs):
    xs = list(xs)
    return (", ".join(xs[:-1]) + " and " + xs[-1]) if len(xs) > 1 else (xs[0] if xs else "")
def _wc(t): return len(t.split())
def lc_phrase(ph):
    w = ph.split(" ", 1)[0]
    return (ph[0].lower() + ph[1:]) if w in ("Gifts", "Beauty", "Tech", "Home", "Jewellery", "Book", "Signed") else ph
def _site(shops): return "website" if len(shops) == 1 else "websites"
def _has_dates(items): return any(x.get("checked") for x in items)
def checked_line(items):
    """Visible line: whose websites the shown prices were checked on, and when (the dates on the cards below)."""
    fe = [x for x in items if x.get("src") == "feed" and priced(x)]
    pi = [x for x in items if priced(x) and x.get("src") != "feed"]
    st = [x for x in items if not priced(x)]
    out = ""
    if fe:
        fs = sorted({x["retailer"] for x in fe}, key=str.lower)
        out = (f"Prices for {_and(fs)} are the shops’ own listed prices from their product feeds ({_feed_range(fe)}), not sale prices, "
               "and we haven’t re-checked them on the shops’ websites, so see the current price at the shop.")
    if pi:
        out += " " if out else ""
        shops = sorted({x["retailer"] for x in pi}, key=str.lower)
        out += f"Prices shown were last checked on {_and(_poss(r) for r in shops)} own {_site(shops)} {_chk_range(pi)}."
    stf = [x for x in st if x.get("src") == "feed"]; st = [x for x in st if x.get("src") != "feed"]
    if stf:
        ss = sorted({x["retailer"] for x in stf}, key=str.lower)
        out += (" " if out else "") + (f"{_and(ss)} {'gifts are' if len(stf) > 1 else 'gift is'} shown without a price because the price we have from the shop is more than {FEED_STALE_DAYS} days old, so see today’s price at the shop.")
    if st:
        ss = sorted({x["retailer"] for x in st}, key=str.lower)
        out += (" " if out else "") + (f"{len(st)} {'gift' if len(st) == 1 else 'gifts'} from {_and(ss)} {'has' if len(st) == 1 else 'have'} no price shown because our last check is more than {STALE_DAYS} days old, so see today’s price at the shop.")
    return out
def _feed_range(items):
    ds = sorted({datetime.date.fromisoformat(x["feed_date"]) for x in items})
    f = lambda d_: f"{d_.day} {d_.strftime('%b')}"
    return f(ds[0]) if ds[0] == ds[-1] else (f"{ds[0].day}–{f(ds[-1])}" if ds[0].month == ds[-1].month else f"{f(ds[0])}–{f(ds[-1])}")
def _short(t): return re.split(r",\s|\s\(", t)[0].strip()
def answer_text(phrase, items, noun="gift ideas"):
    """35–45 word direct answer: what the picks are, and when prices were checked on the shops' own sites."""
    ph = lc_phrase(phrase)
    pi = [x for x in items if priced(x)]
    shops = sorted({x["retailer"] for x in (pi or items)}, key=str.lower)
    sh = "the shop’s own website" if len(shops) == 1 else "the shops’ own websites"
    n_noun = noun[:-1] if len(items) == 1 and noun.endswith("s") else noun
    if pi: when = f", each showing the date we last checked its price on {sh}"
    elif _has_dates(items): when = f", and prices were last checked on {sh} {_chk_range(items)}, so see today’s price at each shop"
    else: when = f": see today’s price on {_and(_poss(r) for r in shops)} own {_site(shops)}"
    one_shop = len({x["retailer"] for x in items}) == 1
    def nm(x, style):
        t = _short(x["title"])
        if style >= 1 and not one_shop: t += f' at {x["retailer"]}'
        if style >= 2 and priced(x): t += f' ({money(x["price"])})'
        return t
    tails = [f" We list {len(items)} {n_noun} in all{when}.", f" We list {len(items)} {n_noun}{when}."]
    extras = ["", " Each was-price shown is the one the shop shows on its own website." if any(pct(x) for x in items) else " Every link goes straight to the shop’s own website.",
              " Every link goes straight to the shop’s own website, where its own prices and policies apply."]
    cands = []
    for k in (3, 2, 1):
        if len(items) < k: continue
        for style in (2, 1, 0):
            lead = (f"Our top picks for {ph} are {_and(nm(x, style) for x in items[:k])}" + (f", all at {items[0]['retailer']}." if one_shop else ".")) if k > 1 else \
                   (f"Our top pick for {ph} is {nm(items[0], style)}" + (f" at {items[0]['retailer']}." if one_shop else "."))
            for tl in tails:
                for ex in extras: cands.append(lead + tl + ex)
    for t in cands:
        if 35 <= _wc(t) <= 45: return t
    return min(cands, key=lambda t: min(abs(_wc(t) - 35), abs(_wc(t) - 45))) if cands else ""
WHO_TXT = {"her": "Her", "him": "Him", "kids": "Kids", "home": "The home"}
CAT_TXT = {"beauty": "Beauty lovers", "toys": "Kids", "tech": "Tech lovers", "home": "The home", "kitchen": "Home cooks", "fashion": "Style lovers", "sport": "Sports fans", "gaming": "Gamers"}
def best_for(x):
    if x.get("best"): return x["best"]
    w = [WHO_TXT[k] for k in (x.get("for") or []) if k in WHO_TXT][:2]
    t = " or ".join(w) if w else CAT_TXT.get(x.get("category") or "", "Anyone")
    if float(x["price"]) <= 20 and "secret-santa" in (x.get("occasions") or []): t += ", Secret Santa"
    return t
def quick_picks(items, n=5):
    rows = []
    for x in items[:n]:
        link = aff(x)
        gift = f'<a href="/{PAGES[x["id"]]}">{html.escape(x["title"])}</a>' if x.get("id") in PAGES else f'<span class="qn">{html.escape(x["title"])}</span>'
        price = (f'<strong>{money(x["price"])}</strong>' if priced(x) else "See today’s price") + f'<span class="vh">. </span><span class="ckl">{check_line(x)}</span>'
        rows.append(f'<tr><td class="qg">{gift}</td><td class="qf">{html.escape(best_for(x))}</td><td class="qpr">{price}</td>'
                    f'<td class="qc"><a class="qbtn" href="{html.escape(link)}" target="_blank" rel="sponsored nofollow noopener noreferrer">{html.escape(cta_text(x, link))}</a></td></tr>')
    if not rows: return ""
    return ('<h2>Quick picks</h2>' + AD_LINE + '<div class="tw"><table class="dates qp"><thead><tr><th>Gift</th><th>Best for</th><th>Price</th><th>Shop</th></tr></thead><tbody>'
            + "".join(rows) + '</tbody></table></div>')
def std_faqs(phrase, items, retailer=None):
    """3–4 search-style questions; answers use only facts we hold (picks, prices we checked, our checking rules)."""
    ph = lc_phrase(phrase); out = []
    if items:
        x = items[0]
        a = f'Our top pick is {x["title"]} at {x["retailer"]}' + ((f', {money(x["price"])}' + (f' (the shop shows a was-price of {money(x["was"])} on its own website)' if pct(x) else "") + (f', price from the shop on {dshort(x["feed_date"])}' if x.get("src") == "feed" else f', checked {dshort(x.get("checked"))}')) if priced(x) else "") + ". "
        a += f"We list {_ideas(len(items))} on this page. {CHECK_CLAIM}"
        out.append((f"What are the best {ph} in the UK?", a))
    out.append(((f"Where do the {retailer} was-prices come from?" if retailer else "Where do the was-prices come from?"),
                "From the shop’s own website: we show a was-price only when the shop shows it for that exact item, and each gift says when we checked it. We don’t use RRPs or ‘worth’ values, and we take an item down when the saving ends."))
    out.append(((f"Can I buy from {retailer} through Under a Ton?" if retailer else f"Where can I buy {ph}?"),
                "Every link on this page goes to the shop’s own website, and you buy directly from the shop. Its own prices, delivery and returns policies apply, so check them at checkout."))
    if any(not priced(x) for x in items):
        out.append(("Why is there no price on some gifts?", f"We check Goldsmiths, TG Jones and Lucy & Yak prices by hand on the shop’s own website. When our last check of one of their items is more than {STALE_DAYS} days old we hide its price, so see today’s price on the shop’s own website."))
    else:
        out.append(("How often are these prices checked?", f"{CHECK_CLAIM} Prices can change during the day, so check the price at checkout."))
    return out[:4]

def for_him(x): return has(x, "for", "him") and not has(x, "for", "kids")  # "for him" pages: grown-up gifts for him only
def for_her(x): return has(x, "for", "her") and not has(x, "for", "kids")
GUIDES = [
    {
        "slug": "secret-santa-gifts-under-20",
        "title": "Secret Santa gifts under £20",
        "intro": [
            "Most office and family Secret Santas set a budget of £10 to £20. The trick is to find something that feels generous without breaking the rules.",
            "Every gift below was £20 or less when we last checked its price on the shop’s own website.",
        ],
        "tips": [
            "Fragrance, cosy accessories and small gadgets are safe bets when you don't know the person well.",
            "Avoid sizes: hoodies and slippers are riskier unless you know the recipient.",
            "Ask for a gift receipt: many shops offer extended Christmas returns.",
        ],
        "filter": lambda x: float(x["price"]) <= 20,
        "limit": 24,
    },
    {
        "slug": "christmas-gifts-for-him-under-100",
        "title": "Christmas gifts for him under £100",
        "intro": [
            "Buying for a dad, partner, brother or friend? These are our picks of gifts for him under £100, from watches and leather bracelets to fragrance.",
            "Each gift shows the date we last checked its price on the shop’s own website, and anything that has sold out or gone back up in price comes off the page.",
        ],
        "tips": [
            "If you are buying a watch, check the strap size and the shop's returns policy.",
            "Ask for a gift receipt so he can swap it after Christmas.",
        ],
        "filter": for_him,
        "limit": 24,
    },
    {
        "slug": "christmas-gifts-for-her-under-100",
        "title": "Christmas gifts for her under £100",
        "intro": [
            "From jewellery and watches to beauty sets and cosy clothes, these are our picks of gifts for her under £100, whether you're shopping for a partner, mum, sister or friend.",
        ],
        "tips": [
            "Check the size: 30ml, 50ml and 100ml bottles of the same perfume can be very differently priced.",
            "Gift sets are only listed with a was-price if the shop shows one for that exact set, never a 'worth' value.",
        ],
        "filter": for_her,
        "limit": 24,
    },
    {
        "slug": "kids-christmas-gifts-under-50",
        "title": "Kids' Christmas gifts under £50",
        "intro": [
            "LEGO sets, games and toys for children, all £50 or less when we last checked the price on the shop’s own website.",
        ],
        "tips": [
            "Check the age guidance on the shop's page before you buy.",
            "Ask for a gift receipt in case it's a duplicate.",
        ],
        "filter": lambda x: has(x, "for", "kids") and float(x["price"]) <= 50,
        "limit": 24,
    },
    {
        "slug": "beauty-and-fragrance-gifts-under-100",
        "title": "Beauty and fragrance gifts under £100",
        "intro": [
            "Premium beauty and fragrance make generous gifts under £100. Each one below shows the date we last checked its price on the shop’s own website.",
        ],
        "tips": [
            "Eau de parfum (EDP) usually lasts longer than eau de toilette (EDT), which is why it costs more.",
            "Buy beauty from the shop directly, so you know where it came from.",
        ],
        "filter": lambda x: x.get("category") == "beauty",
        "limit": 24,
    },
    {
        "slug": "tech-gifts-under-100",
        "title": "Tech gifts under £100",
        "intro": [
            "Headphones, speakers and gadgets under £100, each checked on the shop’s own website.",
        ],
        "tips": [
            "Compare the model number, not just the name: older models are sometimes sold alongside new ones.",
            "Check the warranty and returns policy for electricals before buying.",
        ],
        "filter": lambda x: x.get("category") == "tech",
        "limit": 24,
    },
    {
        "slug": "home-and-kitchen-gifts-under-100",
        "title": "Home and kitchen gifts under £100",
        "intro": [
            "Practical gifts that get used every day, and good housewarming presents too. Each one shows the date we last checked its price on the shop’s own website.",
        ],
        "tips": [
            "Check the capacity of kitchen appliances against the size of the household.",
            "Bulky items can have longer delivery times, so check the delivery date if it's a Christmas present.",
        ],
        "filter": lambda x: x.get("category") in ("home", "kitchen"),
        "limit": 24,
    },
]

BANNER = {}
def banner(slug):
    """No illustrated banners: a page shows real product photos or no picture at all."""
    return ""

CSS = """:root{--ink:#161a33;--paper:#fff;--card:#fff;--muted:#5b6078;--line:#e4e6f0;--tag:#ff8a3d;--hot:#ff4d6d;--brand:#2346f5;--tint:#eef0ff}
*{box-sizing:border-box}html,body{margin:0}body{background:var(--paper);color:var(--ink);font:17px/1.6 "Rethink Sans","Segoe UI",system-ui,sans-serif}
a{color:inherit}a:focus-visible{outline:3px solid var(--brand);outline-offset:2px}
.top{background:#fff;color:var(--ink);border-bottom:1.5px solid var(--line)}.wrap{max-width:900px;margin:0 auto;padding-left:20px;padding-right:20px}
.nav{display:flex;justify-content:space-between;align-items:center;gap:12px;padding-top:14px;padding-bottom:14px;flex-wrap:wrap}
.logo{font:800 24px "Rethink Sans","Segoe UI",system-ui,sans-serif;text-decoration:none;display:inline-flex;gap:8px;align-items:center}
.logo span{background:var(--brand);color:#fff;width:34px;height:34px;border-radius:50%;display:inline-grid;place-items:center;font-size:20px}
.navl a{color:var(--muted);font-weight:600;font-size:15px;text-decoration:none;margin-left:14px}
.lw{display:inline-flex;flex-direction:column;line-height:1.05;font-weight:800}.tsep{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}.tagl{font:600 12px "Inter",system-ui,sans-serif;color:var(--muted);margin-top:3px}
.whostrip{display:flex;gap:8px;overflow-x:auto;padding:4px 20px 12px;scrollbar-width:none}.whostrip a{flex:0 0 auto;border:1.5px solid #e6e8f2;border-radius:999px;padding:6px 13px;font-weight:600;font-size:14px;color:var(--ink);text-decoration:none;background:#fff}.whostrip a:hover{border-color:var(--ink)}
h1{font:800 clamp(32px,6vw,50px)/1.05 "Rethink Sans","Segoe UI",system-ui,sans-serif;margin:34px 0 8px;letter-spacing:-.035em;text-wrap:balance}
h2{letter-spacing:-.025em;font:800 26px/1.2 "Rethink Sans","Segoe UI",system-ui,sans-serif;margin:34px 0 10px}
.meta{color:var(--muted);font-size:15px;margin:0 0 18px}.ad{background:var(--tint);border:0;border-radius:14px;padding:10px 14px;font-size:14px}
ol.deals{list-style:none;padding:0;margin:0;display:grid;gap:12px}
ol.deals li{background:var(--card);border:1.5px solid var(--line);border-radius:20px;padding:14px 16px;display:grid;grid-template-columns:1fr auto;gap:6px 14px;align-items:center}
.t{font-weight:700}.r{color:var(--muted);font-size:14px}.p{text-align:right;font-variant-numeric:tabular-nums}.now{font:800 24px "Rethink Sans","Segoe UI",system-ui,sans-serif}
.was{color:var(--muted);text-decoration:line-through;font-size:14px;margin-left:6px}.off{color:var(--hot);font-weight:700;font-size:14px}
.go{grid-column:1/-1;justify-self:start;background:var(--ink);color:#fff;text-decoration:none;font-weight:700;border-radius:999px;padding:9px 18px;font-size:15px}.go:hover{background:var(--brand)}
ul.tips li{margin:6px 0}.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:12px;padding:0;list-style:none}
.cards a{display:block;background:var(--tint);border:0;border-radius:20px;padding:16px;text-decoration:none;font-weight:700}
.cards small{display:block;color:var(--muted);font-weight:500;margin-top:4px}
.banner{border-radius:24px;margin-top:28px;overflow:hidden;line-height:0}.banner svg{width:100%;height:auto;max-height:200px}
footer{border-top:1px solid var(--line);margin-top:48px;padding-top:22px;padding-bottom:44px;font-size:14px;color:var(--muted)}
footer nav{display:flex;gap:14px;flex-wrap:wrap;margin-bottom:8px}
.chk{font-size:13px;color:#138a5a;margin-top:4px}.chk a{color:#138a5a;font-weight:700;text-decoration:none}.wa{font-weight:600!important;color:#5b6078!important;font-size:13px!important}
.answer{background:var(--tint);border:2px solid var(--ink);border-radius:20px;padding:16px 20px;margin:18px 0;box-shadow:0 6px 0 var(--ink)}.answer strong{display:block;font-size:15px;color:var(--brand);margin-bottom:4px}
.badge{display:inline-block;font-size:12px;font-weight:700;border-radius:999px;padding:1px 8px;margin-left:6px;vertical-align:2px}.b-new{background:#e3f5ef;color:#13866f}.b-end{background:#ffe4e8;color:#c21f3a}
.wa{grid-column:1/-1;justify-self:start;font-size:14px;font-weight:700;color:var(--brand);text-decoration:none;margin-top:-2px}
.faq details{background:var(--card);border:1.5px solid var(--line);border-radius:16px;padding:12px 16px;margin:8px 0}.faq summary{font-weight:700;cursor:pointer}.faq p{margin:8px 0 0}
.tw{overflow-x:auto}tr.best td{background:#eef0ff}
.why{font-size:15px;line-height:1.45;color:#2a2f52;margin:2px 0 0}.bk .why,.bt .why{font-size:14px}p.answer{font-size:18px;line-height:1.55}
table.qp td:first-child{min-width:180px}@media(max-width:560px){table.qp th:nth-child(2),table.qp td:nth-child(2){display:none}table.qp td:first-child{min-width:150px}}table.qp td:last-child a{font-weight:700;white-space:nowrap}table.qp s{color:#5b6078;font-size:13px}
table.dates{width:100%;border-collapse:collapse;background:var(--card);border-radius:16px;border:1.5px solid var(--line);overflow:hidden;font-size:15px}table.dates th,table.dates td{text-align:left;padding:10px 12px;border-bottom:1px solid var(--line);vertical-align:top}table.dates th{background:var(--tint);color:var(--ink)}
.navl a{margin-left:14px}.whostrip{padding-left:20px;padding-right:20px}
.adline{font-size:14px;color:#2a2f52;background:#f4f5fb;border-radius:12px;padding:8px 12px;margin:10px 0 12px}.adline a{font-weight:700}
.pill{display:inline-block;font-size:12px;font-weight:700;color:#3d4260;background:#eef0f5;border-radius:999px;padding:1px 8px;vertical-align:2px;margin-left:6px}
.ckl{font-size:13px;color:#5b6078;margin:2px 0 0}.qw{color:#5b6078;font-size:13px}
ol.deals li{grid-template-columns:auto 1fr auto}ol.deals li.noimg{grid-template-columns:1fr auto}ol.deals .th{width:76px;height:76px;border-radius:12px;background:#fff;display:grid;place-items:center;overflow:hidden}ol.deals .th img{max-width:76px;max-height:76px;object-fit:contain}
ol.deals li .go,ol.deals li .wa{grid-column:1/-1}
@media(max-width:600px){table.qp,table.qp tbody,table.qp tr,table.qp td{display:block;width:100%}table.qp thead{display:none}table.qp{border:0;background:none}
table.qp tr{background:#fff;border:1.5px solid var(--line);border-radius:16px;padding:10px 14px;margin:0 0 10px}table.qp td{border:0;padding:3px 0;min-width:0!important}
table.qp td[data-l]:not([data-l=""])::before{content:attr(data-l) ": ";color:#5b6078;font-size:13px}table.qp td:first-child{font-weight:700}table.qp td:first-child::before{display:none}
table.qp th:nth-child(2),table.qp td:nth-child(2){display:block}.tw{overflow:visible}}"""

# Restyle Dec 2026, option A (founder-approved 18 Dec): modern British lifestyle magazine. The ONE accent colour lives here.
ACCENT = "#1B4332"
RESTYLE = """
:root{--accent:%%ACCENT%%;--accent-hover:color-mix(in srgb,var(--accent) 82%,#000);--accent-soft:color-mix(in srgb,var(--accent) 8%,#fff);--ink:#1C1B19;--ink-2:#3A3733;--muted:#655F56;--paper:#FAF8F5;--card:#fff;--line:#E8E3DC;--rule:#E5DFD5;--imgbg:#F4F1EC;--brand:var(--accent);--hot:var(--ink-2);--tag:var(--accent);--tint:var(--imgbg);--serif:"Fraunces",Georgia,"Times New Roman",serif;--sans:"Rethink Sans","Segoe UI",system-ui,sans-serif}
body{background:var(--paper);color:var(--ink);font-family:var(--sans)}
.vh{position:absolute!important;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0}
a{text-underline-offset:2px}a:focus-visible,button:focus-visible{outline:2px solid var(--accent);outline-offset:3px}
.top{background:var(--paper);border-bottom:1px solid var(--rule)}.nav{padding-top:20px;padding-bottom:14px}
.logo{font:600 28px/1 var(--serif);letter-spacing:-.02em}.logo>span{display:none}.lw{font-weight:600}
.tagl{font:italic 400 14px/1.2 var(--serif);color:var(--muted);margin-top:5px;letter-spacing:0}
.navl a{color:var(--ink-2);font-weight:500}.navl a:hover{color:var(--accent);text-decoration:underline}
.whostrip{padding-bottom:16px}.whostrip a{border:1px solid var(--line);background:var(--card);font-weight:500}.whostrip a:hover{border-color:var(--accent);color:var(--accent)}
h1{font:500 clamp(34px,6vw,56px)/1.06 var(--serif);letter-spacing:-.025em;margin:48px 0 16px}
h2{font:500 clamp(25px,3.4vw,32px)/1.15 var(--serif);letter-spacing:-.015em;margin:56px 0 16px;padding-top:24px;border-top:1px solid var(--rule)}
h3{font-family:var(--sans)}
.meta{color:var(--muted);font-size:14px}
.adline{background:transparent;border-left:2px solid var(--accent);border-radius:0;padding:2px 0 2px 14px;margin:8px 0 20px;color:var(--ink-2);font-size:14px}.adline a{color:var(--accent);font-weight:600}
.answer{background:var(--card);border:1px solid var(--line);border-radius:12px;box-shadow:none;padding:22px 26px;margin:24px 0}.answer strong{color:var(--accent);font-family:var(--sans);font-weight:600}
p.answer{font:400 20px/1.5 var(--serif);letter-spacing:-.005em}
ol.deals{gap:16px}
ol.deals li{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:20px 22px;gap:8px 20px}
ol.deals .th{width:88px;height:88px;border-radius:10px;background:var(--imgbg);padding:8px}ol.deals .th img{width:100%;height:100%;max-width:none;max-height:none;object-fit:contain;mix-blend-mode:multiply}
.t{font-weight:600}.r{color:var(--muted)}
.now{font:700 24px var(--sans);letter-spacing:-.01em;font-variant-numeric:tabular-nums}.p{font-variant-numeric:tabular-nums}
.off{color:var(--ink-2);font-weight:600}
.pill{color:var(--ink-2);background:var(--imgbg);font-weight:600;font-variant-numeric:tabular-nums}
.ckl,.qw{color:var(--muted)}
.go{background:var(--accent);color:#fff;border-radius:8px;font-weight:600;padding:12px 20px;margin-top:6px}.go:hover{background:var(--accent-hover)}
.wa,a.wa{display:inline-flex;align-items:center;min-height:40px;margin-top:8px!important;padding:0 4px;color:var(--muted)!important;font-weight:500!important;font-size:13px!important;text-decoration:underline;text-decoration-color:var(--line)}.wa:hover{color:var(--accent)!important}
.chk{color:var(--accent);font-size:13px}.chk a{color:var(--accent);font-weight:500}
.badge{font-weight:600}.b-new{background:var(--accent-soft);color:var(--accent)}.b-end{background:var(--imgbg);color:var(--ink-2)}
.why{color:var(--ink-2)}
main a:not([class]){color:var(--accent)}.cards a,.cards a:not([class]){color:var(--ink)}
.cards{gap:20px}.cards a{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:20px;font-weight:600}.cards a:hover{border-color:var(--accent)}
.faq details{border:0;border-bottom:1px solid var(--rule);border-radius:0;background:none;padding:16px 0;margin:0}.faq details:first-child{border-top:1px solid var(--rule)}.faq summary{font-weight:600}
table{font-variant-numeric:tabular-nums}th{font-weight:600}
tr.best td{background:var(--accent-soft)}
table.dates{border:1px solid var(--line);border-radius:12px;font-size:15px}table.dates th{background:var(--imgbg);color:var(--muted);font-size:13px}table.dates th,table.dates td{padding:12px 14px;border-bottom:1px solid var(--line);vertical-align:middle}table.dates tr:last-child td{border-bottom:0}
table.qp td:first-child a{color:var(--ink);font-weight:600;text-decoration-color:var(--line);text-underline-offset:3px}
table.qp .qn{font-weight:600}table.qp .qpr{white-space:nowrap}table.qp .qpr strong{font-size:16px}table.qp .qpr .ckl{display:block;white-space:normal;font-size:12px;margin:2px 0 0}
table.qp a.qbtn{display:inline-block;background:var(--accent);color:#fff;font-weight:600;font-size:14px;border-radius:8px;padding:9px 14px;text-decoration:none;white-space:nowrap}table.qp a.qbtn:hover{background:var(--accent-hover)}
svg.hist{border-color:var(--line)!important;border-radius:12px}svg.hist path{stroke:var(--accent)}svg.hist circle{fill:var(--accent)}
.pimg img{background:var(--imgbg)!important;padding:12px;border-radius:12px!important}
.bk h3,.bt h3{font-weight:600}
footer{border-top:1px solid var(--rule);margin-top:80px;padding-top:28px}footer a{color:var(--ink)}
@media(max-width:640px){table.qp,table.qp thead,table.qp tbody,table.qp tr,table.qp td{display:block;width:100%}table.qp thead{display:none}table.qp{border:0;background:none;border-radius:0}
table.qp tr{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 16px;margin:0 0 .75rem}
table.qp td{border:0!important;padding:2px 0;min-width:0!important;white-space:normal}table.qp td::before{display:none!important}
table.qp td.qf{display:block!important;color:var(--muted);font-size:14px}table.qp td.qf::before{content:"Best for: "!important;display:inline!important;font-weight:600;color:var(--muted)}
table.qp td.qpr{margin-top:4px}table.qp td.qc{margin-top:10px}table.qp a.qbtn{display:block;text-align:center;white-space:normal;padding:11px 14px}.tw{overflow:visible}}
@media(max-width:560px){.logo{font-size:25px}.tagl{font-size:13px}h1{margin-top:32px}h2{margin-top:44px}ol.deals li{padding:16px;gap:8px 14px}ol.deals .th{width:72px;height:72px;padding:6px}ol.deals li{grid-template-columns:72px minmax(0,1fr);align-items:start}ol.deals li.noimg{grid-template-columns:minmax(0,1fr)}ol.deals li .p{grid-column:2;text-align:left}ol.deals li.noimg .p{grid-column:1}ol.deals .th{grid-row:span 2}p.answer{font-size:18px}.answer{padding:18px}}
""".replace("%%ACCENT%%", ACCENT)
FAVICON = ("data:image/svg+xml,%3Csvg xmlns=%27http://www.w3.org/2000/svg%27 viewBox=%270 0 32 32%27%3E%3Crect width=%2732%27 height=%2732%27 rx=%276%27 fill=%27%23"
           + ACCENT.lstrip("#") + "%27/%3E%3Ctext x=%2716%27 y=%2723%27 font-size=%2720%27 text-anchor=%27middle%27 font-family=%27Georgia,serif%27 fill=%27%23FAF8F5%27%3EU%3C/text%3E%3C/svg%3E")
FONT_LINK = '<link href="https://fonts.googleapis.com/css2?family=Fraunces:ital,opsz,wght@0,9..144,400..700;1,9..144,400&family=Rethink+Sans:wght@400;500;600;700;800&display=swap" rel="stylesheet">'

FOOTER_GUIDES = []  # (path, label) of guides listed in every footer; filled once the guides' items are known
def page(title, desc, path, body, jsonld="", og="", tt=None, canonical=None, robots=""):
    """canonical: None = this page, False = no canonical tag, else a site path. robots: e.g. NOINDEX."""
    _tt = meta_title(tt or title); _d = meta_desc(desc)
    _can = "" if canonical is False else f'<link rel="canonical" href="https://underaton.co.uk/{path if canonical is None else canonical}">'
    _og = og if og.startswith("https://") else f"https://underaton.co.uk/{og or 'img/og/home.png'}"
    return f"""<!DOCTYPE html>
<html lang="en-GB">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(_tt)}</title>
<meta name="description" content="{html.escape(_d)}">
{_can}{robots}
<meta property="og:title" content="{html.escape(title)}">
<meta property="og:description" content="{html.escape(_d)}">
<meta property="og:type" content="website"><meta property="og:url" content="https://underaton.co.uk/{path}">
<meta property="og:image" content="{html.escape(_og)}"><meta name="twitter:card" content="summary_large_image">
{jsonld}
<link rel="icon" href="{FAVICON}">
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
{FONT_LINK}
<style>{CSS}{RESTYLE}</style>
</head>
<body>
<header class="top"><div class="wrap nav"><a class="logo" href="/"><span>£</span> <b class="lw">Under a Ton <small class="tagl"><span class="tsep">· </span>Beautiful things, perfectly timed</small></b></a><nav class="navl"><a href="/">All gifts</a> <a href="/guides/">Gift guides</a></nav></div><nav class="whostrip wrap" aria-label="Who it's for"><a href="/#for-her">For her</a> <a href="/#for-him">For him</a> <a href="/guides/beauty-and-fragrance-gifts-under-50.html">Treat yourself</a> <a href="/#for-kids">For kids</a> <a href="/#for-home">For the home</a> <a href="/guides/jewellery-gifts-for-her.html">Jewellery</a> <a href="/guides/christmas-last-order-dates-2026.html">Christmas</a> <a href="/guides/january-sales-2027.html">January sales</a></nav></header>
<main class="wrap">
{body}
</main>
<footer class="wrap">
<nav aria-label="Site information"><a href="/guides/">Gift guides</a> <a href="/guides/january-sales-2027.html">January sales 2027</a>{"".join(f' <a href="/{p_}">{html.escape(t_)}</a>' for p_, t_ in FOOTER_GUIDES)} <a href="/how-we-check.html">How we check</a> <a href="/about.html">About</a> <a href="/partners.html">For brands</a> <a href="/contact.html">Contact</a> <a href="/affiliate-disclosure.html">Affiliate disclosure</a> <a href="/privacy.html">Privacy &amp; cookies</a> <a href="/terms.html">Terms</a></nav>
<p>© 2026 Under a Ton · underaton.co.uk · <a href="mailto:hello@underaton.co.uk">hello@underaton.co.uk</a></p>
</footer>
<!-- Cloudflare Web Analytics --><script type='module' src='https://static.cloudflareinsights.com/beacon.min.js' data-cf-beacon='{{"token": "db2f8f2a04c149f3b67841dc65327a5b"}}'></script><!-- End Cloudflare Web Analytics -->
</body>
</html>
"""


import re
def slugify(t):
    import unicodedata
    t = {"M&S": "Marks and Spencer"}.get(t, t)
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", t.lower().replace("&", "and").replace("'", "")).strip("-")

WHO_LABEL = {"her": "her", "him": "him", "kids": "kids"}
WHO_FILTER = {"her": for_her, "him": for_him, "kids": lambda x: has(x, "for", "kids")}
for who in ("her", "him", "kids"):
    for t in (20, 50, 100):
        GUIDES.append({
            "slug": f"gifts-for-{who}-under-{t}", "group": "budget",
            "title": f"Gifts for {WHO_LABEL[who]} under £{t}",
            "intro": [f"Every gift on this page is for {'children' if who == 'kids' else who} and was £{t} or less when we last checked its price on the shop’s own website.",
                      "Anything that sells out or goes back up in price comes off the page."],
            "tips": ["Prices can change during the day, so check the price at checkout.", "Ask for a gift receipt so it can be swapped after Christmas."],
            "filter": (lambda f, lim: (lambda x: f(x) and float(x["price"]) <= lim))(WHO_FILTER[who], t),
            "limit": 30,
        })
for g in GUIDES: g.setdefault("group", "guide")
# Search phrase per guide (what people type) -> H1 "<phrase> (UK)" and the <title>
PHRASE = {"secret-santa-gifts-under-20": "Secret Santa gifts under £20",
          "christmas-gifts-for-him-under-100": "Christmas gifts for him under £100", "christmas-gifts-for-her-under-100": "Christmas gifts for her under £100",
          "kids-christmas-gifts-under-50": "Kids’ Christmas gifts under £50", "beauty-and-fragrance-gifts-under-100": "Beauty and fragrance gifts under £100",
          "tech-gifts-under-100": "Tech gifts under £100", "home-and-kitchen-gifts-under-100": "Home and kitchen gifts under £100"}
for g in GUIDES:
    g["phrase"] = PHRASE.get(g["slug"], g["title"])
    g["h1"] = g["phrase"] + " (UK)"
    g["desc"] = f"{g['phrase']} (UK), hand-picked from UK shops. Every gift shows the date we last checked its price on the shop’s own website."
# guide tags: used to pick 3–5 related guides
def _tags(slug):
    t = set()
    for k, ws in (("her", ("-her", "jewellery", "beauty")), ("him", ("-him",)), ("kids", ("kids", "lego", "toys", "book")), ("christmas", ("christmas", "secret-santa", "letterbox")), ("small", ("letterbox", "secret-santa", "under-20", "under-30")),
                  ("beauty", ("beauty",)), ("home", ("home",)), ("tech", ("tech", "video-game")), ("u20", ("under-20",)), ("u50", ("under-50",)), ("u100", ("under-100",)), ("sale", ("january",))):
        if any(w in slug for w in ws): t.add(k)
    return t

retailers = sorted({x["retailer"] for x in deals} | {r["name"] for r in settings.get("retailers", []) if not r.get("no_deals_page")}, key=str.lower)
for r in retailers:
    GUIDES.append({
        "slug": slugify(r) + "-deals-under-100", "group": "retailer", "dir": "deals",
        "title": f"{r} gift ideas under £100",
        "desc": f"{r} gift ideas under £100, hand-picked. Every gift shows the date we last checked its price on {_poss(r)} own website.",
        "intro": [f"Our picks from {r}, all under £100. Each one shows the date we last checked its price on {_poss(r)} own website, and a was-price only appears when {r} shows one for that exact item.",
                  "You buy directly from the shop, so its own delivery, returns and Christmas returns policies apply."],
        "tips": [(f"Check {_poss(r)} delivery options before Christmas: see our Christmas last order dates page." if BUILD_DATE < datetime.date(2026, 12, 24)
                  else f"Christmas delivery cut-offs have passed for most shops: check {_poss(r)} own website for delivery dates before you order."), "Prices can change during the day, so check the price at checkout."],
        "filter": (lambda rr: (lambda x: x["retailer"] == rr))(r),
        "limit": 30, "retailer": r, "phrase": f"{r} gift ideas under £100", "h1": f"{r} gift ideas under £100",
    })

# ---- Brand sale pages: search-friendly title/H1/intro for partner brands (what shoppers type into Google) ----
def _brank0(x): return brand_rank(x)
def _floor_pct(x):
    if stale(x): return 0
    w, p = float(x.get("was") or 0), float(x["price"])
    return int((1 - p / w) * 100 + 1e-9) if w > p > 0 else 0
def _chk_range(items):
    ds = sorted({ldate(x.get("checked")) for x in items if ldate(x.get("checked"))})
    if not ds: return ""
    if ds[0] == ds[-1]: return "on " + dlong(ds[0])
    if ds[0].month == ds[-1].month: return f"between {ds[0].day} and {dlong(ds[-1])}"
    return f"between {ds[0].day} {ds[0].strftime('%B')} and {dlong(ds[-1])}"
def _brand_seo(g, r):
    alls = [x for x in deals if x["retailer"] == r and float(x.get("was") or 0) > float(x["price"])]
    if not alls: return
    its = [x for x in alls if _floor_pct(x) > 0]  # only deals that still show a saving count towards "up to N% off"
    mx = max(_floor_pct(x) for x in its) if its else 0; when = _chk_range(its)
    upto = f" up to {mx}% off" if mx else ""
    its = alls  # product names below come from everything listed
    if r == "Lucy & Yak":
        kinds = [(r"dungaree", "cord dungarees" if any(re.search(r"cord", x["title"], re.I) and re.search(r"dungaree", x["title"], re.I) for x in its) else "dungarees"),
                 (r"fleece", "fleeces"), (r"dress", "dresses"), (r"jumpsuit", "jumpsuits"), (r"jumper|cardigan|knit", "knitwear")]
        got = [lab for pat, lab in kinds if any(re.search(pat, x["title"], re.I) for x in its)][:3]
        what = (", ".join(got[:-1]) + " and " + got[-1]) if len(got) > 1 else (got[0] if got else "clothing")
        g["title"] = f"Lucy & Yak sale: {what}{upto}"; g["h1"] = g["title"]; g["phrase"] = "the Lucy & Yak sale"; g["seo"] = "Lucy & Yak sale (UK)" + (f": up to {mx}% off" if mx else "")
        g["desc"] = (f"The Lucy & Yak sale, hand-picked: {what}{upto}, each price and was-price checked on Lucy & Yak's UK website." if mx else
                     f"The Lucy & Yak sale, hand-picked: {what}, with today's price on Lucy & Yak's own UK website.")
        g["intro"] = [(f"The Lucy & Yak winter sale includes {what}, now{upto}. "
                       f"We've picked the pieces worth having and checked each price and was-price on Lucy & Yak's own UK website {when}." if mx else
                       f"The Lucy & Yak winter sale includes {what}. "
                       "We've picked the pieces worth having; prices change in the sale, so see today's price on Lucy & Yak's own UK website.")]
    elif r == "Goldsmiths":
        pref = ["BOSS", "Michael Kors", "Swarovski", "Tommy Hilfiger", "Emporio Armani", "Guess", "Ted Baker", "Thomas Sabo"]
        got = [b for b in pref if any(b.lower() in x["title"].lower() for x in its)][:4]
        what = (", ".join(got[:-1]) + " and " + got[-1]) if len(got) > 1 else (got[0] if got else "jewellery and watch")
        g["title"] = f"Goldsmiths sale: {what} gifts under £100"; g["h1"] = g["title"]; g["phrase"] = "Goldsmiths sale gifts under £100"; g["seo"] = "Goldsmiths sale gifts under £100 (UK)"
        g["desc"] = (f"Goldsmiths sale gifts under £100: {what} jewellery and watches{upto}, each was-price checked on Goldsmiths’ own website." if mx else
                     f"Goldsmiths sale gifts: {what} jewellery and watches, with today's price on Goldsmiths’ own website.")
        g["intro"] = [(f"The Goldsmiths sale has some of the best-known names in jewellery and watches under £100: {what},{upto}. "
                       f"Each saving shown is against the was-price Goldsmiths shows on its own website, checked on goldsmiths.co.uk {when}. " if mx else
                       f"The Goldsmiths sale has some of the best-known names in jewellery and watches: {what}. "
                       "See today's price for each piece on goldsmiths.co.uk. ")
                      + "Gifts for her and for him, best-known brands first."]
for g in GUIDES:
    if g.get("group") == "retailer":
        _rn = next((r for r in retailers if slugify(r) + "-deals-under-100" == g["slug"]), None)
        if _rn in ("Lucy & Yak", "Goldsmiths"): _brand_seo(g, _rn)

OGDIR = os.path.join(ROOT, "img", "og"); os.makedirs(OGDIR, exist_ok=True)
og_jobs = []
_FONT = next((f for f in ("/home/claude/fonts/RethinkSans.ttf", os.path.join(ROOT, "tools", "RethinkSans.ttf")) if os.path.exists(f)), "/home/claude/fonts/RethinkSans.ttf")
def og_html(title, sub):
    return f"""<html><head><style>@font-face{{font-family:B;src:url(file://{_FONT})}}@font-face{{font-family:F;src:url(file://{_FONT})}}
*{{margin:0;box-sizing:border-box}}body{{width:1200px;height:630px;background:#2346f5;color:#fff;font-family:F;padding:64px 70px;position:relative;overflow:hidden}}
.l{{display:flex;align-items:center;gap:16px;font:800 40px B}}.l i{{font-style:normal;background:#fff;color:#2346f5;border-radius:50% !important;width:58px;height:58px;border-radius:14px;display:grid;place-items:center;font-size:38px}}
h1{{font:800 78px/1.02 B;letter-spacing:-3px;margin-top:70px;max-width:900px}}p{{font:600 32px F;color:#dfe4ff;margin-top:26px}}
.t{{position:absolute;right:70px;bottom:60px;display:flex;gap:12px}}.t b{{font:800 30px B;padding:12px 22px;border-radius:999px;color:#161a33}}
.c{{position:absolute;right:-90px;top:-90px;width:360px;height:360px;border-radius:50%;border:48px solid rgba(255,138,61,.35)}}</style></head>
<body><div class="c"></div><div class="l"><i>£</i>Under a Ton</div><h1>{html.escape(title)}</h1><p>{html.escape(sub)}</p>
<div class="t"><b style="background:#eef0ff">£20</b><b style="background:#fff1e6">£50</b><b style="background:#e8f7ef">£100</b></div></body></html>"""

# ---- JSON-LD brand: only when the brand is certain (a known brand at the start of the product title) ----
KNOWN_BRANDS = ["BOSS", "Swarovski", "Michael Kors", "Guess", "Tommy Hilfiger", "Emporio Armani", "Ted Baker", "Thomas Sabo", "Rotary", "Timex", "Casio",
                "LEGO", "Lucy & Yak", "Sentier", "Olay", "Laneige", "Bobbi Brown", "Benefit", "Maria Nila", "Scottish Fine Soaps", "Tenth Muse",
                "Bunches", "Social Stories Club", "Charlotte Tilbury", "Clinique", "Estée Lauder", "Dyson", "Ninja", "JBL", "Sony", "Apple", "Nintendo"]
def brand_of(title):
    t = (title or "").strip()
    for b in sorted(KNOWN_BRANDS, key=len, reverse=True):
        if t == b or t.startswith(b + " "): return b
    return ""
def ld_brand(x):
    b = brand_of(x.get("title"))
    return {"brand": {"@type": "Brand", "name": b}} if b else {}
def ld_offer(x):
    """Offer only for a shown price; InStock only where we know it (a deal checked on the shop's site; feed picks carry no stock check by us); no priceValidUntil."""
    o = {"@type": "Offer", "price": "%.2f" % float(x["price"]), "priceCurrency": "GBP", "url": x["url"]}
    if x.get("src") != "feed": o["availability"] = "https://schema.org/InStock"
    o["seller"] = {"@type": "Organization", "name": x["retailer"]}
    return o
def jsonld_for(g, items, url, faqs=(), mod=None):
    offer = ld_offer
    data = [{"@context": "https://schema.org", "@type": "WebPage", "name": g["title"], "url": url, "description": g["desc"], "inLanguage": "en-GB",
             "dateModified": (mod or BUILD_DATE).isoformat(), "isPartOf": {"@type": "WebSite", "name": "Under a Ton", "url": "https://underaton.co.uk/"},
             "publisher": {"@type": "Organization", "name": "Under a Ton", "url": "https://underaton.co.uk/", "logo": "https://underaton.co.uk/img/logo.png"}},
            {"@context": "https://schema.org", "@type": "ItemList", "name": g["title"], "url": url,
             "numberOfItems": len(items),
             "itemListElement": [{"@type": "ListItem", "position": i + 1, "item": {"@type": "Product", "name": x["title"], **ld_brand(x), **({"offers": offer(x)} if priced(x) else {}), **({"image": feed_img(x)} if feed_img(x) else {})}} for i, x in enumerate(items)]},
            {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
                {"@type": "ListItem", "position": 1, "name": "Under a Ton", "item": "https://underaton.co.uk/"},
                {"@type": "ListItem", "position": 2, "name": "Gift guides", "item": "https://underaton.co.uk/guides/"},
                {"@type": "ListItem", "position": 3, "name": g["title"], "item": url}]}]
    if faqs:
        data.append({"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faqs]})
    return '<script type="application/ld+json">' + json.dumps(data, ensure_ascii=False).replace("</", "<\\/") + "</script>"

os.makedirs(os.path.join(ROOT, "guides"), exist_ok=True)
os.makedirs(os.path.join(ROOT, "deals"), exist_ok=True)
PAGES = {}
live_deals = [x for x in deals if x.get("id")]
used = set()
for x in live_deals:
    sl = slugify(x["title"])[:80].strip("-") or x["id"]
    if sl in used: sl = f'{sl}-{x["id"][:6]}'
    used.add(sl); PAGES[x["id"]] = f"p/{sl}.html"
sections = {"guide": [], "budget": [], "retailer": []}
all_urls = []
NOINDEX_PATHS = set()
NOINDEX = '<meta name="robots" content="noindex, follow">'
_NOINDEX = NOINDEX
def redirect_stub(path, to="guides/", label="Gift guides"):
    """An old URL with nothing on it: send visitors on, keep it out of search."""
    open(os.path.join(ROOT, path), "w", encoding="utf-8").write(
        f'<!doctype html><html lang="en-GB"><head><meta charset="utf-8"><title>{html.escape(label)} – Under a Ton</title>'
        f'<link rel="canonical" href="https://underaton.co.uk/{to}"><meta name="robots" content="noindex, follow">'
        f'<meta http-equiv="refresh" content="0; url=/{to}"></head><body><p><a href="/{to}">{html.escape(label)}</a></p></body></html>')
    NOINDEX_PATHS.add(path)
# pass 1: items per guide (needed to choose related guides, merge near-duplicates and skip empty pages)
for g in GUIDES:
    g["path"] = f'{g.get("dir", "guides")}/{g["slug"]}.html'
    g["items"] = sorted([x for x in deals if g["filter"](x)], key=g.get("sort") or curated_key)[: g["limit"]]

# ---- editorial product guides: their item lists are worked out here, the pages are written further down ----
_JW = re.compile(r"\b(necklace|pendant|bracelet|earrings?|studs?|rings?|watch|bangle|charm|locket|hoops?)\b", re.I)
def is_jewellery(x): return x.get("category") == "fashion" and bool(_JW.search(x["title"]))
def _brank(x): return brand_rank(x)
_jall = [x for x in live_deals if is_jewellery(x) and float(x.get("was") or 0) > float(x["price"])]
_jew = sorted([x for x in _jall if "her" in (x.get("for") or [])], key=lambda x: (_brank(x), float(x["price"])))
_jhim = sorted([x for x in _jall if "him" in (x.get("for") or []) and "her" not in (x.get("for") or [])], key=lambda x: (_brank(x), float(x["price"])))
_jitems = sorted([x for x in _jew + _jhim if priced(x)], key=curated_key) + [x for x in _jew + _jhim if not priced(x)]
_lego = sorted([x for x in live_deals if "LEGO" in x["title"] and float(x.get("was") or 0) > float(x["price"])], key=lambda x: float(x["price"]))
_lp = [x for x in _lego if priced(x)]; _lst = [x for x in _lego if not priced(x)]
_litems = sorted(_lp, key=curated_key) + _lst
_beauty = [x for x in live_deals if x.get("category") == "beauty" and float(x.get("was") or 0) > float(x["price"])]
_bitems_b = sorted([x for x in _beauty if priced(x)], key=curated_key) + [x for x in _beauty if not priced(x)]
# letterbox and small gifts under £30 (feed picks) and beauty and fragrance gifts under £50 (checked beauty deals + feed picks)
FEED_BRAND_ORDER = ["Scottish Fine Soaps", "Bunches", "Sentier Fragrance", "Tenth Muse", "Social Stories Club"]  # best-known first
def _brand_mix(items):
    """Brand-first order, one per shop in turn, so no shop dominates the top of the page."""
    groups = {}
    for x in sorted(items, key=lambda x: (float(x["price"]), x["title"])): groups.setdefault(x["retailer"], []).append(x)
    order = sorted(groups, key=lambda r: FEED_BRAND_ORDER.index(r) if r in FEED_BRAND_ORDER else len(FEED_BRAND_ORDER))
    out = []
    while any(groups.values()):
        for r in order:
            if groups[r]: out.append(groups[r].pop(0))
    return out
_lb_all = [x for x in FEED_PICKS if x.get("guide") == "letterbox" and float(x["price"]) <= 30]  # stale feed picks stay (no price shown)
_lb_items = _brand_mix(_lb_all)  # brands mixed; the page's sections split letterbox gifts from other small gifts
_b50_deals = sorted([x for x in live_deals if x.get("category") == "beauty" and priced(x) and float(x["price"]) <= 50], key=curated_key)
_b50_feed = [x for x in FEED_PICKS if x.get("guide") == "beauty50" and float(x["price"]) <= 50]
import itertools
_b50_items = [y for pair in itertools.zip_longest(_b50_deals, _brand_mix(_b50_feed)) for y in pair if y]  # best-known brands first, checked deals and feed picks in turn
FOOTER_GUIDES += [(p_, t_) for p_, t_, its_ in (("guides/letterbox-gifts-under-30.html", "Letterbox gifts under £30", _lb_items),
                                                ("guides/beauty-and-fragrance-gifts-under-50.html", "Beauty and fragrance under £50", _b50_items)) if its_]
try: _nbooks = len(json.load(open(data_path("books.json"), encoding="utf-8")).get("books", []))
except Exception: _nbooks = 0

# ---- one page per topic: a guide or shop page is indexable only with 8+ gifts that are really in its band/category,
# and only if under 70% of its gifts are already on a stronger page; otherwise noindex + canonical to that page ----
MIN_ITEMS, MAX_OVERLAP = 8, 0.7
_PRIO = {"guides/jewellery-gifts-for-her.html": 0, "guides/lego-deals.html": 1, "guides/beauty-and-fragrance-gifts-under-50.html": 2, "guides/beauty-gift-sets.html": 2.5,
         "guides/letterbox-gifts-under-30.html": 2.6, "guides/book-gifts-under-20.html": 3,
         "guides/gifts-for-her-under-100.html": 4, "guides/gifts-for-him-under-100.html": 5, "guides/gifts-for-kids-under-100.html": 6, "guides/secret-santa-gifts-under-20.html": 7}
CANDS = [{"path": g["path"], "ids": {x.get("id") for x in g["items"]}, "n": len(g["items"]), "prio": _PRIO.get(g["path"], {"guide": 10, "budget": 20, "retailer": 30}[g["group"]])} for g in GUIDES]
CANDS += [{"path": "guides/jewellery-gifts-for-her.html", "ids": {x["id"] for x in _jitems}, "n": len(_jitems), "prio": 0},
          {"path": "guides/lego-deals.html", "ids": {x["id"] for x in _litems}, "n": len(_litems), "prio": 1},
          {"path": "guides/beauty-gift-sets.html", "ids": {x["id"] for x in _bitems_b}, "n": len(_bitems_b), "prio": 2.5},
          {"path": "guides/beauty-and-fragrance-gifts-under-50.html", "ids": {x["id"] for x in _b50_items}, "n": len(_b50_items), "prio": 2},
          {"path": "guides/letterbox-gifts-under-30.html", "ids": {x["id"] for x in _lb_items}, "n": len(_lb_items), "prio": 2.6},
          {"path": "guides/book-gifts-under-20.html", "ids": {f"book{i}" for i in range(_nbooks)}, "n": _nbooks, "prio": 3}]
INDEXABLE, CANON = set(), {}
for c in sorted(CANDS, key=lambda c: (c["prio"], -c["n"], c["path"])):
    if c["n"] < MIN_ITEMS: continue
    stronger = next((a for a in sorted(CANDS, key=lambda a: (a["prio"], -a["n"])) if a["path"] in INDEXABLE and len(c["ids"] & a["ids"]) >= MAX_OVERLAP * c["n"]), None)
    if stronger: CANON[c["path"]] = stronger["path"]
    else: INDEXABLE.add(c["path"])
for c in CANDS:
    if c["path"] in INDEXABLE or c["path"] in CANON or not c["n"]: continue
    best = max((a for a in CANDS if a["path"] in INDEXABLE), key=lambda a: (len(c["ids"] & a["ids"]), -a["prio"]), default=None)
    if best and len(c["ids"] & best["ids"]) >= MAX_OVERLAP * c["n"]: CANON[c["path"]] = best["path"]
# date-led editorial pages (their value is the dates and advice, not the product list) are always indexable
INDEXABLE |= {"guides/christmas-last-order-dates-2026.html", "guides/january-sales-2027.html"}
def is_indexable(path): return path in INDEXABLE
TITLE_OF = {g["path"]: (g.get("h1") or g["title"]) for g in GUIDES}
TITLE_OF.update({"guides/jewellery-gifts-for-her.html": "Jewellery and watch gifts (UK)", "guides/lego-deals.html": "LEGO sets on sale (UK)",
                 "guides/beauty-gift-sets.html": "Beauty gift sets on sale (UK)", "guides/book-gifts-under-20.html": "Book gifts under £20 (UK)",
                 "guides/beauty-and-fragrance-gifts-under-50.html": "Beauty and fragrance gifts under £50 (UK)", "guides/letterbox-gifts-under-30.html": "Letterbox and small gifts under £30 (UK)",
                 "guides/january-sales-2027.html": "January sales 2027 (UK)", "guides/christmas-last-order-dates-2026.html": "Christmas last order dates 2026 (UK)"})
COUNT_OF = {c["path"]: c["n"] for c in CANDS}
EDITORIAL_LINKS = {"jewellery-gifts-for-her": "Jewellery and watch gifts", "beauty-and-fragrance-gifts-under-50": "Beauty and fragrance gifts under £50",
                   "letterbox-gifts-under-30": "Letterbox and small gifts under £30", "beauty-gift-sets": "Beauty gift sets",
                   "lego-deals": "LEGO sets on sale", "book-gifts-under-20": "Book gifts under £20", "january-sales-2027": "January sales 2027 (UK)"}
if today_d <= datetime.date(2026, 12, 24): EDITORIAL_LINKS["christmas-last-order-dates-2026"] = "Christmas last order dates 2026"
def related_guides(slug, own_items=(), n=5):
    """3–5 related, indexable guides: shared tags first, then shared gifts."""
    mine = _tags(slug); ids = {x.get("id") for x in own_items}
    pool = [(o["path"], o.get("h1") or o["title"], _tags(o["slug"]), len({x.get("id") for x in o["items"]} & ids), len(o["items"]))
            for o in GUIDES if o["group"] != "retailer" and o["slug"] != slug and o["items"] and is_indexable(o["path"])]
    pool += [(f"guides/{sl}.html", t, _tags(sl), 0, 1) for sl, t in EDITORIAL_LINKS.items() if sl != slug and is_indexable(f"guides/{sl}.html")]
    def _w(t): return sum(1 if k in ("u20", "u50", "u100") else 3 for k in t)
    pool.sort(key=lambda r: (-(_w(mine & r[2]) + (1 if r[3] else 0)), -r[3], -r[4]))
    out = [r for r in pool if (mine & r[2]) or r[3]][:n]
    for r in pool:
        if len(out) >= 3: break
        if r not in out: out.append(r)
    return [(pth, t) for pth, t, *_ in out[:n]]
BRAND_SALES = [("Lucy & Yak", "deals/lucy-and-yak-deals-under-100.html"), ("Goldsmiths", "deals/goldsmiths-deals-under-100.html"), ("TGJones", "deals/tgjones-deals-under-100.html")]
def brand_links(exclude_path=""):
    out = []
    for r, pth in BRAND_SALES:
        g = next((o for o in GUIDES if o.get("path") == pth), None)
        if g and g["items"] and pth != exclude_path and is_indexable(pth): out.append((pth, g["title"]))
    return out
def links_html(slug, own_items=(), own_path=""):
    rel = related_guides(slug, own_items)
    br = brand_links(own_path)
    return (('<h2>Related gift guides</h2><ul class="cards">' + "".join(f'<li><a href="/{pth}">{html.escape(t)}</a></li>' for pth, t in rel) + '</ul>' if rel else "")
            + ('<h2>Shop sales</h2><ul class="cards">' + "".join(f'<li><a href="/{pth}">{html.escape(t)}</a></li>' for pth, t in br) + '<li><a href="/guides/">All gift guides</a></li></ul>' if br else ""))
def card_li(x, url):
    badges = ('<span class="badge b-new"><span class="vh">. </span>New today</span>' if is_new(x) else "") + ('<span class="badge b-end"><span class="vh">. </span>Ends soon</span>' if ends_soon(x) else "")
    im = feed_img(x)
    th = f'<div class="th"><img src="{html.escape(im)}" alt="{html.escape(x["title"])}" loading="lazy" width="76" height="76"></div>' if im else ""
    link = aff(x)
    return (f'<li{"" if im else " class=noimg"}>{th}<div><div class="t">{html.escape(x["title"])}{badges}</div>{why_html(x, "div")}'
            + f'<div class="ckl">{check_line(x)}</div></div><div class="p">'
            + (f'<span class="now">{money(x["price"])}</span>' + ('<span class="vh">, </span>' if pct(x) else "") + pill(x) if priced(x) else "")
            + f'</div><a class="go" href="{html.escape(link)}" target="_blank" rel="sponsored noopener noreferrer">{html.escape(cta_text(x, link))}</a>'
            + (f'<span class="vh">. </span><a class="wa" href="/{PAGES[x["id"]]}">{more_label(x)}</a>' if x.get("id") in PAGES else "")
            + '</li>')
_CHK_SENT = re.compile(r"checked|sells? out|sold out|back up in price|was-price", re.I)
def intro_trim(t):
    """Guide intros: keep the editorial sentences; the price-check explanation is already in the answer box and the checked line above."""
    t = re.sub(r",\s*(?:all £(\d+) or less when we last checked the price on the shop’s own website)", r", all £\1 or less", t)
    t = re.sub(r",\s*each checked on the shop’s own website", "", t)
    sents = re.split(r"(?<=[.!?])\s+", t.strip())
    return " ".join(x for x in sents if x and not _CHK_SENT.search(x)).strip()
def page_head(h1, items, mod):
    return (f'<h1>{html.escape(h1)}</h1>' + f'<p class="answer">{html.escape(answer_text(h1.replace(" (UK)", ""), items))}</p>'
            + f'<p class="meta">{html.escape(checked_line(items))} Page updated <time datetime="{mod.isoformat()}">{dlong(mod)}</time>.</p>')
FAQ_SCHEMA_PAGES = {"guides/christmas-last-order-dates-2026.html", "guides/january-sales-2027.html", "guides/jewellery-gifts-for-her.html",
                    "guides/letterbox-gifts-under-30.html", "guides/beauty-and-fragrance-gifts-under-50.html"}  # + homepage
for g in GUIDES:
    path = g["path"]; url = "https://underaton.co.uk/" + path; items = g["items"]
    h1 = g.get("h1") or g["title"]
    if not items:
        # nothing on this page: never publish an empty page; an old URL sends visitors to the gift guides
        if os.path.exists(os.path.join(ROOT, path)): redirect_stub(path)
        continue
    faqs = std_faqs(g["phrase"], items, g.get("retailer"))[:4]
    mod = content_date(path, [h1] + item_sig(items))
    body = (f'<h1>{html.escape(h1)}</h1>'
            + f'<p class="answer">{html.escape(answer_text(g["phrase"], items))}</p>'
            + f'<p class="meta">{html.escape(checked_line(items))} Page updated <time datetime="{mod.isoformat()}">{dlong(mod)}</time>.</p>'
            + "".join(f"<p>{html.escape(t)}</p>" for t in (intro_trim(t) for t in g["intro"]) if t)
            + quick_picks(items)
            + f'<h2>All {_ideas(len(items))}</h2>' + AD_LINE + f'<ol class="deals">{"".join(card_li(x, url) for x in pf(items))}</ol>'
            + "<h2>Buying tips</h2><ul class=\"tips\">" + "".join(f"<li>{html.escape(t)}</li>" for t in g["tips"]) + "</ul>"
            + '<h2>Frequently asked questions</h2><div class="faq">' + "".join(f'<details><summary>{html.escape(q)}</summary><p>{html.escape(a)}</p></details>' for q, a in faqs) + '</div>'
            + links_html(g["slug"], items, path))
    ogname = g["slug"] + ".png"
    og_jobs.append((ogname, h1, _ideas(len(items))))
    gg = dict(g, title=h1)
    idx = is_indexable(path)
    open(os.path.join(ROOT, path), "w").write(page(h1, g["desc"], path, body, jsonld_for(gg, items, url, (), mod), "img/og/" + ogname, tt=g.get("seo") or h1,
                                                   canonical=None if idx else CANON.get(path), robots="" if idx else NOINDEX))
    if idx:
        sections[g["group"]].append(f'<li><a href="/{path}">{html.escape(h1)}<span class="vh">. </span><small>{_ideas(len(items))}</small></a></li>')
        all_urls.append(path)
    else: NOINDEX_PATHS.add(path)


# ---------- editorial pages: Black Friday 2026 guide + Christmas last order dates ----------
def fdate(iso):
    try: return datetime.date.fromisoformat(iso).strftime("%A %-d %B")
    except Exception: return iso
def editorial(slug, title, desc, body_html, faqs, sub, banner_slug=None, cards_html=None, items=None, h1=None, tt=None, phrase=None, noun="gift ideas", answer=None,
              noindex=False, canonical=None, quick=True, listed=True):
    """Editorial page. With items: H1, 35–45 word answer, checked line, Quick picks table, body, FAQ, related guides; JSON-LD ItemList/Offers.
    Every product grid in body_html gets the Ad line directly above it."""
    path = f"guides/{slug}.html"; url = "https://underaton.co.uk/" + path
    h1 = h1 or title
    idx = (not noindex) and is_indexable(path)
    body_html = re.sub(r'(<ul class="(?:bkl|btl)">)', lambda m: AD_LINE + m.group(1), body_html)
    mod = content_date(path, [h1, item_sig(items or []), hashlib.sha1(re.sub(r"<time[^>]*>.*?</time>", "", body_html).encode("utf-8")).hexdigest()])
    ld = [{"@context": "https://schema.org", "@type": "Article", "headline": h1, "description": meta_desc(desc), "inLanguage": "en-GB", "url": url,
           "dateModified": mod.isoformat(), "author": {"@type": "Organization", "name": "Under a Ton", "url": "https://underaton.co.uk/"},
           "publisher": {"@type": "Organization", "name": "Under a Ton", "logo": {"@type": "ImageObject", "url": "https://underaton.co.uk/img/logo.png"}},
           "image": "https://underaton.co.uk/img/og/" + slug + ".png"},
          {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
              {"@type": "ListItem", "position": 1, "name": "Under a Ton", "item": "https://underaton.co.uk/"},
              {"@type": "ListItem", "position": 2, "name": "Gift guides", "item": "https://underaton.co.uk/guides/"},
              {"@type": "ListItem", "position": 3, "name": h1, "item": url}]}]
    if faqs and path in FAQ_SCHEMA_PAGES:
        ld.append({"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faqs]})
    if items:
        _offer = ld_offer
        ld.insert(1, {"@context": "https://schema.org", "@type": "ItemList", "name": h1, "url": url, "numberOfItems": len(items),
                      "itemListElement": [{"@type": "ListItem", "position": i + 1, "item": {"@type": "Product", "name": x["title"], **ld_brand(x), **({"offers": _offer(x)} if priced(x) and x.get("url") else {}),
                                                                                         **({"image": feed_img(x)} if feed_img(x) else {})}} for i, x in enumerate(items)]})
    jl = '<script type="application/ld+json">' + json.dumps(ld, ensure_ascii=False).replace("</", "<\\/") + "</script>"
    if items:
        body = (f'<h1>{html.escape(h1)}</h1>'
                + f'<p class="answer">{html.escape(answer or answer_text(phrase or h1, items, noun))}</p>'
                + f'<p class="meta">{html.escape(checked_line(items))} Page updated <time datetime="{mod.isoformat()}">{dlong(mod)}</time>.</p>'
                + (quick_picks(items) if quick else "") + body_html)
    else:
        body = f'<h1>{html.escape(h1)}</h1><p class="meta">Page updated <time datetime="{mod.isoformat()}">{dlong(mod)}</time></p>' + body_html
    if faqs:
        body += '<h2>Frequently asked questions</h2><div class="faq">' + "".join(f'<details><summary>{html.escape(q)}</summary><p>{html.escape(a)}</p></details>' for q, a in faqs) + '</div>'
    body += (cards_html if cards_html is not None else links_html(slug, items or (), path))
    open(os.path.join(ROOT, path), "w").write(page(h1, desc, path, body, jl, "img/og/" + slug + ".png", tt=tt or h1,
                                                   canonical=None if idx else (canonical or CANON.get(path)), robots="" if idx else NOINDEX))
    og_jobs.append((slug + ".png", h1, sub))
    if idx:
        if listed: sections["guide"].insert(0, f'<li><a href="/{path}">{html.escape(h1)}<span class="vh">. </span><small>' + (_ideas(len(items)) if items else f"Updated {dlong(mod)}") + '</small></a></li>')
        all_urls.append(path)
    else: NOINDEX_PATHS.add(path)

# ---- Black Friday 2026: over. The explainer stays (past tense) but is kept out of search, the sitemap and our link lists;
# the old Black Friday deals URL points readers to the January sales page ----
bf_answer = ("Black Friday 2026 was on Friday 27 November in the UK, and Cyber Monday was on Monday 30 November. "
             "The next big UK sales are the January sales, which for many shops start on Boxing Day, Saturday 26 December 2026. "
             "The same checks apply in any sale: compare against a price the shop itself charged, check the exact model number, and read the returns policy.")
bf_body = (f'<div class="answer"><strong>Quick answer</strong><span class="vh">. </span>{html.escape(bf_answer)}</div>'
  '<p><strong>Looking for the next sales?</strong> See our <a href="/guides/january-sales-2027.html">January sales 2027 guide</a>.</p>'
  '<h2>Key dates</h2><table class="dates"><tr><th>Event</th><th>Date</th></tr>'
  '<tr><td>Black Friday</td><td>Friday 27 November 2026</td></tr><tr><td>Black Friday weekend</td><td>Saturday 28 – Sunday 29 November 2026</td></tr>'
  '<tr><td>Cyber Monday</td><td>Monday 30 November 2026</td></tr><tr><td>Boxing Day (many January sales start)</td><td>Saturday 26 December 2026</td></tr></table>'
  '<h2>How to spot a fake discount in any sale</h2><ul class="tips">'
  '<li><strong>Check the "was" price.</strong> A real reduction is against a price the shop actually charged. Be wary of "RRP" or "worth" values that the item was never sold at.</li>'
  '<li><strong>Compare the model number.</strong> Electricals sometimes come in sale-only models with a slightly different spec. Search the exact code.</li>'
  '<li><strong>Look at the price history.</strong> If the same item cost less earlier in the year, the sale price may not be the best price of the year.</li>'
  '<li><strong>Check who sells it.</strong> Marketplace sellers on big retail sites have their own returns policies.</li>'
  '<li><strong>Read the returns window.</strong> Many shops extend Christmas returns into January. Check the shop\'s own page before you buy.</li></ul>')
bf_faq = [("When was Black Friday 2026?", "Friday 27 November 2026. Cyber Monday followed on Monday 30 November 2026."),
          ("When are the next big UK sales?", "The January sales. For many UK shops they start on Boxing Day, Saturday 26 December 2026; each shop sets its own dates."),
          ("Were Black Friday prices really lower?", "Sometimes. Some 'was' prices are inflated, so only trust a discount when the shop actually charged the higher price before. The same goes for the January sales.")]
editorial("black-friday-2026-uk", "Black Friday 2026 UK: dates and how to spot a fake discount",
          "Black Friday 2026 was on 27 November in the UK. Key dates, how to spot a fake discount in any sale, and where to find the January sales.",
          bf_body, bf_faq, "Dates and how to spot a fake discount", h1="Black Friday 2026 UK: dates and how to spot a fake discount", tt="Black Friday 2026 (UK): dates and fake discounts",
          noindex=True, canonical="guides/black-friday-2026-uk.html",
          cards_html='<h2>Next</h2><ul class="cards"><li><a href="/guides/january-sales-2027.html">January sales 2027 (UK)</a></li><li><a href="/guides/">All gift guides</a></li></ul>')
_bfd = "guides/black-friday-deals-under-100.html"
open(os.path.join(ROOT, _bfd), "w").write(page("Black Friday 2026 has finished", "Black Friday 2026 was on 27 November. For the next sales, see our January sales 2027 guide.", _bfd,
    '<h1>Black Friday 2026 has finished</h1><p>Black Friday 2026 was on Friday 27 November, and Cyber Monday was on Monday 30 November. '
    'The next big UK sales are the January sales: see our <a href="/guides/january-sales-2027.html">January sales 2027 guide</a> for what to expect and when.</p>'
    '<p><a href="/guides/">All gift guides</a></p>', "", canonical="guides/january-sales-2027.html", robots=NOINDEX))
NOINDEX_PATHS.add(_bfd)

# ---- card grid used by the editorial product guides (real feed photos or no picture; quiet was-price text) ----
GRID_CSS = ('<style>.bkl,.btl{list-style:none;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:24px}'
            '.bk,.bt{display:flex;flex-direction:column;background:#fff;border:1px solid var(--line);border-radius:12px;overflow:hidden}'
            '.bk .cv{background:var(--imgbg);display:grid;place-items:center;aspect-ratio:1/1;padding:16px}.cv.ph{background:linear-gradient(160deg,var(--imgbg),#EFE9E1)}.cv.ph .phin{display:grid;gap:8px;justify-items:center;text-align:center;padding:0 10px}.cv.ph .phshop{font:600 11px/1.2 var(--sans,inherit);letter-spacing:.14em;text-transform:uppercase;color:var(--muted)}.cv.ph .phshop::after{content:\'\';display:block;width:24px;height:1px;background:var(--accent);opacity:.5;margin:10px auto 0}.cv.ph .phtype{font:400 22px/1.15 var(--serif);color:var(--ink)}.cv.ph{position:relative;text-decoration:none;color:var(--ink)}.cv.ph .phsee{position:absolute;left:8px;right:8px;bottom:12px;text-align:center;font-size:12px;line-height:1.3;color:var(--muted)}.cv.ph:hover .phsee{color:var(--accent);text-decoration:underline}.vh{position:absolute!important;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0}.bk .cv img{width:100%;height:100%;object-fit:contain;mix-blend-mode:multiply}'
            '.bk .tx,.bt .tx{padding:18px 18px 20px;display:flex;flex-direction:column;gap:8px;flex:1}.bk h3,.bt h3{font-size:16px;line-height:1.3;margin:0}'
            '.bk p,.bt p{margin:0}.bkp{font-size:15px;margin-top:auto!important}.bk .cta,.bt .cta{margin-top:10px;display:block;text-align:center;background:var(--accent);color:#fff;border-radius:8px;padding:12px 14px;text-decoration:none;font-weight:600;font-size:14px}'
            '.bk .cta:hover,.bt .cta:hover{background:var(--accent-hover)}.bkp strong{font-size:20px;font-variant-numeric:tabular-nums}'
            '@media(max-width:560px){.bkl,.btl{grid-template-columns:1fr 1fr;gap:20px 14px}.bk .cv{padding:12px}.bk h3,.bt h3{font-size:14px}.bk .tx,.bt .tx{padding:12px}}</style>')
PH_TYPE = [(r"\bgift set\b|\bset\b|\bbox\b|cracker", "Gift set"), (r"kettle|toaster|blender|coffee|fryer", "For the kitchen"),
           (r"watch\b", "Watch"), (r"necklace|pendant|bracelet|earring|ring\b|bangle", "Jewellery"), (r"parfum|toilette|fragrance|perfume", "Fragrance")]
CAT_TXT = {"beauty": "Beauty", "home": "For the home", "kitchen": "For the kitchen", "tech": "Tech", "toys": "Toys & games", "fashion": "Fashion"}
def ph_type(x):
    """The product type shown in the no-photo square (same rule as seo.py and index.html JS)."""
    for rx, lab in PH_TYPE:
        if re.search(rx, x["title"], re.I): return lab
    return CAT_TXT.get(x.get("category") or "", "Gift idea")
VH_SEP = '<span class="vh">. </span>'  # visually hidden separator: text extraction reads "Shop. Type. See the photo at Shop"
def ph_link(x, link):
    """No partner photo: the tinted square links to the product like the card's button (duplicate link, so out of the tab order
    and hidden from screen readers). Awin links become /go/out/ + data-aw in _track, the same as the button."""
    r = html.escape(x["retailer"])
    return (f'<a class="cv ph" href="{html.escape(link)}" target="_blank" rel="sponsored nofollow noopener noreferrer" tabindex="-1" aria-hidden="true">'
            f'<span class="phin"><span class="phshop">{r}</span>{VH_SEP}<span class="phtype">{html.escape(ph_type(x))}</span>{VH_SEP}</span>'
            f'<span class="phsee">See the photo at {r}</span></a>')
def grid_li(x, extra=""):
    """A card for the editorial grids: photo (only the deal's feed image), title, note, price + neutral pill, one check line, button."""
    link = aff(x); im = feed_img(x)
    img = (f'<div class="cv"><img src="{html.escape(im)}" alt="{html.escape(x["title"])}" loading="lazy" onerror="this.remove()"></div>' if im
           else ph_link(x, link))
    return (f'<li class="bk">{img}<div class="tx"><h3>{html.escape(x["title"])}</h3>{extra}{why_html(x)}'
            + bk_price(x)
            + f'<a class="cta" href="{html.escape(link)}" target="_blank" rel="sponsored noopener noreferrer">{html.escape(cta_text(x, link))}</a></div></li>')

# ---- Book gifts guide (full-price picks from an approved partner's feed; no "was" prices) ----
_BOOKS = data_path("books.json")
if os.path.exists(_BOOKS):
    _bk = json.load(open(_BOOKS, encoding="utf-8"))
    _bret = _bk.get("retailer", "TGJones")
    def _feed(b): return next((u for u in (b.get("image"), b.get("image2")) if (u or "").startswith("https://images2.productserve.com/")), "")
    def _bx(b):  # a book as a deal-like dict; books.json has no check date, so no price is shown
        return {"id": None, "title": b["title"], "retailer": _bret, "url": b["url"], "price": b["price"], "was": 0, "checked": b.get("checked"), "image": _feed(b),
                "best": "Book lovers" if b.get("section") == "signed" else "Kids, stocking fillers"}
    def _book_li(b):
        x = _bx(b)
        return grid_li(x, (f'<p class="small">{html.escape(b["author"])}</p>' if b.get("author") else "") + f'<p class="why">{html.escape(b["note"])}</p>')
    _signed = [b for b in _bk["books"] if b["section"] == "signed"]
    _kids = [b for b in _bk["books"] if b["section"] == "kids"]
    _bitems = [_bx(b) for b in _signed[:3] + _kids[:2]] + [_bx(b) for b in _signed[3:] + _kids[2:]]
    _body = (GRID_CSS + '<p>Books are one of the easiest gifts to get right under £20, and a signed copy turns a book into something special. '
             'These are full-price picks, not discounts: we never show an RRP comparison on books.</p>'
             f'<h2>Signed editions</h2><ul class="bkl">{"".join(_book_li(b) for b in _signed)}</ul>'
             f'<h2>Children\'s favourites and stocking fillers</h2><ul class="bkl">{"".join(_book_li(b) for b in _kids)}</ul>')
    _faqs = [("What are good book gifts under £20 in the UK?", f"Signed editions such as {_signed[0]['title']} and children's favourites such as {_kids[0]['title']} are our top picks. All were listed at {_bret} for under £20 when we chose them; see today's price on the shop's own website."),
             ("Are these books on offer?", "No, they are full-price picks. Some shops compare book prices with an RRP the book may never have sold at, so we don't show a saving on books."),
             ("What is a signed edition?", "A copy signed by the author. Signed editions are printed in limited numbers."),
             ("Where can I buy these books?", f"Directly from {_bret}: every link goes to its own website. Its delivery and returns policies apply.")]
    editorial("book-gifts-under-20", "Book gifts under £20: signed editions and children's favourites",
              "Book gifts under £20 for Christmas 2026 (UK): signed editions and children's favourites, picked from TG Jones.",
              _body, _faqs, "Signed editions and children's favourites", items=_bitems, h1="Book gifts under £20 (UK): signed editions and children's favourites",
              tt="Book gifts under £20 (UK): signed editions", phrase="Book gifts under £20", noun="books")

# ---- LEGO sets guide (approved partner TGJones; feed photos; was-prices from TGJones's own sale page) ----
if _lego:
    _u20 = [x for x in _lp if float(x["price"]) <= 20]; _u50 = [x for x in _lp if 20 < float(x["price"]) <= 50]; _o50 = [x for x in _lp if float(x["price"]) > 50]
    _lbody = (GRID_CSS
             + (f'<h2>LEGO under £20</h2><ul class="bkl">{"".join(grid_li(x) for x in pf(_u20))}</ul>' if _u20 else "")
             + (f'<h2>LEGO from £20 to £50</h2><ul class="bkl">{"".join(grid_li(x) for x in pf(_u50))}</ul>' if _u50 else "")
             + (f'<h2>Bigger LEGO sets</h2><ul class="bkl">{"".join(grid_li(x) for x in pf(_o50))}</ul>' if _o50 else "")
             + (f'<h2>{"More LEGO sets" if _lp else "LEGO sets"}: see today\'s price</h2><ul class="bkl">{"".join(grid_li(x) for x in pf(_lst))}</ul>' if _lst else ""))
    _lfaq = std_faqs("LEGO sets on sale", _litems)
    editorial("lego-deals", "LEGO sets on sale (UK): under £20, £50 and more",
              "LEGO sets on sale in the UK, from Speed Champions and Minecraft to Botanicals flowers, each with the date we last checked its price on the shop's own website.",
              _lbody, _lfaq, _ideas(len(_litems)), items=_litems, h1="LEGO sets on sale (UK): under £20, £50 and more", tt="LEGO sets on sale (UK) under £20 and £50", phrase="LEGO sets on sale", noun="LEGO sets")
    os.makedirs(os.path.join(ROOT, "lego"), exist_ok=True)
    open(os.path.join(ROOT, "lego", "index.html"), "w").write('<!doctype html><meta charset="utf-8"><title>LEGO sets – Under a Ton</title><link rel="canonical" href="https://underaton.co.uk/guides/lego-deals.html"><meta name="robots" content="noindex, follow"><meta http-equiv="refresh" content="0; url=/guides/lego-deals.html?utm_source=tiktok&amp;utm_medium=organic&amp;utm_campaign=lego"><a href="/guides/lego-deals.html">LEGO sets</a>')

# ---- Beauty gift sets guide ----
if len(_beauty) >= 3:
    _HIM = re.compile(r"\b(men|men's|mens|him|old spice|lynx|boss bottled|man)\b", re.I)
    _bst = [x for x in _beauty if not priced(x)]
    _her = sorted([x for x in _beauty if not _HIM.search(x["title"]) and priced(x)], key=lambda x: float(x["price"]))
    _him = sorted([x for x in _beauty if _HIM.search(x["title"])], key=lambda x: (not priced(x), float(x["price"])))
    def _band(lo, hi, items): return [x for x in items if lo < float(x["price"]) <= hi]
    _bb = GRID_CSS
    for lab, lo, hi in (("under £20", 0, 20), ("from £20 to £50", 20, 50), ("from £50 to £100", 50, 100)):
        b = _band(lo, hi, _her)
        if b: _bb += f'<h2>Beauty gift sets for her {lab}</h2><ul class="bkl">{"".join(grid_li(x) for x in pf(b))}</ul>'
    if _him: _bb += f'<h2>Grooming gift sets for him</h2><ul class="bkl">{"".join(grid_li(x) for x in pf(_him))}</ul>'
    _bst_her = [x for x in _bst if not _HIM.search(x["title"])]
    if _bst_her: _bb += f'<h2>More beauty gift sets for her: see today\'s price</h2><ul class="bkl">{"".join(grid_li(x) for x in pf(_bst_her))}</ul>'
    _bb += ('<h2>How we choose</h2><p>We look for gift sets people actually want: big-name skincare, make-up and fragrance. '
            'We only show a was-price when the shop shows one for that exact set on its own website, never a "worth" value, and we take a set down when the price goes back up.</p>')
    _bfaq = std_faqs("Beauty gift sets on sale", _bitems_b)
    editorial("beauty-gift-sets", "Beauty gift sets on sale: skincare, make-up and fragrance under £20, £50 and £100",
              "Beauty, skincare and fragrance gift sets on sale at UK shops, each with the date we last checked its price on the shop's own website.",
              _bb, _bfaq, _ideas(len(_bitems_b)), items=_bitems_b, h1="Beauty gift sets on sale (UK): skincare, make-up and fragrance", tt="Beauty gift sets on sale (UK)", phrase="Beauty gift sets on sale", noun="gift sets")
    os.makedirs(os.path.join(ROOT, "beauty"), exist_ok=True)
    open(os.path.join(ROOT, "beauty", "index.html"), "w").write('<!doctype html><meta charset="utf-8"><title>Beauty gift sets – Under a Ton</title><link rel="canonical" href="https://underaton.co.uk/guides/beauty-gift-sets.html"><meta name="robots" content="noindex, follow"><meta http-equiv="refresh" content="0; url=/guides/beauty-gift-sets.html?utm_source=tiktok&amp;utm_medium=organic&amp;utm_campaign=beauty"><a href="/guides/beauty-gift-sets.html">Beauty gift sets</a>')
elif os.path.exists(os.path.join(ROOT, "guides", "beauty-gift-sets.html")):  # 26 Dec 2026: too few beauty deals: never leave an old page with removed deals on it
    redirect_stub("guides/beauty-gift-sets.html", *(("guides/beauty-and-fragrance-gifts-under-50.html", "Beauty and fragrance gifts under £50") if _b50_items else ()))

# ---- Jewellery and watch gifts guide (URL kept: /guides/jewellery-gifts-for-her.html): jewellery and watches only ----
if len(_jitems) >= 6:
    _watch = [x for x in _jew if re.search(r"\bwatch\b", x["title"], re.I)]
    _jwl = [x for x in _jew if x not in _watch]
    _jb = GRID_CSS
    _jb += f'<h2>Jewellery gifts for her</h2><ul class="bkl">{"".join(grid_li(x) for x in pf(_jwl))}</ul>'
    if _watch: _jb += f'<h2>Watches for her</h2><ul class="bkl">{"".join(grid_li(x) for x in pf(_watch))}</ul>'
    if _jhim: _jb += f'<h2>Watches and jewellery for him</h2><ul class="bkl">{"".join(grid_li(x) for x in pf(_jhim))}</ul>'
    _jb += ('<h2>How we choose</h2><p>Pieces people will actually wear: names they know and everyday pieces rather than novelty. '
            'We check each price on the shop\'s own product page, show a was-price only when the shop shows one, and take a piece down when the saving ends.</p>')
    def _jnm(x): return _short(x["title"]) + (f' ({money(x["price"])}' + (f', was {money(x["was"])}' if pct(x) else "") + ')' if priced(x) else "")
    _jtop = _jitems[:3]
    _jshops = sorted({x["retailer"] for x in _jitems}, key=str.lower)
    _jpi = [x for x in _jitems if priced(x)]
    _janswer_j = (f"Our top jewellery and watch gifts under £100 are {_and(_jnm(x) for x in _jtop)}, {'all at' if len(_jshops) == 1 else 'at'} {_and(_jshops)}. "
                  "If you don't know their size, choose earrings or an adjustable bracelet; rings and rigid bangles need a size. "
                  + (f"Each price shown was checked on the shop's own website {_chk_range(_jpi)}." if _jpi else "See today's price on the shop's own website."))
    _jstd = std_faqs("Jewellery and watch gifts", _jitems)
    _jfaq = [_jstd[0],
             ("What's the safest jewellery gift if I don't know their size?",
              "Stud or hoop earrings and adjustable bracelets avoid sizing. Rings and rigid bangles need a size, so check the size details on the shop's product page, or ask for a gift receipt so it can be exchanged."),
             _jstd[1], _jstd[3]]
    editorial("jewellery-gifts-for-her", "Jewellery and watch gifts: BOSS, Michael Kors, Swarovski and more under £100",
              "Jewellery and watch gifts under £100 from BOSS, Michael Kors and Swarovski, each with its price check date, and what to buy if you don't know their size.",
              _jb, _jfaq, "BOSS, Michael Kors, Swarovski and more", items=_jitems, h1="Jewellery and watch gifts (UK): BOSS, Michael Kors, Swarovski and more", tt="Jewellery and watch gifts (UK)", phrase="Jewellery and watch gifts", noun="gift ideas",
              answer=_janswer_j)
    os.makedirs(os.path.join(ROOT, "jewellery"), exist_ok=True)
    open(os.path.join(ROOT, "jewellery", "index.html"), "w").write('<!doctype html><meta charset="utf-8"><title>Jewellery and watch gifts – Under a Ton</title><link rel="canonical" href="https://underaton.co.uk/guides/jewellery-gifts-for-her.html"><meta name="robots" content="noindex, follow"><meta http-equiv="refresh" content="0; url=/guides/jewellery-gifts-for-her.html?utm_source=tiktok&amp;utm_medium=organic&amp;utm_campaign=jewellery"><a href="/guides/jewellery-gifts-for-her.html">Jewellery and watch gifts</a>')

# ---- Letterbox and small gifts under £30: feed picks from our normal-price partners. "Letterbox" only where the shop's own name or
# description says letterbox; delivery only where the feed gives it; noindex automatically below 8 gifts ----
def _nm_price(x):
    """Name (price at shop); the shop is left out when the product name already starts with the shop's brand."""
    shop = not x["title"].lower().startswith(x["retailer"].split()[0].lower())
    return _short(x["title"]) + (f' ({money(x["price"])}' + (f' at {x["retailer"]}' if shop else "") + ')' if priced(x) else (f' at {x["retailer"]}' if shop else ""))
_LB_PATH = "guides/letterbox-gifts-under-30.html"
if _lb_items:
    _lbl = [x for x in _lb_items if x.get("letterbox")]; _lbs = [x for x in _lb_items if not x.get("letterbox")]
    _lshops = [r for r in FEED_BRAND_ORDER if any(x["retailer"] == r for x in _lb_items)]
    _lanswer = (f"Our top letterbox and small gifts under £30 are {_and(_nm_price(x) for x in _lb_items[:3])}. "
                f"We list {_ideas(len(_lb_items))} from {len(_lshops)} UK shops at their normal prices"
                + (f"; {len(_lbl)} are sold by the shop as letterbox gifts." if _lbl else "."))
    _lbb = (GRID_CSS
            + '<p>Flowers, sweets, afternoon tea, solid perfume and pampering sets for £30 or less, from UK shops we work with. '
              'We call a gift a letterbox gift only when the shop itself describes it that way; the others are simply small gifts.</p>'
            + (f'<h2 id="letterbox">Letterbox gifts</h2><p>The shop describes each of these as a letterbox gift, letterbox-friendly, or designed to fit through the letterbox.</p><ul class="bkl">{"".join(grid_li(x) for x in pf(_lbl))}</ul>' if _lbl else "")
            + (f'<h2 id="small">{"More small gifts" if _lbl else "Small gifts"} under £30</h2><p>Small gifts that the shop doesn\'t sell as letterbox gifts.</p><ul class="bkl">{"".join(grid_li(x) for x in pf(_lbs))}</ul>' if _lbs else "")
            + '<h2>Buying tips</h2><ul class="tips">'
              '<li>Check the delivery cost and dates on the shop\'s own website before you order: we show delivery only where the shop\'s product feed gives it.</li>'
              '<li>These are normal prices, not sale prices, so there is no saving to compare.</li>'
              + ('<li>Ordering for Christmas? See our <a href="/guides/christmas-last-order-dates-2026.html">Christmas last order dates</a>.</li>' if BUILD_DATE < datetime.date(2026, 12, 24) else "")
            + '</ul>')
    _dl = {}
    for x in _lb_items:
        if x.get("delivery") and priced(x): _dl.setdefault(x["retailer"], set()).add(x["delivery"].split(",")[0].replace("Delivery ", "").replace("Free delivery", "free"))
    _lfaq = []
    if _lbl:
        _lfaq.append(("What are the best letterbox gifts under £30 in the UK?",
                      f"Our top letterbox picks are {_and(_nm_price(x) for x in _lbl[:3])}. Each is described by the shop as a letterbox gift or letterbox-friendly. "
                      f"We list {_ideas(len(_lb_items))} under £30 on this page."))
    _lfaq.append(("Do all of these gifts fit through a letterbox?",
                  "No. Only the gifts in our Letterbox gifts section are sold by the shop as letterbox gifts. We haven't measured them ourselves, and the other gifts are small gifts that aren't sold as letterbox gifts."))
    _lfaq.append(("Are these sale prices?",
                  f"No. Each price is the shop's own listed price from its product feed, and each gift shows the date of that price. We haven't re-checked them on the shops' websites, so see the current price at the shop. After {FEED_STALE_DAYS} days we stop showing a price and link you to the shop instead."))
    _lfaq.append(("How much is delivery?",
                  ("Where the shop's feed gives a delivery cost we show it on the gift: " + "; ".join(f"{r} {_and(sorted(v))}" for r, v in sorted(_dl.items())) + ". "
                   if _dl else "") + "For the other shops, see the delivery cost at checkout on the shop's own website."))
    editorial("letterbox-gifts-under-30", "Letterbox and small gifts under £30 (UK)",
              "Letterbox and small gifts under £30 from Bunches, Scottish Fine Soaps, Social Stories Club, Tenth Muse and Sentier, at the shops' normal prices.",
              _lbb, _lfaq, "Flowers, treats and pampering by post", items=_lb_items, h1="Letterbox and small gifts under £30 (UK)",
              tt="Letterbox and small gifts under £30 (UK)", phrase="Letterbox and small gifts under £30", noun="gifts", answer=_lanswer)
elif os.path.exists(os.path.join(ROOT, _LB_PATH)): redirect_stub(_LB_PATH)

# ---- Beauty and fragrance gifts under £50: beauty deals checked on the shop's own website + Sentier and Tenth Muse feed picks ----
_B50_PATH = "guides/beauty-and-fragrance-gifts-under-50.html"
if _b50_items:
    _bshops_d = sorted({x["retailer"] for x in _b50_deals}, key=str.lower); _bshops_f = [r for r in FEED_BRAND_ORDER if any(x["retailer"] == r for x in _b50_feed)]
    _banswer = (f"Our top beauty and fragrance gifts under £50 are {_and(_nm_price(x) for x in _b50_items[:3])}. "
                + (f"We list {len(_b50_deals)} reduced gift sets checked on {_and(_poss(r) for r in _bshops_d)} own {_site(_bshops_d)}" if _b50_deals else "")
                + (f"{', plus ' if _b50_deals else 'We list '}{len(_b50_feed)} fragrance gifts from {_and(_bshops_f)} at their normal prices." if _b50_feed else "."))
    _b50b = (GRID_CSS
             + (f'<h2 id="sets">Beauty gift sets reduced now</h2><p>Each was-price is the one the shop shows on its own website for that exact set.</p><ul class="bkl">{"".join(grid_li(x) for x in pf(_b50_deals))}</ul>' if _b50_deals else "")
             + (f'<h2 id="fragrance">Fragrance gifts at normal prices</h2><p>Discovery sets, small bottles and solid perfumes from {_and(_bshops_f)}. These are full-price picks, so no saving is shown.</p><ul class="bkl">{"".join(grid_li(x) for x in pf(_brand_mix(_b50_feed)))}</ul>' if _b50_feed else "")
             + '<h2>Buying tips</h2><ul class="tips">'
               '<li>Eau de parfum (EDP) usually lasts longer than eau de toilette (EDT), which is why it costs more.</li>'
               '<li>Not sure of their taste? A discovery set or a small bottle is an easier way to give fragrance.</li>'
               '<li>Buy beauty from the shop directly, so you know where it came from.</li></ul>')
    _bstd = std_faqs("Beauty and fragrance gifts under £50", _b50_items)
    _bfaq50 = [(_bstd[0][0], _bstd[0][1].replace(CHECK_CLAIM, "Each reduced set shows the date we last checked it on the shop's own website, and each fragrance gift shows the date of the shop's product feed." if _b50_feed else CHECK_CLAIM)), _bstd[1]]
    if _b50_feed:
        _bfaq50.append(("Why do some gifts have no saving shown?",
                        f"{_and(_bshops_f)} gifts are shown at the shop's normal price from its product feed, with the date of that price on each gift. They aren't reduced, so there is no saving to show."))
    _bfaq50.append(_bstd[2])
    editorial("beauty-and-fragrance-gifts-under-50", "Beauty and fragrance gifts under £50 (UK)",
              meta_desc(f"Beauty and fragrance gifts under £50"
                        + (f": {_and(list(dict.fromkeys(b_ for b_ in (brand_of(x['title']) for x in _b50_deals) if b_))[:3])} sets checked on the shop's site" if _b50_deals else "")
                        + (f"{', plus' if _b50_deals else ':'} {_and(r.replace(' Fragrance', '') for r in _bshops_f)} fragrance." if _b50_feed else ".")),
              _b50b, _bfaq50, "Gift sets and fragrance", items=_b50_items, h1="Beauty and fragrance gifts under £50 (UK)",
              tt="Beauty and fragrance gifts under £50 (UK)", phrase="Beauty and fragrance gifts under £50", noun="gifts", answer=_banswer)
elif os.path.exists(os.path.join(ROOT, _B50_PATH)): redirect_stub(_B50_PATH)

# ---- January sales 2027 guide. Before Boxing Day: a short "what to expect and when" page, with any list clearly labelled
# "Reduced now, before the sales". From Boxing Day: picks by recipient (date-based, from the build date) ----
_JAN_PARTNERS = ("Goldsmiths", "Lucy & Yak")
_BOXING = datetime.date(2026, 12, 26)
_jel = [x for x in live_deals if float(x.get("was") or 0) > float(x["price"])]
def _jfor(x, w): return w in (x.get("for") or [])
_jused = set()
def _jtake(items, n):
    out = []
    for x in items:
        if len(out) >= n: break
        if x["id"] in _jused: continue
        _jused.add(x["id"]); out.append(x)
    return out
_shop_cards = lambda its: "".join(f'<li><a href="/{g["path"]}">{html.escape(g["title"])}</a></li>' for g in GUIDES
                                  if g.get("group") == "retailer" and is_indexable(g["path"]) and any(x["retailer"] == g.get("retailer") for x in its))
_jan_when = ('<h2 id="when">When do the big UK January sales start?</h2>'
             '<p>For many UK shops the winter sale starts on Boxing Day, Saturday 26 December 2026. Some open their sale online a little earlier, others wait until the first days of January, and many cut prices further as January goes on.</p>'
             '<p>Every shop publishes its own sale dates, usually on its website or app, so that is the place to check. We don\'t guess dates.</p>')
_jan_tips = ('<h2>Before you buy in any sale</h2><ul class="tips">'
             '<li><strong>Check the was-price.</strong> A real reduction is against a price the shop itself charged, not an RRP or a "worth" value.</li>'
             '<li><strong>Read the returns policy.</strong> Sale terms can differ from full-price terms.</li>'
             '<li><strong>Compare the exact model or size.</strong> Sale-only versions sometimes differ slightly.</li></ul>')
_jfaq = [("When do the January sales start in the UK?", "Many UK shops start their winter sale on Boxing Day (Saturday 26 December 2026). Some start a little earlier online and some in early January. Each shop publishes its own dates, so check its website."),
         ("When do the January sales end?", "It varies by shop. Many sales run through most of January, often with further reductions as the month goes on."),
         ("How do you decide which sale prices to show?", "We show a was-price only when the shop's own website shows it for that exact item, and each gift shows the date we last checked it. We never use RRPs or 'worth' values."),
         ("Can I return things I buy in the January sales?", "Usually, under each shop's own returns policy. Sale terms can differ, so check the shop's returns page before you buy.")]
if BUILD_DATE < _BOXING:
    _janall = sorted([x for x in _jel if pct(x)], key=curated_key)
    _janall = curated_mix(_janall)[:8]
    _janswer = ("The January sales haven't started yet. For many big UK shops they start on Boxing Day, Saturday 26 December 2026, though each shop sets its own dates: "
                "some open online a little earlier and some wait until early January. This page explains what to expect, and lists a few gifts that are already reduced.")
    _jb = (GRID_CSS + _jan_when
           + '<h2>What to expect</h2><ul class="tips"><li>Each shop decides what goes into its sale; clothing, jewellery, beauty and homeware are common.</li>'
             '<li>Some Christmas gift sets are reduced once Christmas has passed.</li>'
             '<li>Some shops cut prices further as January goes on.</li></ul>'
           + _jan_tips
           + (('<h2 id="now">Reduced now, before the sales</h2><p>These gifts were already reduced when we last checked them on the shop\'s own website. They are not January sale prices.</p>'
               f'<ul class="bkl">{"".join(grid_li(x) for x in pf(_janall))}</ul>') if _janall else "")
           + (f'<h2 id="brands">Shops we follow</h2><ul class="cards">{_shop_cards(_janall)}</ul>' if _shop_cards(_janall) else ""))
    editorial("january-sales-2027", "January sales 2027 (UK): what to expect and when",
              "When the UK January sales 2027 start, what to expect, and how to check a sale price, plus a few gifts already reduced before the sales.",
              _jb, _jfaq, "What to expect and when", items=_janall or None, answer=_janswer, quick=False,
              h1="January sales 2027 (UK): what to expect and when", tt="January sales 2027 (UK): what to expect and when", phrase="the January sales")
else:
    _jsec = []
    _jsec.append(("her", "For her",
                  _jtake(sorted([x for x in _jel if x["retailer"] == "Goldsmiths" and _jfor(x, "her")], key=curated_key), 4)
                  + _jtake(sorted([x for x in _jel if x["retailer"] != "Goldsmiths" and for_her(x) and x.get("category") == "fashion"], key=curated_key), 4)))
    _jsec.append(("him", "For him",
                  _jtake(sorted([x for x in _jel if x["retailer"] == "Goldsmiths" and _jfor(x, "him")], key=curated_key), 4)
                  + _jtake(sorted([x for x in _jel if x["retailer"] != "Goldsmiths" and for_him(x) and x.get("category") != "beauty"], key=curated_key), 4)))
    _jsec.append(("home", "For the home", _jtake(sorted([x for x in _jel if _jfor(x, "home") or x.get("category") in ("home", "kitchen")], key=curated_key), 8)))
    _jsec.append(("treat", "Treat yourself", _jtake(sorted([x for x in _jel if x.get("category") == "beauty"], key=curated_key), 8)))
    _jsec = [(a_, b_, c_) for a_, b_, c_ in _jsec if c_]
    _janall = [x for _, _, its in _jsec for x in its]
    _jpref = ["BOSS", "Michael Kors", "Swarovski", "Tommy Hilfiger", "Emporio Armani", "Guess", "Ted Baker", "Thomas Sabo"]
    _jnames = [b_ for b_ in _jpref if any(b_.lower() in x["title"].lower() for x in _janall)][:3] + [r for r in ("Lucy & Yak",) if any(x["retailer"] == r for x in _janall)]
    _jincl = (", including " + _and(_jnames)) if _jnames else ""
    _janswer = (f"Many big UK January sales started on Boxing Day, Saturday 26 December 2026, though each shop sets its own dates. We have picked out {_ideas(len(_janall))} that were reduced when we last checked them{_jincl}. "
                "Each one shows the date we last checked its price on the shop's own website.")
    _jb = (GRID_CSS
           + '<ul class="jtoc">' + "".join(f'<li><a href="#{a_}">{b_}</a></li>' for a_, b_, _ in _jsec) + '</ul>'
           + _jan_when
           + "".join(f'<h2 id="{a_}">{b_}</h2><ul class="bkl">{"".join(grid_li(x) for x in pf(its))}</ul>' for a_, b_, its in _jsec)
           + (f'<h2 id="brands">Shop the sales by shop</h2><ul class="cards">{_shop_cards(_janall)}</ul>' if _shop_cards(_janall) else "")
           + _jan_tips)
    editorial("january-sales-2027", "January sales 2027 (UK): our picks",
              "The UK January sales 2027, hand-picked: when the big sales start, and our picks for her, for him, for the home and for you.",
              _jb, _jfaq, "Our picks from the sales", items=_janall or None, answer=_janswer,
              h1="January sales 2027 (UK): our picks", tt="January sales 2027 (UK): our picks", phrase="the January sales")

# ---- Christmas last order dates: Royal Mail plus only retailers whose 2026 dates we confirmed, each with its source ----
def fdate(iso):
    try: dd = datetime.date.fromisoformat(iso); return f"{dd.strftime('%A')} {dd.day} {dd.strftime('%B')}"
    except Exception: return iso
XD = data_load("christmas-dates.json", {"carriers": [], "retailers": []})
_XMAS_OVER = BUILD_DATE > datetime.date(2026, 12, 24)
def _src(sv): return f'<a href="{html.escape(sv["url"])}" target="_blank" rel="noopener">{html.escape(sv["name"])}</a>, checked {dlong(datetime.date.fromisoformat(sv["checked"]))}' if sv else ""
def _passed(iso):
    try: return datetime.date.fromisoformat(iso) < BUILD_DATE
    except Exception: return False
_cs = XD.get("carrierSource"); _rs = XD.get("retailerSource")
crow = "".join(f'<tr><td>{html.escape(c["service"])}</td><td>{fdate(c["date"])}' + (' <small>(passed)</small>' if _passed(c["date"]) else "") + '</td></tr>' for c in XD.get("carriers", []))
def _seg_passed(seg):
    ds = re.findall(r"\b(\d{1,2}) December\b", seg)
    return bool(ds) and all(datetime.date(2026, 12, int(d)) < BUILD_DATE for d in ds)
def _cell(v):
    if not v: return '<span style="color:#5d6270">No option listed</span>'
    return "; ".join(html.escape(g.strip()) + (' <small>(passed)</small>' if _seg_passed(g) else "") for g in v.split(";"))
rrow = "".join(f'<tr><td>{html.escape(r["name"])}</td><td>{_cell(r.get("standard"))}</td><td>{_cell(r.get("nextDay"))}</td><td>{_cell(r.get("clickCollect"))}</td>'
               f'<td><a href="{html.escape((r.get("source") or _rs or {}).get("url", ""))}" target="_blank" rel="noopener">Source</a></td></tr>' for r in XD.get("retailers", []))
_cmap = {c["service"]: c["date"] for c in XD.get("carriers", [])}
def _rm(word): return next((fdate(v) for k, v in _cmap.items() if word in k), "")
_n_ret = len(XD.get("retailers", []))
_RM_ALL_PASSED = bool(XD.get("carriers")) and all(_passed(c["date"]) for c in XD.get("carriers", []))
_XMAS_LATE = _RM_ALL_PASSED and not _XMAS_OVER
if _XMAS_LATE:
    xm_answer = ("All of Royal Mail's Christmas 2026 last posting dates have passed, and so have most shop delivery cut-offs: the tables below mark each passed date. "
                 "A few shops listed click and collect or same-day options up to Thursday 24 December, but those were the dates they published in mid-December, not a promise that anything will arrive in time. "
                 "Check the shop's own website before you rely on it; a gift card or e-gift card sent by email is the safe choice now.")
elif _XMAS_OVER:
    xm_answer = ("The Christmas 2026 delivery deadlines have passed. If you still need a gift, many shops sell gift cards and e-gift cards that can be sent by email straight away.")
else:
    xm_answer = (f"Royal Mail's last posting dates for Christmas 2026 (UK inland) are {_rm('2nd Class')} for 2nd Class, {_rm('Tracked 48')} for Tracked 48, "
                 f"{_rm('1st Class')} for 1st Class and Tracked 24, and {_rm('Special Delivery')} for Special Delivery Guaranteed. "
                 + (f"Below are the last order dates for {_n_ret} big UK shops, each with its source." if _n_ret else ""))
xm_body = (f'<div class="answer"><strong>Quick answer</strong><span class="vh">. </span>{html.escape(xm_answer)}' + (' For what comes next, see our <a href="/guides/january-sales-2027.html">January sales 2027 page</a>.' if _XMAS_OVER else "") + '</div>'
  + ('<p>For reference, these were the 2026 dates.</p>' if _XMAS_OVER else "")
  + '<h2>Royal Mail last posting dates (UK inland)</h2><table class="dates"><tr><th>Service</th><th>Last posting date</th></tr>' + crow + '</table>'
  + (f'<p class="meta">Source: {_src(_cs)}. Royal Mail says its dates can change, so check before you post.</p>' if _cs else "")
  + (('<h2>Shop last order dates for Christmas 2026</h2><div class="tw"><table class="dates"><tr><th>Shop</th><th>Standard delivery</th><th>Next day</th><th>Click &amp; collect</th><th></th></tr>' + rrow + '</table></div>'
      + (f'<p class="meta">Source: {_src(_rs)}. These are the shops\' own cut-offs, not guarantees; check the shop\'s delivery page before you order. '
         'Shops not listed here, including our partner shops, publish their dates on their own websites.</p>' if _rs else "")) if rrow else "")
  + ('<h2>If you have missed the cut-off</h2><ul class="tips"><li>A gift card or e-gift card can be sent by email straight away.</li><li>Some shops listed click &amp; collect until 24 December: check the shop\'s own website for what is still available before you set off.</li></ul>' if _XMAS_LATE
     else '<h2>Tips to beat the Christmas cut-off</h2><ul class="tips"><li>Large items usually have the earliest cut-off.</li><li>Click &amp; collect often runs later than home delivery.</li><li>If you miss the date, a gift card or e-gift card can be sent by email.</li></ul>' if not _XMAS_OVER else ""))
xm_faq = [("What is the last day to post for Christmas 2026?", "Royal Mail's last posting dates for UK inland mail are " + "; ".join(f'{c["service"]}: {fdate(c["date"])}' for c in XD.get("carriers", [])) + "." + (" All of these dates have now passed." if _RM_ALL_PASSED else "")),
          ("Is click and collect later than home delivery?", ("It often was: several of the shops above listed click and collect until 23 or 24 December. Check the shop's own website for what is still available." if _RM_ALL_PASSED
                                                              else "Often, yes: several of the shops above offer click and collect until 23 or 24 December. Check the shop's own delivery page for times.")),
          ("What if I miss the last order date?", "Many shops sell gift cards or e-gift cards that can be sent by email straight away, and some offer same-day delivery or collection in selected areas.")]
editorial("christmas-last-order-dates-2026", "Christmas last order dates 2026 (UK): shops and Royal Mail",
          "Christmas 2026 last posting dates from Royal Mail and last order dates for Argos, Boots, Currys, John Lewis, M&S, Next and Very, each with its source.",
          xm_body, xm_faq, "Royal Mail and shop cut-offs", tt="Christmas last order dates 2026 (UK)")

# ---------- product pages: /p/<slug>.html (noindex for now: one shop per product and little editorial content yet) ----------
CMP = (private_load("compare.json", {}) or {}).get("deals", {})
RET = {r["name"]: r for r in data_load("retailers.json", {}).get("retailers", [])}
HIST = _HIST_ALL
def hist_svg(cid, listed_ret):
    obs = HIST.get(cid, {}).get("obs", [])
    pts = []
    for o in obs:
        try: pts.append((datetime.datetime.fromisoformat(str(o[0]).replace("Z", "+00:00")), float(o[1])))
        except Exception: pass
    if len(pts) < 2: return ""
    W, H, L, R, T, B = 720, 220, 56, 16, 16, 34
    t0, t1 = pts[0][0].timestamp(), pts[-1][0].timestamp(); span = max(t1 - t0, 1)
    ps = [v for _, v in pts]; lo, hi = min(ps), max(ps)
    pad = max((hi - lo) * 0.25, hi * 0.08, 1); ylo, yhi = max(lo - pad, 0), hi + pad
    X = lambda t: L + (t.timestamp() - t0) / span * (W - L - R)
    Y = lambda v: T + (yhi - v) / (yhi - ylo) * (H - T - B)
    d = ""
    for i, (t, v) in enumerate(pts):
        if i == 0: d += f"M{X(t):.1f},{Y(v):.1f}"
        else: d += f" H{X(t):.1f} V{Y(v):.1f}"
    dots = "".join(f'<circle cx="{X(t):.1f}" cy="{Y(v):.1f}" r="3.5" fill="#1B4332"><title>{t.strftime("%-d %b %H:%M")}: {money(v)}</title></circle>' for t, v in pts)
    yt = "".join(f'<text x="{L-8}" y="{Y(v)+4:.1f}" text-anchor="end">{money(v)}</text><line x1="{L}" x2="{W-R}" y1="{Y(v):.1f}" y2="{Y(v):.1f}" stroke="#E8E3DC"/>' for v in sorted(set([lo, hi])))
    xt = f'<text x="{L}" y="{H-10}">{pts[0][0].strftime("%-d %b")}</text><text x="{W-R}" y="{H-10}" text-anchor="end">{pts[-1][0].strftime("%-d %b")}</text>'
    return (f'<h2>Price history</h2><p class="meta">{html.escape(listed_ret)} price at each of our {len(pts)} checks since {pts[0][0].strftime("%-d %b")}.</p>'
            f'<svg class="hist" viewBox="0 0 {W} {H}" role="img" aria-label="Price history: from {money(pts[0][1])} to {money(pts[-1][1])}, lowest {money(lo)}" style="width:100%;height:auto;background:#fff;border:1px solid #E8E3DC;border-radius:12px;font:12px Rethink Sans,system-ui,sans-serif;fill:#5b6078">'
            f'{yt}<path d="{d}" fill="none" stroke="#1B4332" stroke-width="3" stroke-linejoin="round"/>{dots}{xt}</svg>')
PDIR = os.path.join(ROOT, "p")
# Keep old product pages: any page not rewritten in this run becomes a "no longer listed" page (see end of script)
import time as _time
_P_T0 = _time.time() - 1
os.makedirs(PDIR, exist_ok=True)
def stars_txt(r): return f'{float(r["stars"]):.1f}★ from {int(r["count"]):,} reviews at {r["source"]}'
for x in live_deals:
    path = PAGES[x["id"]]; url = "https://underaton.co.uk/" + path
    c = CMP.get(x["id"], {})
    xst = stale(x); cd = ldate(x.get("checked"))
    others = []
    for o in c.get("offers", []):
        try:
            if (now - datetime.datetime.fromisoformat(str(o.get("checked")).replace("Z", "+00:00"))).total_seconds() > 48 * 3600: continue
            others.append({"retailer": o["retailer"], "price": float(o["price"]), "url": o["url"], "checked": o.get("checked", "")})
        except Exception: pass
    link = aff(x)
    rows = [f'<tr><td><strong>{html.escape(x["retailer"])}</strong></td><td>' + (f'<strong>{money(x["price"])}</strong>' + (f' <span class="qw">was {money(x["was"])}</span>' if pct(x) else "") if not xst else "See today’s price")
            + f'</td><td>{dshort(x.get("checked"))}</td><td><a class="go" href="{html.escape(link)}" target="_blank" rel="sponsored noopener noreferrer">{html.escape(cta_text(x, link))}</a></td></tr>']
    rows += [f'<tr><td><strong>{html.escape(o["retailer"])}</strong></td><td><strong>{money(o["price"])}</strong></td><td>{dshort(o["checked"])}</td>'
             f'<td><a class="go" href="{html.escape(go_link(o["retailer"], o["url"]))}" target="_blank" rel="noopener">See it at {html.escape(o["retailer"])}</a></td></tr>' for o in others]
    if xst:
        ans = (f'{see_price(x)}. We check {_poss(x["retailer"])} prices by hand on its own website, and our last check ({dlong(cd) if cd else "date not recorded"}) '
               f'is more than {STALE_DAYS} days old, so we don\'t show a price or saving.')
    else:
        ans = (f'{x["retailer"]} listed it at {money(x["price"])} when we last checked on {dlong(cd)}'
               + (f', and showed a was-price of {money(x["was"])} on its own website' if pct(x) else "") + ".")
    if others: ans += " Also seen at " + _and(f'{o["retailer"]} ({money(o["price"])}, checked {dshort(o["checked"])})' for o in others) + "."
    chk = None if xst else CHECKS.get(x["id"])
    faqs = [(f'Where can I buy {x["title"]}?', ans + " You buy directly from the shop, and its own delivery and returns policies apply.")]
    if pct(x): faqs.append((f'What was-price does {x["retailer"]} show?', f'{x["retailer"]} shows a was-price of {money(x["was"])} on its own website (checked {dshort(x["checked"])}). A was-price is the shop\'s own claim.'))
    if xst: faqs.append(("Why is there no price?", f"Because our last check of this item on {_poss(x['retailer'])} website is more than {STALE_DAYS} days old. Rather than show a price that may be out of date, we send you to the shop."))
    ratings = [r for r in c.get("ratings", []) if r.get("stars") and r.get("count")]
    rat_html = ("<h2>Customer ratings</h2><ul class=tips>" + "".join(f'<li><a href="{html.escape(r["url"])}" target="_blank" rel="noopener">{html.escape(stars_txt(r))}</a></li>' for r in ratings) + "</ul>"
                + '<p class="meta">Star averages and review counts as shown on each shop\'s own website.</p>') if ratings else ""
    rnames = [x["retailer"]] + [o["retailer"] for o in others if o["retailer"] != x["retailer"]]
    cols = [(k, lab) for k, lab in (("standardDelivery", "Delivery"), ("freeDeliveryOver", "Free delivery over"), ("clickCollect", "Click &amp; collect"), ("returnsDays", "Returns"), ("christmasReturns", "Christmas returns"))
            if any(RET.get(n, {}).get(k) for n in rnames)]
    def rv(n, k):
        v = RET.get(n, {}).get(k)
        return "–" if not v else (f"{v} days" if k == "returnsDays" else html.escape(str(v)))
    ret_html = (('<h2>Delivery and returns</h2><div class="tw"><table class="dates"><tr><th>Shop</th>' + "".join(f"<th>{lab}</th>" for _, lab in cols) + "</tr>"
                 + "".join(f'<tr><td><strong>{html.escape(n)}</strong></td>' + "".join(f"<td>{rv(n, k)}</td>" for k, _ in cols) + "</tr>" for n in rnames)
                 + '</table></div><p class="meta">From each shop\'s own delivery and returns pages; policies can change, so check at checkout.</p>') if cols else "")
    title = f'{x["title"]} at {x["retailer"]}'
    desc = (f'{x["title"]} at {x["retailer"]}: {money(x["price"])} when we last checked on {dlong(cd)}' + (f', with a was-price of {money(x["was"])} shown by the shop.' if pct(x) else ".")) if not xst else \
           f'{x["title"]} at {x["retailer"]}: {see_price(x)}.'
    im = feed_img(x)
    body = (f'<p class="meta"><a href="/">All gift ideas</a> › {html.escape(x.get("category", "").title() or "Gift")}</p><h1>{html.escape(x["title"])}</h1>' + why_html(x)
            + f'<p class="meta">Price checked on <time datetime="{cd.isoformat() if cd else ""}">{dlong(cd) if cd else "–"}</time> on {_poss(x["retailer"])} own website</p>'
            + (f'<p class="pimg"><img src="{html.escape(im)}" alt="{html.escape(x["title"])}" onerror="this.style.display=&#39;none&#39;" width="320" height="320" loading="lazy" style="width:min(220px,100%);height:auto;aspect-ratio:1;object-fit:contain;background:#fff;border-radius:14px"></p>' if im else "")
            + f'<div class="answer"><strong>Quick answer</strong><span class="vh">. </span>{html.escape(ans)}</div>'
            + (f'<p class="chk">Our check record: {html.escape(chk)}</p>' if chk else "")
            + '<h2>Where to buy</h2>' + AD_LINE + '<div class="tw"><table class="dates"><tr><th>Shop</th><th>Price</th><th>Checked</th><th></th></tr>' + "".join(rows) + '</table></div>'
            + ("" if xst else hist_svg(x["id"], x["retailer"]))
            + rat_html + ret_html
            + '<h2>Questions</h2><div class="faq">' + "".join(f'<details><summary>{html.escape(q)}</summary><p>{html.escape(a)}</p></details>' for q, a in faqs) + '</div>')
    offers_ld = ([] if xst else [{"@type": "Offer", "price": "%.2f" % float(x["price"]), "priceCurrency": "GBP", "url": x["url"], "seller": {"@type": "Organization", "name": x["retailer"]}, "availability": "https://schema.org/InStock"}]) \
        + [{"@type": "Offer", "price": "%.2f" % o["price"], "priceCurrency": "GBP", "url": o["url"], "seller": {"@type": "Organization", "name": o["retailer"]}} for o in others]
    ld = [{"@context": "https://schema.org", "@type": "Product", "name": x["title"], "url": url, **ld_brand(x), **({"image": im} if im else {}),
           **({"offers": offers_ld[0] if len(offers_ld) == 1 else {"@type": "AggregateOffer", "priceCurrency": "GBP", "lowPrice": "%.2f" % min(float(o["price"]) for o in offers_ld),
                                                                   "highPrice": "%.2f" % max(float(o["price"]) for o in offers_ld), "offerCount": len(offers_ld), "offers": offers_ld}} if offers_ld else {})},
          {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
              {"@type": "ListItem", "position": 1, "name": "Under a Ton", "item": "https://underaton.co.uk/"},
              {"@type": "ListItem", "position": 2, "name": x["title"], "item": url}]}]
    jl = '<script type="application/ld+json">' + json.dumps(ld, ensure_ascii=False).replace("</", "<\\/") + "</script>"
    open(os.path.join(ROOT, path), "w").write(page(title, desc, path, body, jl, im, robots=NOINDEX))
    NOINDEX_PATHS.add(path)
data_save("pages.json", PAGES)

# ---------- trending price watch (trending.json): most-wanted toys + video games ----------
TREND = []  # games/toys price watch switched off 18 Dec 2026 (Google described the site as a video-game tracker); was: data_load("trending.json", {}).get("items", [])  # price-watch data (tools/data); shown only while prices are under 72 hours old
def _fresh(o):
    try: return (now - datetime.datetime.fromisoformat(str(o.get("checked")).replace("Z", "+00:00"))).total_seconds() < 72 * 3600
    except Exception: return False
TWATCH = []
for it in TREND:
    offs = [o for o in it.get("offers", []) if _fresh(o) and o.get("price")]
    if not offs: continue
    for o in offs: o["note"] = "" if re.search(r"\bcode", o.get("note", "") or "", re.I) else (o.get("note") or "")
    offs.sort(key=lambda o: (o.get("inStock") is False, float(o["price"])))
    sl = "watch-" + (slugify(it.get("id") or it["title"])[:70])
    TWATCH.append((it, offs, f"p/{sl}.html"))
def pegi_badge(n):
    return f'<span class="badge" style="background:#1C1B19;color:#fff;font-size:13px;font-weight:600;line-height:1.6;letter-spacing:0;vertical-align:middle">PEGI {int(n)}</span>' if n else ""
for it, offs, path in TWATCH:
    url = "https://underaton.co.uk/" + path
    instock = [o for o in offs if o.get("inStock") is not False] or offs
    low = min(instock, key=lambda o: float(o["price"]))
    reduced = [o for o in offs if float(o.get("was") or 0) > float(o["price"])]
    trs = "".join(
        f'<tr{" class=best" if o is low else ""}><td><strong>{html.escape(o["retailer"])}</strong>' + (' <span class="badge b-new">Lowest price</span>' if o is low and len(offs) > 1 and all(float(q["price"]) > float(low["price"]) for q in offs if q is not low) else "")
        + (f'<br><small>{html.escape(o["note"])}</small>' if o.get("note") else "") + "</td>"
        f'<td><strong>{money(o["price"])}</strong>' + (f' <s>{money(o["was"])}</s>' if float(o.get("was") or 0) > float(o["price"]) else "") + "</td>"
        f'<td>{"In stock" if o.get("inStock") is True else ("Out of stock" if o.get("inStock") is False else "Check site")}</td>'
        f'<td><a class="go" href="{html.escape(go_link(o["retailer"], o["url"]))}" target="_blank" rel="sponsored noopener noreferrer">View</a></td></tr>' for o in offs)
    pegi = it.get("pegi")
    kidsnote = (f'<p class="ad"><strong>Age rating: PEGI {int(pegi)}.</strong> ' + ("Not suitable for children under 18." if int(pegi) >= 18 else f"Suitable for ages {int(pegi)} and over.") + "</p>") if pegi else ""
    ans = (f'Lowest UK price we found: {money(low["price"])} at {low["retailer"]}, checked {dshort(low.get("checked"))}.'
           + (f' {len(offs)} shops checked.' if len(offs) > 1 else "")
           + (" It was reduced at " + ", ".join(o["retailer"] for o in reduced) + "." if reduced else " It wasn't reduced anywhere we checked."))
    faqs = [(f'Where is {it["title"]} the lowest price in the UK?', ans),
            (f'Is {it["title"]} on offer?', ("At " + ", ".join(f'{o["retailer"]} ({money(o["price"])}, was-price {money(o["was"])} shown by the shop)' for o in reduced) + ".") if reduced else "Not at the shops we checked. We only show a saving when the shop shows a was-price on its own website."),
            ("Why is it popular?", it.get("source") or "It's one of the most-wanted products this Christmas.")]
    if pegi: faqs.append((f'What age is {it["title"]} for?', f'It is rated PEGI {int(pegi)}.' + (" It is for adults only." if int(pegi) >= 18 else "")))
    title = f'{it["title"]}: UK prices'
    desc = f'{it["title"]}: {money(low["price"])} at {low["retailer"]} when we checked on {dshort(low.get("checked"))}.'[:300]
    body = (f'<p class="meta"><a href="/">All gift ideas</a> › <a href="/guides/{"most-wanted-toys-2026" if it.get("group") == "toys" else "video-game-prices"}.html">{"Most-wanted toys 2026" if it.get("group") == "toys" else "Video game price watch"}</a></p>'
            f'<h1>{html.escape(it["title"])} {pegi_badge(pegi)}</h1><p class="meta">Prices checked on each shop\'s own website · {html.escape(it.get("source") or "")}</p>' + kidsnote
            + f'<div class="answer"><strong>Quick answer</strong><span class="vh">. </span>{html.escape(ans)}</div>'
            + '<h2>Where to buy</h2>' + AD_LINE + '<div class="tw"><table class="dates"><tr><th>Shop</th><th>Price</th><th>Stock</th><th></th></tr>' + trs + '</table></div>'
            + '<p class="meta">Price watch: we track this item because it\'s one of the most wanted this Christmas, whether or not it\'s reduced.</p>'
            + '<h2>Questions</h2><div class="faq">' + "".join(f'<details><summary>{html.escape(q)}</summary><p>{html.escape(a)}</p></details>' for q, a in faqs) + '</div>')
    prices = [float(o["price"]) for o in offs]
    ld = [{"@context": "https://schema.org", "@type": "Product", "name": it["title"], "url": url,
           "offers": {"@type": "AggregateOffer", "priceCurrency": "GBP", "lowPrice": "%.2f" % min(prices), "highPrice": "%.2f" % max(prices), "offerCount": len(offs)}},
          ]
    open(os.path.join(ROOT, path), "w").write(page(title, desc, path, body, '<script type="application/ld+json">' + json.dumps(ld, ensure_ascii=False).replace("</", "<\\/") + "</script>", robots=NOINDEX))
    NOINDEX_PATHS.add(path)
def watch_list(group, slug, title, desc, intro):
    rows = [(it, offs, path) for it, offs, path in TWATCH if it.get("group") == group]
    path = f"guides/{slug}.html"
    if not rows:
        # no fresh prices: never leave yesterday's prices up; keep the URL, out of search and the sitemap
        if os.path.exists(os.path.join(ROOT, path)):
            body = (f'<h1>{html.escape(title)}</h1><p class="answer">This price watch is paused: we haven’t re-checked these prices on the shops’ own websites in the last 3 days, so we don’t show them. These gift guides are up to date.</p>'
                    + links_html(slug, ()))
            open(os.path.join(ROOT, path), "w").write(page(title, desc, path, body, "", robots=NOINDEX))
            NOINDEX_PATHS.add(path)
        return
    lis = []
    for it, offs, ppath in rows:
        instock = [o for o in offs if o.get("inStock") is not False] or offs
        low = min(instock, key=lambda o: float(o["price"]))
        red = float(low.get("was") or 0) > float(low["price"])
        lis.append(f'<li><div><div class="t"><a href="/{ppath}">{html.escape(it["title"])}</a> {pegi_badge(it.get("pegi"))}' + ('<span class="badge b-end">Reduced</span>' if red else "") + f'</div><div class="r">{html.escape(it.get("source") or "")}</div></div>'
                   f'<div class="p"><span class="now">{money(low["price"])}</span>' + (f'<span class="vh">, </span><span class="was">{money(low["was"])}</span>' if red else "") + f'<div class="r">at {html.escape(low["retailer"])}</div></div>'
                   f'<a class="go" href="/{ppath}">Compare {len(offs)} price{"s" if len(offs) != 1 else ""}</a></li>')
    body = (f'<h1>{html.escape(title)}</h1><p class="meta">Prices checked on each shop\'s own website; each item shows when.</p>'
            + "".join(f"<p>{html.escape(t)}</p>" for t in intro) + AD_LINE + f'<ol class="deals">{"".join(lis)}</ol>'
            + links_html(slug, ()))
    ld = '<script type="application/ld+json">' + json.dumps({"@context": "https://schema.org", "@type": "ItemList", "name": title, "url": "https://underaton.co.uk/" + path, "numberOfItems": len(rows),
          "itemListElement": [{"@type": "ListItem", "position": i + 1, "url": "https://underaton.co.uk/" + pp, "name": it["title"]} for i, (it, _, pp) in enumerate(rows)]}, ensure_ascii=False).replace("</", "<\\/") + "</script>"
    open(os.path.join(ROOT, path), "w").write(page(title, desc, path, body, ld))
    sections["guide"].insert(0, f'<li><a href="/{path}">{html.escape(title)}<span class="vh">. </span><small>{_ideas(len(rows))}</small></a></li>')
    all_urls.append(path)
watch_list("toys", "most-wanted-toys-2026", "Most-wanted toys for Christmas 2026: lowest UK prices",
           "The most-wanted toys for Christmas 2026, including the DreamToys list and Pokémon, with the lowest UK price we found for each.",
           ["These are the toys children are asking for this Christmas, from the Toy Retailers Association's DreamToys 2026 list plus the Pokémon favourites. For each one we show the lowest UK price we found and when we checked it."])
watch_list("gaming", "video-game-prices", "Video game price watch: GTA VI, Pokémon, Mario and more",
           "Lowest UK prices for this Christmas's biggest video games, including GTA VI, with PEGI age ratings.",
           ["The biggest games this Christmas, with the lowest UK price we found for each and when we checked it. Age ratings are shown for every game: GTA VI is PEGI 18 and not suitable for children."])

_idx_lists = "".join(f'<h2>{h}</h2><ul class="cards">{"".join(sections[k])}</ul>' for k, h in (("guide", "Gift guides"), ("budget", "By budget and recipient"), ("retailer", "By shop")) if sections[k])
_idx_mod = content_date("guides/index.html", [_idx_lists])
idx_body = (f'<h1>Gift guides (UK)</h1><p class="meta">Page updated <time datetime="{_idx_mod.isoformat()}">{dlong(_idx_mod)}</time></p>'
            '<p>Our gift guides bring together beautiful gifts under £100 from UK shops, by who they’re for, by budget, by occasion and by shop. '
            + CHECK_CLAIM + '</p>' + _idx_lists)
open(os.path.join(ROOT, "guides", "index.html"), "w").write(page("Gift guides (UK)", "Gift guides under £20, £50 and £100 for her, him, kids and the home, by occasion and by shop. Every gift shows the date we last checked its price.", "guides/", idx_body, "", "img/og/guides.png", tt="Gift guides (UK): under £20, £50 and £100"))
og_jobs.append(("guides.png", "Gift guides under £20, £50 and £100", "For her, him, kids and the home"))
og_jobs.append(("home.png", "Beautiful gifts, made simple", "Hand-picked gifts from UK shops"))

try:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        b = pw.chromium.launch(); pg = b.new_page(viewport={"width": 1200, "height": 630})
        tmp = "/tmp/og_render.html"
        for name, t, sub in og_jobs:
            open(tmp, "w").write(og_html(t, sub)); pg.goto("file://" + tmp); pg.wait_for_timeout(120)
            pg.screenshot(path=os.path.join(OGDIR, name))
        b.close()
except Exception as e:
    print("OG image render skipped:", e)

# ---- Product pages no longer listed, and the 404 page: visitors from Google never land on a dead end ----
def _deal_cards(items):
    out = []
    for x in items:
        out.append(f'<li><a href="/{PAGES[x["id"]]}"><strong>{html.escape(x["title"])}</strong>'
                   + f'<span class="vh">. </span><small>{(money(x["price"]) + " · ") if priced(x) else ""}{check_line(x)}</small></a></li>')
    return '<ul class="cards">' + "".join(out) + '</ul>'
def _similar(title, retailer=""):
    words = {w for w in re.findall(r"[a-z0-9]+", title.lower()) if len(w) > 3}
    pool = [x for x in live_deals if x["id"] in PAGES]
    pool.sort(key=lambda x: (-len(words & set(re.findall(r"[a-z0-9]+", x["title"].lower()))), x["retailer"] != retailer, curated_key(x)))
    return pool[:6]
# near-duplicate product URLs from earlier feeds: removed for good (the live page for the same product stays)
RETIRED_P = ["swarovski-idyllia-silver-coloured-cubic-zirconia-snowflake-pendant-necklace.html", "swarovski-idyllia-lilia-yellow-gold-coloured-cubic-zirconia-butterfly-pendant-ne.html",
             "ted-baker-molina-yellow-gold-coloured-monogram-crystal-bracelet.html", "ted-baker-yellow-gold-coloured-crystal-heart-bracelet.html",
             "ted-baker-yellow-gold-coloured-soltell-cubic-zirconia-pendant-necklace.html", "call-of-duty-modern-warfare-4-ps5-game-pegi-18.html",
             "nintendo-switch-sports-resort-nintendo-switch-2-pegi-7.html"]
for f in RETIRED_P:
    fp = os.path.join(PDIR, f)
    if os.path.exists(fp) and os.path.getmtime(fp) < _P_T0: os.remove(fp)
_ended = 0
for f in sorted(os.listdir(PDIR)):
    fp = os.path.join(PDIR, f)
    if not f.endswith(".html") or os.path.getmtime(fp) >= _P_T0: continue
    old = open(fp, encoding="utf-8").read()
    m = re.search(r'data-ended-title="([^"]*)"', old) or re.search(r"<h1>(.*?)</h1>", old, re.S)
    t = html.unescape(re.sub(r"<[^>]+>", "", m.group(1))).strip() if m else f[:-5].replace("-", " ")
    mr = re.search(r'data-ended-retailer="([^"]*)"', old)
    ret = html.unescape(mr.group(1)) if mr else ""
    body = (f'<div data-ended-title="{html.escape(t)}" data-ended-retailer="{html.escape(ret)}"></div>'
            f'<h1>This gift is no longer listed</h1><p><strong>{html.escape(t)}</strong> is no longer on Under a Ton: it has sold out, gone back up in price, '
            'or we could no longer check its price on the shop\'s own website.</p>'
            f'<h2>Similar gift ideas</h2>{_deal_cards(_similar(t, ret))}'
            '<p><a class="btn" href="/">See all gift ideas</a></p>')
    open(fp, "w", encoding="utf-8").write(page(f"No longer listed: {t}", f"{t} is no longer listed on Under a Ton. See similar gift ideas.", "p/" + f, body, "", robots=NOINDEX))
    _ended += 1
print(f"No-longer-listed pages: {_ended}")
body404 = ('<h1>We couldn\'t find that page</h1><p>The page you were looking for has moved, or the gift is no longer listed. Here are some of our current gift ideas instead.</p>'
           f'{_deal_cards(curated_mix([x for x in live_deals if x["id"] in PAGES])[:6])}'
           '<p><a class="btn" href="/">See all gift ideas</a></p><p><a class="btn" href="/guides/">Browse the gift guides</a></p>')
open(os.path.join(ROOT, "404.html"), "w", encoding="utf-8").write(page("Page not found", "This page has moved, or the gift is no longer listed.", "404.html", body404, "", canonical=False, robots=NOINDEX))

print("pages:", len(all_urls), "og images:", len(og_jobs))

# ---- Click tracking: Awin clickref = page, clickref3 = traffic source (from utm_source, kept for the visit) ----
_SRC_JS = ('<script>(function(){var v="direct",ss=null;try{ss=window.sessionStorage}catch(x){}'
           'try{var q=new URLSearchParams(location.search),s=q.get("utm_source");'
           'if(s){s=(s+(q.get("utm_campaign")?"-"+q.get("utm_campaign"):"")).toLowerCase().replace(/[^a-z0-9_-]/g,"").slice(0,40);try{ss&&ss.setItem("uat_src",s)}catch(x){}v=s}'
           'else{var st=null;try{st=ss&&ss.getItem("uat_src")}catch(x){}v=st||(document.referrer?"ref-"+new URL(document.referrer).hostname.replace(/^www\\./,"").replace(/[^a-z0-9-]/g,"").slice(0,30):"direct")}}catch(x){}'
           'if(/tiktok|musical_ly|bytedance|trill/i.test(navigator.userAgent||"")&&(v=="direct"||/^ref-/.test(v)))v="tiktok-app";'
           'var c=/tiktok|^tt/.test(v)?"tt":/google/.test(v)?"go":/bing/.test(v)?"bi":/chatgpt|openai|perplexity|claude/.test(v)?"ai":/instagram|facebook/.test(v)?"ig":v=="direct"?"dr":/^ref-/.test(v)?"rf":"ut";'
           'function fix(a){try{var u=a.getAttribute("data-aw")||a.href;if(u.indexOf("clickref3=")>-1){a.href=u;return}a.href=u.replace(/([?&]clickref=)([^&]*)/,function(m,k,r){return k+(c+"."+decodeURIComponent(r).replace(/^nj\\./,"")).slice(0,40)})+"&clickref3="+encodeURIComponent(v)}catch(x){}}'
           'function all(){var l=document.querySelectorAll("a[data-aw],a[href*=\'awin1.com/cread.php\'],a[href*=\'awin1.com/pclick.php\']");for(var i=0;i<l.length;i++)fix(l[i])}'
           'all();document.addEventListener("DOMContentLoaded",all);'
           'document.addEventListener("click",function(e){var a=e.target.closest&&e.target.closest("a[data-aw],a[href*=\'awin1.com/cread.php\'],a[href*=\'awin1.com/pclick.php\']");if(a)fix(a)},true)})();</script>')
# Awin merchant id -> shop, for the no-JavaScript fallback page /go/out/<shop>/
MID2SHOP = {}
for _r in settings.get("retailers", []):
    _m = re.search(r"awinmid=(\d+)", _r.get("template") or "")
    if _m and _r.get("approved"): MID2SHOP[_m.group(1)] = _r["name"]
def _track(fp, ref):
    h = open(fp, encoding="utf-8").read()
    ref = re.sub(r"[^a-z0-9_-]", "-", ref.lower())[:40]
    parts = re.split(r'(<script type="application/ld\+json">.*?</script>)', h, flags=re.S)  # JSON-LD is left alone (raw URLs, no HTML escaping)
    for i in range(0, len(parts), 2):
        t = parts[i]
        # cread.php (shop deep links) and pclick.php (product links from Awin feeds) both take clickref
        t = re.sub(r'(https://www\.awin1\.com/(?:cread|pclick)\.php\?[^"\']*?)(?=["\'])', lambda m: m.group(1) if "clickref=" in m.group(1) else m.group(1) + "&amp;clickref=nj." + ref, t)
        def _href(m):
            mid = re.search(r"(?:awinmid|[?&;]m)=(\d+)", m.group(1)); shop = MID2SHOP.get(mid.group(1)) if mid else None
            return f'href="/go/out/{_rslug(shop)}/" data-aw="{m.group(1)}"' if shop else f'href="/go/out/" data-aw="{m.group(1)}"'
        t = re.sub(r'href="(https://www\.awin1\.com/(?:cread|pclick)\.php\?[^"]*)"', _href, t)
        parts[i] = t
    h2 = "".join(parts)
    h2 = re.sub(r"<script>\(function\(\)\{.*?uat_src.*?</script>", "", h2, flags=re.S)
    h2 = h2.replace("</body>", _SRC_JS + "</body>", 1)
    if h2 != h: open(fp, "w", encoding="utf-8").write(h2)
# ---- Approved voucher codes (tools/data/promos.json): shown only between start and end (UK date), only on pages that list that shop ----
import datetime as _dt, urllib.parse as _up
try:
    _PROMOS = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "promos.json"), encoding="utf-8")).get("promos", [])
except Exception:
    _PROMOS = []
_today = _dt.datetime.now(ZoneInfo("Europe/London")).date().isoformat()
def _promo_box(pr, ref):
    aw = ("https://www.awin1.com/cread.php?awinmid=" + pr["awinmid"] + "&amp;awinaffid=" + str(settings.get("awinPublisherId", ""))
          + "&amp;ued=" + _up.quote(pr["url"], safe="") + "&amp;clickref=nj." + ref)
    e = html.escape
    return ('<div class="promo" data-promo="' + e(pr["id"]) + '" style="border:1px solid var(--accent,#1B4332);border-radius:10px;padding:12px 14px;margin:12px 0;background:#fff">'
            + '<p style="margin:0 0 4px"><strong>' + e(pr["headline"]) + '</strong></p>'
            + '<p style="margin:0 0 4px">' + e(pr["detail"]) + '</p>'
            + '<p style="margin:0 0 8px;font-size:.9em;opacity:.8">' + e(pr["source"]) + '</p>'
            + '<a class="qbtn" href="/go/out/' + e(pr["shop_slug"]) + '/" data-aw="' + aw + '" target="_blank" rel="sponsored nofollow noopener noreferrer">' + e(pr["button"]) + '*</a></div>')
def _apply_promos(fp, ref):
    h = open(fp, encoding="utf-8").read()
    h2 = re.sub(r'<div class="promo" data-promo="[^"]*".*?</a></div>', "", h, flags=re.S)
    ref = re.sub(r"[^a-z0-9_-]", "-", ref.lower())[:40]
    for pr in _PROMOS:
        if not (pr["start"] <= _today <= pr["end"]): continue
        shop_h = html.escape(pr["shop"])
        if ("at " + shop_h + "*") not in h2 and ("at " + pr["shop"] + "*") not in h2: continue
        m = re.search(r'<p class="adline">.*?</p>', h2, flags=re.S)
        if not m: continue
        h2 = h2[:m.end()] + _promo_box(pr, ref + "-promo") + h2[m.end():]
    if h2 != h: open(fp, "w", encoding="utf-8").write(h2)
_promoed = 0
for d in ("", "guides", "deals"):
    dd = os.path.join(ROOT, d) if d else ROOT
    for f in os.listdir(dd):
        if f.endswith(".html"):
            _apply_promos(os.path.join(dd, f), (d[:1] + "-" + f[:-5]) if d else ("home" if f == "index.html" else f[:-5])); _promoed += 1
print("promo check on", _promoed, "pages")

_tracked = 0
for d in ("guides", "deals", "p"):
    dd = os.path.join(ROOT, d)
    if not os.path.isdir(dd): continue
    for f in os.listdir(dd):
        if f.endswith(".html"):
            _track(os.path.join(dd, f), (d[0] + "-" + f[:-5])); _tracked += 1
_track(os.path.join(ROOT, "404.html"), "404")
print("click tracking added to", _tracked, "pages")

# ---- /go/out/<shop>/: what a click without JavaScript reaches. A plain link to the shop's homepage (not an affiliate link) ----
from urllib.parse import urlparse as _up
def _home_of(name):
    r = next((r for r in settings.get("retailers", []) if r.get("name") == name), {}) or {}
    if (r.get("home") or "").startswith("https://"): return r["home"]
    for x in deals + FEED_PICKS:
        if x["retailer"] == name:
            try: return f"https://{_up(x['url']).hostname}/"
            except Exception: pass
    return ""
_GO_CSS = '<style>body{font:18px/1.5 system-ui,sans-serif;max-width:560px;margin:80px auto;padding:0 20px;color:#1C1B19;background:#FAF8F5}h1{font-family:Georgia,serif;font-weight:500}a{color:#1B4332;font-weight:600}</style>'
_homes = []
for _r in settings.get("retailers", []):
    if not (_r.get("approved") and _r.get("template")): continue
    hm = _home_of(_r["name"])
    if not hm: continue
    _homes.append((_r["name"], hm))
    gd = os.path.join(ROOT, "go", "out", _rslug(_r["name"])); os.makedirs(gd, exist_ok=True)
    open(os.path.join(gd, "index.html"), "w", encoding="utf-8").write(
        '<!doctype html><html lang="en-GB"><head><meta charset="utf-8"><meta name="robots" content="noindex,nofollow"><meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>Go to {html.escape(_r["name"])} – Under a Ton</title>{_GO_CSS}</head><body><h1>Go to {html.escape(_r["name"])}</h1>'
        f'<p>Our shop buttons open with JavaScript, which seems to be switched off. You can go straight to {html.escape(_r["name"])} here instead:</p>'
        f'<p><a href="{html.escape(hm)}" rel="noopener">{html.escape(_up(hm).hostname)}</a></p>'
        '<p>Search for the product by name on the shop\'s website. <a href="/">Back to Under a Ton</a></p></body></html>')
os.makedirs(os.path.join(ROOT, "go", "out"), exist_ok=True)
open(os.path.join(ROOT, "go", "out", "index.html"), "w", encoding="utf-8").write(
    '<!doctype html><html lang="en-GB"><head><meta charset="utf-8"><meta name="robots" content="noindex,nofollow"><meta name="viewport" content="width=device-width,initial-scale=1">'
    f'<title>Opening the shop – Under a Ton</title>{_GO_CSS}</head><body><h1>Opening the shop</h1>'
    '<p>Our shop buttons open with JavaScript, which seems to be switched off. You can go straight to the shop\'s own website instead:</p><ul>'
    + "".join(f'<li><a href="{html.escape(hm)}" rel="noopener">{html.escape(n)}</a></li>' for n, hm in sorted(_homes, key=lambda t: t[0].lower()))
    + '</ul><p><a href="/">Back to Under a Ton</a></p></body></html>')

# ---- /go/<shop>/ referral counters (non-affiliate shops) ----
_hosts = _GO_HOSTS
for x in deals:
    try: h = _up(x["url"]).hostname
    except Exception: h = None
    if h: _hosts.setdefault(x["retailer"], set()).add(h)
for rn, hs in _hosts.items():
    gd = os.path.join(ROOT, "go", _rslug(rn)); os.makedirs(gd, exist_ok=True)
    allowed = json.dumps(sorted(hs))
    open(os.path.join(gd, "index.html"), "w", encoding="utf-8").write(
        '<!doctype html><html lang="en-GB"><head><meta charset="utf-8"><meta name="robots" content="noindex, nofollow">'
        '<meta name="viewport" content="width=device-width,initial-scale=1"><title>Taking you to ' + html.escape(rn) + '…</title>'
        "<!-- Cloudflare Web Analytics --><script type='module' src='https://static.cloudflareinsights.com/beacon.min.js' data-cf-beacon='{\"token\": \"db2f8f2a04c149f3b67841dc65327a5b\"}'></script>"
        '<style>body{font:18px system-ui,sans-serif;display:grid;place-items:center;height:90vh;color:#1C1B19;background:#FAF8F5}</style></head><body>'
        '<p>Taking you to ' + html.escape(rn) + '…</p><script>(function(){var ok=' + allowed + ';var u;'
        'try{u=new URL(decodeURIComponent(location.hash.slice(1)))}catch(e){}'
        'if(!u||u.protocol!=="https:"||ok.indexOf(u.hostname)<0){location.replace("/");return}'
        'setTimeout(function(){location.replace(u.href)},450)})();</script></body></html>')
print("go pages:", len(_hosts), "+ no-JS fallbacks:", len(_homes))

# ---- homepage link tiles (guides.py knows which pages are indexable, so it fills these; counts = the pages' own counts) ----
def _hsub(src, name, content):
    a_, b_ = f"<!--SSR:{name}-->", f"<!--/SSR:{name}-->"
    if a_ not in src: return src
    return re.sub(re.escape(a_) + r".*?" + re.escape(b_), lambda m: a_ + content + b_, src, flags=re.S)
def _tile_ok(path): return is_indexable(path) and os.path.exists(os.path.join(ROOT, path)) and COUNT_OF.get(path, 1)
def _has_items(path):
    """A real page with gifts on it (indexed or not): not a redirect stub, and its own item count is above 0."""
    fp = os.path.join(ROOT, path)
    return COUNT_OF.get(path, 0) > 0 and os.path.exists(fp) and 'http-equiv="refresh"' not in open(fp, encoding="utf-8").read()
# "Who are you shopping for?": one tile per recipient, each linking to the best existing page for it; omitted only if that page has 0 items.
# Counts come from COUNT_OF, the same numbers the pages themselves show.
WHO_TILES = [("For her", "guides/gifts-for-her-under-100.html"), ("For him", "guides/gifts-for-him-under-100.html"),
             ("Treat yourself", "guides/beauty-and-fragrance-gifts-under-50.html"), ("For the home", "guides/home-and-kitchen-gifts-under-100.html"),
             ("For kids", "guides/gifts-for-kids-under-100.html")]
_who = [f'<a class="whotile" href="/{pth}"><span><b>{lab}</b><span class="vh">. </span><small>{_ideas(COUNT_OF[pth])}</small></span></a>' for lab, pth in WHO_TILES if _has_items(pth)]
who_html = ('<section class="block wrap" id="who-wrap"><div class="sechead"><h2>Who are you shopping for?</h2></div><div class="who" id="who">' + " ".join(_who) + '</div></section>') if _who else ""
def _until(m, dd): return BUILD_DATE <= datetime.date(2026 if m >= 10 else 2027, m, dd)
OCC_TILES = [("Christmas gifts for her", "guides/christmas-gifts-for-her-under-100.html", "#e8364f", (12, 25)),
             ("Christmas gifts for him", "guides/christmas-gifts-for-him-under-100.html", "#3a52d9", (12, 25)),
             ("Kids’ Christmas gifts", "guides/kids-christmas-gifts-under-50.html", "#b98a00", (12, 25)),
             ("Secret Santa", "guides/secret-santa-gifts-under-20.html", "#0e9f8e", (12, 24)),
             ("Christmas last order dates", "guides/christmas-last-order-dates-2026.html", "#2346f5", (12, 24)),
             ("January sales", "guides/january-sales-2027.html", "#d0346a", (1, 31))]
_occ = []
for label, pth, color, (m_, dd_) in OCC_TILES:
    if not _until(m_, dd_) or not _tile_ok(pth): continue
    small = _ideas(COUNT_OF[pth]) if pth in COUNT_OF else ("Royal Mail and shop cut-offs" if "order-dates" in pth else "What to expect and when")
    _occ.append(f'<a class="occbtn" href="/{pth}"><span class="bar" style="background:{color}"></span><b>{label}</b><span class="vh">. </span><small>{small}</small></a>')
occ_html = ('<section class="block wrap" id="occ-wrap"><div class="sechead"><h2>Shop by occasion</h2></div><div class="occ" id="occ">' + " ".join(_occ) + '</div></section>') if _occ else ""
GUIDE_TILES = [("Jewellery &amp; watches", "guides/jewellery-gifts-for-her.html", "#d0346a"), ("Beauty gift sets", "guides/beauty-gift-sets.html", "#e58fb1"),
               ("LEGO sets", "guides/lego-deals.html", "#ff8a3d"), ("Book gifts under £20", "guides/book-gifts-under-20.html", "#13866f"),
               ("Gifts for her under £50", "guides/gifts-for-her-under-50.html", "#d0346a"), ("Gifts for him under £50", "guides/gifts-for-him-under-50.html", "#3a52d9"),
               ("Tech gifts", "guides/tech-gifts-under-100.html", "#6d4aff"), ("Home &amp; kitchen", "guides/home-and-kitchen-gifts-under-100.html", "#13866f")]
_gt = [f'<a class="occbtn" href="/{pth}"><span class="bar" style="background:{c_}"></span><b>{lab}</b><span class="vh">. </span><small>{_ideas(COUNT_OF[pth])}</small></a>' for lab, pth, c_ in GUIDE_TILES if _tile_ok(pth) and pth in COUNT_OF]
guides_html = ('<section class="block wrap" id="guides-wrap"><div class="sechead"><h2>Gift guides</h2><p><a href="/guides/">See all guides →</a></p></div><div class="occ">' + " ".join(_gt) + '</div></section>') if _gt else ""
_tl = [(pth, TITLE_OF.get(pth, pth).replace(" (UK)", "")) for pth in ("guides/jewellery-gifts-for-her.html", "guides/gifts-for-her-under-50.html", "guides/january-sales-2027.html", "guides/lego-deals.html") if _tile_ok(pth)][:5]
trend_html = ('<div class="trend"><span>Popular guides:</span> ' + " ".join(f'<a href="/{pth}">{html.escape(lab)}</a>' for pth, lab in _tl) + '</div>') if _tl else ""
_rets = sorted([g for g in GUIDES if g.get("group") == "retailer" and is_indexable(g["path"])], key=lambda g: g["retailer"].lower())
retailers_html = ('<nav id="retailers" aria-label="Gifts by shop"><strong>Gifts by shop</strong><ul class="shopgrid">' + "".join(f'<li><a href="/{g["path"]}">{html.escape(g["retailer"])}</a></li>' for g in _rets) + '</ul></nav>') if _rets else ""
_ip = os.path.join(ROOT, "index.html"); _src = open(_ip, encoding="utf-8").read()
for _n, _c in (("WHO", who_html), ("OCC", occ_html), ("GUIDES", guides_html), ("TREND", trend_html), ("RETAILERS", retailers_html)): _src = _hsub(_src, _n, _c)
open(_ip, "w", encoding="utf-8").write(_src)

# ---- llms.txt: guides and shop pages with a one-line summary each (indexable pages only) ----
SUFFIX = " – Under a Ton"
_llms = os.path.join(ROOT, "llms.txt")
def _meta(fp):
    try: h = open(os.path.join(ROOT, fp), encoding="utf-8").read()
    except Exception: return None
    if 'name="robots" content="noindex' in h: return None
    t = re.search(r"<title>(.*?)</title>", h, re.S); dsc = re.search(r'<meta name="description" content="([^"]*)"', h)
    t = html.unescape(t.group(1)).replace(SUFFIX, "").strip() if t else fp
    return t, html.unescape(dsc.group(1)) if dsc else ""
if os.path.exists(_llms):
    _lt = open(_llms, encoding="utf-8").read()
    def _section(title, dirn):
        out = [f"## {title}"]
        for f in sorted(os.listdir(os.path.join(ROOT, dirn))):
            if not f.endswith(".html") or f == "index.html": continue
            m = _meta(f"{dirn}/{f}")
            if m: out.append(f"- [{m[0]}](https://underaton.co.uk/{dirn}/{f}): {m[1]}")
        return "\n".join(out) + "\n"
    _lt = re.sub(r"## Guides\n(?:- .*\n)*", lambda m: _section("Guides", "guides"), _lt)
    _lt = re.sub(r"## Gift ideas by shop\n(?:- .*\n)*", lambda m: _section("Gift ideas by shop", "deals"), _lt)
    open(_llms, "w", encoding="utf-8").write(_lt)

# ---- sitemap.xml: indexable pages only. lastmod = the day the page's content (items or prices) last changed
# (tools/data/content-dates.json for generated pages; a hash of the file for the hand-written pages) ----
def _norm(fp):
    h = open(os.path.join(ROOT, fp), encoding="utf-8").read()
    h = re.sub(r"<time[^>]*>.*?</time>", "", h, flags=re.S)
    return hashlib.sha1(h.encode("utf-8")).hexdigest()
LM = data_load("lastmod.json", {})
_static = ["how-we-check.html", "about.html", "partners.html", "contact.html", "affiliate-disclosure.html", "privacy.html", "terms.html"]
_cands = ["index.html"] + _static + ["guides/index.html"] + [u for u in dict.fromkeys(all_urls) if u not in NOINDEX_PATHS]
sm_rows = []
for fp in _cands:
    if not os.path.exists(os.path.join(ROOT, fp)) or _meta(fp) is None: continue
    if fp in CDATES: lm = CDATES[fp]["d"]
    else:
        hsh = _norm(fp)
        if LM.get(fp, {}).get("h") != hsh: LM[fp] = {"h": hsh, "d": BUILD_DATE.isoformat()}
        lm = LM[fp]["d"]
    loc = "" if fp == "index.html" else ("guides/" if fp == "guides/index.html" else fp)
    sm_rows.append(f"  <url><loc>https://underaton.co.uk/{loc}</loc><lastmod>{lm}</lastmod></url>\n")
data_save("lastmod.json", {k: v for k, v in LM.items() if k in _static})
data_save("content-dates.json", CDATES)
open(os.path.join(ROOT, "sitemap.xml"), "w").write('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + "".join(sm_rows) + "</urlset>\n")
print("sitemap:", len(sm_rows), "urls; indexable guide/shop pages:", len([p_ for p_ in INDEXABLE]), "; merged:", len(CANON))
