#!/usr/bin/env python3
"""OpenShelf daily catalog builder.

Fetches public-domain / openly licensed items from free sources, appends new
ones to data/catalog.json (deduplicated), and builds the static site into
dist/ with category pages, item pages, sitemap.xml and robots.txt.

Free sources only. No paid tool. Items link to their source; files are not
hosted here. License badges come from source metadata; when a license is not
confirmed the item is labelled "check source".
"""
import hashlib
import html
import json
import re
import shutil
import sys
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
DIST = ROOT / "dist"
SITE = "https://openshelf-free.pages.dev"
UA = {"User-Agent": "OpenShelfCatalog/1.0 (+https://openshelf-free.pages.dev)"}

TOPICS = [
    "nature", "city", "ocean", "mountain", "animal", "food", "travel",
    "architecture", "space", "forest", "river", "village", "market",
    "festival", "music", "dance", "history", "science", "sport", "art",
    "piano", "guitar", "folk", "jazz", "rain", "bird", "flower", "night",
    "sunset", "winter", "desert", "island", "bridge", "train", "book",
]


def fetch_json(url, timeout=30):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def slugify(title, url):
    base = re.sub(r"[^a-z0-9]+", "-", (title or "item").lower()).strip("-")[:60] or "item"
    return base + "-" + hashlib.sha1(url.encode()).hexdigest()[:8]


def archive_items(collection, kind, rows, page):
    q = urllib.parse.quote(f"collection:{collection} AND mediatype:(movies OR audio)")
    fields = "&".join(f"fl[]={f}" for f in
                       ["identifier", "title", "year", "creator", "licenseurl", "description", "downloads"])
    url = (f"https://archive.org/advancedsearch.php?q={q}&{fields}"
           f"&sort%5B%5D=downloads+desc&rows={rows}&page={page}&output=json")
    docs = (fetch_json(url).get("response") or {}).get("docs") or []
    items = []
    for x in docs:
        ident = x.get("identifier")
        if not ident or not x.get("title"):
            continue
        creator = x.get("creator")
        if isinstance(creator, list):
            creator = ", ".join(creator)
        desc = x.get("description") or ""
        if isinstance(desc, list):
            desc = " ".join(desc)
        items.append({
            "kind": kind,
            "title": str(x["title"]).strip(),
            "creator": creator or "",
            "year": str(x.get("year") or ""),
            "license": x.get("licenseurl") or "",
            "source": "Internet Archive",
            "url": f"https://archive.org/details/{ident}",
            "thumb": f"https://archive.org/services/img/{ident}",
            "description": re.sub(r"<[^>]+>", " ", str(desc))[:400].strip(),
        })
    return items


def openverse_items(kind, topic, rows=20):
    endpoint = "images" if kind == "image" else "audio"
    params = urllib.parse.urlencode(
        {"q": topic, "page_size": rows, "license_type": "commercial"})
    j = fetch_json(f"https://api.openverse.org/v1/{endpoint}/?{params}")
    items = []
    for x in j.get("results") or []:
        url = x.get("foreign_landing_url") or x.get("url")
        if not url or not x.get("title"):
            continue
        items.append({
            "kind": kind,
            "title": str(x["title"]).strip(),
            "creator": x.get("creator") or "",
            "year": "",
            "license": x.get("license") or "",
            "source": "Openverse" + (f" / {x['source']}" if x.get("source") else ""),
            "url": url,
            "thumb": (x.get("thumbnail") or x.get("url") or "") if kind == "image" else "",
            "audio": x.get("url") or "" if kind == "music" else "",
            "attribution": x.get("attribution") or "",
            "description": f"Free {kind} about {topic}, openly licensed for commercial use with credit where required.",
        })
    return items


def license_label(license_value):
    l = str(license_value or "").lower()
    if "cc0" in l or "publicdomain" in l or "pdm" in l:
        return "Public domain / CC0"
    if "by-nc-nd" in l or "by-nd-nc" in l:
        return "Non-commercial · no derivatives"
    if "by-nc-sa" in l:
        return "Non-commercial · credit + share alike"
    if "by-nc" in l:
        return "Non-commercial only"
    if "by-nd" in l:
        return "CC BY-ND · credit, no derivatives"
    if "by-sa" in l:
        return "CC BY-SA · credit + share alike"
    if l == "by" or "/by" in l or "by/" in l:
        return "CC BY · credit required"
    if l:
        return "License: " + l.upper()
    return "Check source license"


UNWANTED_TITLE = re.compile(
    r"^(LL-Q\d+|[a-z]{2}(?:-[a-z]{2})?-[a-z]+$)|loquax|"
    r"\b(sex|sexual|erotic|erotikon|seduction|porn|adult|nude|nudist|naked|rape|"
    r"child molester|training bra|16 year old girls|disturbed children|"
    r"nazi|hitler|white power|kkk)\b", re.I)


