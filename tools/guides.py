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
d = json.load(open(os.path.join(ROOT, "deals.json")))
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
try:
    upd_txt = datetime.datetime.fromisoformat(updated.replace("Z", "+00:00")).strftime("%-d %B %Y")
except Exception:
    upd_txt = now.strftime("%-d %B %Y")

settings = json.load(open(os.path.join(ROOT, "settings.json")))
from urllib.parse import quote
def _rslug(name): return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
_GO_HOSTS = {}
def go_link(retailer, url):
    """Non-affiliate retailer links go via /go/<retailer>/ so Cloudflare counts referrals we send (evidence for brands)."""
    if not url.startswith("https://") or "awin1.com/" in url: return url
    from urllib.parse import urlparse
    h = urlparse(url).hostname
    if not h: return url
    _GO_HOSTS.setdefault(retailer, set()).add(h)
    return f"/go/{_rslug(retailer)}/#" + quote(url, safe="")

def aff(x):
    url = x["url"]
    if not url.startswith(("https://", "http://")):
        return "#"
    r = next((r for r in settings.get("retailers", []) if r.get("name") == x.get("retailer")), None)
    if not r or not r.get("approved") or not r.get("template"):
        return go_link(x["retailer"], url)
    t = r["template"]
    if "{awin}" in t:
        if not settings.get("awinPublisherId"):
            return url
        t = t.replace("{awin}", quote(str(settings["awinPublisherId"]), safe=""))
    return t.replace("{url}", quote(url, safe=""))

# ---- Stale partner prices (pure function of deals.json + build date; same rule in seo.py and index.html JS) ----
# Partner shops whose sites block our automatic checks: once a deal's last live check ("checked") is more than
# STALE_DAYS calendar days (Europe/London) before the build date, we show no price, was-price, % saving, price note,
# price history or Offer price for it, only "See today's price at <Shop>" with the same link.
# Build date = today (Europe/London) or $UAT_BUILD_DATE (YYYY-MM-DD, for tests).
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
def priced(x): return not stale(x)
def see_price(x): return f"See today's price at {x['retailer']}"
def cta_text(x, link): return (see_price(x) if stale(x) else f"See it at {x['retailer']}") + ("*" if "awin1.com" in link else "")
def note_of(x): return "" if stale(x) else (x.get("note") or "")
def bk_price(x, save_suffix=False):
    """Price line for card-style guides: price + shop's was-price, or (stale partner price) just the shop."""
    if stale(x): return f'<p class="bkp">At {html.escape(x["retailer"])}</p>'
    return (f'<p class="bkp"><strong>{money(x["price"])}</strong> <s>{money(x["was"])}</s> at {html.escape(x["retailer"])}'
            + (f' · save {pct(x)}%' if save_suffix else "") + '</p>')
def bk_off(x): return f'<span class="off">-{pct(x)}%</span>' if pct(x) else ""

def pct(x):
    if stale(x): return 0
    w, p = float(x.get("was") or 0), float(x["price"])
    return int((1 - p / w) * 100 + 1e-6) if w > p > 0 else 0  # discounts are always rounded DOWN

def money(v):
    v = float(v)
    return "£%d" % v if v == int(v) else "£%.2f" % v

def has(x, key, val):
    return val in (x.get(key) or [])

from urllib.parse import quote as _q
# ---- price history + "Real deal check" text (same logic as seo.py; idempotent, so running both is safe) ----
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
    return H, checks
_HIST_ALL, CHECKS = update_history(d.get("deals", []))
today_d = now.date()
def is_new(x):
    try: return (now - datetime.datetime.fromisoformat(str(x.get("added")).replace("Z", "+00:00"))).total_seconds() < 36 * 3600
    except Exception: return False
def ends_soon(x):
    try: return 0 < (datetime.datetime.fromisoformat(x["ends"].replace("Z", "+00:00")) - now).total_seconds() < 48 * 3600
    except Exception: return False
def wa_link(x, page_url):
    t = f"{x['title']}" + ("" if stale(x) else f" for {money(x['price'])}") + (f" (was {money(x['was'])})" if pct(x) else "") + f" at {x['retailer']}. Found on Under a Ton: {page_url}"
    return "https://wa.me/?text=" + _q(t)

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
    """Visible line: whose websites the shown prices were checked on, and when."""
    pi = [x for x in items if priced(x)]
    st = [x for x in items if not priced(x)]
    out = ""
    if pi:
        shops = sorted({x["retailer"] for x in pi}, key=str.lower)
        out = f"Prices checked on {_and(_poss(r) for r in shops)} own {_site(shops)} {_chk_range(pi)}."
    if st:
        ss = sorted({x["retailer"] for x in st}, key=str.lower)
        out += (" " if out else "") + (f"{len(st)} {'gift' if len(st) == 1 else 'gifts'} from {_and(ss)} {'has' if len(st) == 1 else 'have'} no price shown: "
                + (f"we could not re-check {'it' if len(st) == 1 else 'them'} in the last {STALE_DAYS} days" if _has_dates(st) else "the shop blocks our automatic price checks")
                + ", so see today’s price at the shop.")
    return out
def _short(t): return re.split(r",\s|\s\(", t)[0].strip()
def answer_text(phrase, items, noun="gift ideas"):
    """35–45 word direct answer: what the picks are, and that prices were checked on the shops' own sites on <date>."""
    ph = lc_phrase(phrase)
    pi = [x for x in items if priced(x)]
    shops = sorted({x["retailer"] for x in (pi or items)}, key=str.lower)
    sh = "the shop’s own website" if len(shops) == 1 else "the shops’ own websites"
    if pi: when = f", and every price shown was checked on {sh} {_chk_range(pi)}"
    elif _has_dates(items): when = f", and prices were last checked on {sh} {_chk_range(items)}, so see today’s price at each shop"
    else: when = f": see today’s price on {_and(_poss(r) for r in shops)} own {_site(shops)}"
    one_shop = len({x["retailer"] for x in items}) == 1
    def nm(x, style):
        t = _short(x["title"])
        if style >= 1 and not one_shop: t += f' at {x["retailer"]}'
        if style >= 2 and priced(x): t += f' ({money(x["price"])})'
        return t
    tails = [f" We list {len(items)} {noun} in all{when}.", f" We list {len(items)} {noun}{when}."]
    extras = ["", " Each saving shown is against a price the shop itself charged before." if any(pct(x) for x in items) else " Every link goes straight to the shop’s own website.",
              " Every link goes straight to the shop’s own website, and we re-check the list every morning."]
    cands = []
    for k in (3, 2, 1):
        if len(items) < k: continue
        for style in (2, 1, 0):
            lead = (f"Our top picks for {ph} today are {_and(nm(x, style) for x in items[:k])}" + (f", all at {items[0]['retailer']}." if one_shop else ".")) if k > 1 else \
                   (f"Our top pick for {ph} today is {nm(items[0], style)}" + (f" at {items[0]['retailer']}." if one_shop else "."))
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
        gift = f'<a href="/{PAGES[x["id"]]}">{html.escape(x["title"])}</a>' if x.get("id") in PAGES else html.escape(x["title"])
        price = (f'<strong>{money(x["price"])}</strong>' + (f' <s>{money(x["was"])}</s>' if pct(x) else "")) if priced(x) else "See today’s price"
        rows.append(f'<tr><td>{gift}</td><td>{html.escape(best_for(x))}</td><td>{html.escape(x["retailer"])}</td><td>{price}</td>'
                    f'<td><a href="{html.escape(link)}" target="_blank" rel="sponsored noopener noreferrer">See it at {html.escape(x["retailer"])}{"*" if "awin1.com" in link else ""}</a></td></tr>')
    if not rows: return ""
    return ('<h2>Quick picks</h2><div class="tw"><table class="dates qp"><thead><tr><th>Gift</th><th>Best for</th><th>Shop</th><th>Price</th><th>Link</th></tr></thead><tbody>'
            + "".join(rows) + '</tbody></table></div>')
def std_faqs(phrase, items, retailer=None):
    """3–4 search-style questions; answers use only facts we hold (picks, prices we checked, our checking rules)."""
    ph = lc_phrase(phrase); out = []
    if items:
        x = items[0]
        a = f'Our top pick today is {x["title"]} at {x["retailer"]}' + (f', {money(x["price"])}' + (f' (was {money(x["was"])}, {pct(x)}% off)' if pct(x) else "") if priced(x) else "") + ". "
        a += f"We list {len(items)} gift ideas on this page, each one checked on the shop’s own website, and we update the list every morning."
        out.append((f"What are the best {ph} in the UK right now?", a))
    out.append(((f"Are {retailer} sale prices genuine?" if retailer else "Are the savings on these gifts genuine?"),
                "We only show a saving when the shop’s own website shows a higher price it actually charged before. We don’t use RRPs or ‘worth’ values, and we take an item down when the saving ends."))
    out.append(((f"Can I buy from {retailer} through Under a Ton?" if retailer else f"Where can I buy {ph}?"),
                "Every link on this page goes to the shop’s own website, and you buy directly from the shop. Its own prices, delivery and returns policies apply, so check them at checkout."))
    if any(not priced(x) for x in items):
        out.append(("Why is there no price on some gifts?", f"Goldsmiths, TG Jones and Lucy & Yak block our automatic price checks. When we haven’t re-checked one of their prices in the last {STALE_DAYS} days we hide it, so see today’s price on the shop’s own website."))
    else:
        out.append(("How often are these prices checked?", f"Every morning, on each shop’s own website. This page was last updated on {upd_txt}, and prices can change during the day, so check the price at checkout."))
    return out[:4]

GUIDES = [
    {
        "slug": "black-friday-deals-under-100",
        "title": "The best Black Friday deals under £100",
        "desc": "The best UK Black Friday deals under £100, price-checked every morning at M&S, Currys, Argos, John Lewis, Boots and more.",
        "intro": [
            "Black Friday falls on 27 November this year, but most UK retailers have already started cutting prices. This page collects the biggest genuine reductions we can find under £100, checked on each retailer's own website every morning.",
            "A Black Friday price is only a deal if the retailer actually charged more before. We only list items where the retailer itself shows a higher previous price, and we never count the 'worth' value of gift sets.",
        ],
        "tips": [
            "Check the price at checkout: Black Friday prices can change several times a day.",
            "Look at the delivery date if it's a Christmas present. Most retailers publish last order dates in early December.",
            "Click and collect is often free at Argos, John Lewis and M&S, and can save on delivery costs.",
        ],
        "filter": lambda x: True,
        "limit": 24,
        "faq": [("When is Black Friday 2026 in the UK?", "Black Friday 2026 is Friday 27 November, and Cyber Monday is Monday 30 November. Many UK retailers start their Black Friday sales a week or more before."),
                ("Is it worth waiting until Black Friday itself?", "Not always. Many retailers cut prices early and some items sell out before the day. If something is already at a price you're happy with, it can be sensible to buy it and check the retailer's price-match or returns policy.")],
    },
    {
        "slug": "secret-santa-gifts-under-20",
        "title": "Secret Santa gifts under £20",
        "desc": "Secret Santa gift ideas under £20 that look more expensive than they are, all from big UK retailers and price-checked daily.",
        "intro": [
            "Most office and family Secret Santas set a budget of £10 to £20. The trick is to find something that would normally cost more, so it feels generous without breaking the rules.",
            "Every gift below is under £20 today and currently reduced, so you're getting something that usually sells for more.",
        ],
        "tips": [
            "Fragrance, cosy accessories and small gadgets are safe bets when you don't know the person well.",
            "Avoid sizes: hoodies and slippers are riskier unless you know the recipient.",
            "Keep the receipt or gift receipt option: most retailers on this page offer extended Christmas returns.",
        ],
        "filter": lambda x: float(x["price"]) <= 20,
        "limit": 24,
    },
    {
        "slug": "christmas-gifts-for-him-under-100",
        "title": "Christmas gifts for him under £100",
        "desc": "Christmas gift ideas for men under £100: headphones, trainers, fragrance and gadgets, reduced and price-checked every morning.",
        "intro": [
            "Buying for a dad, partner, brother or friend? These are the best reductions we've found today on gifts for him under £100, from headphones and trainers to fragrance and gadgets.",
            "Prices are checked on the retailer's own website every morning, so anything that's sold out or gone back up in price is removed.",
        ],
        "tips": [
            "Trainers in the sale sell out by size quickly, so if you know his size, buy early.",
            "Tech gifts like headphones and power banks are some of the steepest Black Friday reductions.",
        ],
        "filter": lambda x: has(x, "for", "him"),
        "limit": 24,
    },
    {
        "slug": "christmas-gifts-for-her-under-100",
        "title": "Christmas gifts for her under £100",
        "desc": "Christmas gift ideas for her under £100: perfume, beauty, cosy home and fashion gifts, reduced and price-checked daily.",
        "intro": [
            "From designer perfume to cosy homeware, these are today's best reductions on gifts for her under £100, whether you're shopping for a partner, mum, sister or friend.",
            "Fragrance is one of the most heavily discounted categories in the run-up to Christmas, so it's a good moment to buy a full-size bottle for less.",
        ],
        "tips": [
            "Check the size: 30ml, 50ml and 100ml bottles of the same perfume can be very differently priced.",
            "Gift sets are only listed if the retailer shows a genuine previous price, not a 'worth' value.",
        ],
        "filter": lambda x: has(x, "for", "her"),
        "limit": 24,
    },
    {
        "slug": "kids-christmas-gifts-under-50",
        "title": "Kids' Christmas gifts under £50",
        "desc": "Kids' Christmas gift ideas under £50: LEGO, toys, games and kids' trainers, reduced and price-checked every morning.",
        "intro": [
            "The most-wanted toys tend to sell out before December, so Black Friday is a good time to buy. These are today's best reductions on kids' gifts under £50, from LEGO and playsets to games and trainers.",
        ],
        "tips": [
            "Check the age guidance on the retailer's page before you buy.",
            "Popular LEGO sets and dolls often go out of stock and come back at full price, so don't wait too long.",
        ],
        "filter": lambda x: has(x, "for", "kids") and float(x["price"]) <= 50,
        "limit": 24,
    },
    {
        "slug": "beauty-and-fragrance-gifts-under-100",
        "title": "Beauty and fragrance gifts under £100",
        "desc": "The best beauty and designer fragrance deals under £100 at Boots, Sephora, John Lewis and more, checked every morning.",
        "intro": [
            "Designer fragrance and premium beauty are some of the most generous gifts you can buy under £100, especially when they're reduced. These are today's genuine reductions, checked on each retailer's own site.",
        ],
        "tips": [
            "Eau de parfum (EDP) usually lasts longer than eau de toilette (EDT), which is why it costs more.",
            "Buy beauty from the retailer directly, as we do, so you know it's genuine.",
        ],
        "filter": lambda x: x.get("category") == "beauty",
        "limit": 24,
    },
    {
        "slug": "tech-gifts-under-100",
        "title": "Tech gifts under £100",
        "desc": "Tech gift deals under £100: headphones, speakers, power banks and gadgets from Currys, Argos, Very and more.",
        "intro": [
            "Headphones, speakers and gadgets get some of the biggest Black Friday reductions. These are today's best tech gifts under £100, each checked on the retailer's own website.",
        ],
        "tips": [
            "Compare the model number, not just the name: older models are sometimes discounted alongside new ones.",
            "Check the warranty and returns policy for electricals before buying.",
        ],
        "filter": lambda x: x.get("category") == "tech",
        "limit": 24,
    },
    {
        "slug": "home-and-kitchen-gifts-under-100",
        "title": "Home and kitchen gifts under £100",
        "desc": "Home and kitchen gift deals under £100: air fryers, kettles, lamps and cosy homeware, reduced and price-checked daily.",
        "intro": [
            "Air fryers, kettles, blenders and cosy homeware make practical gifts that get used every day, and they're also good housewarming presents. These are today's best reductions under £100.",
        ],
        "tips": [
            "Check the capacity of air fryers and slow cookers against the size of the household.",
            "Bulky items can have longer delivery times, so order earlier if it's a Christmas present.",
        ],
        "filter": lambda x: x.get("category") in ("home", "kitchen"),
        "limit": 24,
    },
]

