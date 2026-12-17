"""Search + AI-search layer for underaton.co.uk.
Usage: python3 seo.py /home/claude/underaton-site      (daily order: seo.py first, then guides.py)
- Pre-renders today's top gifts into index.html between <!--SSR:...--> markers (crawlers that don't run JavaScript see them):
  LD (Organization/WebSite/WebPage/ItemList/FAQPage JSON-LD), GRID (deal cards), FAQ (visible FAQ), UPDATED, CHECKS (Real deal check data)
- Affiliate (Awin) CTAs are written as href="/go/out/" data-aw="<awin url>&clickref=nj.home"; page JS swaps in the real link + source
- Writes llms.txt (plain-text site map for AI tools) and robots.txt (search + AI crawlers allowed, /go/ and /tools/ disallowed)
Data (price history, checks, pages map) lives in <repo>/tools/data/ (see guides.py). Discounts are always rounded DOWN.
"""
import json, os, sys, html, datetime, re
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

d = json.load(open(os.path.join(ROOT, "deals.json")))
settings = json.load(open(os.path.join(ROOT, "settings.json")))
now = datetime.datetime.now(datetime.timezone.utc)
updated = d.get("updated", "") or now.isoformat()
try: upd_txt = datetime.datetime.fromisoformat(updated.replace("Z", "+00:00")).strftime("%-d %B %Y")
except Exception: upd_txt = now.strftime("%-d %B %Y")

# ---- Stale partner prices (pure function of deals.json + build date; same rule in guides.py and index.html JS) ----
# Partner shops whose sites block our automatic checks: once a deal's last live check ("checked") is more than
# STALE_DAYS calendar days (Europe/London) before the build date, we show no price, was-price or % saving for it,
# only "See today's price at <Shop>" with the same link. Build date = today (Europe/London) or $UAT_BUILD_DATE (YYYY-MM-DD, tests).
from zoneinfo import ZoneInfo
LONDON = ZoneInfo("Europe/London")
NOCHECK_PARTNERS = {"Goldsmiths", "TG Jones", "TGJones", "Lucy & Yak"}
STALE_DAYS = 3
BUILD_DATE = datetime.date.fromisoformat(os.environ["UAT_BUILD_DATE"]) if os.environ.get("UAT_BUILD_DATE") else datetime.datetime.now(LONDON).date()
def stale(x):
    if x.get("retailer") not in NOCHECK_PARTNERS: return False
    try: c = datetime.datetime.fromisoformat(str(x["checked"]).replace("Z", "+00:00")).astimezone(LONDON).date()
    except Exception: return True
    return (BUILD_DATE - c).days > STALE_DAYS
def see_price(x): return f"See today's price at {x['retailer']}"

def live(x):
    try: return not x.get("ends") or datetime.datetime.fromisoformat(x["ends"].replace("Z", "+00:00")) > now
    except Exception: return True
def pct(x):
    if stale(x): return 0
    w, p = float(x.get("was") or 0), float(x["price"]); return int((1 - p / w) * 100 + 1e-6) if w > p > 0 else 0
def money(v):
    v = float(v); return "£%d" % v if v == int(v) else "£%.2f" % v
def _rslug(name): return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
def go_link(retailer, url):
    """Non-affiliate retailer links go via /go/<retailer>/ (guides.py writes those pages) so Cloudflare counts referrals."""
    if not url.startswith("https://") or "awin1.com/" in url: return url
    return f"/go/{_rslug(retailer)}/#" + quote(url, safe="")
def aff(x):
    url = x["url"]
    if not url.startswith(("https://", "http://")): return "#"
    r = next((r for r in settings.get("retailers", []) if r.get("name") == x.get("retailer")), None)
    if not r or not r.get("approved") or not r.get("template"): return go_link(x["retailer"], url)
    t = r["template"]
    if "{awin}" in t:
        if not settings.get("awinPublisherId"): return url
        t = t.replace("{awin}", quote(str(settings["awinPublisherId"]), safe=""))
    return t.replace("{url}", quote(url, safe=""))
