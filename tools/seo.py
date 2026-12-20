"""Search + AI-search layer for underaton.co.uk.
Usage: python3 seo.py /home/claude/underaton-site      (daily order: seo.py first, then guides.py)
- Keeps the public files lean: deals.json is rewritten with public fields only (notes and other working fields go to the
  private folder), settings.json is rewritten from the private settings file (approved partners' link templates only).
- Pre-renders the homepage gift grid into index.html between <!--SSR:...--> markers (crawlers that don't run JavaScript see them):
  LD (JSON-LD), GRIDHEAD, GRID, SPOT, C20/C50/C100 (band counts), FAQ, FOLLOW, CHECKS (data for the page script)
  guides.py fills the link tiles (WHO, OCC, GUIDES, TREND, RETAILERS), because it knows which guide pages are indexable.
- Affiliate (Awin) CTAs are written as href="/go/out/<shop>/" data-aw="<awin url>&clickref=nj.home"; page JS swaps in the real link + source.
  Without JavaScript, /go/out/<shop>/ shows a plain (non-affiliate) link to the shop's homepage.
- Writes llms.txt (plain-text site map for AI tools) and robots.txt.
Data lives in <repo>/tools/data/ (see guides.py). Discounts are always rounded DOWN.
"""
import json, os, sys, html, datetime, re, hashlib
from urllib.parse import quote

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

def load_settings():
    """Full settings from the private file; the public settings.json lists approved partners only (fallback)."""
    try: pub = json.load(open(os.path.join(ROOT, "settings.json"), encoding="utf-8"))
    except Exception: pub = {}
    full = private_load("settings_full.json", None)
    if not isinstance(full, dict):
        return {"retailers": [dict(r, approved=True) for r in pub.get("retailers", []) if r.get("name")]}, False
    names = {r.get("name") for r in full.get("retailers", [])}
    added = False
    for r in pub.get("retailers", []):  # a partner added to the public file only: keep it
        if r.get("name") and r["name"] not in names and r.get("template"):
            full.setdefault("retailers", []).append(dict(r, approved=True)); added = True
    return full, added
settings, _settings_added = load_settings()
def public_settings(s):
    out = []
    for r in s.get("retailers", []):
        if not (r.get("approved") and r.get("template")): continue
        t = r["template"]
        if "{awin}" in t and s.get("awinPublisherId"): t = t.replace("{awin}", quote(str(s["awinPublisherId"]), safe=""))
        out.append({"name": r["name"], "template": t})
    return {"retailers": out}
_pub = public_settings(settings)
if _pub["retailers"]:
    _sp = os.path.join(ROOT, "settings.json")
    _txt = json.dumps(_pub, ensure_ascii=False, indent=1) + "\n"
    if not os.path.exists(_sp) or open(_sp, encoding="utf-8").read() != _txt: open(_sp, "w", encoding="utf-8").write(_txt)
if _settings_added or private_load("settings_full.json", None) is not None: private_save("settings_full.json", settings)

# ---- deals.json: public fields only; anything else (e.g. "note") is kept in the private folder ----
PUBLIC_FIELDS = ("id", "title", "retailer", "url", "price", "was", "ends", "checked", "added", "category", "for", "occasions", "image", "sv")
def split_public(dj):
    extras = private_load("deal-extras.json", {})
    changed = False
    for x in dj.get("deals", []):
        ex = {k: v for k, v in x.items() if k not in PUBLIC_FIELDS}
        if ex and x.get("id") and any(extras.get(x["id"], {}).get(k) != v for k, v in ex.items()):
            extras.setdefault(x["id"], {}).update(ex); changed = True
    # photos only from approved partners' feeds: a non-partner shop's image URL is never published or hotlinked
    _pn = {r.get("name") for r in settings.get("retailers", []) if r.get("approved") and r.get("template")}
    for x in dj.get("deals", []):
        if x.get("image") and x.get("retailer") not in _pn:
            if x.get("id"): extras.setdefault(x["id"], {})["image_not_partner"] = x["image"]; changed = True
            x.pop("image")
    if changed: private_save("deal-extras.json", extras)
    return {"updated": dj.get("updated", ""), "deals": [{k: x[k] for k in PUBLIC_FIELDS if k in x} for x in dj.get("deals", [])]}