ICON = {
 "tech":'<path d="M14 34v-6a18 18 0 0 1 36 0v6" fill="none" stroke="currentColor" stroke-width="5" stroke-linecap="round"/><rect x="9" y="32" width="12" height="18" rx="5" fill="currentColor"/><rect x="43" y="32" width="12" height="18" rx="5" fill="currentColor"/>',
 "beauty":'<rect x="26" y="8" width="12" height="8" rx="2" fill="currentColor"/><rect x="29" y="15" width="6" height="6" fill="currentColor" opacity=".7"/><rect x="15" y="21" width="34" height="35" rx="9" fill="currentColor"/><circle cx="32" cy="38" r="7" fill="#fff" opacity=".45"/>',
 "kitchen":'<rect x="10" y="26" width="44" height="24" rx="8" fill="currentColor"/><rect x="6" y="22" width="52" height="7" rx="3.5" fill="currentColor" opacity=".75"/><rect x="28" y="15" width="8" height="7" rx="3" fill="currentColor"/>',
 "home":'<path d="M20 8h24l7 22H13z" fill="currentColor"/><rect x="30" y="30" width="4" height="16" fill="currentColor" opacity=".7"/><rect x="20" y="46" width="24" height="7" rx="3.5" fill="currentColor"/>',
 "gaming":'<rect x="6" y="20" width="52" height="28" rx="14" fill="currentColor"/><rect x="15" y="31" width="12" height="4" rx="2" fill="#fff"/><rect x="19" y="27" width="4" height="12" rx="2" fill="#fff"/><circle cx="43" cy="30" r="3" fill="#fff"/><circle cx="49" cy="37" r="3" fill="#fff"/>',
 "toys":'<circle cx="18" cy="16" r="7" fill="currentColor"/><circle cx="46" cy="16" r="7" fill="currentColor"/><circle cx="32" cy="30" r="17" fill="currentColor"/><rect x="18" y="44" width="28" height="13" rx="6" fill="currentColor"/>',
 "fashion":'<path d="M24 8l8 7 8-7 16 9-6 12-6-3v30H20V26l-6 3-6-12z" fill="currentColor"/>',
 "sport":'<path d="M6 40c0-6 2-14 4-20h12c2 6 8 10 16 12l14 3c5 1 8 4 8 8v3H6z" fill="currentColor"/><rect x="6" y="46" width="52" height="7" rx="3.5" fill="currentColor" opacity=".7"/>',
 "gaming":'<rect x="6" y="20" width="52" height="28" rx="14" fill="currentColor"/><rect x="15" y="31" width="12" height="4" rx="2" fill="#fff"/><rect x="19" y="27" width="4" height="12" rx="2" fill="#fff"/><circle cx="43" cy="30" r="3" fill="#fff"/><circle cx="49" cy="37" r="3" fill="#fff"/>',
 "gift":'<rect x="10" y="26" width="44" height="30" rx="5" fill="currentColor"/><rect x="6" y="18" width="52" height="11" rx="4" fill="currentColor" opacity=".8"/><rect x="29" y="18" width="6" height="38" fill="#fff" opacity=".6"/><path d="M32 18c-8-12-20-10-17-3 2 5 11 4 17 3zM32 18c8-12 20-10 17-3-2 5-11 4-17 3z" fill="currentColor"/>',
}
BANNER = {
 "black-friday-deals-under-100": ("#2346f5", "#ffd6b8", ["gift", "tech", "beauty"]),
 "secret-santa-gifts-under-20": ("#0e9f8e", "#ffffff", ["gift", "beauty", "fashion"]),
 "christmas-gifts-for-him-under-100": ("#3a52d9", "#ffffff", ["tech", "sport", "gift"]),
 "christmas-gifts-for-her-under-100": ("#d0346a", "#ffffff", ["beauty", "home", "gift"]),
 "kids-christmas-gifts-under-50": ("#ff8a3d", "#161a33", ["toys", "gift", "sport"]),
 "beauty-and-fragrance-gifts-under-100": ("#fdeaf3", "#161a33", ["beauty", "gift", "beauty"]),
 "tech-gifts-under-100": ("#6d4aff", "#ffffff", ["tech", "gift", "tech"]),
 "home-and-kitchen-gifts-under-100": ("#13866f", "#ffffff", ["kitchen", "home", "gift"]),
}
def banner(slug):
    if slug not in BANNER:
        if slug.startswith("gifts-for-him"): BANNER[slug] = ("#3a52d9", "#ffffff", ["tech", "gift", "sport"])
        elif slug.startswith("gifts-for-her"): BANNER[slug] = ("#d0346a", "#ffffff", ["beauty", "gift", "home"])
        elif slug.startswith("gifts-for-kids"): BANNER[slug] = ("#ff8a3d", "#161a33", ["toys", "gift", "sport"])
        else: BANNER[slug] = ("#2346f5", "#ffd6b8", ["gift", "tech", "beauty"])
    bg, fg, icons = BANNER[slug]
    sizes = [(70, 26, 120, -8), (230, 8, 150, 0), (420, 34, 110, 9)]
    parts = "".join(f'<g transform="translate({x} {y}) rotate({r} {sz/2} {sz/2})" style="color:{fg}"><svg width="{sz}" height="{sz}" viewBox="0 0 64 64">{ICON[i]}</svg></g>' for (x, y, sz, r), i in zip(sizes, icons))
    conf = '<circle cx="40" cy="30" r="6" fill="#ff8a3d"/><circle cx="560" cy="150" r="7" fill="#ffffff" opacity=".6"/><rect x="380" y="20" width="9" height="20" rx="3" fill="#ffffff" opacity=".5" transform="rotate(30 384 30)"/><rect x="20" y="140" width="9" height="20" rx="3" fill="#ff8a3d" transform="rotate(-25 24 150)"/>'
    return f'<div class="banner" style="background:{bg}"><svg viewBox="0 0 600 180" role="img" aria-label="Illustration">{conf}{parts}</svg></div>'

CSS = """:root{--ink:#161a33;--paper:#fff;--card:#fff;--muted:#5b6078;--line:#e4e6f0;--tag:#ff8a3d;--hot:#ff4d6d;--brand:#2346f5;--tint:#eef0ff}
*{box-sizing:border-box}html,body{margin:0}body{background:var(--paper);color:var(--ink);font:17px/1.6 "Rethink Sans","Segoe UI",system-ui,sans-serif}
a{color:inherit}a:focus-visible{outline:3px solid var(--brand);outline-offset:2px}
.top{background:#fff;color:var(--ink);border-bottom:1.5px solid var(--line)}.wrap{max-width:900px;margin:0 auto;padding-left:20px;padding-right:20px}
.nav{display:flex;justify-content:space-between;align-items:center;gap:12px;padding-top:14px;padding-bottom:14px;flex-wrap:wrap}
.logo{font:800 24px "Rethink Sans","Segoe UI",system-ui,sans-serif;text-decoration:none;display:inline-flex;gap:8px;align-items:center}
.logo span{background:var(--brand);color:#fff;width:34px;height:34px;border-radius:50%;display:inline-grid;place-items:center;font-size:20px}
.navl a{color:var(--muted);font-weight:600;font-size:15px;text-decoration:none;margin-left:14px}
.lw{display:inline-flex;flex-direction:column;line-height:1.05;font-weight:800}.tagl{font:600 12px "Inter",system-ui,sans-serif;color:var(--muted);margin-top:3px}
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
table.dates{width:100%;border-collapse:collapse;background:var(--card);border-radius:16px;border:1.5px solid var(--line);overflow:hidden;font-size:15px}table.dates th,table.dates td{text-align:left;padding:10px 12px;border-bottom:1px solid var(--line);vertical-align:top}table.dates th{background:var(--tint);color:var(--ink)}"""

