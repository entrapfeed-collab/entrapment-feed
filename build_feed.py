#!/usr/bin/env python3
"""
Global MVC Entrapment Feed builder.

Pulls news/fire-service reports of motor vehicle collisions with entrapment
from Google News RSS, Bing News RSS and any custom RSS feeds, scores them for
relevance (entrapment + vehicle + fire service), enriches each with the
source page's photo/description (Open Graph), de-duplicates, and writes:

  docs/index.html   - browsable card feed (post this link / embed it)
  docs/feed.xml     - RSS 2.0 with image enclosures (auto-post to a group)
  docs/feed.json    - JSON Feed 1.1 (for any other integration)
  data/items.json   - rolling store so items persist between runs

Usage:
  python build_feed.py                 # normal run
  python build_feed.py --no-images     # skip article page fetches (faster)
  python build_feed.py --fixture tests/sample_rss.xml   # offline test
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime, parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote_plus, urlparse, parse_qs, unquote

import feedparser
import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data" / "items.json"
DOCS = ROOT / "docs"
UA = ("Mozilla/5.0 (compatible; EntrapmentFeedBot/1.0; "
      "+https://github.com/) Python-requests")

# --------------------------------------------------------------------------- #
# Source URL builders
# --------------------------------------------------------------------------- #

def google_news_url(q: dict) -> str:
    lang = q["hl"].split("-")[0]
    return (f"https://news.google.com/rss/search?q={quote_plus(q['q'])}+when:7d"
            f"&hl={q['hl']}&gl={q['gl']}&ceid={q['gl']}:{lang}")


def bing_news_url(q: dict) -> str:
    mkt = q["hl"] if "-" in q["hl"] else f"{q['hl']}-{q['gl']}"
    return (f"https://www.bing.com/news/search?q={quote_plus(q['q'])}"
            f"&format=rss&setmkt={mkt}")


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def clean_text(s: str | None) -> str:
    if not s:
        return ""
    s = BeautifulSoup(s, "html.parser").get_text(" ")
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def norm_title(t: str) -> str:
    t = re.sub(r"\s[-–|]\s[^-–|]{2,60}$", "", t)          # strip " - Publisher"
    return re.sub(r"[^a-z0-9à-ÿ]+", " ", t.lower()).strip()


def short_title(t: str, n: int = 150) -> str:
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0] + "…"


def item_id(title: str) -> str:
    return hashlib.sha1(norm_title(title)[:80].encode()).hexdigest()[:16]


def parse_date(entry) -> datetime:
    for key in ("published_parsed", "updated_parsed"):
        v = entry.get(key)
        if v:
            return datetime(*v[:6], tzinfo=timezone.utc)
    for key in ("published", "updated"):
        v = entry.get(key)
        if v:
            try:
                return parsedate_to_datetime(v).astimezone(timezone.utc)
            except Exception:
                pass
    return datetime.now(timezone.utc)


def unwrap_bing(url: str) -> str:
    """Bing News RSS links wrap the real URL in an apiclick redirect."""
    if "bing.com" in url:
        qs = parse_qs(urlparse(url).query)
        if "url" in qs:
            return unquote(qs["url"][0])
    return url


TLD_REGION = {
    ".co.uk": "UK", ".uk": "UK", ".ie": "Ireland", ".de": "Germany", ".at": "Austria", ".ch": "Switzerland",
    ".fr": "France", ".be": "Belgium", ".nl": "Netherlands", ".es": "Spain", ".it": "Italy", ".pt": "Portugal",
    ".br": "Brazil", ".pl": "Poland", ".se": "Sweden", ".no": "Norway", ".dk": "Denmark", ".fi": "Finland",
    ".ca": "Canada", ".au": "Australia", ".nz": "New Zealand", ".za": "South Africa", ".mx": "Mexico",
    ".ar": "Argentina", ".cl": "Chile", ".co": "Colombia", ".us": "USA", ".gov": "USA",
}


def infer_region(domain: str, fallback: str) -> str:
    d = (domain or "").lower().split(":")[0]
    for tld in sorted(TLD_REGION, key=len, reverse=True):
        if d.endswith(tld):
            return TLD_REGION[tld]
    return fallback


def matched(text: str, terms: list[str]) -> list[str]:
    t = text.lower()
    return [term for term in terms if term in t]


def score(text: str, cfg: dict) -> tuple[int, list[str]]:
    ent = matched(text, cfg["entrapment_terms"])
    veh = matched(text, cfg["vehicle_terms"])
    fire = matched(text, cfg["fire_service_terms"])
    if matched(text, cfg["exclude_terms"]) or not ent or not veh:
        return 0, []
    s = 4 * min(len(ent), 2) + 1 * min(len(veh), 3) + 2 * min(len(fire), 2)
    tags = sorted(set(ent[:2] + fire[:1]))
    return s, tags


# --------------------------------------------------------------------------- #
# Fetch + enrich
# --------------------------------------------------------------------------- #

session = requests.Session()
session.headers.update({"User-Agent": UA, "Accept-Language": "en,de;q=0.8,fr;q=0.7,*;q=0.5"})


def fetch_feed(url: str, timeout: int):
    try:
        r = session.get(url, timeout=timeout)
        r.raise_for_status()
        return feedparser.parse(r.content)
    except Exception as e:
        print(f"  ! feed failed: {url[:90]} ({e})", file=sys.stderr)
        return None


def entry_image(entry) -> str:
    for key in ("media_content", "media_thumbnail"):
        for m in entry.get(key, []) or []:
            if m.get("url"):
                return m["url"]
    for enc in entry.get("enclosures", []) or []:
        if str(enc.get("type", "")).startswith("image") and enc.get("href"):
            return enc["href"]
    m = re.search(r'<img[^>]+src="([^"]+)"', entry.get("summary", "") or "")
    return m.group(1) if m else ""


def resolve_google(item: dict, timeout: int) -> None:
    """Find the publisher's direct URL for a Google News item via a Bing title lookup."""
    q = f'"{item["title"][:110]}"'
    feed = fetch_feed(f"https://www.bing.com/news/search?q={quote_plus(q)}&format=rss", timeout)
    if not feed:
        feed = fetch_feed(f"https://www.bing.com/search?q={quote_plus(q)}&format=rss", timeout)
    if not feed:
        return
    want = norm_title(item["title"])[:60]
    for e in feed.entries[:8]:
        if norm_title(clean_text(e.get("title")))[:60] == want:
            link = unwrap_bing(e.get("link", ""))
            if link and "bing.com" not in link:
                item["url"] = link
                item["image"] = item.get("image") or entry_image(e)
                return