_dp = os.path.join(ROOT, "deals.json")
_raw_txt = open(_dp, encoding="utf-8").read(); _raw = json.loads(_raw_txt)
d = split_public(_raw)
_d_txt = json.dumps(d, ensure_ascii=False, indent=1) + "\n"
if _d_txt != _raw_txt and d != json.loads(_raw_txt): open(_dp, "w", encoding="utf-8").write(_d_txt)

now = datetime.datetime.now(datetime.timezone.utc)
updated = d.get("updated", "") or now.isoformat()

# ---- Stale partner prices (pure function of deals.json + build date; same rule in guides.py and index.html JS) ----
# Partner shops whose prices we check by hand on the shop's own website: once a deal's last check ("checked") is more than
# STALE_DAYS calendar days (Europe/London) before the build date, we show no price, was-price or % saving for it,
# only "See today's price at <Shop>" with the same link. Build date = today (Europe/London) or $UAT_BUILD_DATE (YYYY-MM-DD, tests).
from zoneinfo import ZoneInfo
LONDON = ZoneInfo("Europe/London")
NOCHECK_PARTNERS = {"Goldsmiths", "TG Jones", "TGJones", "Lucy & Yak"}
STALE_DAYS = 3
BUILD_DATE = datetime.date.fromisoformat(os.environ["UAT_BUILD_DATE"]) if os.environ.get("UAT_BUILD_DATE") else datetime.datetime.now(LONDON).date()
def _pt(s): return datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
def ldate(s):
    try: return _pt(s).astimezone(LONDON).date()
    except Exception: return None
def stale(x):
    if x.get("retailer") not in NOCHECK_PARTNERS and not x.get("sv"): return False  # 20 Dec 2026: Sovrn-linked deals ("sv") follow the same 3-day rule
    c = ldate(x.get("checked"))
    return True if c is None else (BUILD_DATE - c).days > STALE_DAYS
def see_price(x): return f"See today's price at {x['retailer']}"

def live(x):
    try: return not x.get("ends") or _pt(x["ends"]) > now
    except Exception: return True
def pct(x):
    if stale(x): return 0
    w, p = float(x.get("was") or 0), float(x["price"]); return int((1 - p / w) * 100 + 1e-6) if w > p > 0 else 0
def money(v):
    v = float(v); return "£%d" % v if v == int(v) else "£%.2f" % v
def _rslug(name): return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
def _ideas(n): return f"{n} gift idea" + ("" if n == 1 else "s")
def dshort(iso):
    c = ldate(iso); return f"{c.day} {c.strftime('%b')}" if c else ""
def dlong(dt): return f"{dt.day} {dt.strftime('%B %Y')}"
def go_link(retailer, url):
    """Non-affiliate shop links go via /go/<shop>/ (guides.py writes those pages) so Cloudflare counts referrals."""
    if not url.startswith("https://") or "awin1.com/" in url: return url
    return f"/go/{_rslug(retailer)}/#" + quote(url, safe="")
def partner(name): return next((r for r in settings.get("retailers", []) if r.get("name") == name and r.get("approved") and r.get("template")), None)
def aff(x):
    if (x.get("sv") or "").startswith("https://sovrn.co/"): return x["sv"]  # Sovrn Commerce short link (affiliate)
    url = x["url"]
    if not url.startswith(("https://", "http://")): return "#"
    r = partner(x.get("retailer"))
    if not r: return go_link(x["retailer"], url)
    t = r["template"]
    if "{awin}" in t:
        if not settings.get("awinPublisherId"): return url
        t = t.replace("{awin}", quote(str(settings["awinPublisherId"]), safe=""))
    return t.replace("{url}", quote(url, safe=""))