def page(title, desc, path, body, jsonld="", og="", tt=None):
    _tt = meta_title(tt or title); _d = meta_desc(desc)
    return f"""<!DOCTYPE html>
<html lang="en-GB">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(_tt)}</title>
<meta name="description" content="{html.escape(_d)}">
<link rel="canonical" href="https://underaton.co.uk/{path}">
<meta property="og:title" content="{html.escape(title)}">
<meta property="og:description" content="{html.escape(_d)}">
<meta property="og:type" content="website"><meta property="og:url" content="https://underaton.co.uk/{path}">
<meta property="og:image" content="https://underaton.co.uk/{og or 'img/og/home.png'}"><meta name="twitter:card" content="summary_large_image">
{jsonld}
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns=%27http://www.w3.org/2000/svg%27 viewBox=%270 0 32 32%27%3E%3Crect width=%2732%27 height=%2732%27 rx=%2716%27 fill=%27%232346f5%27/%3E%3Ctext x=%2716%27 y=%2724%27 font-size=%2722%27 text-anchor=%27middle%27 font-family=%27Arial Black,Arial%27 fill=%27%23ffffff%27%3E%C2%A3%3C/text%3E%3C/svg%3E">
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Rethink+Sans:wght@400;600;700;800&display=swap" rel="stylesheet">
<style>{CSS}</style>
</head>
<body>
<header class="top"><div class="wrap nav"><a class="logo" href="/"><span>£</span><b class="lw">Under a Ton<small class="tagl">Beautiful things, perfectly timed</small></b></a><nav class="navl"><a href="/">All gifts</a><a href="/guides/">Gift guides</a></nav></div><nav class="whostrip wrap" aria-label="Who it's for"><a href="/#for-her">For her</a><a href="/#for-him">For him</a><a href="/guides/beauty-gift-sets.html">Treat yourself</a><a href="/#for-kids">For kids</a><a href="/#for-home">For the home</a><a href="/guides/jewellery-gifts-for-her.html">Jewellery</a><a href="/guides/christmas-last-order-dates-2026.html">Christmas</a><a href="/guides/january-sales-2027.html">January sales</a></nav></header>
<main class="wrap">
{body}
</main>
<footer class="wrap">
<nav aria-label="Site information"><a href="/guides/">Gift guides</a><a href="/guides/january-sales-2027.html">January sales 2027</a><a href="/how-we-check.html">How we check</a><a href="/about.html">About</a><a href="/partners.html">For brands</a><a href="/contact.html">Contact</a><a href="/affiliate-disclosure.html">Affiliate disclosure</a><a href="/privacy.html">Privacy &amp; cookies</a><a href="/terms.html">Terms</a></nav>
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
for who in ("her", "him", "kids"):
    for t in (20, 50, 100):
        GUIDES.append({
            "slug": f"gifts-for-{who}-under-{t}", "group": "budget",
            "title": f"Gifts for {WHO_LABEL[who]} under £{t}",
            "desc": f"The best gift deals for {who} under £{t} from UK retailers, price-checked every morning.",
            "intro": [f"Every gift on this page is for {'children' if who=='kids' else who}, costs £{t} or less today, and is genuinely reduced: the retailer shows a higher price it charged before.",
                      "Prices are checked on each retailer's own website every morning, and anything sold out or back at full price is removed."],
            "tips": ["Prices can change during the day, so check the price at checkout.", "Look for click and collect if you need it before Christmas."],
            "filter": (lambda w, lim: (lambda x: w in (x.get("for") or []) and float(x["price"]) <= lim))(who, t),
            "limit": 30,
        })
for g in GUIDES: g.setdefault("group", "guide")
# Search phrase per guide (what people type) -> H1 "<phrase> (UK)" and the <title>
PHRASE = {"black-friday-deals-under-100": "Black Friday deals under £100", "secret-santa-gifts-under-20": "Secret Santa gifts under £20",
          "christmas-gifts-for-him-under-100": "Christmas gifts for him under £100", "christmas-gifts-for-her-under-100": "Christmas gifts for her under £100",
          "kids-christmas-gifts-under-50": "Kids’ Christmas gifts under £50", "beauty-and-fragrance-gifts-under-100": "Beauty and fragrance gifts under £100",
          "tech-gifts-under-100": "Tech gifts under £100", "home-and-kitchen-gifts-under-100": "Home and kitchen gifts under £100"}
for g in GUIDES:
    g["phrase"] = PHRASE.get(g["slug"], g["title"])
    g["h1"] = g["phrase"] + " (UK)"
    g["desc"] = f"{g['phrase']} (UK), hand-picked from the UK’s best shops. Every price shown is checked on the shop’s own website and the list is updated each morning."
# guide tags: used to pick 3–5 related guides
def _tags(slug):
    t = set()
    for k, ws in (("her", ("-her", "jewellery", "beauty")), ("him", ("-him",)), ("kids", ("kids", "lego", "toys", "book")), ("christmas", ("christmas", "secret-santa")),
                  ("beauty", ("beauty",)), ("home", ("home",)), ("tech", ("tech", "video-game")), ("u20", ("under-20",)), ("u50", ("under-50",)), ("u100", ("under-100",)), ("sale", ("january", "black-friday"))):
        if any(w in slug for w in ws): t.add(k)
    return t

_set = json.load(open(os.path.join(ROOT, "settings.json")))
retailers = sorted({x["retailer"] for x in deals} | {r["name"] for r in _set.get("retailers", []) if not r.get("no_deals_page")}, key=str.lower)
for r in retailers:
    GUIDES.append({
        "slug": slugify(r) + "-deals-under-100", "group": "retailer", "dir": "deals",
        "title": f"Best {r} deals under £100 today",
        "desc": f"Today's best {r} deals and offers under £100, price-checked on {r}'s website every morning.",
        "intro": [f"These are the biggest genuine reductions we've found at {r} today, all under £100. We check every price on {r}'s own website each morning and only list items where {r} shows a higher previous price.",
                  "You buy directly from the retailer, so their delivery, returns and Christmas returns policies apply."],
        "tips": [f"Check {r}'s delivery options before Christmas: last order dates are on our Christmas delivery page once published.", "Prices can change during the day, so check the price at checkout."],
        "filter": (lambda rr: (lambda x: x["retailer"] == rr))(r),
        "limit": 30, "retailer": r, "phrase": f"{r} deals under £100", "h1": f"Best {r} deals under £100 today",
    })

# ---- Brand sale pages: search-friendly title/H1/intro for partner brands (what shoppers type into Google) ----
_BR_EARLY = ["boss", "emporio armani", "michael kors", "swarovski", "tommy hilfiger", "vivienne westwood", "guess", "ted baker", "thomas sabo", "fossil", "casio", "g-shock", "radley", "hot diamonds", "rotary", "timex"]
def _brank0(x):
    t = x["title"].lower()
    for i, b in enumerate(_BR_EARLY):
        if t.startswith(b) or (" " + b + " ") in (" " + t + " "): return i
    return len(_BR_EARLY)
def _floor_pct(x):
    if stale(x): return 0
    w, p = float(x.get("was") or 0), float(x["price"])
    return int((1 - p / w) * 100 + 1e-9) if w > p > 0 else 0
def _chk_range(items):
    ds = sorted({str(x.get("checked", ""))[:10] for x in items if x.get("checked")})
    try: ds = [datetime.date.fromisoformat(v) for v in ds]
    except Exception: return f"on {upd_txt}"
    if not ds: return f"on {upd_txt}"
    if ds[0] == ds[-1]: return "on " + ds[0].strftime("%-d %B %Y")
    if ds[0].month == ds[-1].month: return f"between {ds[0].day} and {ds[-1].strftime('%-d %B %Y')}"
    return f"between {ds[0].strftime('%-d %B')} and {ds[-1].strftime('%-d %B %Y')}"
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
        g["desc"] = (f"The Lucy & Yak sale, hand-picked: {what}{upto}, with every price and was-price checked on Lucy & Yak's UK website." if mx else
                     f"The Lucy & Yak sale, hand-picked: {what}, with today's price on Lucy & Yak's own UK website.")
        g["intro"] = [(f"The Lucy & Yak winter sale has reached the good stuff: {what}, now{upto}. "
                       f"We've picked the pieces worth having and checked every price and was-price on Lucy & Yak's own UK website {when}. " if mx else
                       f"The Lucy & Yak winter sale has reached the good stuff: {what}. "
                       "We've picked the pieces worth having; prices change quickly in the sale, so see today's price on Lucy & Yak's own UK website. ")
                      + "Sizes go quickly in the sale, so if your size is there, that's your sign."]
    elif r == "Goldsmiths":
        pref = ["BOSS", "Michael Kors", "Swarovski", "Tommy Hilfiger", "Emporio Armani", "Guess", "Ted Baker", "Thomas Sabo"]
        got = [b for b in pref if any(b.lower() in x["title"].lower() for x in its)][:4]
        what = (", ".join(got[:-1]) + " and " + got[-1]) if len(got) > 1 else (got[0] if got else "jewellery and watch")
        g["title"] = f"Goldsmiths sale: {what} gifts under £100"; g["h1"] = g["title"]; g["phrase"] = "Goldsmiths sale gifts under £100"; g["seo"] = "Goldsmiths sale gifts under £100 (UK)"
        g["desc"] = (f"Goldsmiths sale gifts under £100: {what} jewellery and watches{upto}, each was-price checked on Goldsmiths' own website." if mx else
                     f"Goldsmiths sale gifts: {what} jewellery and watches, with today's price on Goldsmiths' own website.")
        g["intro"] = [(f"The Goldsmiths sale has some of the most-wanted names in jewellery and watches under £100: {what},{upto}. "
                       f"Every saving shown is a genuine reduction against Goldsmiths' own previous price, checked on goldsmiths.co.uk {when}. " if mx else
                       f"The Goldsmiths sale has some of the most-wanted names in jewellery and watches: {what}. "
                       "See today's price for each piece on goldsmiths.co.uk. ")
                      + "Gifts for her and for him, best-known brands first."]
        g["sort"] = lambda x: (_brank0(x), -pct(x))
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

def jsonld_for(g, items, url, faqs=()):
    def offer(x):
        o = {"@type": "Offer", "price": "%.2f" % float(x["price"]), "priceCurrency": "GBP", "url": x["url"], "availability": "https://schema.org/InStock",
             "seller": {"@type": "Organization", "name": x["retailer"]}}
        if x.get("ends"): o["priceValidUntil"] = x["ends"][:10]
        return o
    data = [{"@context": "https://schema.org", "@type": "WebPage", "name": g["title"], "url": url, "description": g["desc"], "inLanguage": "en-GB",
             "dateModified": updated or now.isoformat(), "isPartOf": {"@type": "WebSite", "name": "Under a Ton", "url": "https://underaton.co.uk/"},
             "publisher": {"@type": "Organization", "name": "Under a Ton", "url": "https://underaton.co.uk/", "logo": "https://underaton.co.uk/img/logo.png"}},
            {"@context": "https://schema.org", "@type": "ItemList", "name": g["title"], "url": url,
             "numberOfItems": len(items),
             "itemListElement": [{"@type": "ListItem", "position": i + 1, "item": {"@type": "Product", "name": x["title"], **({"offers": offer(x)} if priced(x) else {})}} for i, x in enumerate(items)]},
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
# pass 1: items per guide (needed to choose related guides and to skip empty pages)
for g in GUIDES:
    g["path"] = f'{g.get("dir", "guides")}/{g["slug"]}.html'
    g["items"] = (sorted([x for x in deals if g["filter"](x)], key=g["sort"]) if g.get("sort") else sorted([x for x in deals if g["filter"](x)], key=pct, reverse=True))[: g["limit"]]
# editorial product guides (built further down) for related links: slug -> (title, tags); included only if the page exists
EDITORIAL_LINKS = {"jewellery-gifts-for-her": "Jewellery and watch gifts for her", "beauty-gift-sets": "Beauty gift sets",
                   "lego-deals": "LEGO sets on sale", "book-gifts-under-20": "Book gifts under £20", "january-sales-2027": "January sales 2027 (UK)"}
if today_d <= datetime.date(2026, 12, 24): EDITORIAL_LINKS["christmas-last-order-dates-2026"] = "Christmas last order dates 2026"
def related_guides(slug, own_items=(), n=5):
    """3–5 related, non-empty guides: shared tags first, then shared gifts."""
    mine = _tags(slug); ids = {x.get("id") for x in own_items}
    pool = [(o["path"], o.get("h1") or o["title"], _tags(o["slug"]), len({x.get("id") for x in o["items"]} & ids), len(o["items"]))
            for o in GUIDES if o["group"] != "retailer" and o["slug"] != slug and o["items"]]
    pool += [(f"guides/{sl}.html", t, _tags(sl), 0, 1) for sl, t in EDITORIAL_LINKS.items() if sl != slug and os.path.exists(os.path.join(ROOT, "guides", sl + ".html"))]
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
        if g and g["items"] and pth != exclude_path: out.append((pth, g["title"]))
    return out
def links_html(slug, own_items=(), own_path=""):
    rel = related_guides(slug, own_items)
    br = brand_links(own_path)
    return (('<h2>Related gift guides</h2><ul class="cards">' + "".join(f'<li><a href="/{pth}">{html.escape(t)}</a></li>' for pth, t in rel) + '</ul>' if rel else "")
            + ('<h2>Brand sales</h2><ul class="cards">' + "".join(f'<li><a href="/{pth}">{html.escape(t)}</a></li>' for pth, t in br) + '<li><a href="/guides/">All gift guides</a></li></ul>' if br else ""))
def card_li(x, url):
    badges = ('<span class="badge b-new">New today</span>' if is_new(x) else "") + ('<span class="badge b-end">Ends soon</span>' if ends_soon(x) else "")
    off = pct(x)
    return (f'<li><div><div class="t">{html.escape(x["title"])}{badges}</div>{why_html(x, "div")}<div class="r">{html.escape(x["retailer"])}'
            + (f' · {html.escape(note_of(x))}' if note_of(x) else "")
            + (f'</div><div class="chk"><a href="/how-we-check.html">✓ Price checked {_pt(x["checked"]).strftime("%-d %b")}</a>' if priced(x) and x.get("checked") else "")
            + '</div></div><div class="p">' + (f'<span class="now">{money(x["price"])}</span>' if priced(x) else "")
            + (f'<span class="was">{money(x["was"])}</span><div class="off">{off}% off</div>' if off else "")
            + f'</div><a class="go" href="{html.escape(aff(x))}" target="_blank" rel="sponsored noopener noreferrer">{html.escape(cta_text(x, aff(x)))}</a>'
            + (f'<a class="wa" href="/{PAGES[x["id"]]}">{more_label(x)}</a>' if x.get("id") in PAGES else "")
            + f'<a class="wa" href="{html.escape(wa_link(x, url))}" target="_blank" rel="noopener">Share on WhatsApp</a></li>')
AD_P = ('<p class="ad"><strong>#ad</strong> We may earn a commission if you buy through links on this page, at no extra cost to you. '
        '<a href="/affiliate-disclosure.html">How we make money</a>.</p>')
_NOINDEX = '<meta name="robots" content="noindex, follow">'
for g in GUIDES:
    path = g["path"]; url = "https://underaton.co.uk/" + path; items = g["items"]
    h1 = g.get("h1") or g["title"]
    if not items:
        # nothing on this page today: keep the URL working, but keep it out of search, the sitemap and our own link lists
        body = (banner(g["slug"]) + f'<h1>{html.escape(h1)}</h1>'
                + f'<p class="answer">There is nothing on this page today. We only list gifts whose price we have checked on the shop’s own website, and none match right now. These guides have gift ideas checked on {upd_txt}.</p>'
                + links_html(g["slug"], (), path))
        open(os.path.join(ROOT, path), "w").write(page(h1, g["desc"], path, body, _NOINDEX, "img/og/" + g["slug"] + ".png", tt=g.get("seo") or h1))
        NOINDEX_PATHS.add(path)
        continue
    faqs = list(g.get("faq", []))[:1] + std_faqs(g["phrase"], items, g.get("retailer"))
    faqs = faqs[:4]
    body = (banner(g["slug"]) + f'<h1>{html.escape(h1)}</h1>'
            + f'<p class="answer">{html.escape(answer_text(g["phrase"], items))}</p>'
            + f'<p class="meta">{html.escape(checked_line(items))} Page updated <time datetime="{html.escape(updated or now.isoformat())}">{upd_txt}</time>.</p>'
            + AD_P
            + "".join(f"<p>{html.escape(t)}</p>" for t in g["intro"])
            + quick_picks(items)
            + f'<h2>All {len(items)} gift ideas</h2><ol class="deals">{"".join(card_li(x, url) for x in items)}</ol>'
            + "<h2>Buying tips</h2><ul class=\"tips\">" + "".join(f"<li>{html.escape(t)}</li>" for t in g["tips"]) + "</ul>"
            + '<h2>Frequently asked questions</h2><div class="faq">' + "".join(f'<details><summary>{html.escape(q)}</summary><p>{html.escape(a)}</p></details>' for q, a in faqs) + '</div>'
            + links_html(g["slug"], items, path))
    ogname = g["slug"] + ".png"
    og_jobs.append((ogname, h1, f"{len(items)} gift ideas · checked {upd_txt}"))
    gg = dict(g, title=h1)
    open(os.path.join(ROOT, path), "w").write(page(h1, g["desc"], path, body, jsonld_for(gg, items, url, faqs), "img/og/" + ogname, tt=g.get("seo") or h1))
    sections[g["group"]].append(f'<li><a href="/{path}">{html.escape(h1)}<small>{len(items)} gift ideas today</small></a></li>')
    all_urls.append(path)


# ---------- editorial pages: Black Friday 2026 guide + Christmas last order dates ----------
def fdate(iso):
    try: return datetime.date.fromisoformat(iso).strftime("%A %-d %B")
    except Exception: return iso
def editorial(slug, title, desc, body_html, faqs, sub, banner_slug="black-friday-deals-under-100", cards_html=None, items=None, h1=None, tt=None, phrase=None, noun="gift ideas", answer=None):
    """Editorial page. With items: H1, 35–45 word answer, checked line, #ad note, Quick picks table, body, FAQ, related guides + brand sales; JSON-LD ItemList/Offers."""
    path = f"guides/{slug}.html"; url = "https://underaton.co.uk/" + path
    h1 = h1 or title
    ld = [{"@context": "https://schema.org", "@type": "Article", "headline": h1, "description": meta_desc(desc), "inLanguage": "en-GB", "url": url,
           "dateModified": updated or now.isoformat(), "author": {"@type": "Organization", "name": "Under a Ton", "url": "https://underaton.co.uk/"},
           "publisher": {"@type": "Organization", "name": "Under a Ton", "logo": {"@type": "ImageObject", "url": "https://underaton.co.uk/img/logo.png"}},
           "image": "https://underaton.co.uk/img/og/" + slug + ".png"},
          {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
              {"@type": "ListItem", "position": 1, "name": "Under a Ton", "item": "https://underaton.co.uk/"},
              {"@type": "ListItem", "position": 2, "name": "Gift guides", "item": "https://underaton.co.uk/guides/"},
              {"@type": "ListItem", "position": 3, "name": h1, "item": url}]},
          {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faqs]}]
    if items:
        def _offer(x):
            return {"@type": "Offer", "price": "%.2f" % float(x["price"]), "priceCurrency": "GBP", "url": x["url"], "availability": "https://schema.org/InStock", "seller": {"@type": "Organization", "name": x["retailer"]}}
        ld.insert(1, {"@context": "https://schema.org", "@type": "ItemList", "name": h1, "url": url, "numberOfItems": len(items),
                      "itemListElement": [{"@type": "ListItem", "position": i + 1, "item": {"@type": "Product", "name": x["title"], **({"offers": _offer(x)} if priced(x) else {})}} for i, x in enumerate(items)]})
    jl = '<script type="application/ld+json">' + json.dumps(ld, ensure_ascii=False).replace("</", "<\\/") + "</script>"
    if items:
        top = items
        body = (banner(banner_slug) + f'<h1>{html.escape(h1)}</h1>'
                + f'<p class="answer">{html.escape(answer or answer_text(phrase or h1, top, noun))}</p>'
                + f'<p class="meta">{html.escape(checked_line(items))} Page updated <time datetime="{html.escape(updated or now.isoformat())}">{upd_txt}</time>.</p>'
                + AD_P + quick_picks(top) + body_html)
    else:
        body = banner(banner_slug) + f'<h1>{html.escape(h1)}</h1><p class="meta">Last checked <time datetime="{html.escape(updated or now.isoformat())}">{upd_txt}</time></p>' + body_html
    body += ('<h2>Frequently asked questions</h2><div class="faq">' + "".join(f'<details><summary>{html.escape(q)}</summary><p>{html.escape(a)}</p></details>' for q, a in faqs) + '</div>'
             + (cards_html if cards_html is not None else links_html(slug, items or (), path)))
    open(os.path.join(ROOT, path), "w").write(page(h1, desc, path, body, jl, "img/og/" + slug + ".png", tt=tt or h1))
    og_jobs.append((slug + ".png", h1, sub))
    sections["guide"].insert(0, f'<li><a href="/{path}">{html.escape(h1)}<small>Updated {upd_txt}</small></a></li>')
    all_urls.append(path)