LANG_NAMES = {"de": "German", "fr": "French", "nl": "Dutch", "es": "Spanish", "it": "Italian",
              "pt": "Portuguese", "pl": "Polish", "sv": "Swedish", "no": "Norwegian", "da": "Danish",
              "fi": "Finnish", "cs": "Czech", "hu": "Hungarian", "ro": "Romanian", "el": "Greek",
              "tr": "Turkish", "ja": "Japanese", "zh-CN": "Chinese", "ko": "Korean", "ca": "Catalan"}


class RateLimited(Exception):
    pass


def _gtx(text: str, timeout: int) -> tuple[str, str]:
    """Free Google Translate endpoint. Returns (english_text, detected_lang)."""
    for attempt in range(3):
        try:
            r = session.get("https://translate.googleapis.com/translate_a/single",
                            params={"client": "gtx", "sl": "auto", "tl": "en", "dt": "t", "q": text},
                            timeout=timeout)
            if r.status_code == 429:
                raise RateLimited()
            j = r.json()
            return "".join(seg[0] for seg in j[0] if seg[0]), j[2] or ""
        except RateLimited:
            raise
        except Exception:
            time.sleep(1.5 * (attempt + 1))
    return "", ""


def _deepl(text: str, key: str, timeout: int) -> tuple[str, str]:
    host = "api-free.deepl.com" if key.endswith(":fx") else "api.deepl.com"
    try:
        r = session.post(f"https://{host}/v2/translate", timeout=timeout,
                         headers={"Authorization": f"DeepL-Auth-Key {key}"},
                         data={"text": text, "target_lang": "EN-US"})
        t = r.json()["translations"][0]
        return t["text"], t["detected_source_language"].lower()
    except Exception:
        return "", ""


def translate_item(item: dict, timeout: int) -> None:
    """Translate title + summary to English in place; keep originals."""
    if item.get("lang"):
        return
    key = os.environ.get("DEEPL_API_KEY", "")
    tr = (lambda t: _deepl(t, key, timeout)) if key else (lambda t: _gtx(t, timeout))
    title_en, lang = tr(item["title"])
    if not lang:
        return                      # service unavailable; retry next run
    item["lang"] = lang.split("-")[0] if lang != "zh-CN" else lang
    if item["lang"] == "en":
        return
    item["original_title"], item["title"] = item["title"], short_title(title_en or item["title"])
    if item.get("summary"):
        sum_en, _ = tr(item["summary"])
        if sum_en:
            item["original_summary"], item["summary"] = item["summary"], sum_en
    item["translated_from"] = LANG_NAMES.get(item["lang"], item["lang"].upper())