def cta_attrs(link, ref):
    """Awin links only become real links when JavaScript runs (no-JS clicks are tagged nj.<ref>)."""
    if "awin1.com/" in link:
        if "clickref=" not in link: link += "&clickref=nj." + ref
        return f'href="/go/out/" data-aw="{html.escape(link)}"'
    return f'href="{html.escape(link)}"'

# ---- price history + Real deal check (same logic as guides.py; idempotent) ----
def _pt(s): return datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
def check_text(obs):
    d0 = _pt(obs[0][0]).strftime("%-d %b")
    if len(obs) == 1: return f"First spotted {d0}. We'll re-check it every day."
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
deals.sort(key=pct, reverse=True)
top = deals[:24]
tiers = {t: len([x for x in deals if lo < float(x["price"]) <= t]) for lo, t in ((0, 20), (20, 50), (50, 100))}

def sub(src, name, content):
    """Replace the content between <!--SSR:name--> and <!--/SSR:name--> (empty content = section omitted)."""
    a, b = f"<!--SSR:{name}-->", f"<!--/SSR:{name}-->"
    if a not in src: raise SystemExit(f"marker {name} missing in index.html")
    return re.sub(re.escape(a) + r".*?" + re.escape(b), lambda m: a + content + b, src, flags=re.S)
def short_date(iso):
    try: return _pt(iso).strftime("%-d %b")
    except Exception: return ""

# ---- gift notes (tools/data/why.json, keyed by deal id; written by the content agent) ----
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
def why_html(x):
    t = WHY.get(x.get("id") or "")
    return f'<p class="why">{html.escape(t)}</p>' if t else ""
_HIST = data_load("price-history.json", {})
def has_history(x):
    """The /p/ page draws a price-history chart only for priced deals with 2+ observations (guides.py hist_svg)."""
    return (not stale(x)) and len((_HIST.get(x.get("id") or "") or {}).get("obs", [])) >= 2
def more_label(x): return "Price history" if has_history(x) else "More about this gift"
# Social profiles: Instagram and Threads accounts were disabled on 23 Nov 2026, never link them
def social_links():
    s = settings.get("social") or {}
    out = []
    for name, k in (("TikTok", "tiktok"), ("YouTube", "youtube"), ("Pinterest", "pinterest"), ("WhatsApp", "whatsapp"), ("Telegram", "telegram")):
        u = (s.get(k) or "").strip()
        if u.startswith("https://") and not re.search(r"instagram\.com|threads\.(net|com)", u): out.append((name, u))
    return out

def chk_badge(x):
    """Compact badge; the full check history is on the /p/ page. None when the stale-partner rule hides the price."""
    return f'<a class="badge-chk" href="/how-we-check.html">✓ Price checked {short_date(x.get("checked"))}</a>' if (not stale(x) and x.get("checked")) else ""
def card_html(x, ref="home"):
    off = pct(x); link = aff(x); star = "*" if "awin1.com" in link else ""; st = stale(x)
    img = x.get("image") or ""
    art = (f'<div class="art photo" style="background:#fff"><img src="{html.escape(img)}" alt="{html.escape(x["title"])}" loading="lazy" decoding="async"></div>' if img.startswith("https://") else "")
    wasl = (f'<span class="wasl">{html.escape(x["retailer"])}’s own was-price</span>' if off else "")
    return (f'<article class="deal ssr">{art}<div class="dbody"><h3>{html.escape(x["title"])}</h3>{why_html(x)}<p class="small">{html.escape(x["retailer"])}</p>'
            + ("" if st else
               f'<div class="price"><span class="now">{money(x["price"])}</span>'
               + (f'<span class="was">{money(x["was"])}</span><span class="save">{off}% off</span>{wasl}' if off else "")
               + '</div>' + chk_badge(x))
            + f'<div><a class="cta" {cta_attrs(link, ref)} target="_blank" rel="sponsored noopener noreferrer">{html.escape(see_price(x)) if st else "See it at " + html.escape(x["retailer"])}{star}</a>'
            + (f'<a class="share" href="/{PAGES[x["id"]]}">{more_label(x)}</a>' if x.get("id") in PAGES else "")
            + '</div></div></article>')

