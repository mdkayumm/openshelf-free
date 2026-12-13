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
            "audio": x.get("url") or "" if kind == "audio" else "",
            "attribution": x.get("attribution") or "",
            "description": f"Free {kind} about {topic}, openly licensed for commercial use with credit where required.",
        })
    return items


def license_label(license_value):
    l = str(license_value or "").lower()
    if "cc0" in l or "publicdomain" in l or "pdm" in l:
        return "Public domain / CC0"
    if "by-nc" in l:
        return "Non-commercial only"
    if "by-sa" in l:
        return "CC BY-SA · credit + share alike"
    if l == "by" or "/by" in l or "by/" in l:
        return "CC BY · credit required"
    if l:
        return "License: " + l.upper()
    return "Check source license"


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


def card(item, prefix=""):
    label = license_label(item.get("license"))
    warn = " warn" if "Check" in label or "Non-commercial" in label else ""
    media = (f'<img loading="lazy" src="{html.escape(item["thumb"])}" alt="">'
             if item.get("thumb") else
             f'<div class="noimg">{KIND_META[item["kind"]][1]}</div>')
    return f"""<article class="card">{media}<div class="body">
<span class="badge{warn}">{html.escape(KIND_META[item['kind']][0])} · {html.escape(label)}</span>
<h3><a href="{prefix}item/{item['slug']}.html">{html.escape(item['title'])}</a></h3>
<p class="meta">{html.escape(item.get('creator') or '')}{' · ' + html.escape(item['year']) if item.get('year') else ''}<br>Source: {html.escape(item['source'])}</p>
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
<link rel="stylesheet" href="/styles.css"></head><body>
<header class="topbar"><a class="brand" href="/">🌍 OpenShelf</a>
<nav><a href="/free-movies/">Free Movies</a><a href="/free-music/">Free Music</a><a href="/free-images/">Free Images</a><a href="/free-books/">Free Books</a><a href="/browse/">Browse All</a></nav></header>
<main>{body}</main>
<footer><p>OpenShelf · Free for everyone · Public-domain and openly licensed works, linked to their sources. Verify the license on the source page before commercial use.</p></footer>
</body></html>"""