def enrich(item: dict, timeout: int) -> None:
    """Fetch the article page and pull og:image / og:description / site name."""
    try:
        r = session.get(item["url"], timeout=timeout, allow_redirects=True)
        if r.status_code >= 400 or "text/html" not in r.headers.get("content-type", ""):
            return
        final = r.url
        if "news.google.com" in final or "consent.google" in final:
            return  # unresolved Google redirect: keep RSS data, don't take Google's logo
        item["url"] = final
        item["region"] = infer_region(urlparse(final).netloc, item["region"])
        soup = BeautifulSoup(r.text, "html.parser")

        def meta(*names):
            for n in names:
                tag = soup.find("meta", attrs={"property": n}) or soup.find("meta", attrs={"name": n})
                if tag and tag.get("content"):
                    return tag["content"].strip()
            return ""

        img = meta("og:image", "og:image:url", "twitter:image", "twitter:image:src")
        if img and not item.get("image"):
            if img.startswith("//"):
                img = "https:" + img
            elif img.startswith("/"):
                p = urlparse(final)
                img = f"{p.scheme}://{p.netloc}{img}"
            item["image"] = img
        desc = meta("og:description", "description", "twitter:description")
        if desc and len(desc) > len(item.get("summary", "")):
            item["summary"] = clean_text(desc)
        site = meta("og:site_name")
        if site:
            item["source"] = site
    except Exception:
        pass


def collect(cfg: dict, fixture: str | None) -> list[dict]:
    jobs: list[tuple[str, str, str]] = []  # (url, region, kind)
    if fixture:
        jobs.append((fixture, "Test", "fixture"))
    else:
        for q in cfg["news_queries"]:
            jobs.append((google_news_url(q), q["region"], "google"))
            jobs.append((bing_news_url(q), q["region"], "bing"))
        for f in cfg.get("rss_feeds", []):
            if f.get("url"):
                jobs.append((f["url"], f.get("region", ""), "rss"))

    cutoff = datetime.now(timezone.utc) - timedelta(days=cfg["lookback_days"])
    out = []
    for url, region, kind in jobs:
        print(f"- {kind:7} {region:12} {url[:80]}")
        feed = feedparser.parse(url) if kind == "fixture" else fetch_feed(url, cfg["request_timeout"])
        if not feed:
            continue
        for e in feed.entries:
            title = clean_text(e.get("title"))
            summary = clean_text(e.get("summary") or e.get("description"))
            link = unwrap_bing(e.get("link", ""))
            if not title or not link:
                continue
            pub = parse_date(e)
            if pub < cutoff and kind != "fixture":
                continue
            src, src_domain = "", urlparse(link).netloc
            if e.get("source") and isinstance(e["source"], dict):
                src = e["source"].get("title", "")
                if "news.google" in src_domain and e["source"].get("href"):
                    src_domain = urlparse(e["source"]["href"]).netloc
            src = src or e.get("news_source", "") or urlparse(link).netloc.replace("www.", "")
            s, tags = score(f"{title} {summary}", cfg)
            if s < cfg["min_score"]:
                continue
            out.append({
                "id": item_id(title),
                "title": short_title(re.sub(r"\s[-–|]\s[^-–|]{2,60}$", "", title)),
                "summary": summary[:600],
                "url": link,
                "source": src,
                "region": infer_region(src_domain, region),
                "published": pub.isoformat(),
                "image": entry_image(e),
                "score": s,
                "tags": tags,
                "first_seen": datetime.now(timezone.utc).isoformat(),
            })
        time.sleep(0.4)
    return out


# --------------------------------------------------------------------------- #
# Store
# --------------------------------------------------------------------------- #

def merge(existing: list[dict], new: list[dict], cfg: dict) -> list[dict]:
    by_id = {i["id"]: i for i in existing}
    added = 0
    for n in new:
        if n["id"] in by_id:
            old = by_id[n["id"]]
            for k in ("image", "summary"):
                if not old.get(k) and n.get(k):
                    old[k] = n[k]
            old["score"] = max(old["score"], n["score"])
        else:
            by_id[n["id"]] = n
            added += 1
    keep_after = datetime.now(timezone.utc) - timedelta(days=cfg["retention_days"])
    items = [i for i in by_id.values() if datetime.fromisoformat(i["published"]) >= keep_after]
    items.sort(key=lambda i: i["published"], reverse=True)
    print(f"+ {added} new, {len(items)} total")
    return items[: cfg["max_items"]]


# --------------------------------------------------------------------------- #
# Output
# --------------------------------------------------------------------------- #