# ---- static gift grid (JS replaces it on load) ----
grid = "".join(card_html(x) for x in top)
gridhead = (f'<div class="sechead"><h2>Today’s gift ideas</h2><p>{len(deals)} gifts under £100 · updated {html.escape(upd_txt)}</p></div>' if top else "")

# ---- today's standout gift: biggest checked saving; omitted entirely when nothing shows a saving ----
_sp = [x for x in deals if pct(x) > 0]
spot_html = ""
if _sp:
    x = _sp[0]; link = aff(x); img = x.get("image") or ""
    spot_html = ('<section class="block wrap" id="spot-wrap"><div class="sechead"><h2>Today’s standout gift</h2><p>Our favourite find this morning</p></div><div id="spot"><div class="spot">'
                 + (f'<div class="art photo" style="background:#fff;aspect-ratio:auto;height:100%"><img src="{html.escape(img)}" alt="{html.escape(x["title"])}" loading="lazy" decoding="async"></div>' if img.startswith("https://") else '<div class="art" style="background:var(--tint)"></div>')
                 + f'<div class="body"><span class="eyebrow">{pct(x)}% off today</span><h3>{html.escape(x["title"])}</h3>{why_html(x)}'
                 + f'<div class="price"><span class="now">{money(x["price"])}</span><span class="was">{money(x["was"])}</span><span class="save">Save {money(float(x["was"]) - float(x["price"]))}</span>'
                 + f'<span class="wasl">{html.escape(x["retailer"])}’s own was-price</span></div>' + chk_badge(x)
                 + f'<a class="cta" {cta_attrs(link, "home-spot")} target="_blank" rel="sponsored noopener noreferrer">See it at {html.escape(x["retailer"])}{"*" if "awin1.com" in link else ""}</a>'
                 + (f'<a class="share" href="/{PAGES[x["id"]]}">{more_label(x)}</a>' if x.get("id") in PAGES else "")
                 + '</div></div></div></section>')

# ---- who-it's-for and occasion tiles: real links to real, non-empty pages only ----
def _exists(path): return os.path.exists(os.path.join(ROOT, path))
def _has(x, k, v): return v in (x.get(k) or [])
def _red(x): return float(x.get("was") or 0) > float(x["price"])
IC = {"her": '<circle cx="32" cy="20" r="11" fill="currentColor"/><path d="M12 56c0-12 9-20 20-20s20 8 20 20z" fill="currentColor"/><path d="M19 20c0-9 6-15 13-15s13 6 13 15c0 6-2 11-2 11H21s-2-5-2-11z" fill="currentColor" opacity=".55"/>',
      "him": '<circle cx="32" cy="21" r="11" fill="currentColor"/><path d="M12 56c0-12 9-20 20-20s20 8 20 20z" fill="currentColor"/><path d="M28 36h8l-1 8h-6z" fill="#fff" opacity=".55"/>',
      "treat": '<rect x="26" y="8" width="12" height="8" rx="2" fill="currentColor"/><rect x="29" y="15" width="6" height="6" fill="currentColor" opacity=".7"/><rect x="15" y="21" width="34" height="35" rx="9" fill="currentColor"/><circle cx="32" cy="38" r="7" fill="#fff" opacity=".45"/>',
      "kids": '<circle cx="32" cy="24" r="12" fill="currentColor"/><circle cx="21" cy="14" r="5" fill="currentColor" opacity=".6"/><circle cx="43" cy="14" r="5" fill="currentColor" opacity=".6"/><path d="M16 56c0-10 7-17 16-17s16 7 16 17z" fill="currentColor"/>',
      "home": '<path d="M32 8L6 30h8v24h36V30h8z" fill="currentColor"/><rect x="27" y="38" width="10" height="16" fill="#fff" opacity=".55"/>'}