def unwanted(item):
    """Keep out pronunciation records, sensitive titles and unknown licenses."""
    return (not str(item.get("license") or "").strip()
            or bool(UNWANTED_TITLE.search(str(item.get("title") or ""))))


def title_key(item):
    title = re.sub(r"\W+", " ", str(item.get("title") or "").lower()).strip()
    if item.get("kind") in ("film", "book"):
        return (item.get("kind"), title)
    return (item.get("kind"), title, str(item.get("creator") or "").lower().strip())


def clean_catalog(catalog):
    """Remove unwanted items and duplicate titles, keeping the richest record."""
    best = {}
    order = []
    for item in catalog:
        if unwanted(item):
            continue
        key = title_key(item)
        score = (bool(item.get("thumb")), bool(item.get("creator")),
                 bool(item.get("year")), len(str(item.get("description") or "")))
        if key not in best:
            best[key] = (score, item)
            order.append(key)
        elif score > best[key][0]:
            best[key] = (score, item)
    return [best[key][1] for key in order]


KIND_META = {
    "film": ("Films", "🎬", "free-movies",
             "Free Movies to Watch Legally",
             "Watch classic public-domain and openly licensed movies free, with a clear license badge on every film. No sign-up."),
    "music": ("Music", "🎵", "free-music",
              "Free Music & Sound for Videos",
              "Copyright-free and openly licensed music and sound you can use in videos, with license badges and credit text."),
    "image": ("Images", "🖼️", "free-images",
              "Free Images for Commercial Use",
              "Openly licensed images for websites, videos and design, filtered for commercial use with clear credit rules."),
    "book": ("Books & Audiobooks", "📚", "free-books",
             "Free Books & Audiobooks",
             "Read and listen to public-domain books and audiobooks free, from classic literature to history."),
}


KIND_ICONS = {
    "film": '<svg aria-hidden="true"><use href="#icon-film"></use></svg>',
    "music": '<svg aria-hidden="true"><use href="#icon-music"></use></svg>',
    "image": '<svg aria-hidden="true"><use href="#icon-image"></use></svg>',
    "book": '<svg aria-hidden="true"><use href="#icon-book"></use></svg>',
}


def card(item, prefix=""):
    label = license_label(item.get("license"))
    warn = " warn" if "Check" in label or "Non-commercial" in label else ""
    kind_label = KIND_META[item["kind"]][0]
    icon = KIND_ICONS[item["kind"]]
    attribution = item.get("attribution") or (
        f"{item['title']} — {item.get('creator') or 'Unknown creator'} · "
        f"Source: {item['source']} · License: {label} · {item['url']}")
    media = (f'<div class="card-media"><img loading="lazy" width="640" height="360" '
             f'src="{html.escape(item["thumb"])}" alt="{html.escape(item["title"])}">'
             f'<span class="kind-tag">{icon}{html.escape(kind_label)}</span></div>'
             if item.get("thumb") else
             f'<div class="card-media"><div class="noimg" aria-hidden="true">{icon}</div>'
             f'<span class="kind-tag">{icon}{html.escape(kind_label)}</span></div>')
    return f"""<article class="card kind-{item['kind']}">{media}<div class="body">
<span class="badge{warn}">{html.escape(kind_label)} · {html.escape(label)}</span>
<h3><a class="card-link" href="{prefix}item/{item['slug']}.html">{html.escape(item['title'])}</a></h3>
<p class="meta">{html.escape(item.get('creator') or '')}{' · ' + html.escape(item['year']) if item.get('year') else ''}<br>Source: {html.escape(item['source'])}</p>
<p class="meta credit-line">Credit: {html.escape(item.get('creator') or 'Unknown creator')} · {html.escape(item['source'])} · {html.escape(label)}</p>
<div class="actions"><a class="open" href="{prefix}item/{item['slug']}.html">Details</a>
<a class="copy" href="{html.escape(item['url'])}" target="_blank" rel="noopener">Open source</a></div>
</div></article>"""