bfdays = (datetime.date(2026, 11, 27) - today_d).days
bf_answer = ("Black Friday 2026 is on Friday 27 November in the UK, and Cyber Monday is Monday 30 November. "
             + (f"That's {bfdays} days away, but most big UK retailers have already started cutting prices. " if bfdays > 0 else "")
             + "The safest way to shop it is to check that a reduction is against a price the retailer genuinely charged before, compare the exact model number, and check delivery dates if it's a Christmas present.")
bf_body = (f'<div class="answer"><strong>Quick answer</strong>{html.escape(bf_answer)}</div>'
  '<h2>Key dates</h2><table class="dates"><tr><th>Event</th><th>Date</th></tr>'
  '<tr><td>Black Friday</td><td>Friday 27 November 2026</td></tr><tr><td>Black Friday weekend</td><td>Saturday 28 – Sunday 29 November 2026</td></tr>'
  '<tr><td>Cyber Monday</td><td>Monday 30 November 2026</td></tr><tr><td>Christmas Day</td><td>Friday 25 December 2026</td></tr></table>'
  '<h2>How to spot a fake Black Friday discount</h2><ul class="tips">'
  '<li><strong>Check the "was" price.</strong> A real reduction is against a price the retailer actually charged. Be wary of "RRP" or "worth" values that the item was never sold at.</li>'
  '<li><strong>Compare the model number.</strong> Electricals sometimes have a Black-Friday-only model with a slightly different spec. Search the exact code.</li>'
  '<li><strong>Look at the price history.</strong> If the same item cost less in the summer sale, the "deal" may not be the best price of the year.</li>'
  '<li><strong>Check who sells it.</strong> Marketplace sellers on big retail sites have their own returns policies. We only list items sold by the retailer itself.</li>'
  '<li><strong>Read the returns window.</strong> Many retailers extend Christmas returns into January. Check the retailer\'s own page before you buy.</li></ul>'
  '<h2>Which UK retailers take part?</h2><p>Almost all the big UK retailers run Black Friday offers, including M&amp;S, Currys, Argos, John Lewis, Boots, Next, Very, Dunelm, AO, JD Sports and Foot Locker. We list the best genuine reductions under £100 from each one on our <a href="/guides/">retailer pages</a>, checked every morning.</p>')
bf_faq = [("When is Black Friday 2026?", "Friday 27 November 2026. Cyber Monday follows on Monday 30 November 2026."),
          ("When do Black Friday sales start in the UK?", "Many UK retailers start a week or more before the day itself, and some run offers through the whole of November. Prices can change daily, so we re-check every deal each morning."),
          ("Are Black Friday prices really lower?", "Sometimes. Many reductions are genuine, but some 'was' prices are inflated. Only trust a discount when the retailer actually charged the higher price before; that's the rule we use for every deal we list."),
          ("Is Cyber Monday better than Black Friday?", "Usually the offers are similar, and popular items can sell out over the weekend. If the price is already good, waiting rarely gets you a much better one."),
          ("Can I return Black Friday purchases bought as Christmas gifts?", "Most big UK retailers extend their returns window over Christmas, often into January. Check the retailer's own returns page before you buy, as policies differ.")]
editorial("black-friday-2026-uk", "Black Friday 2026 UK: dates, deals and how to spot a fake discount",
          "When was Black Friday 2026 in the UK? Key dates, and how to spot a fake discount in any sale, from Black Friday to the January sales.",
          bf_body, bf_faq[:4], "Dates, tips and genuine deals under £100", h1="Black Friday 2026 UK: dates and how to spot a fake discount", tt="Black Friday 2026 (UK): dates and fake discounts")

try:
    dv = json.load(open(os.path.join(ROOT, "delivery.json")))
except Exception:
    dv = {"carriers": [], "retailers": []}
crow = "".join(f'<tr><td>{html.escape(c["service"])}</td><td>{fdate(c["date"])}</td></tr>' for c in dv.get("carriers", []))
# ---- Book gifts guide (full-price picks from approved retailer feeds; no "was" prices) ----
_BOOKS = data_path("books.json")
if os.path.exists(_BOOKS):
    _bk = json.load(open(_BOOKS, encoding="utf-8"))
    _bret = _bk.get("retailer", "TGJones")
    def _bx(b):  # a book as a deal-like dict; no "checked" date in books.json, so (TG Jones blocks checks) its price is not shown
        return {"id": None, "title": b["title"], "retailer": _bret, "url": b["url"], "price": b["price"], "was": 0, "checked": b.get("checked"),
                "best": "Book lovers" if b.get("section") == "signed" else "Kids, stocking fillers"}
    def _book_li(b):
        x = _bx(b); link = aff(x)
        img = (f'<img src="{html.escape(b["image"])}" alt="{html.escape(b["title"])}" loading="lazy"' + (f' onerror="if(!this.dataset.f){{this.dataset.f=1;this.src=\'{html.escape(b["image2"])}\'}}else{{this.style.display=\'none\'}}"' if b.get("image2") else ' onerror="this.style.display=\'none\'"') + '>' if b.get("image", "").startswith("https://") else "")
        return (f'<li class="bk"><div class="cv">{img}</div><div class="tx"><h3>{html.escape(b["title"])}</h3>'
                + (f'<p class="small">{html.escape(b["author"])}</p>' if b.get("author") else "")
                + f'<p class="why">{html.escape(b["note"])}</p>' + bk_price(x)
                + f'<a class="cta" href="{html.escape(link)}" target="_blank" rel="sponsored noopener noreferrer">{html.escape(cta_text(x, link))}</a></div></li>')
    _signed = [b for b in _bk["books"] if b["section"] == "signed"]
    _kids = [b for b in _bk["books"] if b["section"] == "kids"]
    _css = ('<style>.bkl{list-style:none;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:18px}'
            '.bk{display:flex;flex-direction:column;background:#fff;border:1.5px solid #e6e8f2;border-radius:18px;overflow:hidden}'
            '.bk .cv{background:#f4f5fb;display:grid;place-items:center;height:260px;padding:16px}'
            '.bk .cv img{max-height:228px;max-width:100%;width:auto;height:auto;object-fit:contain;border-radius:4px;box-shadow:0 6px 18px rgba(22,26,51,.18)}'
            '.bk .tx{padding:14px 16px 16px;display:flex;flex-direction:column;gap:4px;flex:1}.bk h3{font-size:16px;line-height:1.3;margin:0}'
            '.bk p{margin:0;font-size:14px;line-height:1.45}.bkp{font-size:15px;margin-top:auto!important;padding-top:6px}.bk .cta{margin-top:10px;display:block;text-align:center;background:#161a33;color:#fff;border-radius:999px;padding:10px 14px;text-decoration:none;font-weight:700;font-size:14px}.bk .cta:hover{background:#2346f5}'
            '@media(max-width:560px){.bkl{grid-template-columns:1fr 1fr;gap:12px}.bk .cv{height:200px;padding:12px}.bk .cv img{max-height:176px}.bk h3{font-size:14px}}</style>')
    _bitems = [_bx(b) for b in _signed[:3] + _kids[:2]] + [_bx(b) for b in _signed[3:] + _kids[2:]]
    _body = (_css + '<p>Books are one of the easiest gifts to get right under £20, and a signed copy turns a book into something special. '
             'These are full-price picks, not discounts: we never show an RRP comparison on books.</p>'
             f'<h2>Signed editions</h2><ul class="bkl">{"".join(_book_li(b) for b in _signed)}</ul>'
             f'<h2>Children\'s favourites and stocking fillers</h2><ul class="bkl">{"".join(_book_li(b) for b in _kids)}</ul>')
    _faqs = [("What are good book gifts under £20 in the UK?", f"Signed editions such as {_signed[0]['title']} and children's favourites such as {_kids[0]['title']} are our top picks. All are listed at {_bret} for under £20 when we chose them; see today's price on the shop's own website."),
             ("Are these books on offer?", "No, they are full-price picks. Some shops compare book prices with an RRP the book may never have sold at, so we don't show a saving on books."),
             ("What is a signed edition?", "A copy signed by the author. Signed editions are printed in limited numbers."),
             ("Where can I buy these books?", f"Directly from {_bret}: every link goes to its own website. Its delivery and returns policies apply.")]
    editorial("book-gifts-under-20", "Book gifts under £20: signed editions and children's favourites",
              "Book gifts under £20 for Christmas 2026 (UK): signed editions and children's favourites, picked from TG Jones.",
              _body, _faqs, "Signed editions and children's favourites", items=_bitems, h1="Book gifts under £20 (UK): signed editions and children's favourites",
              tt="Book gifts under £20 (UK): signed editions", phrase="Book gifts under £20", noun="books")

# ---- LEGO deals guide (approved partner TGJones; feed photos; was-prices from TGJones's own sale page) ----
_lego = [x for x in live_deals if "LEGO" in x["title"] and float(x.get("was") or 0) > float(x["price"])]
if _lego:
    _lego.sort(key=lambda x: float(x["price"]))
    def _lego_li(x):
        link = aff(x)
        im = x.get("image2") or x.get("image") or ""
        alt = x.get("image") if x.get("image2") else ""
        img = (f'<img src="{html.escape(im)}" alt="{html.escape(x["title"])}" loading="lazy"' + (f' onerror="if(!this.dataset.f){{this.dataset.f=1;this.src=\'{html.escape(alt)}\'}}else{{this.style.display=\'none\'}}"' if alt else ' onerror="this.style.display=\'none\'"') + '>') if im.startswith("https://") else ""
        return (f'<li class="bk"><div class="cv">{img}</div><div class="tx"><h3>{html.escape(x["title"])}</h3>{why_html(x)}'
                + bk_price(x, True)
                + f'<a class="cta" href="{html.escape(link)}" target="_blank" rel="sponsored noopener noreferrer">{html.escape(cta_text(x, link))}</a></div></li>')
    _lcss = ('<style>.bkl{list-style:none;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:18px}'
            '.bk{display:flex;flex-direction:column;background:#fff;border:1.5px solid #e6e8f2;border-radius:18px;overflow:hidden}'
            '.bk .cv{background:#fff;display:grid;place-items:center;height:240px;padding:12px}.bk .cv img{max-height:216px;max-width:100%;object-fit:contain}'
            '.bk .tx{padding:14px 16px 16px;display:flex;flex-direction:column;gap:6px;flex:1}.bk h3{font-size:16px;line-height:1.3;margin:0}'
            '.bkp{font-size:15px;margin:auto 0 0!important}.bkp s{color:#5d6270}.bk .cta{margin-top:10px;display:block;text-align:center;background:#161a33;color:#fff;border-radius:999px;padding:10px 14px;text-decoration:none;font-weight:700;font-size:14px}.bk .cta:hover{background:#2346f5}'
            '@media(max-width:560px){.bkl{grid-template-columns:1fr 1fr;gap:12px}.bk .cv{height:180px}.bk .cv img{max-height:160px}.bk h3{font-size:14px}}</style>')
    _lp = [x for x in _lego if priced(x)]; _lst = [x for x in _lego if not priced(x)]  # stale partner prices: no price bands
    _u20 = [x for x in _lp if float(x["price"]) <= 20]; _u50 = [x for x in _lp if 20 < float(x["price"]) <= 50]; _o50 = [x for x in _lp if float(x["price"]) > 50]
    _lbody = (_lcss + ''
             + (f'<h2>LEGO under £20</h2><ul class="bkl">{"".join(_lego_li(x) for x in _u20)}</ul>' if _u20 else "")
             + (f'<h2>LEGO under £50</h2><ul class="bkl">{"".join(_lego_li(x) for x in _u50)}</ul>' if _u50 else "")
             + (f'<h2>Bigger LEGO sets</h2><ul class="bkl">{"".join(_lego_li(x) for x in _o50)}</ul>' if _o50 else "")
             + (f'<h2>{"More LEGO sets" if _lp else "LEGO sets"}: see today\'s price</h2><ul class="bkl">{"".join(_lego_li(x) for x in _lst)}</ul>' if _lst else ""))
    _litems = sorted(_lp, key=pct, reverse=True) + _lst
    _lfaq = std_faqs("LEGO sets on sale", _litems)
    editorial("lego-deals", "LEGO deals today: sets on sale under £20, £50 and more",
              "LEGO sets on sale in the UK today, from Speed Champions and Minecraft to Botanicals flowers, with prices checked on the shop's own sale page.",
              _lbody, _lfaq, "Sets on sale, prices checked today", items=_litems, h1="LEGO sets on sale (UK): under £20, £50 and more", tt="LEGO sets on sale (UK) under £20 and £50", phrase="LEGO sets on sale", noun="LEGO sets")
    os.makedirs(os.path.join(ROOT, "lego"), exist_ok=True)
    open(os.path.join(ROOT, "lego", "index.html"), "w").write('<!doctype html><meta charset="utf-8"><title>LEGO deals – Under a Ton</title><link rel="canonical" href="https://underaton.co.uk/guides/lego-deals.html"><meta name="robots" content="noindex, follow"><meta http-equiv="refresh" content="0; url=/guides/lego-deals.html?utm_source=tiktok&amp;utm_medium=organic&amp;utm_campaign=lego"><a href="/guides/lego-deals.html">LEGO deals</a>')