WHO_TILES = [("her", "For her", "guides/gifts-for-her-under-100.html", "#ffe4ec", "#d0346a", lambda x: _has(x, "for", "her")),
             ("him", "For him", "guides/gifts-for-him-under-100.html", "#e6ecff", "#3a52d9", lambda x: _has(x, "for", "him")),
             ("treat", "Treat yourself", "guides/beauty-gift-sets.html", "#fdeaf3", "#c2185b", lambda x: x.get("category") == "beauty" and _red(x)),
             ("kids", "For kids", "guides/gifts-for-kids-under-100.html", "#fff6cc", "#b98a00", lambda x: _has(x, "for", "kids")),
             ("home", "For the home", "guides/home-and-kitchen-gifts-under-100.html", "#e3f5ef", "#13866f", lambda x: x.get("category") in ("home", "kitchen"))]
def _ideas(n): return f"{n} gift idea" + ("" if n == 1 else "s")
_who = []
for k, label, path, bg, fg, f in WHO_TILES:
    n = len([x for x in deals if f(x)])
    if n and _exists(path):
        _who.append(f'<a class="whotile" href="/{path}"><span class="ic" style="background:{bg}"><svg class="icon" width="40" height="40" viewBox="0 0 64 64" aria-hidden="true" style="color:{fg}">{IC[k]}</svg></span><span><b>{label}</b><small>{_ideas(n)}</small></span></a>')
who_html = ('<section class="block wrap" id="who-wrap"><div class="sechead"><h2>Who are you shopping for?</h2></div><div class="who" id="who">' + "".join(_who) + '</div></section>') if _who else ""

def _until(m, d): return BUILD_DATE <= datetime.date(2026 if m >= 10 else 2027, m, d)  # this season: Oct–Dec 2026, Jan–Sep 2027
OCC_TILES = [("Christmas gifts for her", "guides/christmas-gifts-for-her-under-100.html", "#e8364f", lambda x: _has(x, "for", "her"), (12, 25)),
             ("Christmas gifts for him", "guides/christmas-gifts-for-him-under-100.html", "#3a52d9", lambda x: _has(x, "for", "him"), (12, 25)),
             ("Kids’ Christmas gifts", "guides/kids-christmas-gifts-under-50.html", "#b98a00", lambda x: _has(x, "for", "kids") and float(x["price"]) <= 50, (12, 25)),
             ("Secret Santa", "guides/secret-santa-gifts-under-20.html", "#0e9f8e", lambda x: float(x["price"]) <= 20, (12, 24)),
             ("Christmas last order dates", "guides/christmas-last-order-dates-2026.html", "#2346f5", None, (12, 24)),
             ("January sales", "guides/january-sales-2027.html", "#d0346a", lambda x: _red(x), (1, 31))]
_occ = []
for label, path, color, f, (m, dd) in OCC_TILES:
    if not _until(m, dd) or not _exists(path): continue
    n = len([x for x in deals if f(x)]) if f else None
    if f and not n: continue
    _occ.append(f'<a class="occbtn" href="/{path}"><span class="bar" style="background:{color}"></span><b>{label}</b><small>{_ideas(n) if n else "Royal Mail and shop cut-offs"}</small></a>')
occ_html = ('<section class="block wrap" id="occ-wrap"><div class="sechead"><h2>Shop by occasion</h2></div><div class="occ" id="occ">' + "".join(_occ) + '</div></section>') if _occ else ""