def page(title, description, body, canonical):
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)} | OpenShelf</title>
<meta name="description" content="{html.escape(description)}">
<link rel="canonical" href="{canonical}">
<meta property="og:title" content="{html.escape(title)} | OpenShelf">
<meta property="og:description" content="{html.escape(description)}">
<meta property="og:type" content="website">
<meta property="og:url" content="{canonical}">
<meta property="og:image" content="{SITE}/og.svg">
<meta name="twitter:card" content="summary_large_image">
<meta name="robots" content="index,follow,max-image-preview:large">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;600;700;800;900&family=Noto+Sans+Bengali:wght@400;600;700;800&display=swap" rel="stylesheet">
<link rel="stylesheet" href="/styles.css">
<script>if(localStorage.theme)document.documentElement.dataset.theme=localStorage.theme</script></head><body>
<svg class="svg-sprite" aria-hidden="true"><symbol id="icon-film" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="5" width="18" height="14" rx="3"/><path d="m10 9 5 3-5 3Z"/></symbol><symbol id="icon-music" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 18V5l10-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="16" cy="16" r="3"/></symbol><symbol id="icon-image" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="5" width="18" height="14" rx="3"/><circle cx="9" cy="10" r="2"/><path d="m5 19 5-5 3 3 2-2 4 4"/></symbol><symbol id="icon-book" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20V4H6.5A2.5 2.5 0 0 0 4 6.5Z"/><path d="M4 19.5A2.5 2.5 0 0 0 6.5 22H20v-5"/></symbol></svg>
<a class="skip-link" href="#main">Skip to content</a>
<header class="topbar">
<a class="brand" href="/"><span class="brand-mark" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a15 15 0 0 1 0 18M12 3a15 15 0 0 0 0 18"/></svg></span><span>OpenShelf</span></a>
<nav id="mainNav" class="main-nav" aria-label="Main navigation"><a href="/">Home</a><a href="/free-movies/">Free Movies</a><a href="/free-music/">Free Music</a><a href="/free-images/">Free Images</a><a href="/free-books/">Free Books</a><a href="/browse/">Browse All</a><a href="/collections/">Collections</a></nav>
<div class="header-actions">
<button id="themeToggle" type="button" aria-label="Dark mode" aria-pressed="false"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12.8A9 9 0 1 1 11.2 3 7 7 0 0 0 21 12.8Z"/></svg></button>
<button id="langToggle" type="button">বাংলা</button>
<button class="burger" id="burger" type="button" aria-label="Menu" aria-controls="mainNav" aria-expanded="false"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" aria-hidden="true"><path d="M4 7h16M4 12h16M4 17h16"/></svg></button>
</div></header>
<main id="main">{body}</main>
<footer>
<nav aria-label="Footer navigation"><a href="/free-movies/">Free Movies</a><a href="/free-music/">Free Music</a><a href="/free-images/">Free Images</a><a href="/free-books/">Free Books</a><a href="/browse/">Browse All</a><a href="/collections/">Collections</a><a href="/about/">About</a><a href="/licenses/">Licenses</a><a href="/privacy/">Privacy</a><a href="/terms/">Terms</a><a href="/contact/">Contact</a></nav>
<p>OpenShelf · Free for everyone · Public-domain and openly licensed works, linked to their sources. Verify the license on the source page before commercial use.</p></footer>
<script>
const burger=document.getElementById('burger'),mainNav=document.getElementById('mainNav');
burger.addEventListener('click',()=>{{const open=mainNav.classList.toggle('open');burger.setAttribute('aria-expanded',String(open));}});
mainNav.addEventListener('click',e=>{{if(e.target.closest('a')){{mainNav.classList.remove('open');burger.setAttribute('aria-expanded','false');}}}});
const themeToggle=document.getElementById('themeToggle');
const moonIcon='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12.8A9 9 0 1 1 11.2 3 7 7 0 0 0 21 12.8Z"/></svg>';
const sunIcon='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>';
function syncThemeButton(){{const dark=document.documentElement.dataset.theme==='dark';themeToggle.innerHTML=dark?sunIcon:moonIcon;themeToggle.setAttribute('aria-pressed',String(dark));themeToggle.setAttribute('aria-label',dark?'Light mode':'Dark mode');}}
syncThemeButton();
themeToggle.addEventListener('click',()=>{{const next=document.documentElement.dataset.theme==='dark'?'light':'dark';document.documentElement.dataset.theme=next;localStorage.theme=next;syncThemeButton();}});
let lang='en';
document.getElementById('langToggle').addEventListener('click',e=>{{lang=lang==='en'?'bn':'en';document.documentElement.lang=lang;document.querySelectorAll('[data-en]').forEach(el=>el.textContent=el.dataset[lang]);e.target.textContent=lang==='en'?'বাংলা':'English';}});
document.addEventListener('error',e=>{{const img=e.target;if(img instanceof HTMLImageElement){{img.classList.add('is-broken');img.closest('.card-media')?.classList.add('is-broken');}}}},true);
</script>
</body></html>"""


COLLECTIONS = [
    ("classic-movies", "Classic Movies to Watch Free", "film", r"chaplin|keaton|casablanca|metropolis|nosferatu|wizard|king kong|dracula|frankenstein",
     "Start with famous public-domain and openly licensed classics. Open any title to see its creator, source and license before watching."),
    ("family-movies", "Family-Friendly Free Movies", "film", r"cartoon|animation|adventure|jungle|alice|oz|treasure|pirate|robin hood",
     "Adventure, animation and storybook titles selected from the free movie shelf for an easy family movie night."),
    ("music-for-videos", "Free Music for Videos", "music", r"piano|guitar|jazz|folk|ambient|instrumental|soundtrack|beat",
     "Music and sound for creators. Check each badge: some tracks need credit, and non-commercial tracks must not be used to earn money."),
    ("nature-sounds", "Nature Sounds and Calm Audio", "music", r"rain|ocean|river|forest|bird|night|wind|nature|water",
     "Rain, water, forest and night sounds for focus, sleep, study and video backgrounds, each linked to its original source."),
    ("free-images-for-design", "Free Images for Websites and Design", "image", r"city|architecture|nature|travel|food|market|bridge|mountain|ocean",
     "Openly licensed images for websites, thumbnails and design. The credit line and license stay visible on every card."),
    ("space-and-science", "Space and Science Collection", None, r"space|moon|mars|planet|star|science|nasa|earth|cosmos",
     "Space films, science images, books and sounds gathered from public-domain and openly licensed sources."),
    ("sherlock-holmes", "Sherlock Holmes Books and Audiobooks", "book", r"sherlock|holmes|conan doyle",
     "Detective stories and audiobook recordings featuring Sherlock Holmes, ready to read or listen to from the source."),
    ("classic-literature", "Classic Literature and Audiobooks", "book", r"pride|alice|treasure|frankenstein|dracula|moby|great expectations|jane eyre|wuthering|odyssey",
     "Well-known classic books and LibriVox audiobooks, with source and license information on every item page."),
    ("history-collection", "History Films, Books and Images", None, r"history|ancient|rome|egypt|war|revolution|century|empire",
     "History across film, books, images and sound. Historical works may contain difficult subjects, so read the item page first."),
    ("classic-comedy", "Classic Comedy Films", "film", r"chaplin|keaton|comedy|laurel|hardy|buster|charlie",
     "Chaplin, Keaton and other classic comedy from public-domain and openly licensed sources."),
]

TRUST_PAGES = {
    "about": ("About OpenShelf", "What OpenShelf is and how it works.", """<h1>About OpenShelf</h1>