# ---- Beauty gift sets guide ----
_beauty = [x for x in live_deals if x.get("category") == "beauty" and float(x.get("was") or 0) > float(x["price"])]
if len(_beauty) >= 3:
    _HIM = re.compile(r"\b(men|men's|mens|him|old spice|lynx|boss bottled|man)\b", re.I)
    def _b_li(x):
        link = aff(x)
        return (f'<li class="bt"><div class="tx">{bk_off(x)}<h3>{html.escape(x["title"])}</h3>{why_html(x)}'
                + bk_price(x)
                + f'<a class="cta" href="{html.escape(link)}" target="_blank" rel="sponsored noopener noreferrer">{html.escape(cta_text(x, link))}</a></div></li>')
    _bcss = ('<style>.btl{list-style:none;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:16px}'
             '.bt{background:#fff;border:1.5px solid #e6e8f2;border-radius:18px}.bt .tx{padding:16px;display:flex;flex-direction:column;gap:6px;height:100%}'
             '.bt .off{align-self:flex-start;background:#e8364f;color:#fff;font-weight:800;font-size:13px;padding:3px 9px;border-radius:999px}'
             '.bt h3{font-size:16px;line-height:1.3;margin:0}.bkp{margin:auto 0 0!important}.bkp s{color:#5d6270}'
             '.bt .cta{margin-top:8px;display:block;text-align:center;background:#161a33;color:#fff;border-radius:999px;padding:10px 14px;text-decoration:none;font-weight:700;font-size:14px}.bt .cta:hover{background:#2346f5}</style>')
    _bst = [x for x in _beauty if not priced(x)]
    _her = sorted([x for x in _beauty if not _HIM.search(x["title"]) and priced(x)], key=lambda x: float(x["price"]))
    _him = sorted([x for x in _beauty if _HIM.search(x["title"])], key=lambda x: (not priced(x), float(x["price"])))
    _bp = [x for x in _beauty if priced(x)]
    def _band(lo, hi, items): return [x for x in items if lo < float(x["price"]) <= hi]
    _bb = _bcss
    for lab, lo, hi in (("under £20", 0, 20), ("under £50", 20, 50), ("under £100", 50, 100)):
        b = _band(lo, hi, _her)
        if b: _bb += f'<h2>Beauty gift sets for her {lab}</h2><ul class="btl">{"".join(_b_li(x) for x in b)}</ul>'
    if _him: _bb += f'<h2>Grooming gift sets for him</h2><ul class="btl">{"".join(_b_li(x) for x in _him)}</ul>'
    _bst_her = [x for x in _bst if not _HIM.search(x["title"])]
    if _bst_her: _bb += f'<h2>More beauty gift sets for her: see today\'s price</h2><ul class="btl">{"".join(_b_li(x) for x in _bst_her)}</ul>'
    _bb += ('<h2>How we choose</h2><p>We look for gift sets people actually want: big-name skincare, make-up and fragrance, '
            'and the electric toothbrushes and beauty tech that rarely see a real reduction. We only list a set when the retailer shows a genuine '
            'reduction on its own site, and we take it down as soon as the price goes back up.</p>')
    _bitems = sorted(_bp, key=pct, reverse=True) + _bst
    _bfaq = std_faqs("Beauty gift sets on sale", _bitems)
    editorial("beauty-gift-sets", "Beauty gift sets on sale: skincare, make-up and fragrance under £20, £50 and £100",
              "Beauty, skincare and fragrance gift sets reduced today at UK shops, with every saving checked on the shop's own website.",
              _bb, _bfaq, "Skincare, make-up & fragrance, checked today", items=_bitems, h1="Beauty gift sets on sale (UK): skincare, make-up and fragrance", tt="Beauty gift sets on sale (UK)", phrase="Beauty gift sets on sale", noun="gift sets")
    os.makedirs(os.path.join(ROOT, "beauty"), exist_ok=True)
    open(os.path.join(ROOT, "beauty", "index.html"), "w").write('<!doctype html><meta charset="utf-8"><title>Beauty gift sets – Under a Ton</title><link rel="canonical" href="https://underaton.co.uk/guides/beauty-gift-sets.html"><meta name="robots" content="noindex, follow"><meta http-equiv="refresh" content="0; url=/guides/beauty-gift-sets.html?utm_source=tiktok&amp;utm_medium=organic&amp;utm_campaign=beauty"><a href="/guides/beauty-gift-sets.html">Beauty gift sets</a>')

# ---- Jewellery gifts for her guide (Goldsmiths etc.) ----
_JW = re.compile(r"(necklace|pendant|bracelet|earring|stud|ring|watch|bangle|charm|locket)", re.I)
_BRANDS = ["boss", "emporio armani", "michael kors", "swarovski", "tommy hilfiger", "vivienne westwood", "guess", "ted baker", "thomas sabo", "fossil", "casio", "g-shock", "radley", "hot diamonds", "rotary", "timex"]
def _brank(x):
    t = x["title"].lower()
    for i, b in enumerate(_BRANDS):
        if t.startswith(b) or (" " + b + " ") in (" " + t + " "): return i
    return len(_BRANDS)
_jall = [x for x in live_deals if x.get("category") == "fashion" and _JW.search(x["title"]) and float(x.get("was") or 0) > float(x["price"])]
_jew = sorted([x for x in _jall if "her" in (x.get("for") or [])], key=lambda x: (_brank(x), float(x["price"])))
_jhim = sorted([x for x in _jall if "him" in (x.get("for") or []) and "her" not in (x.get("for") or [])], key=lambda x: (_brank(x), float(x["price"])))
if len(_jew) >= 6:
    def _j_li(x):
        link = aff(x); im = x.get("image2") or x.get("image") or ""
        img = f'<img src="{html.escape(im)}" alt="{html.escape(x["title"])}" loading="lazy">' if im else ""
        return (f'<li class="bk"><div class="cv">{img}</div><div class="tx">{bk_off(x)}<h3>{html.escape(x["title"])}</h3>{why_html(x)}'
                + bk_price(x)
                + f'<a class="cta" href="{html.escape(link)}" target="_blank" rel="sponsored noopener noreferrer">{html.escape(cta_text(x, link))}</a></div></li>')
    _jcss = ('<style>.bkl{list-style:none;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:18px}'
             '.bk{display:flex;flex-direction:column;background:#fff;border:1.5px solid #e6e8f2;border-radius:18px;overflow:hidden}'
             '.bk .cv{background:#fff;display:grid;place-items:center;height:240px;padding:12px}.bk .cv img{max-height:216px;max-width:100%;object-fit:contain}'
             '.bk .tx{padding:14px 16px 16px;display:flex;flex-direction:column;gap:6px;flex:1}.bk h3{font-size:16px;line-height:1.3;margin:0}'
             '.bk .off{align-self:flex-start;background:#e8364f;color:#fff;font-weight:800;font-size:13px;padding:3px 9px;border-radius:999px}'
             '.bkp{font-size:15px;margin:auto 0 0!important}.bkp s{color:#5d6270}.bk .cta{margin-top:10px;display:block;text-align:center;background:#161a33;color:#fff;border-radius:999px;padding:10px 14px;text-decoration:none;font-weight:700;font-size:14px}.bk .cta:hover{background:#2346f5}'
             '@media(max-width:560px){.bkl{grid-template-columns:1fr 1fr;gap:12px}.bk .cv{height:180px}.bk .cv img{max-height:160px}.bk h3{font-size:14px}}</style>')
    _watch = [x for x in _jew if re.search(r"watch", x["title"], re.I)]
    _jwl = [x for x in _jew if x not in _watch]
    _jb = _jcss
    _jb += f'<h2>Jewellery gifts for her</h2><ul class="bkl">{"".join(_j_li(x) for x in _jwl)}</ul>'
    if _watch: _jb += f'<h2>Watches for her</h2><ul class="bkl">{"".join(_j_li(x) for x in _watch)}</ul>'
    if _jhim: _jb += f'<h2>Gifts for him: watches and jewellery</h2><ul class="bkl">{"".join(_j_li(x) for x in _jhim)}</ul>'
    _jb += ('<h2>How we choose</h2><p>Jewellery she will actually wear: names she knows, everyday pieces rather than novelty, and only genuine reductions. '
            'We check every price on the retailer\'s own product page and take a piece down as soon as the saving ends.</p>')
    _jitems = sorted([x for x in _jew + _jhim if priced(x)], key=lambda x: (_brank(x), -pct(x))) + [x for x in _jew + _jhim if not priced(x)]
    _jfaq = std_faqs("Jewellery and watch gifts", _jitems)
    editorial("jewellery-gifts-for-her", "Jewellery and watch gifts on sale: BOSS, Michael Kors, Swarovski and more under £100",
              "Jewellery and watch gifts reduced today in the UK, from BOSS, Michael Kors, Swarovski and more, with savings checked on the shop's own website.",
              _jb, _jfaq, "BOSS, Michael Kors, Swarovski and more, checked today", items=_jitems, h1="Jewellery and watch gifts on sale (UK): BOSS, Michael Kors, Swarovski", tt="Jewellery and watch gifts on sale (UK)", phrase="Jewellery and watch gifts", noun="gift ideas")
    os.makedirs(os.path.join(ROOT, "jewellery"), exist_ok=True)
    open(os.path.join(ROOT, "jewellery", "index.html"), "w").write('<!doctype html><meta charset="utf-8"><title>Jewellery gifts for her – Under a Ton</title><link rel="canonical" href="https://underaton.co.uk/guides/jewellery-gifts-for-her.html"><meta name="robots" content="noindex, follow"><meta http-equiv="refresh" content="0; url=/guides/jewellery-gifts-for-her.html?utm_source=tiktok&amp;utm_medium=organic&amp;utm_campaign=jewellery"><a href="/guides/jewellery-gifts-for-her.html">Jewellery gifts for her</a>')

# ---- January sales 2027 guide: for her / for him / for the home / treat yourself, from today's genuine reductions ----
BANNER["january-sales-2027"] = ("#fdeaf3", "#161a33", ["gift", "fashion", "beauty"])
_JAN_PARTNERS = ("Goldsmiths", "Lucy & Yak")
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
_jsec = []
_jsec.append(("her", "For her",
              _jtake(sorted([x for x in _jel if x["retailer"] == "Goldsmiths" and _jfor(x, "her")], key=lambda x: (_brank0(x), -pct(x))), 4)
              + _jtake(sorted([x for x in _jel if x["retailer"] != "Goldsmiths" and _jfor(x, "her") and x.get("category") == "fashion"], key=pct, reverse=True), 4)))
_jsec.append(("him", "For him",
              _jtake(sorted([x for x in _jel if x["retailer"] == "Goldsmiths" and _jfor(x, "him")], key=lambda x: (_brank0(x), -pct(x))), 4)
              + _jtake(sorted([x for x in _jel if x["retailer"] != "Goldsmiths" and _jfor(x, "him") and x.get("category") != "beauty"], key=pct, reverse=True), 4)))