# ---- gift guides row: only guides that have something on them today ----
try: _books = len(data_load("books.json", {}).get("books", []))
except Exception: _books = 0
GUIDE_TILES = [("Jewellery &amp; watches", "guides/jewellery-gifts-for-her.html", "#d0346a", lambda x: x.get("category") == "fashion" and _has(x, "for", "her") and _red(x) and re.search(r"necklace|pendant|bracelet|earring|stud|ring|watch|bangle|charm|locket", x["title"], re.I)),
               ("Beauty &amp; fragrance", "guides/beauty-and-fragrance-gifts-under-100.html", "#e58fb1", lambda x: x.get("category") == "beauty"),
               ("LEGO sets", "guides/lego-deals.html", "#ff8a3d", lambda x: "LEGO" in x["title"] and _red(x)),
               ("Book gifts under £20", "guides/book-gifts-under-20.html", "#13866f", "books"),
               ("Gifts for her under £50", "guides/gifts-for-her-under-50.html", "#d0346a", lambda x: _has(x, "for", "her") and float(x["price"]) <= 50),
               ("Gifts for him under £50", "guides/gifts-for-him-under-50.html", "#3a52d9", lambda x: _has(x, "for", "him") and float(x["price"]) <= 50),
               ("Tech gifts", "guides/tech-gifts-under-100.html", "#6d4aff", lambda x: x.get("category") == "tech"),
               ("Home &amp; kitchen", "guides/home-and-kitchen-gifts-under-100.html", "#13866f", lambda x: x.get("category") in ("home", "kitchen"))]
_gt = []
for label, path, color, f in GUIDE_TILES:
    n = _books if f == "books" else len([x for x in deals if f(x)])
    if n and _exists(path):
        _gt.append(f'<a class="occbtn" href="/{path}"><span class="bar" style="background:{color}"></span><b>{label}</b><small>{_ideas(n)}</small></a>')
guides_html = ('<section class="block wrap" id="guides-wrap"><div class="sechead"><h2>Gift guides</h2><p><a href="/guides/">See all guides →</a></p></div><div class="occ">' + "".join(_gt) + '</div></section>') if _gt else ""

# ---- trending row (hero): only price-watch pages whose prices are fresh (guides.py rebuilds those daily) ----
try: _trend = json.load(open(os.path.join(ROOT, "trending.json"))).get("items", [])
except Exception: _trend = []
def _fresh(o):
    try: return (now - _pt(o.get("checked"))).total_seconds() < 72 * 3600 and o.get("price")
    except Exception: return False
_tg = {it.get("group") for it in _trend if any(_fresh(o) for o in it.get("offers", []))}
_lyk = [x for x in deals if x["retailer"] == "Lucy & Yak"]
_tl = [("guides/jewellery-gifts-for-her.html", "Jewellery and watch gifts", [x for x in deals if GUIDE_TILES[0][3](x)]),
       ("guides/gifts-for-her-under-50.html", "Gifts for her under £50", [x for x in deals if _has(x, "for", "her") and float(x["price"]) <= 50]),
       ("guides/january-sales-2027.html", "January sales 2027", [x for x in deals if _red(x)]),
       ("deals/lucy-and-yak-deals-under-100.html", "Lucy &amp; Yak sale", _lyk)]
_tl += [("guides/most-wanted-toys-2026.html", "Most-wanted toys", [1])] if "toys" in _tg else []
_tl = [(pth, lab) for pth, lab, its in _tl if its and _exists(pth)][:5]
trend_html = ('<div class="trend"><span>Popular right now:</span>' + "".join(f'<a href="/{pth}">{lab}</a>' for pth, lab in _tl) + '</div>') if _tl else ""