<p>OpenShelf gathers public-domain and openly licensed movies, music, images, books and audiobooks in one searchable place.</p>
<p>Files stay with their original sources, including Internet Archive, Openverse and LibriVox. OpenShelf links to those sources and shows the creator, source and license information available for each item.</p>
<p>The goal is simple: help everyone watch, read, listen and create legally, without sign-up.</p>"""),
    "licenses": ("Licenses and Safe Use", "How to understand OpenShelf license badges.", """<h1>Licenses and safe use</h1>
<ul><li><strong>Public domain / CC0:</strong> generally no copyright conditions.</li>
<li><strong>CC BY:</strong> credit the creator.</li>
<li><strong>CC BY-SA:</strong> credit the creator and share adaptations under the same license.</li>
<li><strong>CC BY-ND:</strong> credit the creator and do not share changed versions.</li>
<li><strong>Non-commercial:</strong> do not use the work to earn money.</li></ul>
<p>Copyright terms differ by country and source metadata can be wrong. Always open the source page and verify the license before commercial use.</p>"""),
    "privacy": ("Privacy", "OpenShelf privacy information.", """<h1>Privacy</h1>
<p>OpenShelf does not require an account and does not ask visitors for payment details.</p>
<p>Cloudflare Web Analytics may count page views, visits, country, device type and referring site so the owner can understand whether the site is being used. OpenShelf does not sell visitor information.</p>
<p>When you open an item, you leave OpenShelf and the source website's own privacy rules apply.</p>"""),
    "terms": ("Terms of Use", "OpenShelf terms of use.", """<h1>Terms of use</h1>
<p>OpenShelf is a link directory for public-domain and openly licensed works. It does not host the listed media files.</p>
<p>You are responsible for checking the license and local law before reusing any work, especially for commercial use.</p>
<p>Items may be corrected or removed when a source, license or rights problem is reported.</p>"""),
    "contact": ("Contact and Report a Problem", "Contact OpenShelf or report a rights problem.", """<h1>Contact and report a problem</h1>
<p>Found a wrong license, broken link, sensitive item or rights problem?</p>
<p><a class="open source-button" href="https://github.com/mdkayumm/openshelf-free/issues/new" target="_blank" rel="noopener">Report it on GitHub</a></p>
<p>Please include the OpenShelf item address and the source address. Reported items will be checked and corrected or removed when needed.</p>"""),
}


def collection_items(catalog, kind, pattern, limit=48):
    rx = re.compile(pattern, re.I)
    chosen = [i for i in reversed(catalog)
              if (not kind or i["kind"] == kind)
              and rx.search(i["title"] + " " + str(i.get("creator") or "") + " " + str(i.get("description") or ""))]
    if len(chosen) < 12 and kind:
        chosen += [i for i in reversed(catalog) if i["kind"] == kind and i not in chosen]
    return chosen[:limit]