_jsec.append(("home", "For the home", _jtake(sorted([x for x in _jel if _jfor(x, "home") or x.get("category") in ("home", "kitchen")], key=pct, reverse=True), 8)))
_jsec.append(("treat", "Treat yourself", _jtake(sorted([x for x in _jel if x.get("category") == "beauty"], key=pct, reverse=True), 8)))
_jsec = [(a, b, c) for a, b, c in _jsec if c]
_jall = [x for _, _, its in _jsec for x in its]
if _jall:
    def _jan_li(x):
        link = aff(x); im = x.get("image2") or x.get("image") or ""
        img = f'<div class="cv"><img src="{html.escape(im)}" alt="{html.escape(x["title"])}" loading="lazy" onerror="this.parentNode.style.display=\'none\'"></div>' if im.startswith("https://") else ""
        return (f'<li class="bk">{img}<div class="tx">{bk_off(x)}<h3>{html.escape(x["title"])}</h3>{why_html(x)}'
                + bk_price(x)
                + f'<a class="cta" href="{html.escape(link)}" target="_blank" rel="sponsored noopener noreferrer">{html.escape(cta_text(x, link))}</a></div></li>')
    _jcss2 = ('<style>.bkl{list-style:none;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:18px}'
              '.bk{display:flex;flex-direction:column;background:#fff;border:1.5px solid #e6e8f2;border-radius:18px;overflow:hidden}'
              '.bk .cv{background:#fff;display:grid;place-items:center;height:220px;padding:12px}.bk .cv img{max-height:196px;max-width:100%;object-fit:contain}'
              '.bk .tx{padding:14px 16px 16px;display:flex;flex-direction:column;gap:6px;flex:1}.bk h3{font-size:16px;line-height:1.3;margin:0}'
              '.bk .off{align-self:flex-start;background:#e8364f;color:#fff;font-weight:800;font-size:13px;padding:3px 9px;border-radius:999px}'
              '.bkp{font-size:15px;margin:auto 0 0!important}.bkp s{color:#5d6270}.bk .cta{margin-top:10px;display:block;text-align:center;background:#161a33;color:#fff;border-radius:999px;padding:10px 14px;text-decoration:none;font-weight:700;font-size:14px}.bk .cta:hover{background:#2346f5}'
              '.jtoc{display:flex;flex-wrap:wrap;gap:8px;padding:0;list-style:none}.jtoc a{display:inline-block;border:1.5px solid #e4e6f0;border-radius:999px;padding:6px 14px;text-decoration:none;font-weight:600;font-size:15px}'
              '@media(max-width:560px){.bkl{grid-template-columns:1fr 1fr;gap:12px}.bk .cv{height:170px}.bk .cv img{max-height:150px}.bk h3{font-size:14px}.bk .tx{padding:12px}}</style>')
    _jpref = ["BOSS", "Michael Kors", "Swarovski", "Tommy Hilfiger", "Emporio Armani", "Guess", "Ted Baker", "Thomas Sabo"]
    _jnames = [b for b in _jpref if any(b.lower() in x["title"].lower() for x in _jall)][:3] + [r for r in ("Lucy & Yak",) if any(x["retailer"] == r for x in _jall)]
    _jincl = (", including " + ((", ".join(_jnames[:-1]) + " and " + _jnames[-1]) if len(_jnames) > 1 else _jnames[0])) if _jnames else ""
    _boxing = datetime.date(2026, 12, 26)
    _jwhen = ("Many big UK January sales start on Boxing Day, Saturday 26 December 2026, though each shop sets its own dates." if today_d < _boxing else
              "Many big UK January sales started on Boxing Day, Saturday 26 December 2026, though each shop sets its own dates.")
    _jnp = len([x for x in _jall if priced(x)])
    _janswer = ((f'{_jwhen} Right now we have {len(_jall)} beautiful things genuinely reduced{_jincl}. ' if _jnp == len(_jall) else
                 f'{_jwhen} Right now we have {len(_jall)} beautiful things picked out{_jincl}, {_jnp} of them with a saving we\'ve checked in the last {STALE_DAYS} days; for the rest, see today\'s price at the shop. ')
                + "Every saving shown is the shop's own was-price, checked on its website. " if _jnp else
                 f'{_jwhen} Right now we have {len(_jall)} beautiful things picked out{_jincl}: see today\'s price at each shop. ') + f"Page updated {upd_txt}."
    _jbrands = sorted({x["retailer"] for x in _jall}, key=lambda r: (r not in _JAN_PARTNERS, r.lower()))
    _jgt = {g["slug"]: g["title"] for g in GUIDES if g.get("group") == "retailer"}
    _jbcards = "".join(f'<li><a href="/deals/{slugify(r)}-deals-under-100.html">{html.escape(_jgt[slugify(r) + "-deals-under-100"])}</a></li>' for r in _jbrands if slugify(r) + "-deals-under-100" in _jgt)
    _jb = (_jcss2
           + '<p>January: cold toast, unread gift-card balances and, to be fair, some genuinely lovely sales. We\'ve already been round the big UK shops, so you don\'t have to. '
             'Below are the beautiful things actually worth buying, each one reduced against a price the shop itself charged, with nothing padded out by "worth" values or RRPs.</p>'
             '<p>We update this page every morning from now until the sales wind down, so it is just as useful on Boxing Day as on the 2nd of January.</p>'
           + '<ul class="jtoc">' + "".join(f'<li><a href="#{a}">{b}</a></li>' for a, b, _ in _jsec) + ('<li><a href="#brands">Shop by brand</a></li>' if _jbcards else "") + '</ul>'
           + '<h2 id="when">When do the big UK January sales start?</h2>'
             '<p>For many UK shops the winter sale starts on Boxing Day, which is Saturday 26 December 2026. Some open their sale online a little earlier, others wait until the first days of January, and plenty keep cutting prices further as January goes on.</p>'
             '<p>Every shop publishes its own sale dates, usually on its website or app, so that is the place to check. We don\'t guess dates: as soon as we can see and check a genuine reduction on a shop\'s own website, it goes on this page.</p>'
           + "".join(f'<h2 id="{a}">{b}</h2><ul class="bkl">{"".join(_jan_li(x) for x in its)}</ul>' for a, b, its in _jsec)
           + (f'<h2 id="brands">Shop the sales by brand</h2><ul class="cards">{_jbcards}</ul>' if _jbcards else "")
           + '<h2>How we choose</h2><p>Names people actually want, things that look and feel like a proper treat, and only genuine reductions. '
             'We check every price on the shop\'s own website and take an item down as soon as the saving ends or it sells out.</p>')
    _jfaq = [("When do the January sales start in the UK?", "Many UK shops start their winter sale on Boxing Day (Saturday 26 December 2026). Some start a little earlier online and some in early January. Each shop publishes its own dates, so check its website."),
             ("When do the January sales end?", "It varies by shop. Many sales run through most of January, often with further reductions as the month goes on."),
             ("Are these January sale prices real reductions?", "We only show a saving when the shop's own website shows the higher price it actually charged. We never use RRPs or 'worth' values."),
             ("Can I return things I buy in the January sales?", "Usually, under each shop's own returns policy. Sale terms can differ, so check the shop's returns page before you buy.")]
    editorial("january-sales-2027", "January sales 2027: the beautiful things actually worth buying (UK)",
              "The UK January sales 2027, hand-picked: when the big sales start, and gifts genuinely reduced now for her, for him, for the home and for you.",
              _jb, _jfaq, "Hand-picked, genuine reductions, checked daily", banner_slug="january-sales-2027", items=_jall,
              h1="January sales 2027 (UK): the beautiful things actually worth buying", tt="January sales 2027 (UK): what's worth buying", phrase="the January sales")

def rcell(v): return html.escape(fdate(v)) if v else '<span style="color:#5d6270">Not announced yet</span>'
rrow = "".join(f'<tr><td>{html.escape(r["name"])}</td><td>{rcell(r.get("standard"))}</td><td>{rcell(r.get("nextDay"))}</td><td>{rcell(r.get("clickCollect"))}</td></tr>' for r in dv.get("retailers", []))
known = [r for r in dv.get("retailers", []) if r.get("standard")]
rm2 = next((c for c in dv.get("carriers", []) if "2nd" in c["service"]), None)
rmsd = next((c for c in dv.get("carriers", []) if "Special" in c["service"]), None)
xm_answer = ("For Christmas 2026, Royal Mail recommends posting 2nd Class by " + (fdate(rm2["date"]) if rm2 else "mid-December")
             + " and Special Delivery by " + (fdate(rmsd["date"]) if rmsd else "23 December") + ". "
             + (f"{len(known)} of the retailers we track have published their Christmas last order dates so far; the rest are marked 'Not announced yet' and we check every morning." if known else
                "The big UK retailers usually publish their Christmas last order dates in late November or early December; we check their delivery pages every morning and add each date here as soon as it's published."))
xm_body = (f'<div class="answer"><strong>Quick answer</strong>{html.escape(xm_answer)}</div>'
  '<h2>Royal Mail last posting dates (UK)</h2><table class="dates"><tr><th>Service</th><th>Last recommended posting date</th></tr>' + crow + '</table>'
  f'<p class="meta">{html.escape(dv.get("carrierSource", ""))}</p>'
  '<h2>Retailer last order dates for Christmas 2026</h2><table class="dates"><tr><th>Retailer</th><th>Standard delivery</th><th>Next day</th><th>Click &amp; collect</th></tr>' + rrow + '</table>'
  f'<p class="meta">{html.escape(dv.get("note", ""))} Dates are the retailers\' own recommendations, not guarantees.</p>'
  '<h2>Tips to beat the Christmas cut-off</h2><ul class="tips"><li>Order large items (furniture, appliances) earliest: they usually have the first cut-off.</li><li>Click &amp; collect often runs later than home delivery and is frequently free.</li><li>If you miss the date, a gift card or e-voucher can be sent instantly.</li></ul>')
xm_faq = [("What is the last day to post for Christmas 2026?", "Royal Mail's recommended last posting dates for UK inland mail are " + "; ".join(f'{c["service"]}: {fdate(c["date"])}' for c in dv.get("carriers", [])) + "."),
          ("When do retailers publish their Christmas delivery dates?", "Most big UK retailers publish them in late November or early December. We check each retailer's own delivery page every morning and update this page."),
          ("Is click and collect later than home delivery?", "Often, yes. Several big UK retailers have offered click and collect up to 23 or 24 December in past years. Check the retailer's own page for this year's times."),
          ("What if I miss the last order date?", "Many retailers offer gift cards or e-gift vouchers that can be sent by email instantly, and some offer same-day delivery or collection in selected areas.")]
editorial("christmas-last-order-dates-2026", "Christmas last order dates 2026 (UK): retailers and Royal Mail",
          "Christmas 2026 last order and posting dates for UK retailers and Royal Mail, checked every morning so your gifts arrive in time.",
          xm_body, xm_faq, "Royal Mail and retailer cut-offs, checked daily", tt="Christmas last order dates 2026 (UK)")

# ---------- product comparison pages: /p/<slug>.html ----------
import shutil as _sh
try: CMP = json.load(open(os.path.join(ROOT, "compare.json"))).get("deals", {})
except Exception: CMP = {}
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
    dots = "".join(f'<circle cx="{X(t):.1f}" cy="{Y(v):.1f}" r="3.5" fill="#2346f5"><title>{t.strftime("%-d %b %H:%M")}: {money(v)}</title></circle>' for t, v in pts)
    yt = "".join(f'<text x="{L-8}" y="{Y(v)+4:.1f}" text-anchor="end">{money(v)}</text><line x1="{L}" x2="{W-R}" y1="{Y(v):.1f}" y2="{Y(v):.1f}" stroke="#e4e6f0"/>' for v in sorted(set([lo, hi])))
    xt = f'<text x="{L}" y="{H-10}">{pts[0][0].strftime("%-d %b")}</text><text x="{W-R}" y="{H-10}" text-anchor="end">{pts[-1][0].strftime("%-d %b")}</text>'
    return (f'<h2>Price history</h2><p class="meta">{html.escape(listed_ret)} price at each of our {len(pts)} checks since {pts[0][0].strftime("%-d %b")}.</p>'
            f'<svg class="hist" viewBox="0 0 {W} {H}" role="img" aria-label="Price history: from {money(pts[0][1])} to {money(pts[-1][1])}, lowest {money(lo)}" style="width:100%;height:auto;background:#fff;border:1.5px solid #e4e6f0;border-radius:16px;font:12px Rethink Sans,system-ui,sans-serif;fill:#5b6078">'
            f'{yt}<path d="{d}" fill="none" stroke="#2346f5" stroke-width="3" stroke-linejoin="round"/>{dots}{xt}</svg>')
PDIR = os.path.join(ROOT, "p")
# Keep old product pages: any page not rewritten in this run becomes a "deal ended" page (see end of script)
import time as _time
_P_T0 = _time.time() - 1
os.makedirs(PDIR, exist_ok=True)
def best_rating(cid):
    rs = [r for r in CMP.get(cid, {}).get("ratings", []) if r.get("stars") and r.get("count")]
    return max(rs, key=lambda r: int(r["count"])) if rs else None