def build(catalog):
    if DIST.exists():
        shutil.rmtree(DIST)
    DIST.mkdir(parents=True)
    for name in ["index.html", "styles.css", "app.js"]:
        shutil.copy(ROOT / name, DIST / name)
    slim = [{k: i.get(k, "") for k in
             ["kind", "title", "creator", "year", "license", "source", "url", "thumb", "slug"]}
            for i in reversed(catalog)]
    (DIST / "catalog.json").write_text(
        json.dumps(slim, ensure_ascii=False), encoding="utf-8")

    urls = [SITE + "/"]
    # Category landing pages (search entry points)
    for kind, (label, icon, path, heading, intro) in KIND_META.items():
        items = [i for i in reversed(catalog) if i["kind"] == kind]
        folder = DIST / path
        folder.mkdir()
        body = f"""<section class="hero"><p class="eyebrow">Free · Legal · No sign-up</p>
<h1>{icon} {html.escape(heading)}</h1><p class="sub">{html.escape(intro)}</p>
<p class="sub">{len(items)} items and growing every day.</p></section>
<section class="grid">{''.join(card(i, '/') for i in items)}</section>"""
        (folder / "index.html").write_text(
            page(heading, intro, body, f"{SITE}/{path}/"), encoding="utf-8")
        urls.append(f"{SITE}/{path}/")

    # Item pages
    item_dir = DIST / "item"
    item_dir.mkdir()
    for item in catalog:
        label = license_label(item.get("license"))
        kind_label = KIND_META[item["kind"]][0]
        attribution = item.get("attribution") or (
            f"{item['title']} — {item.get('creator') or 'Unknown creator'} · "
            f"Source: {item['source']} · License: {label} · {item['url']}")
        media = (f'<img src="{html.escape(item["thumb"])}" alt="" style="max-width:100%;border-radius:16px">'
                 if item.get("thumb") else "")
        player = (f'<p><audio controls preload="none" src="{html.escape(item["audio"])}" style="width:100%"></audio></p>'
                  if item.get("audio") else "")
        body = f"""<section class="panel" style="margin-top:26px">
<p class="meta"><a href="/">Home</a> · <a href="/{KIND_META[item['kind']][2]}/">{kind_label}</a></p>
<h1>{html.escape(item['title'])}</h1>
<p><span class="badge">{html.escape(label)}</span></p>
{media}{player}
<p class="meta">Creator: {html.escape(item.get('creator') or 'Unknown')}{' · Year: ' + html.escape(item['year']) if item.get('year') else ''}<br>
Source: {html.escape(item['source'])}</p>
<p>{html.escape(item.get('description') or '')}</p>
<p><a class="open" style="display:inline-block;padding:12px 22px;border-radius:10px" href="{html.escape(item['url'])}" target="_blank" rel="noopener">Open at source — watch / read / listen / download</a></p>
<h2>Credit text</h2><p class="meta">{html.escape(attribution)}</p>
<p class="note">Copyright terms differ by country. Verify the license on the source page before commercial use.</p>
</section>"""
        desc = (item.get("description") or
                f"{item['title']} — free {kind_label.lower()} on OpenShelf, {label}.")[:155]
        (item_dir / f"{item['slug']}.html").write_text(
            page(item["title"], desc, body, f"{SITE}/item/{item['slug']}.html"),
            encoding="utf-8")
        urls.append(f"{SITE}/item/{item['slug']}.html")

    # Browse-all page: every item, searchable in the browser
    browse = DIST / "browse"; browse.mkdir()
    counts = {k: sum(1 for i in catalog if i["kind"] == k) for k in KIND_META}
    body = f"""<section class="hero"><p class="eyebrow">Free · Legal · No sign-up</p>
<h1>Browse everything on OpenShelf</h1>
<p class="sub">{len(catalog)} free items: {counts['film']} movies, {counts['music']} music &amp; sound, {counts['image']} images, {counts['book']} books &amp; audiobooks. New items are added every day.</p>
<p><input id="q" type="search" placeholder="Search {len(catalog)} free items..." style="width:100%;max-width:560px;padding:14px 18px;border-radius:12px;font-size:17px">
<select id="kind" style="padding:14px;border-radius:12px;font-size:16px"><option value="">All kinds</option><option value="film">Movies</option><option value="music">Music</option><option value="image">Images</option><option value="book">Books</option></select></p>
<p class="sub" id="count"></p></section><section class="grid" id="grid"></section>
<p style="text-align:center"><button id="more" class="open" style="padding:14px 28px;border-radius:12px;font-size:16px">Show more</button></p>
<script>
let all=[],shown=60;
const grid=document.getElementById('grid'),q=document.getElementById('q'),kind=document.getElementById('kind'),count=document.getElementById('count');
function esc(t){{return (t||'').replace(/[&<>"]/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}}[c]))}}
function filtered(){{const t=q.value.toLowerCase();return all.filter(i=>(!kind.value||i.kind===kind.value)&&(!t||(i.title+' '+(i.creator||'')).toLowerCase().includes(t)))}}
function render(){{const f=filtered();count.textContent=f.length+' items found';grid.innerHTML=f.slice(0,shown).map(i=>'<article class="card">'+(i.thumb?'<img loading="lazy" src="'+esc(i.thumb)+'" alt="">':'<div class="noimg">🌍</div>')+'<div class="body"><span class="badge">'+esc(i.kind)+'</span><h3><a href="/item/'+i.slug+'.html">'+esc(i.title)+'</a></h3><p class="meta">'+esc(i.creator||'')+'<br>Source: '+esc(i.source)+'</p><div class="actions"><a class="open" href="/item/'+i.slug+'.html">Details</a><a class="copy" href="'+esc(i.url)+'" target="_blank" rel="noopener">Open source</a></div></div></article>').join('')}}
fetch('/catalog.json').then(r=>r.json()).then(d=>{{all=d;render()}});
q.oninput=kind.onchange=()=>{{shown=60;render()}};
document.getElementById('more').onclick=()=>{{shown+=60;render()}};
</script>"""
    (browse / "index.html").write_text(page(
        "Browse All Free Movies, Music, Images and Books",
        f"Browse {len(catalog)} free public-domain and openly licensed movies, music, images, books and audiobooks on OpenShelf.",
        body, f"{SITE}/browse/"), encoding="utf-8")
    urls.append(f"{SITE}/browse/")

    # Homepage: live counts + latest items, visible without searching
    home = (DIST / "index.html").read_text(encoding="utf-8")
    latest = "".join(card(i, "/") for i in list(reversed(catalog))[:24])
    stats = f"""<section class="hero"><h2>Everything here is free and legal</h2>
<p class="sub"><strong>{len(catalog)} items</strong> and growing by 150 every day:
<a href="/free-movies/">{counts['film']} free movies</a> ·
<a href="/free-music/">{counts['music']} free music &amp; sound</a> ·
<a href="/free-images/">{counts['image']} free images</a> ·
<a href="/free-books/">{counts['book']} free books &amp; audiobooks</a></p>
<p><a class="open" style="display:inline-block;padding:14px 26px;border-radius:12px;font-size:17px" href="/browse/">Browse all {len(catalog)} free items</a></p></section>
<section><h2 style="text-align:center">Latest additions</h2><div class="grid">{latest}</div>
<p style="text-align:center"><a href="/browse/">See everything →</a></p></section>"""
    if "</main>" in home:
        home = home.replace("</main>", stats + "</main>", 1)
        (DIST / "index.html").write_text(home, encoding="utf-8")

    today = date.today().isoformat()
    sitemap = ['<?xml version="1.0" encoding="UTF-8"?>',
               '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    sitemap += [f"<url><loc>{u}</loc><lastmod>{today}</lastmod></url>" for u in urls]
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
    seen = {i["url"] for i in catalog}
    today = date.today().isoformat()
    added = []

    def take(items, limit):
        count = 0
        for item in items:
            if count >= limit or len(added) >= target:
                break
            if item["url"] in seen:
                continue
            if re.search(r"\b(sex|erotic|nude|porn|adult)\b", item["title"], re.I):
                continue
            item["slug"] = slugify(item["title"], item["url"])
            item["added"] = today
            seen.add(item["url"])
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