def build(catalog):
    catalog = clean_catalog(catalog)
    if DIST.exists():
        shutil.rmtree(DIST)
    DIST.mkdir(parents=True)
    for name in ["index.html", "styles.css", "app.js", "og.svg"]:
        shutil.copy(ROOT / name, DIST / name)
    slim = [{k: i.get(k, "") for k in
             ["kind", "title", "creator", "year", "license", "source", "url", "thumb", "slug"]}
            for i in reversed(catalog)]
    (DIST / "catalog.json").write_text(
        json.dumps(slim, ensure_ascii=False), encoding="utf-8")

    latest_added = max((str(i.get("added") or "2026-12-13") for i in catalog), default="2026-12-13")
    urls = [(SITE + "/", latest_added)]
    # Category landing pages (search entry points)
    for kind, (label, icon, path, heading, intro) in KIND_META.items():
        items = [i for i in reversed(catalog) if i["kind"] == kind]
        folder = DIST / path
        folder.mkdir()
        body = f"""<section class="hero"><p class="eyebrow">Free to explore · License shown · No sign-up</p>
<h1>{html.escape(heading)}</h1><p class="sub">{html.escape(intro)}</p>
<p class="sub">{len(items)} items and growing every day.</p></section>
<section class="grid category-grid" id="categoryGrid">{''.join(card(i, '/') for i in items)}</section>
<p class="more-wrap"><button class="open show-more category-more" type="button" hidden>Show more</button></p>
<script>
(() => {{
  const cards=[...document.querySelectorAll('#categoryGrid .card')];
  const button=document.querySelector('.category-more');
  let shown=60;
  function apply() {{
    cards.forEach((card,index)=>card.classList.toggle('hidden-card',index>=shown));
    button.hidden=shown>=cards.length;
  }}
  button.addEventListener('click',()=>{{shown+=60;apply();}});
  apply();
}})();
</script>"""
        (folder / "index.html").write_text(
            page(heading, intro, body, f"{SITE}/{path}/"), encoding="utf-8")
        urls.append((f"{SITE}/{path}/", max((str(i.get("added") or "2026-12-13") for i in items), default=latest_added)))

    # Item pages
    item_dir = DIST / "item"
    item_dir.mkdir()
    for item in catalog:
        label = license_label(item.get("license"))
        kind_label = KIND_META[item["kind"]][0]
        attribution = item.get("attribution") or (
            f"{item['title']} — {item.get('creator') or 'Unknown creator'} · "
            f"Source: {item['source']} · License: {label} · {item['url']}")
        warn = " warn" if "Check" in label or "Non-commercial" in label else ""
        media = (f'<div class="item-media"><img width="960" height="540" src="{html.escape(item["thumb"])}" '
                 f'alt="{html.escape(item["title"])}"></div>'
                 if item.get("thumb") else
                 f'<div class="item-media"><div class="noimg" aria-hidden="true">{KIND_ICONS[item["kind"]]}</div></div>')
        player = (f'<p><audio controls preload="none" src="{html.escape(item["audio"])}"></audio></p>'
                  if item.get("audio") else "")
        related = [i for i in reversed(catalog)
                   if i["kind"] == item["kind"] and i["slug"] != item["slug"]][:8]
        body = f"""<section class="panel">
<nav class="breadcrumb" aria-label="Breadcrumb"><a href="/">Home</a><span aria-hidden="true">›</span><a href="/{KIND_META[item['kind']][2]}/">{kind_label}</a><span aria-hidden="true">›</span><span aria-current="page">{html.escape(item['title'])}</span></nav>
<div class="itemwrap">
<div>{media}{player}</div>
<div class="item-details">
<h1>{html.escape(item['title'])}</h1>
<p><span class="badge{warn}">{html.escape(label)}</span></p>
<p class="meta">Creator: {html.escape(item.get('creator') or 'Unknown')}{' · Year: ' + html.escape(item['year']) if item.get('year') else ''}<br>
Source: {html.escape(item['source'])}</p>
<p>{html.escape(item.get('description') or '')}</p>
<p><a class="open source-button" href="{html.escape(item['url'])}" target="_blank" rel="noopener">Open at source — watch / read / listen / download</a></p>
<h2>Credit text</h2><p class="credit">{html.escape(attribution)}</p>
<p class="note">Copyright terms differ by country. Verify the license on the source page before commercial use.</p>
</div></div>
</section>
<section class="panel"><div class="section-head"><h2>More like this</h2></div>
<div class="grid">{''.join(card(i, '/') for i in related)}</div></section>"""
        desc = (item.get("description") or
                f"{item['title']} — free {kind_label.lower()} on OpenShelf, {label}.")[:155]
        (item_dir / f"{item['slug']}.html").write_text(
            page(item["title"], desc, body, f"{SITE}/item/{item['slug']}.html"),
            encoding="utf-8")
        urls.append((f"{SITE}/item/{item['slug']}.html", str(item.get("added") or "2026-12-13")))

    # Browse-all page: every item, searchable in the browser
    browse = DIST / "browse"; browse.mkdir()
    counts = {k: sum(1 for i in catalog if i["kind"] == k) for k in KIND_META}
    body = f"""<section class="hero"><p class="eyebrow">Free to explore · License shown · No sign-up</p>
<h1>Browse everything on OpenShelf</h1>
<p class="sub">{len(catalog)} free items: {counts['film']} movies, {counts['music']} music &amp; sound, {counts['image']} images, {counts['book']} books &amp; audiobooks. New items are added every day.</p>
<button id="filterToggle" class="filter-toggle" type="button" aria-controls="browseControls" aria-expanded="false">Search &amp; filter</button>
<div id="browseControls" class="browse-controls">
<label class="visually-hidden" for="q">Search all free items</label>
<input id="q" type="search" placeholder="Search {len(catalog)} free items...">
<label class="visually-hidden" for="kind">Choose a category</label>
<select id="kind"><option value="">All kinds</option><option value="film">Movies</option><option value="music">Music</option><option value="image">Images</option><option value="book">Books</option></select>
<button id="filterClose" class="filter-close" type="button">Show results</button>
</div>
<p class="sub" id="count" aria-live="polite"></p></section><section class="grid" id="grid"></section>
<p class="more-wrap"><button id="more" class="open show-more" type="button">Show more</button></p>
<script>
let all=[],shown=60;
const grid=document.getElementById('grid'),q=document.getElementById('q'),kind=document.getElementById('kind'),count=document.getElementById('count');
const kindLabels={{film:'Films',music:'Music',image:'Images',book:'Books & Audiobooks'}};
const kindIcons={{
  film:'<svg aria-hidden="true"><use href="#icon-film"></use></svg>',
  music:'<svg aria-hidden="true"><use href="#icon-music"></use></svg>',
  image:'<svg aria-hidden="true"><use href="#icon-image"></use></svg>',
  book:'<svg aria-hidden="true"><use href="#icon-book"></use></svg>'
}};
function esc(t){{return String(t||'').replace(/[&<>"']/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]))}}
function licenseBadge(license) {{
  const l = String(license || "").toLowerCase();
  if (l.includes("cc0") || l.includes("publicdomain") || l.includes("pdm")) return ["PUBLIC DOMAIN / CC0", ""];
  if (l === "by" || l.includes("by/") || l.includes("/by")) return ["CC BY · CREDIT REQUIRED", ""];
  if (l.includes("by-sa")) return ["CC BY-SA · CREDIT + SHARE ALIKE", ""];
  if (l.includes("by-nc")) return ["NON-COMMERCIAL ONLY", "warn"];
  if (l) return [("LICENSE: " + l).toUpperCase(), ""];
  return ["CHECK SOURCE LICENSE", "warn"];
}}
function filtered(){{const t=q.value.toLowerCase();return all.filter(i=>(!kind.value||i.kind===kind.value)&&(!t||(i.title+' '+(i.creator||'')).toLowerCase().includes(t)))}}
function render(){{
  const f=filtered();count.textContent=f.length+' items found';
  grid.innerHTML=f.slice(0,shown).map(i=>{{
    const badge=licenseBadge(i.license),label=kindLabels[i.kind]||i.kind,icon=kindIcons[i.kind]||kindIcons.image;
    const credit=(i.creator||'Unknown creator')+' · '+i.source+' · '+badge[0];
    const media=i.thumb
      ? '<div class="card-media"><img loading="lazy" width="640" height="360" src="'+esc(i.thumb)+'" alt="'+esc(i.title)+'"><span class="kind-tag">'+icon+esc(label)+'</span></div>'
      : '<div class="card-media"><div class="noimg" aria-hidden="true">'+icon+'</div><span class="kind-tag">'+icon+esc(label)+'</span></div>';
    return '<article class="card kind-'+esc(i.kind)+'">'+media+'<div class="body">'
      +'<span class="badge '+badge[1]+'">'+esc(label)+' · '+esc(badge[0])+'</span>'
      +'<h3><a class="card-link" href="/item/'+esc(i.slug)+'.html">'+esc(i.title)+'</a></h3>'
      +'<p class="meta">'+esc(i.creator||'')+(i.year?' · '+esc(i.year):'')+'<br>Source: '+esc(i.source)+'</p>'
      +'<p class="meta credit-line">Credit: '+esc(credit)+'</p>'
      +'<div class="actions"><a class="open" href="/item/'+esc(i.slug)+'.html">Details</a>'
      +'<a class="copy" href="'+esc(i.url)+'" target="_blank" rel="noopener">Open source</a></div>'
      +'</div></article>';
  }}).join('');
  document.getElementById('more').hidden=shown>=f.length;
}}
fetch('/catalog.json').then(r=>r.json()).then(d=>{{all=d;render()}});
q.oninput=kind.onchange=()=>{{shown=60;render()}};
document.getElementById('more').onclick=()=>{{shown+=60;render()}};
const filterToggle=document.getElementById('filterToggle'),browseControls=document.getElementById('browseControls');
function setFilterOpen(open){{browseControls.classList.toggle('open',open);filterToggle.setAttribute('aria-expanded',String(open));if(open)q.focus();}}
filterToggle.addEventListener('click',()=>setFilterOpen(!browseControls.classList.contains('open')));
document.getElementById('filterClose').addEventListener('click',()=>setFilterOpen(false));
document.addEventListener('keydown',e=>{{if(e.key==='Escape')setFilterOpen(false);}});
</script>"""
    (browse / "index.html").write_text(page(
        "Browse All Free Movies, Music, Images and Books",
        f"Browse {len(catalog)} free public-domain and openly licensed movies, music, images, books and audiobooks on OpenShelf.",
        body, f"{SITE}/browse/"), encoding="utf-8")
    urls.append((f"{SITE}/browse/", latest_added))

    # Curated collections: useful entry points for visitors and search engines
    collections_dir = DIST / "collections"; collections_dir.mkdir()
    collection_cards = []
    for slug, title, kind, pattern, intro in COLLECTIONS:
        items = collection_items(catalog, kind, pattern)
        folder = collections_dir / slug; folder.mkdir()
        body = f"""<section class="hero"><p class="eyebrow">Curated collection</p>
<h1>{html.escape(title)}</h1><p class="sub">{html.escape(intro)}</p>
<p class="sub">{len(items)} selected items. Every card shows its source and license.</p></section>
<section class="grid">{''.join(card(i, '/') for i in items)}</section>
<p class="more-wrap"><a href="/collections/">See all collections</a> · <a href="/browse/">Browse everything</a></p>"""
        (folder / "index.html").write_text(page(title, intro, body, f"{SITE}/collections/{slug}/"), encoding="utf-8")
        urls.append((f"{SITE}/collections/{slug}/", max((str(i.get("added") or "2026-12-13") for i in items), default=latest_added)))
        collection_cards.append(f'<article class="card"><div class="body"><h3><a class="card-link" href="/collections/{slug}/">{html.escape(title)}</a></h3><p class="meta">{html.escape(intro)}</p><div class="actions"><a class="open" href="/collections/{slug}/">Open collection</a></div></div></article>')
    body = f"""<section class="hero"><p class="eyebrow">Start here</p><h1>Free collections</h1>
<p class="sub">Curated shelves for movies, music, images, books and audiobooks. Each item keeps its creator, source and license badge.</p></section>
<section class="grid">{''.join(collection_cards)}</section>"""
    (collections_dir / "index.html").write_text(page(
        "Free Collections of Movies, Music, Images and Books",
        "Curated public-domain and openly licensed collections on OpenShelf.",
        body, f"{SITE}/collections/"), encoding="utf-8")
    urls.append((f"{SITE}/collections/", latest_added))

    # Trust and rights pages
    for slug, (title, desc, content) in TRUST_PAGES.items():
        folder = DIST / slug; folder.mkdir()
        body = f'<section class="panel prose">{content}</section>'
        (folder / "index.html").write_text(page(title, desc, body, f"{SITE}/{slug}/"), encoding="utf-8")
        urls.append((f"{SITE}/{slug}/", "2026-12-24"))

    # Homepage: live counts + latest items, visible without searching
    home = (DIST / "index.html").read_text(encoding="utf-8")
    for kind_name, count in counts.items():
        home = home.replace(
            f'data-count="{kind_name}">…',
            f'data-count="{kind_name}">{count} free items', 1)
    # Latest additions: mix kinds, prefer commercial-use licences, and
    # keep sensitive titles off the homepage (items stay in the catalog).
    def homepage_ok(item):
        return not UNWANTED_TITLE.search(str(item.get("title") or "")) and not re.search(
            r"\bsexy\b", str(item.get("title") or ""), re.I)
    def commercial(item):
        return "nc" not in str(item.get("license") or "").lower()
    pools = {}
    for kind in ("film", "music", "book", "image"):
        recent = [i for i in reversed(catalog) if i["kind"] == kind and homepage_ok(i)]
        pools[kind] = [i for i in recent if commercial(i)] + [i for i in recent if not commercial(i)]
    picked = []
    seen_titles = set()
    while len(picked) < 24 and any(pools.values()):
        for kind in ("film", "music", "book", "image"):
            while pools[kind] and re.sub(r"\W+", " ", pools[kind][0]["title"].lower()).strip() in seen_titles:
                pools[kind].pop(0)
            if pools[kind] and len(picked) < 24:
                item = pools[kind].pop(0)
                seen_titles.add(re.sub(r"\W+", " ", item["title"].lower()).strip())
                picked.append(item)
    latest = "".join(card(i, "/") for i in picked)
    stats = f"""<section class="hero stats-band"><h2>Free to explore, with the license shown clearly</h2>
<p class="sub"><strong>{len(catalog)} items</strong> with new items added every day:
<a href="/free-movies/">{counts['film']} free movies</a> ·
<a href="/free-music/">{counts['music']} free music &amp; sound</a> ·
<a href="/free-images/">{counts['image']} free images</a> ·
<a href="/free-books/">{counts['book']} free books &amp; audiobooks</a></p>
<p><a class="open source-button" href="/browse/">Browse all {len(catalog)} free items</a></p></section>
<section class="latest-section"><h2>Latest additions</h2><div class="grid">{latest}</div>
<p class="more-wrap"><a href="/browse/">See everything →</a></p></section>"""
    if "</main>" in home:
        home = home.replace("</main>", stats + "</main>", 1)
        (DIST / "index.html").write_text(home, encoding="utf-8")

    sitemap = ['<?xml version="1.0" encoding="UTF-8"?>',
               '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    sitemap += [f"<url><loc>{u}</loc><lastmod>{modified}</lastmod></url>" for u, modified in urls]
    sitemap.append("</urlset>")
    (DIST / "sitemap.xml").write_text("\n".join(sitemap), encoding="utf-8")
    (DIST / "b6288f02a0f300f929afffbb76610982.txt").write_text("b6288f02a0f300f929afffbb76610982", encoding="utf-8")
    (DIST / "robots.txt").write_text(
        f"User-agent: *\nAllow: /\nSitemap: {SITE}/sitemap.xml\n", encoding="utf-8")
    return len(urls)


def indexnow_ping():
    """Tell Bing/Yandex about live pages (previous deploy). Never fails the run."""
    try:
        req = urllib.request.Request(SITE + "/sitemap.xml", headers={"User-Agent": "OpenShelf/1.0"})
        xml = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "ignore")
        urls = re.findall(r"<loc>([^<]+)</loc>", xml)[:10000]
        body = json.dumps({"host": "openshelf-free.pages.dev", "key": "b6288f02a0f300f929afffbb76610982",
                            "keyLocation": SITE + "/b6288f02a0f300f929afffbb76610982.txt", "urlList": urls}).encode()
        req = urllib.request.Request("https://api.indexnow.org/indexnow", data=body,
                                     headers={"Content-Type": "application/json; charset=utf-8"})
        print("indexnow", urllib.request.urlopen(req, timeout=30).status, len(urls))
    except Exception as e:
        print("indexnow skipped:", e)