def write_rss(items: list[dict], cfg: dict) -> None:
    e = html.escape
    now = format_datetime(datetime.now(timezone.utc))
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/" '
        'xmlns:atom="http://www.w3.org/2005/Atom"><channel>',
        f"<title>{e(cfg['feed_title'])}</title>",
        f"<link>{e(cfg['site_url'])}</link>",
        f"<description>{e(cfg['feed_description'])}</description>",
        f'<atom:link href="{e(cfg["site_url"])}feed.xml" rel="self" type="application/rss+xml"/>',
        f"<lastBuildDate>{now}</lastBuildDate>",
    ]
    for i in items:
        pub = format_datetime(datetime.fromisoformat(i["published"]))
        desc = f"[{i['region']}] {i['summary']} (Source: {i['source']})"
        parts.append("<item>")
        parts.append(f"<title>{e(i['title'])}</title>")
        parts.append(f"<link>{e(i['url'])}</link>")
        parts.append(f'<guid isPermaLink="false">{i["id"]}</guid>')
        parts.append(f"<pubDate>{pub}</pubDate>")
        parts.append(f"<category>{e(i['region'])}</category>")
        parts.append(f"<description>{e(desc)}</description>")
        if i.get("image"):
            parts.append(f'<media:content url="{e(i["image"])}" medium="image"/>')
            parts.append(f'<enclosure url="{e(i["image"])}" type="image/jpeg" length="0"/>')
        parts.append("</item>")
    parts.append("</channel></rss>")
    (DOCS / "feed.xml").write_text("\n".join(parts), encoding="utf-8")


def write_json(items: list[dict], cfg: dict) -> None:
    feed = {
        "version": "https://jsonfeed.org/version/1.1",
        "title": cfg["feed_title"],
        "home_page_url": cfg["site_url"],
        "feed_url": cfg["site_url"] + "feed.json",
        "description": cfg["feed_description"],
        "items": [{
            "id": i["id"], "url": i["url"], "title": i["title"],
            "content_text": i["summary"], "image": i.get("image") or None,
            "date_published": i["published"], "tags": [i["region"], *i["tags"]],
            "_source": i["source"],
        } for i in items],
    }
    (DOCS / "feed.json").write_text(json.dumps(feed, ensure_ascii=False, indent=1), encoding="utf-8")


def write_html(items: list[dict], cfg: dict) -> None:
    tpl = (ROOT / "template.html").read_text(encoding="utf-8")
    payload = json.dumps(items, ensure_ascii=False).replace("</", "<\\/")
    out = (tpl.replace("{{TITLE}}", html.escape(cfg["feed_title"]))
              .replace("{{DESCRIPTION}}", html.escape(cfg["feed_description"]))
              .replace("{{UPDATED}}", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))
              .replace("{{ITEMS_JSON}}", payload))
    (DOCS / "index.html").write_text(out, encoding="utf-8")


# --------------------------------------------------------------------------- #

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "config.json"))
    ap.add_argument("--no-images", action="store_true")
    ap.add_argument("--fixture", help="parse a local RSS file instead of the web")
    args = ap.parse_args()

    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    DOCS.mkdir(exist_ok=True)
    DATA.parent.mkdir(exist_ok=True)

    existing = json.loads(DATA.read_text()) if DATA.exists() else []
    known = {i["id"] for i in existing}
    new = collect(cfg, args.fixture)

    # keep best-scoring copy of duplicates within this run
    best: dict[str, dict] = {}
    def rank(n):  # prefer direct publisher links, then photos, then score
        return ("news.google" not in n["url"], bool(n["image"]), n["score"])
    for n in new:
        if n["id"] not in best or rank(n) > rank(best[n["id"]]):
            best[n["id"]] = n
    new = list(best.values())

    if cfg.get("fetch_article_images") and not args.no_images and not args.fixture:
        todo = [n for n in new if n["id"] not in known]
        print(f"- enriching {len(todo)} new items (photos/descriptions)")
        for n in todo:
            if "news.google" in n["url"]:
                resolve_google(n, cfg["request_timeout"])
            enrich(n, cfg["request_timeout"])
            time.sleep(0.3)

    items = merge(existing, new, cfg)
    if cfg.get("translate_to_english", True):
        todo = [i for i in items if not i.get("lang")]
        print(f"- translating {len(todo)} items to English")
        for n, i in enumerate(todo):
            try:
                translate_item(i, cfg["request_timeout"])
            except RateLimited:
                print(f"  ! translator rate-limited; {len(todo) - n} left for next run "
                      "(set DEEPL_API_KEY for a dedicated quota)")
                break
            time.sleep(0.8)
    DATA.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    write_html(items, cfg)
    write_rss(items, cfg)
    write_json(items, cfg)
    if cfg.get("social_outputs", True):
        from social import build_social
        build_social(items, cfg, DOCS)
    print(f"✓ wrote docs/index.html, feed.xml, feed.json ({len(items)} items)")


if __name__ == "__main__":
    main()