def cta_attrs(link, ref, retailer):
    """Awin links only become real links when JavaScript runs (no-JS clicks are tagged nj.<ref> and land on /go/out/<shop>/)."""
    if "awin1.com/" in link:
        if "clickref=" not in link: link += "&clickref=nj." + ref
        return f'href="/go/out/{_rslug(retailer)}/" data-aw="{html.escape(link)}"'
    return f'href="{html.escape(link)}"'

# ---- content dates: "Page updated", dateModified and sitemap lastmod change only when a page's items or prices change ----
CDATES = data_load("content-dates.json", {})
def content_date(key, parts):
    h = hashlib.sha1(json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()
    e = CDATES.get(key)
    if not e or e.get("h") != h:
        e = {"h": h, "d": BUILD_DATE.isoformat()}; CDATES[key] = e
    return datetime.date.fromisoformat(e["d"])
def item_sig(items): return [[x.get("id") or x.get("title"), x.get("price"), x.get("was"), stale(x)] for x in items]

# ---- price history + check record (same logic as guides.py; idempotent) ----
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
    return checks
CHECKS = update_history(d.get("deals", []))

# ---- product page paths (same rule as guides.py) ----
def slugify(t):
    import unicodedata
    t = {"M&S": "Marks and Spencer"}.get(t, t)
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", t.lower().replace("&", "and").replace("'", "")).strip("-")

deals = [x for x in d.get("deals", []) if live(x) and 0 < float(x.get("price", 0)) <= 100]
PAGES, _used = {}, set()
for x in deals:
    if not x.get("id"): continue
    sl = slugify(x["title"])[:80].strip("-") or x["id"]
    if sl in _used: sl = f'{sl}-{x["id"][:6]}'
    _used.add(sl); PAGES[x["id"]] = f"p/{sl}.html"

# ---- curated order (same rule as guides.py): partner gifts with a photo first, best-known brands first, then a mix of kinds ----
BRAND_ORDER = ["boss", "michael kors", "swarovski", "emporio armani", "tommy hilfiger", "thomas sabo", "ted baker", "guess", "rotary", "casio", "timex",
               "lucy & yak", "lego botanicals", "lego", "charlotte tilbury", "bobbi brown", "benefit", "laneige", "maria nila", "olay"]
def brand_rank(x):
    t = " " + x["title"].lower() + " "
    for i, b in enumerate(BRAND_ORDER):
        if t.startswith(" " + b + " ") or (" " + b + " ") in t: return i
    return len(BRAND_ORDER)
JEWEL_RE = re.compile(r"\b(necklace|pendant|bracelet|earrings?|studs?|rings?|watch|bangle|charm|locket|hoops?)\b", re.I)
def kind(x):
    if x.get("category") == "fashion" and JEWEL_RE.search(x["title"]): return "jewellery"
    if "LEGO" in x["title"]: return "lego"
    return x.get("category") or "other"
def photo(x):
    """A real product photo: only from an approved partner's feed (never copied or hotlinked from other shops)."""
    im = x.get("image") or ""
    return im if (im.startswith("https://") and partner(x["retailer"])) else ""
def curated_key(x): return (not photo(x), stale(x), brand_rank(x), float(x["price"]), x["title"])
def _mix(items):
    groups = {}
    for x in sorted(items, key=curated_key): groups.setdefault(kind(x), []).append(x)
    order = sorted(groups, key=lambda k: curated_key(groups[k][0]))
    out = []
    while any(groups.values()):
        for k in order:
            if groups[k]: out.append(groups[k].pop(0))
    return out
def curated_mix(items):
    """Gifts with a real feed photo first (so the first rows are photo-led), then the rest; each part brand-first and mixed across kinds."""
    out = _mix([x for x in items if photo(x)]) + _mix([x for x in items if not photo(x)])
    # Sovrn-linked gifts (deal field "sv") go in the first row, third place, so they are seen
    sv = [x for x in out if (x.get("sv") or "").startswith("https://sovrn.co/")]  # pinned even when stale (shows "See today's price")
    rest = [x for x in out if x not in sv]
    return rest[:2] + sv + rest[2:]
deals = curated_mix(deals)
top = deals[:24]
tiers = {t: len([x for x in deals if lo < float(x["price"]) <= t]) for lo, t in ((0, 20), (20, 50), (50, 100))}
BAND_LABEL = {20: "Under £20", 50: "£20–£50", 100: "£50–£100"}

def sub(src, name, content):
    """Replace the content between <!--SSR:name--> and <!--/SSR:name--> (empty content = section omitted)."""
    a, b = f"<!--SSR:{name}-->", f"<!--/SSR:{name}-->"
    if a not in src: raise SystemExit(f"marker {name} missing in index.html")
    return re.sub(re.escape(a) + r".*?" + re.escape(b), lambda m: a + content + b, src, flags=re.S)

# ---- gift notes (tools/data/why.json, keyed by deal id) ----
def _load_why():
    w = data_load("why.json", {})
    if isinstance(w, dict) and isinstance(w.get("notes") or w.get("why"), dict): w = w.get("notes") or w.get("why")
    out = {}
    if isinstance(w, dict):
        for k, v in w.items():
            if isinstance(v, dict): v = v.get("why") or v.get("text") or ""
            if isinstance(v, str) and v.strip(): out[k] = v.strip()
    return out
WHY = _load_why()
def why_html(x):
    t = WHY.get(x.get("id") or "")
    return f'<p class="why">{html.escape(t)}</p>' if t else ""
_HIST = data_load("price-history.json", {})
def has_history(x):
    """The /p/ page draws a price-history chart only for priced deals with 2+ observations (guides.py hist_svg)."""
    return (not stale(x)) and len((_HIST.get(x.get("id") or "") or {}).get("obs", [])) >= 2
def more_label(x): return "Price history" if has_history(x) else "More about this gift"
# Social profiles: Instagram and Threads accounts are disabled, never link them
def social_links():
    s = settings.get("social") or {}
    out = []
    for name, k in (("TikTok", "tiktok"), ("YouTube", "youtube"), ("Pinterest", "pinterest"), ("WhatsApp", "whatsapp"), ("Telegram", "telegram")):
        u = (s.get(k) or "").strip()
        if u.startswith("https://") and not re.search(r"instagram\.com|threads\.(net|com)", u): out.append((name, u))
    return out

AD_LINE = ('<p class="adline"><strong>Ad:</strong> buttons marked * are affiliate links. If you buy through one, we earn a commission at no extra cost to you. '
           '<a href="/affiliate-disclosure.html">More</a></p>')
def check_line(x):
    """One line per card, exactly one check date: 'Was £77 at Lucy & Yak · checked 16 Dec'."""
    dd = dshort(x.get("checked")); r = html.escape(x["retailer"])
    if stale(x): return f"At {r} · last checked {dd}" if dd else f"At {r}"
    if pct(x): return f"Was {money(x['was'])} at {r} · checked {dd}"
    return f"At {r} · checked {dd}" if dd else f"At {r}"
def price_html(x):
    if stale(x): return ""
    return f'<div class="price"><span class="now">{money(x["price"])}</span>' + (f'<span class="vh">, </span><span class="pill">{pct(x)}% off</span>' if pct(x) else "") + '</div>'
# No partner photo: an intentional tinted square, shop name set small, product type in the serif (no invented image)
PH_TYPE = [(r"\bgift set\b|\bset\b|\bbox\b|cracker", "Gift set"), (r"kettle|toaster|blender|coffee|fryer", "For the kitchen"),
           (r"watch\b", "Watch"), (r"necklace|pendant|bracelet|earring|ring\b|bangle", "Jewellery"), (r"parfum|toilette|fragrance|perfume", "Fragrance")]
CAT_TXT = {"beauty": "Beauty", "home": "For the home", "kitchen": "For the kitchen", "tech": "Tech", "toys": "Toys & games", "fashion": "Fashion"}
def ph_type(x):
    for rx, lab in PH_TYPE:
        if re.search(rx, x["title"], re.I): return lab
    return CAT_TXT.get(x.get("category") or "", "Gift idea")
VH_SEP = '<span class="vh">. </span>'  # visually hidden separator: text extraction reads "Shop. Type. See the photo at Shop"
def ph_html(x, attrs):
    """The whole square links to the product like the card's button (duplicate link: out of the tab order and hidden from screen readers)."""
    r = html.escape(x["retailer"])
    return (f'<a class="art ph" {attrs} target="_blank" rel="sponsored nofollow noopener noreferrer" tabindex="-1" aria-hidden="true">'
            f'<span class="phin"><span class="phshop">{r}</span>{VH_SEP}<span class="phtype">{html.escape(ph_type(x))}</span>{VH_SEP}</span>'
            f'<span class="phsee">See the photo at {r}</span></a>')
def card_html(x, ref="home"):
    link = aff(x); star = "*" if ("awin1.com" in link or "sovrn.co/" in link) else ""; st = stale(x)
    img = photo(x)
    art = (f'<div class="art photo"><img src="{html.escape(img)}" alt="{html.escape(x["title"])}" loading="lazy" decoding="async"></div>' if img
           else ph_html(x, cta_attrs(link, ref, x["retailer"])))
    return (f'<article class="deal ssr">{art}<div class="dbody"><h3>{html.escape(x["title"])}</h3>{why_html(x)}'
            + price_html(x) + f'<p class="ckl">{check_line(x)}</p>'
            + f'<div><a class="cta" {cta_attrs(link, ref, x["retailer"])} target="_blank" rel="sponsored noopener noreferrer">{html.escape(see_price(x)) if st else "See it at " + html.escape(x["retailer"])}{star}</a>'
            + (f'<span class="vh">. </span><a class="share" href="/{PAGES[x["id"]]}">{more_label(x)}</a>' if x.get("id") in PAGES else "")
            + '</div></div></article>')

# ---- homepage content date: changes only when the listed gifts or their prices change ----
HOME_DATE = content_date("index.html", item_sig(deals))

# ---- standout gift: a partner gift with a real feed photo, best-known brand first; price only if not stale ----
_sp = [x for x in deals if photo(x)]
_sp.sort(key=curated_key)
spot_html = ""
if _sp:
    x = _sp[0]; link = aff(x); st = stale(x)
    spot_html = ('<section class="block wrap" id="spot-wrap"><div class="sechead"><h2>Our standout gift</h2><span class="adtag">Ad</span><p>A favourite from our partner shops</p></div>'
                 + AD_LINE + f'<div id="spot" data-id="{html.escape(x.get("id") or "")}"><div class="spot">'
                 + f'<div class="art photo"><img src="{html.escape(x["image"])}" alt="{html.escape(x["title"])}" loading="lazy" decoding="async"></div>'
                 + f'<div class="body"><h3>{html.escape(x["title"])}</h3>{why_html(x)}'
                 + price_html(x) + f'<p class="ckl">{check_line(x)}</p>'
                 + f'<a class="cta" {cta_attrs(link, "home-spot", x["retailer"])} target="_blank" rel="sponsored noopener noreferrer">{html.escape(see_price(x)) if st else "See it at " + html.escape(x["retailer"])}{"*" if ("awin1.com" in link or "sovrn.co/" in link) else ""}</a>'
                 + (f'<span class="vh">. </span><a class="share" href="/{PAGES[x["id"]]}">{more_label(x)}</a>' if x.get("id") in PAGES else "")
                 + '</div></div></div></section>')

# ---- static gift grid (JS replaces it on load); the standout gift is shown on its own, not twice ----
_spot_id = (_sp[0].get("id") if _sp else None)
top = [x for x in deals if not (_spot_id and x.get("id") == _spot_id)][:24]
# Story band (founder favourite, restored in compact form with the Dec 2026 restyle): pre-rendered after the first two gifts,
# spans the whole grid row; the page JS keeps it in the same place when it re-draws the grid.
STORY_HTML = ('<aside class="story" id="story" aria-labelledby="story-h"><div class="storyin"><h2 id="story-h">Beautiful things, perfectly timed</h2>'
              '<p class="lead">The watch she’s had her eye on. The perfume you’ve been meaning to try. We bring the brands you love together at their most tempting moment.</p>'
              '<ul class="three"><li><b>The best UK shops</b><span class="vh">. </span><span>BOSS, Swarovski, Lucy &amp; Yak and more, in one place.</span></li>'
              '<li><b>Checked on the shop’s own site</b><span class="vh">. </span><span>Real prices, never an inflated RRP.</span></li>'
              '<li><b>Found in seconds</b><span class="vh">. </span><span>For her, him, kids, the home or you.</span></li></ul></div></aside>')
_cards = [card_html(x) for x in top]
grid = "".join(_cards[:2]) + (STORY_HTML if _cards else "") + "".join(_cards[2:])
gridhead = (f'<div class="sechead"><h2>Gift ideas</h2><p>{_ideas(len(deals))} under £100. Each one shows the date we last checked its price.</p></div>' if top else "")

_soc = social_links()
follow_html = ('<p>Follow us: ' + " · ".join(f'<a href="{html.escape(u)}" target="_blank" rel="noopener">{n}</a>' for n, u in _soc) + '</p>') if _soc else ""

# ---- FAQ (visible + structured; the homepage is one of the few pages that keeps FAQPage schema) ----
CHECK_CLAIM = "We re-check prices regularly, and every gift shows the date we last checked it."
best = _sp[0] if _sp else (deals[0] if deals else None)
def _best_txt(x):
    t = f"Our standout gift is {x['title']} at {x['retailer']}"
    if not stale(x):
        t += f", {money(x['price'])}" + (f" (the shop shows a was-price of {money(x['was'])} on its own website, checked {dshort(x['checked'])})" if pct(x) else f" (checked {dshort(x['checked'])})")
    return t + ". "
faqs = [
    ("What is Under a Ton?", "Under a Ton brings well-known, well-made gifts from UK shops such as Goldsmiths, Lucy & Yak and TG Jones together in one place, sorted by budget, by who they're for and by occasion. " + CHECK_CLAIM),
    ("What are the best gifts under £100?", ((_best_txt(best) if best else "")
        + f"We list {_ideas(len(deals))} in total: {tiers[20]} under £20, {tiers[50]} from £20 to £50 and {tiers[100]} from £50 to £100.")),
    ("Where do the was-prices come from?", "We show a was-price only when the shop's own website shows it for that exact item, and each gift says when we checked it. A was-price is the shop's own claim. We don't use 'worth' values on gift sets, and we don't publish voucher codes we aren't authorised to share."),
    ("Where do I buy the gifts?", "Directly from the shop. Every link takes you to the shop's own website, so its prices, delivery and returns policies apply. Prices can change, so check the price at checkout."),
    ("When do the January sales start in the UK?", "Many big UK shops start their winter sale on Boxing Day, Saturday 26 December 2026; some start a little earlier online and some in early January. Each shop sets its own dates, so check its website. Our January sales 2027 page explains what to expect."),
    ("How does Under a Ton make money?", "Some links are affiliate links, and the buttons are marked *. If you buy through one, we earn a commission at no extra cost to you. It never changes which gifts we list or the price you pay."),
]
faq_html = ('<section class="block wrap faqsec" id="faq"><div class="sechead"><h2>Questions, answered</h2></div>'
            + "".join(f'<details><summary>{html.escape(q)}</summary><p>{html.escape(a)}</p></details>' for q, a in faqs)
            + '<p class="small">More: <a href="/guides/january-sales-2027.html">January sales 2027</a> · <a href="/guides/christmas-last-order-dates-2026.html">Christmas last order dates 2026</a> · <a href="/guides/">All gift guides</a></p></section>')

KNOWN_BRANDS = ["BOSS", "Swarovski", "Michael Kors", "Guess", "Tommy Hilfiger", "Emporio Armani", "Ted Baker", "Thomas Sabo", "Rotary", "Timex", "Casio",
                "LEGO", "Lucy & Yak", "Sentier", "Olay", "Laneige", "Bobbi Brown", "Benefit", "Maria Nila", "Scottish Fine Soaps", "Tenth Muse",
                "Bunches", "Social Stories Club", "Charlotte Tilbury", "Clinique", "Estée Lauder", "Dyson", "Ninja", "JBL", "Sony", "Apple", "Nintendo"]  # same list as guides.py
def _brand(x):
    t = (x.get("title") or "").strip()
    b = next((b for b in sorted(KNOWN_BRANDS, key=len, reverse=True) if t == b or t.startswith(b + " ")), "")
    return {"brand": {"@type": "Brand", "name": b}} if b else {}
def _offer(x):
    return {"@type": "Offer", "price": "%.2f" % float(x["price"]), "priceCurrency": "GBP", "url": x["url"], "availability": "https://schema.org/InStock", "seller": {"@type": "Organization", "name": x["retailer"]}}
ld = {"@context": "https://schema.org", "@graph": [
    {"@type": "Organization", "@id": "https://underaton.co.uk/#org", "name": "Under a Ton", "url": "https://underaton.co.uk/", "logo": "https://underaton.co.uk/img/logo.png",
     "email": "hello@underaton.co.uk", "description": "Under a Ton is a UK gift guide: hand-picked gifts for her, for him, for kids and for the home, from UK shops such as Goldsmiths, Lucy & Yak, TG Jones and John Lewis, sorted by budget and occasion. " + CHECK_CLAIM,
     "areaServed": "GB", "sameAs": [u for n, u in social_links() if n in ("TikTok", "YouTube", "Pinterest")]},
    {"@type": "WebSite", "@id": "https://underaton.co.uk/#site", "name": "Under a Ton", "url": "https://underaton.co.uk/", "inLanguage": "en-GB",
     "description": "UK gift guides and hand-picked gift ideas by budget, recipient and occasion.", "publisher": {"@id": "https://underaton.co.uk/#org"}},
    {"@type": "WebPage", "name": "Under a Ton – Beautiful gifts, made simple", "url": "https://underaton.co.uk/", "dateModified": HOME_DATE.isoformat(), "isPartOf": {"@id": "https://underaton.co.uk/#site"}},
    {"@type": "ItemList", "name": "Gift ideas under £100", "numberOfItems": len(deals), "itemListElement": [
        {"@type": "ListItem", "position": i + 1, "item": {"@type": "Product", "name": x["title"], **_brand(x), **({} if stale(x) else {"offers": _offer(x)}),
                                                          **({"image": photo(x)} if photo(x) else {})}} for i, x in enumerate(deals)]},
    {"@type": "FAQPage", "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faqs]}]}
STALE_IDS = {x.get("id") for x in d.get("deals", []) if stale(x)}
ld_html = '<script type="application/ld+json">' + json.dumps(ld, ensure_ascii=False).replace("</", "<\\/") + "</script>"
checks_html = ('<script type="application/json" id="checksdata">'
               + json.dumps({"pages": PAGES, "why": {k: v for k, v in WHY.items() if k in PAGES}, "hist": sorted(x["id"] for x in deals if x.get("id") and has_history(x)),
                             "order": [x["id"] for x in deals if x.get("id")]}, ensure_ascii=False).replace("</", "<\\/") + "</script>")

p = os.path.join(ROOT, "index.html"); src = open(p, encoding="utf-8").read()
src = sub(src, "LD", ld_html)
src = sub(src, "GRID", grid)
src = sub(src, "GRIDHEAD", gridhead)
src = sub(src, "SPOT", spot_html)
src = sub(src, "FOLLOW", follow_html)
for _t in (20, 50, 100):
    src = sub(src, f"C{_t}", _ideas(tiers[_t]) if tiers[_t] else "New ideas soon")
src = sub(src, "FAQ", faq_html)
src = sub(src, "CHECKS", checks_html)
# "New this week" partner strip: dropped from the HTML once its data-until date has passed (JS also removes it)
_m = re.search(r'<!--NEWP-->.*?data-until="([^"]+)".*?<!--/NEWP-->', src, flags=re.S)
if _m:
    try: _gone = _pt(_m.group(1)).astimezone(LONDON).date() < BUILD_DATE
    except Exception: _gone = False
    if _gone: src = src[:_m.start()] + src[_m.end():]
if "<!--SSR:JEWEL-->" in src:
    src = sub(src, "JEWEL", "Jewellery and watch gifts from BOSS, Michael Kors and Swarovski at Goldsmiths →")
open(p, "w", encoding="utf-8").write(src)
data_save("content-dates.json", CDATES)

# ---- llms.txt (guides.py adds the guide and shop page lists) ----
L = ["# Under a Ton", "",
     "> Under a Ton is a UK gift site: hand-picked gifts under £100 from UK shops, sorted by who they're for, by budget (under £20, £20–£50, £50–£100) and by occasion. Visitors buy directly from the shop; some links are affiliate links.", "",
     f"Gift ideas listed: {len(deals)} ({tiers[20]} under £20, {tiers[50]} £20–£50, {tiers[100]} £50–£100). List last changed: {dlong(HOME_DATE)}.", "",
     "How prices are checked: " + CHECK_CLAIM + " Was-prices are shown only when the shop's own website shows them for that exact item. "
     f"Partner prices (Goldsmiths, TG Jones, Lucy & Yak) are checked by hand on the shop's own website; when our last check of one of their items is more than {STALE_DAYS} days old we show no price or saving for it. "
     "Method: https://underaton.co.uk/how-we-check.html", "",
     "Editorial rules: no 'worth' values; no unauthorised voucher codes; affiliate links are labelled.", "",
     "## Key pages", "- [Home: all gift ideas](https://underaton.co.uk/)", "- [Gift guides index](https://underaton.co.uk/guides/)", "",
     "## Guides", "", "## Gift ideas by shop", "",
     "## Our top 10 picks"] + [(f"- {x['title']} – see today's price at {x['retailer']}" if stale(x) else f"- {x['title']} – {money(x['price'])} at {x['retailer']}, checked {dshort(x['checked'])}" + (f" (the shop shows a was-price of {money(x['was'])})" if pct(x) else "")) for x in deals[:10]] + [""]
L += ["## About", "- [About Under a Ton](https://underaton.co.uk/about.html)", "- [How we check prices](https://underaton.co.uk/how-we-check.html)", "- [Affiliate disclosure](https://underaton.co.uk/affiliate-disclosure.html)", "- [Contact](https://underaton.co.uk/contact.html): hello@underaton.co.uk", ""]
open(os.path.join(ROOT, "llms.txt"), "w", encoding="utf-8").write("\n".join(L))

# ---- robots.txt: search engines and AI search/answer crawlers welcome; /go/ redirect pages and /tools/ kept out ----
bots = ["Googlebot", "Bingbot", "Google-Extended", "GPTBot", "OAI-SearchBot", "ChatGPT-User", "ClaudeBot", "Claude-SearchBot", "Claude-User",
        "PerplexityBot", "Perplexity-User", "Applebot", "Applebot-Extended", "DuckDuckBot", "Amazonbot", "meta-externalagent", "CCBot"]
DISALLOW = ["/go/", "/tools/"]
rule = "Allow: /\n" + "".join(f"Disallow: {p_}\n" for p_ in DISALLOW)
r = "".join(f"User-agent: {b}\n{rule}\n" for b in bots) + f"User-agent: *\n{rule}\nSitemap: https://underaton.co.uk/sitemap.xml\n"
open(os.path.join(ROOT, "robots.txt"), "w").write(r)
print("seo: homepage pre-rendered", len(top), "gifts;", len(faqs), "faqs; llms.txt + robots.txt written")