def main():
    indexnow_ping()
    target = int(sys.argv[1]) if len(sys.argv) > 1 else 150
    DATA.mkdir(exist_ok=True)
    catalog_path = DATA / "catalog.json"
    state_path = DATA / "state.json"
    catalog = json.loads(catalog_path.read_text()) if catalog_path.exists() else []
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    catalog = clean_catalog(catalog)
    seen = {i["url"] for i in catalog}
    seen_titles = {title_key(i) for i in catalog}
    today = date.today().isoformat()
    added = []

    def take(items, limit):
        count = 0
        for item in items:
            if count >= limit or len(added) >= target:
                break
            if item["url"] in seen or title_key(item) in seen_titles or unwanted(item):
                continue
            item["slug"] = slugify(item["title"], item["url"])
            item["added"] = today
            seen.add(item["url"])
            seen_titles.add(title_key(item))
            added.append(item)
            count += 1
        return count

    jobs = [
        ("film", lambda p: archive_items("feature_films", "film", 60, p), 50),
        ("book", lambda p: archive_items("librivoxaudio", "book", 40, p), 30),
        ("music", lambda p: archive_items("netlabels", "music", 40, p), 30),
    ]
    for kind, fetch, limit in jobs:
        page_no = int(state.get(kind + "_page", 1))
        for _ in range(3):
            try:
                got = take(fetch(page_no), limit)
            except Exception as e:
                print(f"{kind} page {page_no} failed: {e}")
                break
            page_no += 1
            if got >= limit or len(added) >= target:
                break
        state[kind + "_page"] = page_no

    topic_i = int(state.get("topic", 0))
    for kind, limit in [("image", 20), ("music", 20)]:
        got_total = 0
        for _ in range(3):
            if got_total >= limit or len(added) >= target:
                break
            topic = TOPICS[topic_i % len(TOPICS)]
            topic_i += 1
            try:
                got_total += take(openverse_items(kind, topic), limit - got_total)
            except Exception as e:
                print(f"openverse {kind} {topic} failed: {e}")
    state["topic"] = topic_i

    catalog.extend(added)
    catalog_path.write_text(json.dumps(catalog, ensure_ascii=False, indent=1), encoding="utf-8")
    state_path.write_text(json.dumps(state, indent=1), encoding="utf-8")
    pages = build(catalog)
    by_kind = {}
    for i in added:
        by_kind[i["kind"]] = by_kind.get(i["kind"], 0) + 1
    print(json.dumps({"added": len(added), "by_kind": by_kind,
                      "catalog_total": len(catalog), "pages_built": pages}))


if __name__ == "__main__":
    main()