def stars_txt(r): return f'{float(r["stars"]):.1f}★ from {int(r["count"]):,} reviews at {r["source"]}'
for x in live_deals:
    path = PAGES[x["id"]]; url = "https://underaton.co.uk/" + path
    c = CMP.get(x["id"], {})
    xst = stale(x)  # stale partner price: the listed row shows no price (price None), only "See today's price at <Shop>"
    rows = [{"retailer": x["retailer"], "price": None if xst else float(x["price"]), "was": 0 if xst else float(x.get("was") or 0), "url": aff(x), "inStock": None if xst else True,
             "note": "Our listed pick" if xst else "Our listed deal", "checked": x.get("checked", "")}]
    for o in c.get("offers", []):
        try:
            if (now - datetime.datetime.fromisoformat(str(o.get("checked")).replace("Z", "+00:00"))).total_seconds() > 48 * 3600: continue
        except Exception: continue
        try: rows.append({"retailer": o["retailer"], "price": float(o["price"]), "was": 0, "url": o["url"], "inStock": o.get("inStock"), "note": "" if re.search(r"\bcode", o.get("note", ""), re.I) else o.get("note", ""), "checked": o.get("checked", "")})
        except Exception: pass
    rows.sort(key=lambda r: (r["inStock"] is False, r["price"] is None, r["price"] or 0))
    prow = [r for r in rows if r["price"] is not None]
    instock = [r for r in prow if r["inStock"] is not False]
    low = min(instock, key=lambda r: r["price"]) if instock else (prow[0] if prow else None)
    def stock(v): return "In stock" if v is True else ("Out of stock" if v is False else "Check site")
    trs = "".join(
        f'<tr{" class=best" if r is low else ""}><td><strong>{html.escape(r["retailer"])}</strong>' + (' <span class="badge b-new">Lowest price</span>' if r is low and len(rows) > 1 else "")
        + (f'<br><small>{html.escape(r["note"])}</small>' if r["note"] else "") + "</td>"
        + (f'<td><a href="{html.escape(go_link(r["retailer"], r["url"]))}" target="_blank" rel="sponsored noopener noreferrer">See today\'s price at {html.escape(r["retailer"])}</a></td>' if r["price"] is None else
           f'<td><strong>{money(r["price"])}</strong>' + (f' <s>{money(r["was"])}</s>' if r["was"] > r["price"] else "") + "</td>")
        + f'<td>{stock(r["inStock"])}</td><td>{html.escape(RET.get(r["retailer"], {}).get("standardDelivery", "") or "–")}</td>'
        f'<td><a class="go" href="{html.escape(go_link(r["retailer"], r["url"]))}" target="_blank" rel="sponsored noopener noreferrer">View</a></td></tr>' for r in rows)
    tried = [t for t in c.get("checkedRetailers", []) if t not in {r["retailer"] for r in rows}]
    blocked = c.get("blocked", [])
    cover = (f'<p class="meta">Also checked: {html.escape(", ".join(tried))} (no exact match in stock, or price not confirmed today).' if tried else '<p class="meta">')
    cover += (f' Couldn\'t check: {html.escape(", ".join(blocked))}.' if blocked else "") + " Prices checked on each retailer's own website.</p>"
    ratings = [r for r in c.get("ratings", []) if r.get("stars") and r.get("count")]
    rat_html = ("<ul class=tips>" + "".join(f'<li><a href="{html.escape(r["url"])}" target="_blank" rel="noopener">{html.escape(stars_txt(r))}</a></li>' for r in ratings) + "</ul>"
                + '<p class="meta">Star averages and review counts as shown on each retailer\'s own site. We don\'t edit or select reviews.</p>') if ratings else "<p>No customer ratings were shown for this exact item at the retailers we checked.</p>"
    peers = [y for y in live_deals if y is not x and y.get("category") == x.get("category")]
    peers.sort(key=lambda y: (-(float(best_rating(y["id"])["stars"]) if best_rating(y["id"]) else 0), float(y["price"])))
    me_r = best_rating(x["id"])
    peer_rows = [(x, me_r, True)] + [(y, best_rating(y["id"]), False) for y in peers[:5]]
    peer_html = ""
    if len(peer_rows) > 1:
        peer_html = (f'<h2>How it stacks up against other {html.escape(x.get("category") or "")} deals today</h2><table class="dates"><tr><th>Product</th><th>Price</th><th>Rating</th></tr>' + "".join(
            f'<tr{" class=best" if me else ""}><td>' + (f'<strong>{html.escape(y["title"])}</strong> (this item)' if me else f'<a href="/{PAGES[y["id"]]}">{html.escape(y["title"])}</a>')
            + f' <small>{html.escape(y["retailer"])}</small></td><td>{"See price at shop" if stale(y) else money(y["price"])}</td><td>' + (html.escape(stars_txt(rt)) if rt else "No ratings shown") + "</td></tr>"
            for y, rt, me in peer_rows) + '</table><p class="meta">Other live deals in the same category today, highest rated first. Ratings are each retailer\'s own star average.</p>')
    rnames = []
    for r in rows:
        if r["retailer"] not in rnames: rnames.append(r["retailer"])
    def rv(n, k): return html.escape(str(RET.get(n, {}).get(k, "") or "–"))
    ret_html = ""
    if any(n in RET for n in rnames):
        ret_html = ('<h2>How the retailers compare</h2><table class="dates"><tr><th>Retailer</th><th>Delivery</th><th>Free over</th><th>Next day</th><th>Click &amp; collect</th><th>Returns</th><th>Price match</th></tr>' + "".join(
            f'<tr><td><strong>{html.escape(n)}</strong>' + (f'<br><small><a href="{html.escape(RET[n]["trustpilot"])}" target="_blank" rel="noopener">Customer reviews on Trustpilot</a></small>' if RET.get(n, {}).get("trustpilot") else "") + "</td>"
            f'<td>{rv(n,"standardDelivery")}</td><td>{rv(n,"freeDeliveryOver")}</td><td>{rv(n,"nextDay")}</td><td>{rv(n,"clickCollect")}</td>'
            f'<td>{(str(RET[n]["returnsDays"]) + " days") if RET.get(n, {}).get("returnsDays") else "–"}' + (f'<br><small>{html.escape(RET[n]["christmasReturns"])}</small>' if RET.get(n, {}).get("christmasReturns") else "") + "</td>"
            f'<td>{rv(n,"priceMatch")}</td></tr>' for n in rnames)
            + '</table><p class="meta">From each retailer\'s own delivery and returns pages; policies can change, so check at checkout.</p>')
    others = [r for r in prow if r is not low]
    ans = (((f'Lowest price today: {money(low["price"])} at {low["retailer"]}' + (f', {money(min(o["price"] for o in others) - low["price"]) } less than the next retailer we found' if others and min(o["price"] for o in others) > low["price"] else "")) if low else
           f'{see_price(x)}: {x["retailer"]} blocks our automatic price checks and we could not re-check this item in the last {STALE_DAYS} days, so we don\'t show a price or saving')
           + (f'. We compared {len(rows)} retailers that sell this exact item.' if len(rows) != 1 else '. So far we have only confirmed this exact item at this retailer.') + (f' Rated {stars_txt(me_r)}.' if me_r else ""))
    chk = None if xst else CHECKS.get(x["id"])
    faqs = [(f'Where is {x["title"]} the lowest price in the UK?', ans),
            (f'Is the {x["title"]} deal genuine?', f'We only show a price or saving we have checked on {x["retailer"]}\'s own website in the last {STALE_DAYS} days, and we could not re-check this one. {see_price(x)}.') if xst else
            (f'Is the {x["title"]} deal genuine?', f'Yes: {x["retailer"]} shows a previous price of {money(x["was"])} and it is {money(x["price"])} now ({pct(x)}% off).' + (f' Our Real deal check: {chk}' if chk else "")),
            ("Where do I buy it?", "Directly from the retailer you choose. Delivery, returns and Christmas returns follow that retailer's own policy, shown in the table above.")]
    title = f'{x["title"]}: price comparison'
    desc = (f'{x["title"]} is {money(low["price"])} at {low["retailer"]} today. Compare prices, stock, ratings, delivery and returns across UK retailers.' if low else
            f'{x["title"]}: {see_price(x)}. Compare stock, ratings, delivery and returns across UK retailers.')[:300]
    body = (f'<p class="meta"><a href="/">All gift ideas</a> › {html.escape(x.get("category","").title() or "Gift")}</p><h1>{html.escape(x["title"])}</h1>' + why_html(x)
            + f'<p class="meta">Compared on <time datetime="{html.escape(updated or now.isoformat())}">{upd_txt}</time> · prices from each retailer\'s own website</p>'
            '<p class="ad"><strong>#ad</strong> Some links may earn us a commission at no extra cost to you. <a href="/how-we-check.html">How we check</a>.</p>'
            + (f'<p class="pimg"><img src="{html.escape(x["image"])}" alt="{html.escape(x["title"])}" onerror="{("if(!this.dataset.f){this.dataset.f=1;this.src=&#39;" + html.escape(x["image2"]) + "&#39;}else{this.style.display=&#39;none&#39;}") if x.get("image2") else "this.style.display=&#39;none&#39;"}" width="320" height="320" loading="lazy" style="width:min(220px,100%);height:auto;aspect-ratio:1;object-fit:contain;background:#fff;border-radius:14px"></p>' if (x.get("image") or "").startswith("https://") else "")
            + f'<div class="answer"><strong>Quick answer</strong>{html.escape(ans)}</div>'
            + (f'<p class="chk">Real deal check: {html.escape(chk)}</p>' if chk else "")
            + '<h2>Compare prices</h2><div class="tw"><table class="dates"><tr><th>Retailer</th><th>Price</th><th>Stock</th><th>Delivery</th><th></th></tr>' + trs + '</table></div>' + cover
            + ("" if xst else hist_svg(x["id"], x["retailer"]))
            + '<h2>Customer ratings</h2>' + rat_html + peer_html + ('<div class="tw">' + ret_html + '</div>' if ret_html else "")
            + '<h2>Frequently asked questions</h2><div class="faq">' + "".join(f'<details><summary>{html.escape(q)}</summary><p>{html.escape(a)}</p></details>' for q, a in faqs) + '</div>')
    prices = [r["price"] for r in prow]  # stale partner prices never go into Offer data
    ld = [{"@context": "https://schema.org", "@type": "Product", "name": x["title"], "url": url, **({"image": x["image"]} if (x.get("image") or "").startswith("https://") else {}),
           **({"offers": {"@type": "AggregateOffer", "priceCurrency": "GBP", "lowPrice": "%.2f" % min(prices), "highPrice": "%.2f" % max(prices), "offerCount": len(prow),
                      "offers": [{"@type": "Offer", "price": "%.2f" % r["price"], "priceCurrency": "GBP", "url": r["url"], "seller": {"@type": "Organization", "name": r["retailer"]},
                                  "availability": "https://schema.org/" + ("OutOfStock" if r["inStock"] is False else "InStock")} for r in prow]}} if prow else {})},
          {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
              {"@type": "ListItem", "position": 1, "name": "Under a Ton", "item": "https://underaton.co.uk/"},
              {"@type": "ListItem", "position": 2, "name": title, "item": url}]},
          {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faqs]}]
    jl = '<script type="application/ld+json">' + json.dumps(ld, ensure_ascii=False).replace("</", "<\\/") + "</script>"
    open(os.path.join(ROOT, path), "w").write(page(title, desc, path, body, jl))
    all_urls.append(path)
data_save("pages.json", PAGES)

# ---------- trending price watch (trending.json): most-wanted toys + video games ----------
try: TREND = json.load(open(os.path.join(ROOT, "trending.json"))).get("items", [])
except Exception: TREND = []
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
    return f'<span class="badge" style="background:#161a33;color:#fff;font-size:13px;font-weight:700;line-height:1.6;letter-spacing:0;vertical-align:middle">PEGI {int(n)}</span>' if n else ""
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
    ans = (f'Lowest UK price today: {money(low["price"])} at {low["retailer"]}.'
           + (f' {len(offs)} retailers compared.' if len(offs) > 1 else "")
           + (" It is currently reduced at " + ", ".join(o["retailer"] for o in reduced) + "." if reduced else " It isn't reduced anywhere we checked yet; we re-check daily and it will appear in our deals if a genuine reduction lands."))
    faqs = [(f'Where is {it["title"]} the lowest price in the UK?', ans),
            (f'Is {it["title"]} on offer for Black Friday?', ("Yes, at " + ", ".join(f'{o["retailer"]} ({money(o["price"])}, was {money(o["was"])})' for o in reduced) + ".") if reduced else "Not at the retailers we checked today. We only call something a deal when the retailer shows a genuine previous price."),
            ("Why is it popular?", it.get("source") or "It's one of the most-wanted products this Christmas.")]
    if pegi: faqs.append((f'What age is {it["title"]} for?', f'It is rated PEGI {int(pegi)}.' + (" It is for adults only." if int(pegi) >= 18 else "")))
    title = f'{it["title"]}: lowest UK price'
    desc = f'{it["title"]} is {money(low["price"])} at {low["retailer"]} today. Compare UK prices and stock, checked on each retailer\'s own website.'[:300]
    body = (f'<p class="meta"><a href="/">All deals</a> › <a href="/guides/{"most-wanted-toys-2026" if it.get("group") == "toys" else "video-game-prices"}.html">{"Most-wanted toys 2026" if it.get("group") == "toys" else "Video game price watch"}</a></p>'
            f'<h1>{html.escape(it["title"])} {pegi_badge(pegi)}</h1><p class="meta">Prices checked on <time datetime="{html.escape(updated or now.isoformat())}">{upd_txt}</time> on each retailer\'s own website · {html.escape(it.get("source") or "")}</p>'
            '<p class="ad"><strong>#ad</strong> Some links may earn us a commission at no extra cost to you. <a href="/how-we-check.html">How we check</a>.</p>' + kidsnote
            + f'<div class="answer"><strong>Quick answer</strong>{html.escape(ans)}</div>'
            + '<h2>Compare prices</h2><div class="tw"><table class="dates"><tr><th>Retailer</th><th>Price</th><th>Stock</th><th></th></tr>' + trs + '</table></div>'
            + '<p class="meta">Price watch: we track this item because it\'s one of the most wanted this Christmas, whether or not it\'s reduced.</p>'
            + '<h2>Frequently asked questions</h2><div class="faq">' + "".join(f'<details><summary>{html.escape(q)}</summary><p>{html.escape(a)}</p></details>' for q, a in faqs) + '</div>')
    prices = [float(o["price"]) for o in offs]
    ld = [{"@context": "https://schema.org", "@type": "Product", "name": it["title"], "url": url,
           "offers": {"@type": "AggregateOffer", "priceCurrency": "GBP", "lowPrice": "%.2f" % min(prices), "highPrice": "%.2f" % max(prices), "offerCount": len(offs)}},
          {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faqs]}]
    open(os.path.join(ROOT, path), "w").write(page(title, desc, path, body, '<script type="application/ld+json">' + json.dumps(ld, ensure_ascii=False).replace("</", "<\\/") + "</script>"))
    all_urls.append(path)
def watch_list(group, slug, title, desc, intro):
    rows = [(it, offs, path) for it, offs, path in TWATCH if it.get("group") == group]
    path = f"guides/{slug}.html"
    if not rows:
        # no fresh prices: never leave yesterday's prices up; keep the URL, out of search and the sitemap
        if os.path.exists(os.path.join(ROOT, path)):
            body = (f'<h1>{html.escape(title)}</h1><p class="answer">This price watch is paused: we haven’t re-checked these prices on the shops’ own websites in the last 3 days, so we don’t show them. These guides have gift ideas checked on {upd_txt}.</p>'
                    + links_html(slug, ()))
            open(os.path.join(ROOT, path), "w").write(page(title, desc, path, body, _NOINDEX))
            NOINDEX_PATHS.add(path)
        return
    lis = []
    for it, offs, ppath in rows:
        instock = [o for o in offs if o.get("inStock") is not False] or offs
        low = min(instock, key=lambda o: float(o["price"]))
        red = float(low.get("was") or 0) > float(low["price"])
        lis.append(f'<li><div><div class="t"><a href="/{ppath}">{html.escape(it["title"])}</a> {pegi_badge(it.get("pegi"))}' + ('<span class="badge b-end">Reduced</span>' if red else "") + f'</div><div class="r">{html.escape(it.get("source") or "")}</div></div>'
                   f'<div class="p"><span class="now">{money(low["price"])}</span>' + (f'<span class="was">{money(low["was"])}</span>' if red else "") + f'<div class="r">at {html.escape(low["retailer"])}</div></div>'
                   f'<a class="go" href="/{ppath}">Compare {len(offs)} price{"s" if len(offs) != 1 else ""}</a></li>')
    body = (f'<h1>{html.escape(title)}</h1><p class="meta">Prices checked <time datetime="{html.escape(updated or now.isoformat())}">{upd_txt}</time> on each retailer\'s own website</p>'
            '<p class="ad"><strong>#ad</strong> We may earn a commission if you buy through links on this page, at no extra cost to you.</p>'
            + "".join(f"<p>{html.escape(t)}</p>" for t in intro) + f'<ol class="deals">{"".join(lis)}</ol>'
            + '<h2>More like this</h2><ul class="cards"><li><a href="/guides/kids-christmas-gifts-under-50.html">Kids\' Christmas gifts under £50</a></li><li><a href="/guides/black-friday-2026-uk.html">Black Friday 2026: dates and tips</a></li><li><a href="/guides/">All gift guides</a></li></ul>')
    ld = '<script type="application/ld+json">' + json.dumps({"@context": "https://schema.org", "@type": "ItemList", "name": title, "url": "https://underaton.co.uk/" + path, "numberOfItems": len(rows),
          "itemListElement": [{"@type": "ListItem", "position": i + 1, "url": "https://underaton.co.uk/" + pp, "name": it["title"]} for i, (it, _, pp) in enumerate(rows)]}, ensure_ascii=False).replace("</", "<\\/") + "</script>"
    open(os.path.join(ROOT, path), "w").write(page(title, desc, path, body, ld))
    sections["guide"].insert(0, f'<li><a href="/{path}">{html.escape(title)}<small>Updated {upd_txt}</small></a></li>')
    all_urls.append(path)
