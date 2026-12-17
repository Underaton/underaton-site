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
    a, b = f"<!--SSR:{name}-->", f"<!--/SSR:{name}-->"
    if a not in src: raise SystemExit(f"marker {name} missing in index.html")
    return re.sub(re.escape(a) + r".*?" + re.escape(b), lambda m: a + content + b, src, flags=re.S)
def short_date(iso):
    try: return _pt(iso).strftime("%-d %b")
    except Exception: return ""

# ---- static gift grid (JS replaces it on load) ----
cards = []
for x in top:
    off = pct(x); link = aff(x); star = "*" if "awin1.com" in link else ""; st = stale(x)
    wasl = (f'<span class="wasl">{html.escape(x["retailer"])}’s own was-price, checked {short_date(x.get("checked"))}</span>' if off and x.get("checked") else "")
    cards.append(f'<article class="deal ssr"><div class="dbody"><h3>{html.escape(x["title"])}</h3><p class="small">{html.escape(x["retailer"])}</p>'
                 + ("" if st else
                    f'<div class="price"><span class="now">{money(x["price"])}</span>'
                    + (f'<span class="was">{money(x["was"])}</span><span class="save">{off}% off</span>{wasl}' if off else "")
                    + '</div>'
                    + (f'<p class="chk">Price check: {html.escape(CHECKS[x["id"]])}</p>' if CHECKS.get(x.get("id")) else ""))
                 + f'<a class="cta" {cta_attrs(link, "home")} target="_blank" rel="sponsored noopener noreferrer">{html.escape(see_price(x)) if st else "See it at " + html.escape(x["retailer"])}{star}</a>'
                 + (f'<a class="share" href="/{PAGES[x["id"]]}">Compare prices &amp; ratings</a>' if x.get("id") in PAGES else "")
                 + '</div></article>')
grid = "".join(cards) or "<p>Today's gifts land at 7am.</p>"

# ---- FAQ (visible + structured) ----
best = deals[0] if deals else None
faqs = [
    ("What is Under a Ton?", "Under a Ton brings the UK's most-wanted gifts together in one place. Every morning we search big UK shops such as Goldsmiths, John Lewis, Argos and TG Jones for beautiful, desirable gifts at their most tempting moment, then sort them by budget, by who they're for and by occasion, so you can find the right gift in a few clicks. Every price is checked on the shop's own website."),
    ("What are the best gifts under £100 today?", (f"On {upd_txt}, the biggest reduction is {best['title']} at {best['retailer']} for {money(best['price'])} (was {money(best['was'])}, {pct(best)}% off). We're listing {len(deals)} deals in total: {tiers[20]} under £20, {tiers[50]} from £20 to £50 and {tiers[100]} from £50 to £100.") if best and pct(best) else "New gifts are checked and added every morning."),
    ("Are the discounts genuine?", "We only list an item when the retailer's own website shows a higher price it actually charged before. We don't use 'worth' values on gift sets, and we don't publish voucher codes we aren't authorised to share. Every deal also shows our Real deal check: how many times we've checked the price since we first spotted it, and whether it has changed."),
    ("Where do I buy the deals?", "Directly from the retailer. Every link takes you to the retailer's website, so their prices, delivery, returns and Christmas returns policies apply."),
    ("When is Black Friday 2026?", "Black Friday 2026 is Friday 27 November, and Cyber Monday is Monday 30 November. See our Black Friday 2026 guide for dates and tips."),
    ("How does Under a Ton make money?", "Some links are affiliate links. If you buy, the retailer may pay us a small commission at no extra cost to you. It never changes which deals we list or the price you pay."),
]
faq_html = ('<section class="block wrap faqsec" id="faq"><div class="sechead"><h2>Questions, answered</h2><p>Last checked ' + html.escape(upd_txt) + '</p></div>'
            + "".join(f'<details><summary>{html.escape(q)}</summary><p>{html.escape(a)}</p></details>' for q, a in faqs)
            + '<p class="small">More: <a href="/guides/january-sales-2027.html">January sales 2027</a> · <a href="/guides/black-friday-2026-uk.html">Black Friday 2026 dates and tips</a> · <a href="/guides/christmas-last-order-dates-2026.html">Christmas last order dates 2026</a> · <a href="/guides/">All gift guides</a></p></section>')

ld = {"@context": "https://schema.org", "@graph": [
    {"@type": "Organization", "@id": "https://underaton.co.uk/#org", "name": "Under a Ton", "url": "https://underaton.co.uk/", "logo": "https://underaton.co.uk/img/logo.png",
     "email": "hello@underaton.co.uk", "description": "Hand-picked gifts from the UK's best shops, brought together in one place, with prices checked every morning.",
     "areaServed": "GB", "sameAs": [u for u in [(settings.get("social") or {}).get(k) for k in ("instagram", "threads", "tiktok", "youtube", "pinterest")] if u]},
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
               + json.dumps({"checks": {k: v for k, v in CHECKS.items() if k not in STALE_IDS}, "pages": PAGES}, ensure_ascii=False).replace("</", "<\\/") + "</script>")

p = os.path.join(ROOT, "index.html"); src = open(p, encoding="utf-8").read()
src = sub(src, "LD", ld_html)
src = sub(src, "GRID", grid)
src = sub(src, "FAQ", faq_html)
src = sub(src, "UPDATED", f'Updated {html.escape(upd_txt)}')
src = sub(src, "CHECKS", checks_html)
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
     "> UK deals site listing genuine reductions under £100 (in £20, £50 and £100 tiers) from major UK retailers. Every price is checked on the retailer's own website every morning. Visitors buy directly from the retailer; some links are affiliate links.", "",
     f"Last updated: {upd_txt}. Live deals: {len(deals)} ({tiers[20]} under £20, {tiers[50]} £20–£50, {tiers[100]} £50–£100).", "",
     "Real deal check: every listed deal is re-checked on the retailer's site at least daily; each deal shows how many times it has been checked since first spotted and whether its price changed. Method: https://underaton.co.uk/how-we-check.html", "",
     "Editorial rules: a deal is listed only when the retailer itself shows a higher price it actually charged before; no 'worth' values; no unauthorised voucher codes; all posts and pages disclose affiliate links.", "",
     "## Key pages", "- [Home: all of today's deals](https://underaton.co.uk/)", "- [Gift guides index](https://underaton.co.uk/guides/)",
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