# ---- footer: retailer pages that have something on them; social links ----
_rets = sorted({x["retailer"] for x in deals} | {r["name"] for r in settings.get("retailers", []) if r.get("approved") and not r.get("no_deals_page") and any(y["retailer"] == r["name"] for y in deals)}, key=str.lower)
_rets = [r for r in _rets if _exists(f"deals/{slugify(r)}-deals-under-100.html")]
retailers_html = ('<nav id="retailers" aria-label="Gifts by shop"><strong>Gifts by shop</strong><ul class="shopgrid">' + "".join(f'<li><a href="/deals/{slugify(r)}-deals-under-100.html">{html.escape(r)}</a></li>' for r in _rets) + '</ul></nav>') if _rets else ""
_soc = social_links()
follow_html = ('<p>Follow us: ' + " · ".join(f'<a href="{html.escape(u)}" target="_blank" rel="noopener">{n}</a>' for n, u in _soc) + '</p>') if _soc else ""

# ---- FAQ (visible + structured) ----
best = deals[0] if deals else None
faqs = [
    ("What is Under a Ton?", "Under a Ton brings the UK's most-wanted gifts together in one place. Every morning we search big UK shops such as Goldsmiths, John Lewis, Argos and TG Jones for beautiful, desirable gifts at their most tempting moment, then sort them by budget, by who they're for and by occasion, so you can find the right gift in a few clicks. Every price is checked on the shop's own website."),
    ("What are the best gifts under £100 today?", (f"On {upd_txt}, the biggest reduction is {best['title']} at {best['retailer']} for {money(best['price'])} (was {money(best['was'])}, {pct(best)}% off). We're listing {len(deals)} deals in total: {tiers[20]} under £20, {tiers[50]} from £20 to £50 and {tiers[100]} from £50 to £100.") if best and pct(best) else "New gifts are checked and added every morning."),
    ("Are the discounts genuine?", "We only list an item when the retailer's own website shows a higher price it actually charged before. We don't use 'worth' values on gift sets, and we don't publish voucher codes we aren't authorised to share. Every deal also shows our Real deal check: how many times we've checked the price since we first spotted it, and whether it has changed."),
    ("Where do I buy the gifts?", "Directly from the shop. Every link takes you to the shop's own website, so their prices, delivery and returns policies apply."),
    ("When do the January sales start in the UK?", "Many big UK shops start their winter sale on Boxing Day, Saturday 26 December 2026; some start a little earlier online and some in early January. Each shop sets its own dates, so check its website. Our January sales 2027 guide lists the genuine reductions we have checked."),
    ("How does Under a Ton make money?", "Some links are affiliate links. If you buy, the retailer may pay us a small commission at no extra cost to you. It never changes which deals we list or the price you pay."),
]
faq_html = ('<section class="block wrap faqsec" id="faq"><div class="sechead"><h2>Questions, answered</h2><p>Last checked ' + html.escape(upd_txt) + '</p></div>'
            + "".join(f'<details><summary>{html.escape(q)}</summary><p>{html.escape(a)}</p></details>' for q, a in faqs)
            + '<p class="small">More: <a href="/guides/january-sales-2027.html">January sales 2027</a> · <a href="/guides/christmas-last-order-dates-2026.html">Christmas last order dates 2026</a> · <a href="/guides/">All gift guides</a></p></section>')