watch_list("toys", "most-wanted-toys-2026", "Most-wanted toys for Christmas 2026: lowest UK prices",
           "The most-wanted toys for Christmas 2026, including the DreamToys list and Pokémon, with the lowest UK price for each, checked daily.",
           ["These are the toys children are asking for this Christmas, from the Toy Retailers Association's DreamToys 2026 list plus the Pokémon favourites. For each one we show the lowest UK price we found today and where it's genuinely reduced."])
watch_list("gaming", "video-game-prices", "Video game price watch: GTA VI, Pokémon, Mario and more",
           "Lowest UK prices for this Christmas's biggest video games, including GTA VI, with PEGI age ratings, checked daily.",
           ["The biggest games this Christmas, with the lowest UK price for each, checked daily. Age ratings are shown for every game: GTA VI is PEGI 18 and not suitable for children."])

idx_body = ('<h1>Gift guides (UK)</h1><p class="meta">Updated ' + upd_txt + '</p>'
            '<p>Our gift guides bring together beautiful gifts under £100 from the UK’s best shops, by who they’re for, by budget, by occasion and by shop. '
            'Every price is checked on the shop’s own website, and every guide is updated each morning.</p>'
            + "".join(f'<h2>{h}</h2><ul class="cards">{"".join(sections[k])}</ul>' for k, h in (("guide", "Gift guides"), ("budget", "By budget and recipient"), ("retailer", "By shop")) if sections[k]))
open(os.path.join(ROOT, "guides", "index.html"), "w").write(page("Gift guides (UK)", "Gift guides under £20, £50 and £100 for her, him, kids and the home, by occasion and by shop, with prices checked every morning.", "guides/", idx_body, "", "img/og/guides.png", tt="Gift guides (UK): under £20, £50 and £100"))
og_jobs.append(("guides.png", "Gift guides under £20, £50 and £100", "For her, him, kids and the home · updated every morning"))
og_jobs.append(("home.png", "Every UK deal under £100, checked every morning", "M&S · Currys · Argos · John Lewis · Boots and more"))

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

# ---- Ended deal pages and 404: visitors from Google never land on a dead end ----
def _deal_cards(items):
    out = []
    for x in items:
        out.append(f'<li><a href="/{PAGES[x["id"]]}"><strong>{html.escape(x["title"])}</strong><br>'
                   + (f'{html.escape(see_price(x))}</a></li>' if stale(x) else f'{money(float(x["price"]))} <s>{money(float(x["was"]))}</s> at {html.escape(x["retailer"])}</a></li>'))
    return '<ul class="cards">' + "".join(out) + '</ul>'
def _similar(title, retailer=""):
    words = {w for w in re.findall(r"[a-z0-9]+", title.lower()) if len(w) > 3}
    pool = [x for x in live_deals if x["id"] in PAGES and pct(x) > 0]  # only deals that still show a checked saving
    pool.sort(key=lambda x: (-len(words & set(re.findall(r"[a-z0-9]+", x["title"].lower()))), x["retailer"] != retailer, -pct(x)))
    return pool[:6]
_NOINDEX = '<meta name="robots" content="noindex, follow">'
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
            f'<h1>This deal has ended</h1><p><strong>{html.escape(t)}</strong> is no longer on Under a Ton. '
            'It has sold out or gone back up in price. We only list prices we\'ve checked on the retailer\'s own website.</p>'
            f'<h2>Live deals like it, checked today</h2>{_deal_cards(_similar(t, ret))}'
            '<p><a class="btn" href="/">See every deal under £100</a></p>')
    open(fp, "w", encoding="utf-8").write(page(f"Deal ended: {t}", f"This {t} deal has ended. See similar live deals under £100, price-checked today.", "p/" + f, body, _NOINDEX))
    _ended += 1
print(f"Ended-deal pages: {_ended}")
body404 = ('<h1>We couldn\'t find that page</h1><p>The deal or page you were looking for has moved or ended. '
           'Here are today\'s biggest price-checked reductions instead.</p>'
           f'{_deal_cards(sorted([x for x in live_deals if x["id"] in PAGES and pct(x) > 0], key=pct, reverse=True)[:6])}'
           '<p><a class="btn" href="/">See every deal under £100</a> <a class="btn" href="/guides/">Gift guides</a></p>')
open(os.path.join(ROOT, "404.html"), "w", encoding="utf-8").write(page("Page not found", "This page has moved or the deal has ended.", "404.html", body404, _NOINDEX))

pass  # robots.txt is written by seo.py (crawler rules + Disallow /go/)
print("pages:", len(all_urls), "og images:", len(og_jobs))

# ---- Click tracking: Awin clickref = page, clickref3 = traffic source (from utm_source, kept for the visit) ----
_SRC_JS = ('<script>(function(){var v="direct",ss=null;try{ss=window.sessionStorage}catch(x){}'
           'try{var q=new URLSearchParams(location.search),s=q.get("utm_source");'
           'if(s){s=(s+(q.get("utm_campaign")?"-"+q.get("utm_campaign"):"")).toLowerCase().replace(/[^a-z0-9_-]/g,"").slice(0,40);try{ss&&ss.setItem("uat_src",s)}catch(x){}v=s}'
           'else{var st=null;try{st=ss&&ss.getItem("uat_src")}catch(x){}v=st||(document.referrer?"ref-"+new URL(document.referrer).hostname.replace(/^www\\./,"").replace(/[^a-z0-9-]/g,"").slice(0,30):"direct")}}catch(x){}'
           'if(/tiktok|musical_ly|bytedance|trill/i.test(navigator.userAgent||"")&&(v=="direct"||/^ref-/.test(v)))v="tiktok-app";'
           'var c=/tiktok|^tt/.test(v)?"tt":/google/.test(v)?"go":/bing/.test(v)?"bi":/chatgpt|openai|perplexity|claude/.test(v)?"ai":/instagram|facebook/.test(v)?"ig":v=="direct"?"dr":/^ref-/.test(v)?"rf":"ut";'
           'function fix(a){try{var u=a.getAttribute("data-aw")||a.href;if(u.indexOf("clickref3=")>-1){a.href=u;return}a.href=u.replace(/([?&]clickref=)([^&]*)/,function(m,k,r){return k+(c+"."+decodeURIComponent(r).replace(/^nj\\./,"")).slice(0,40)})+"&clickref3="+encodeURIComponent(v)}catch(x){}}'
           'function all(){var l=document.querySelectorAll("a[data-aw],a[href*=\'awin1.com/cread.php\']");for(var i=0;i<l.length;i++)fix(l[i])}'
           'all();document.addEventListener("DOMContentLoaded",all);'
           'document.addEventListener("click",function(e){var a=e.target.closest&&e.target.closest("a[data-aw],a[href*=\'awin1.com/cread.php\']");if(a)fix(a)},true)})();</script>')
def _track(fp, ref):
    h = open(fp, encoding="utf-8").read()
    ref = re.sub(r"[^a-z0-9_-]", "-", ref.lower())[:40]
    h2 = re.sub(r'(https://www\.awin1\.com/cread\.php\?[^"\']*?)(?=["\'])', lambda m: m.group(1) if "clickref=" in m.group(1) else m.group(1) + "&amp;clickref=nj." + ref, h)
    h2 = re.sub(r'href="(https://www\.awin1\.com/cread\.php\?[^"]*)"', r'href="/go/out/" data-aw="\1"', h2)
    h2 = re.sub(r"<script>\(function\(\)\{.*?uat_src.*?</script>", "", h2, flags=re.S)
    h2 = h2.replace("</body>", _SRC_JS + "</body>", 1)
    h2 = re.sub(r"(<s>£[\d.,]+</s>)(?! <small class=\"wasl\")", r'\1 <small class="wasl" style="color:#5d6270;font-size:12px">retailer’s own was-price</small>', h2)
    first = min([k for k in (h2.find("awin1.com/cread"), h2.find('rel="sponsored')) if k >= 0] or [-1])
    disc = [k for k in (h2.find("<strong>#ad</strong>"), h2.find('class="adnote"')) if k >= 0]
    if first >= 0 and (not disc or min(disc) > first) and "</h1>" in h2[:first]:
        h2 = h2.replace("</h1>", '</h1><p class="adnote" style="font-size:14px;color:#5d6270;margin:6px 0 14px"><strong>Ad · affiliate links.</strong> '
                        'We may earn a commission if you buy through links on this page, at no extra cost to you. <a href="/affiliate-disclosure.html">How we make money</a>.</p>', 1)
    if h2 != h: open(fp, "w", encoding="utf-8").write(h2)
_tracked = 0
for d in ("guides", "deals", "p"):
    dd = os.path.join(ROOT, d)
    if not os.path.isdir(dd): continue
    for f in os.listdir(dd):
        if f.endswith(".html"):
            _track(os.path.join(dd, f), (d[0] + "-" + f[:-5])); _tracked += 1
_track(os.path.join(ROOT, "404.html"), "404")
print("click tracking added to", _tracked, "pages")

# ---- /go/<retailer>/ referral counters (non-affiliate retailers) ----
from urllib.parse import urlparse as _up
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
        '<style>body{font:18px system-ui,sans-serif;display:grid;place-items:center;height:90vh;color:#161a33}</style></head><body>'
        '<p>Taking you to ' + html.escape(rn) + '…</p><script>(function(){var ok=' + allowed + ';var u;'
        'try{u=new URL(decodeURIComponent(location.hash.slice(1)))}catch(e){}'
        'if(!u||u.protocol!=="https:"||ok.indexOf(u.hostname)<0){location.replace("/");return}'
        'setTimeout(function(){location.replace(u.href)},450)})();</script></body></html>')
print("go pages:", len(_hosts))

# ---- llms.txt: seo.py writes it before this script rebuilds the pages, so refresh guide/deals page titles now ----
_llms = os.path.join(ROOT, "llms.txt")
if os.path.exists(_llms):
    def _ltitle(m):
        fp = os.path.join(ROOT, m.group(2))
        try: t = re.search(r"<title>(.*?) – Under a Ton</title>", open(fp, encoding="utf-8").read())
        except Exception: return m.group(0)
        return f"- [{t.group(1)}](https://underaton.co.uk/{m.group(2)})" if t else m.group(0)
    _lt = open(_llms, encoding="utf-8").read()
    _lt2 = re.sub(r"^- \[(.*?)\]\(https://underaton\.co\.uk/((?:guides|deals)/[^)]+\.html)\)$", _ltitle, _lt, flags=re.M)
    if _lt2 != _lt: open(_llms, "w", encoding="utf-8").write(_lt2)

# ---- llms.txt: guides and shop pages with a one-line summary each (indexable pages only) ----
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
    _lt = re.sub(r"## Guides\n.*?\n\n", lambda m: _section("Guides", "guides") + "\n", _lt, flags=re.S)
    _lt = re.sub(r"## Deals by retailer\n.*?\n\n", lambda m: _section("Gift ideas by shop", "deals") + "\n", _lt, flags=re.S)
    open(_llms, "w", encoding="utf-8").write(_lt)

# ---- sitemap.xml: indexable pages only, lastmod = the day each page's content last changed (tools/data/lastmod.json) ----
def _norm(fp):
    h = open(os.path.join(ROOT, fp), encoding="utf-8").read()
    h = re.sub(r"<time[^>]*>.*?</time>", "", h, flags=re.S)
    h = re.sub(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)?", "", h)
    for t in {upd_txt, now.strftime("%-d %B %Y")}: h = h.replace(t, "")
    import hashlib
    return hashlib.sha1(h.encode("utf-8")).hexdigest()
LM = data_load("lastmod.json", {})
_static = ["index.html", "how-we-check.html", "about.html", "partners.html", "contact.html", "affiliate-disclosure.html", "privacy.html", "terms.html"]
_cands = _static + ["guides/index.html"] + [u for u in dict.fromkeys(all_urls) if u not in NOINDEX_PATHS]
_today = BUILD_DATE.isoformat()
sm_rows = []
for fp in _cands:
    if not os.path.exists(os.path.join(ROOT, fp)) or _meta(fp) is None: continue
    hsh = _norm(fp)
    if LM.get(fp, {}).get("h") != hsh: LM[fp] = {"h": hsh, "d": _today}
    loc = "" if fp == "index.html" else ("guides/" if fp == "guides/index.html" else fp)
    sm_rows.append(f"  <url><loc>https://underaton.co.uk/{loc}</loc><lastmod>{LM[fp]['d']}</lastmod></url>\n")
data_save("lastmod.json", {k: v for k, v in LM.items() if k in _cands})
open(os.path.join(ROOT, "sitemap.xml"), "w").write('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + "".join(sm_rows) + "</urlset>\n")
print("sitemap:", len(sm_rows), "urls")