ld = {"@context": "https://schema.org", "@graph": [
    {"@type": "Organization", "@id": "https://underaton.co.uk/#org", "name": "Under a Ton", "url": "https://underaton.co.uk/", "logo": "https://underaton.co.uk/img/logo.png",
     "email": "hello@underaton.co.uk", "description": "Hand-picked gifts from the UK's best shops, brought together in one place, with prices checked every morning.",
     "areaServed": "GB", "sameAs": [u for n, u in social_links() if n in ("TikTok", "YouTube", "Pinterest")]},
    {"@type": "WebSite", "@id": "https://underaton.co.uk/#site", "name": "Under a Ton", "url": "https://underaton.co.uk/", "inLanguage": "en-GB",
     "description": "Beautiful gifts from the UK's best shops, made simple.", "publisher": {"@id": "https://underaton.co.uk/#org"}},
    {"@type": "WebPage", "name": "Under a Ton – Beautiful gifts, made simple", "url": "https://underaton.co.uk/", "dateModified": updated, "isPartOf": {"@id": "https://underaton.co.uk/#site"}},
    {"@type": "ItemList", "name": "Today's best gifts under £100", "numberOfItems": len(top), "itemListElement": [
        {"@type": "ListItem", "position": i + 1, "item": {"@type": "Product", "name": x["title"], **({} if stale(x) else {"offers": {"@type": "Offer", "price": "%.2f" % float(x["price"]), "priceCurrency": "GBP",
         "url": x["url"], "availability": "https://schema.org/InStock", "seller": {"@type": "Organization", "name": x["retailer"]}}})}} for i, x in enumerate(top)]},
    {"@type": "FAQPage", "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faqs]}]}
STALE_IDS = {x.get("id") for x in d.get("deals", []) if stale(x)}
ld_html = '<script type="application/ld+json">' + json.dumps(ld, ensure_ascii=False).replace("</", "<\\/") + "</script>"
checks_html = ('<script type="application/json" id="checksdata">'
               + json.dumps({"checks": {k: v for k, v in CHECKS.items() if k not in STALE_IDS}, "pages": PAGES, "why": {k: v for k, v in WHY.items() if k in PAGES}, "hist": sorted(x["id"] for x in deals if x.get("id") and has_history(x))}, ensure_ascii=False).replace("</", "<\\/") + "</script>")

p = os.path.join(ROOT, "index.html"); src = open(p, encoding="utf-8").read()
src = sub(src, "LD", ld_html)
src = sub(src, "GRID", grid)
src = sub(src, "GRIDHEAD", gridhead)
src = sub(src, "SPOT", spot_html)
src = sub(src, "WHO", who_html)
src = sub(src, "OCC", occ_html)
src = sub(src, "GUIDES", guides_html)
src = sub(src, "TREND", trend_html)
src = sub(src, "RETAILERS", retailers_html)
src = sub(src, "FOLLOW", follow_html)
for _t in (20, 50, 100):
    src = sub(src, f"C{_t}", _ideas(tiers[_t]) if tiers[_t] else "New ideas every morning")
src = sub(src, "FAQ", faq_html)
src = sub(src, "CHECKS", checks_html)
# "New this week" partner strip: dropped from the HTML once its data-until date has passed (JS also removes it)
_m = re.search(r'<!--NEWP-->.*?data-until="([^"]+)".*?<!--/NEWP-->', src, flags=re.S)
if _m:
    try: _gone = _pt(_m.group(1)).astimezone(LONDON).date() < BUILD_DATE
    except Exception: _gone = False
    if _gone: src = src[:_m.start()] + src[_m.end():]
if "<!--SSR:JEWEL-->" in src:
    _gs = [pct(x) for x in deals if x["retailer"] == "Goldsmiths" and pct(x) > 0]
    src = sub(src, "JEWEL", "New: BOSS, Michael Kors &amp; Swarovski gifts" + (f", up to {max(_gs)}% off" if _gs else "") + " at Goldsmiths →")
open(p, "w", encoding="utf-8").write(src)

# ---- llms.txt ----
def pages(dirn):
    out = []
    for f in sorted(os.listdir(os.path.join(ROOT, dirn))):
        if not f.endswith(".html") or f == "index.html": continue
        t = re.search(r"<title>(.*?) – Under a Ton</title>", open(os.path.join(ROOT, dirn, f), encoding="utf-8").read())
        out.append((t.group(1) if t else f, f"https://underaton.co.uk/{dirn}/{f}"))
    return out
L = ["# Under a Ton", "",
     "> Under a Ton is a UK gift site: hand-picked gifts under £100 from the UK's best shops, sorted by who they're for, by budget (£20, £50, £100) and by occasion. Every price shown is checked on the shop's own website. Visitors buy directly from the shop; some links are affiliate links.", "",
     f"Last updated: {upd_txt}. Live deals: {len(deals)} ({tiers[20]} under £20, {tiers[50]} £20–£50, {tiers[100]} £50–£100).", "",
     "Real deal check: every listed deal is re-checked on the retailer's site at least daily; each deal shows how many times it has been checked since first spotted and whether its price changed. Method: https://underaton.co.uk/how-we-check.html", "",
     "Editorial rules: a deal is listed only when the retailer itself shows a higher price it actually charged before; no 'worth' values; no unauthorised voucher codes; all posts and pages disclose affiliate links.", "",
     "## Key pages", "- [Home: all of today's gift ideas](https://underaton.co.uk/)", "- [Gift guides index](https://underaton.co.uk/guides/)",
     "- [Today's deals as JSON](https://underaton.co.uk/deals.json): title, retailer, price, was price, url, date checked", "",
     f"Price freshness: Goldsmiths, TG Jones and Lucy & Yak block automatic checks, so when one of their items was last checked more than {STALE_DAYS} days ago we show no price or saving for it (its price and was price in deals.json are then out of date); see today's price on the shop's own website.", ""]
L += ["## Guides"] + [f"- [{t}]({u})" for t, u in pages("guides")] + [""]
L += ["## Product price comparisons"] + [f"- [{x['title']} price comparison](https://underaton.co.uk/{PAGES[x['id']]})" for x in deals if x.get("id") in PAGES] + [""]
L += ["## Deals by retailer"] + [f"- [{t}]({u})" for t, u in pages("deals")] + [""]
L += ["## Today's top 10 deals"] + [(f"- {x['title']} – see today's price at {x['retailer']}" if stale(x) else f"- {x['title']} – {money(x['price'])} at {x['retailer']}" + (f" (was {money(x['was'])}, {pct(x)}% off)" if pct(x) else "")) for x in deals[:10]] + [""]
L += ["## About", "- [About Under a Ton](https://underaton.co.uk/about.html)", "- [Affiliate disclosure](https://underaton.co.uk/affiliate-disclosure.html)", "- [Contact](https://underaton.co.uk/contact.html): hello@underaton.co.uk", ""]
open(os.path.join(ROOT, "llms.txt"), "w", encoding="utf-8").write("\n".join(L))

# ---- robots.txt: search engines and AI search/answer crawlers welcome; /go/ redirect pages and /tools/ kept out ----
bots = ["Googlebot", "Bingbot", "Google-Extended", "GPTBot", "OAI-SearchBot", "ChatGPT-User", "ClaudeBot", "Claude-SearchBot", "Claude-User",
        "PerplexityBot", "Perplexity-User", "Applebot", "Applebot-Extended", "DuckDuckBot", "Amazonbot", "meta-externalagent", "CCBot"]
DISALLOW = ["/go/", "/tools/"]
rule = "Allow: /\n" + "".join(f"Disallow: {p_}\n" for p_ in DISALLOW)
r = "".join(f"User-agent: {b}\n{rule}\n" for b in bots) + f"User-agent: *\n{rule}\nSitemap: https://underaton.co.uk/sitemap.xml\n"
open(os.path.join(ROOT, "robots.txt"), "w").write(r)

# ---- sitemap: make sure the key editorial pages are in (guides.py rewrites the full sitemap) ----
sm = os.path.join(ROOT, "sitemap.xml")
if os.path.exists(sm):
    s = open(sm).read()
    for path in ("guides/black-friday-2026-uk.html", "guides/christmas-last-order-dates-2026.html", "guides/january-sales-2027.html"):
        if path not in s and os.path.exists(os.path.join(ROOT, path)):
            s = s.replace("</urlset>", f"  <url><loc>https://underaton.co.uk/{path}</loc><lastmod>{now:%Y-%m-%d}</lastmod></url>\n</urlset>")
    open(sm, "w").write(s)
print("seo: homepage pre-rendered", len(top), "gifts;", len(faqs), "faqs; llms.txt + robots.txt written")
