"""
Social outputs for the entrapment feed.

- docs/cards/<id>.jpg      Original 1080x1350 incident card (Instagram 4:5). Contains no
                           publisher photos, only text facts with credit, so it is safe to post.
- docs/feed-instagram.xml  RSS whose enclosure is the card and whose description is the
                           finished IG caption (hashtags included). Point Zapier/Make here.
- docs/feed-facebook.xml   RSS for a Facebook Page: the link goes to the original report, so
                           Facebook builds the photo preview itself.
"""
from __future__ import annotations

import html
import json
import re
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent
FONTS = ROOT / "fonts"
W, H = 1080, 1350
BG, PANEL, INK, MUTE, ACCENT = (15, 17, 21), (26, 29, 37), (240, 242, 245), (160, 168, 182), (228, 87, 46)


def _font(weight: str, size: int):
    return ImageFont.truetype(str(FONTS / f"Inter-{weight}.otf"), size)


def _wrap(draw, text, font, max_w, max_lines):
    words, lines, cur = text.split(), [], ""
    for w in words:
        trial = f"{cur} {w}".strip()
        if draw.textlength(trial, font=font) <= max_w:
            cur = trial
        else:
            if cur:
                lines.append(cur)
            cur = w
        if len(lines) == max_lines:
            break
    if cur and len(lines) < max_lines:
        lines.append(cur)
    if len(lines) == max_lines and " ".join(lines) != " ".join(words):
        while draw.textlength(lines[-1] + "…", font=font) > max_w:
            lines[-1] = lines[-1].rsplit(" ", 1)[0]
        lines[-1] += "…"
    return lines


def make_card(item: dict, out: Path, brand: str) -> None:
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    pad = 80

    # header band
    d.rectangle([0, 0, W, 14], fill=ACCENT)
    d.polygon([(pad, 118), (pad + 22, 80), (pad + 44, 118)], fill=ACCENT)
    d.text((pad + 62, 78), "MVC · ENTRAPMENT", font=_font("Bold", 34), fill=ACCENT)
    pub = datetime.fromisoformat(item["published"]).strftime("%d %b %Y")
    d.text((pad, 150), f"{item['region'].upper()}  ·  {pub}", font=_font("SemiBold", 30), fill=MUTE)

    # title: shrink the font until it fits in 6 lines
    y = 230
    for size in (76, 68, 60, 54, 48):
        f = _font("Bold", size)
        lines = _wrap(d, item["title"], f, W - 2 * pad, 6)
        if len(lines) < 6 or size == 48:
            break
    for ln in lines:
        d.text((pad, y), ln, font=f, fill=INK)
        y += int(size * 1.18)

    # summary panel
    summ = item.get("summary") or ""
    if summ and norm(summ).startswith(norm(item["title"])[:40]):
        summ = ""  # summary just repeats the headline
    summ = clean_summary(summ)
    if summ:
        y += 40
        fs = _font("Regular", 36)
        room = max(2, (H - 240 - y - 60) // 50)
        sentences = re.split(r"(?<=[.!?])\s+", summ)
        fit = summ
        for k in range(len(sentences), 0, -1):  # keep whole sentences that fit
            cand = " ".join(sentences[:k])
            if len(_wrap(d, cand + " x", fs, W - 2 * pad - 60, 99)) <= min(room, 7):
                fit = cand
                break
        sl = _wrap(d, fit, fs, W - 2 * pad - 60, min(room, 7))
        box_h = len(sl) * 50 + 60
        if y + box_h < H - 240:
            d.rounded_rectangle([pad, y, W - pad, y + box_h], radius=24, fill=PANEL)
            d.rectangle([pad, y, pad + 8, y + box_h], fill=ACCENT)
            ty = y + 30
            for ln in sl:
                d.text((pad + 36, ty), ln, font=fs, fill=(205, 210, 220))
                ty += 50

    # footer
    fy = H - 210
    d.line([(pad, fy), (W - pad, fy)], fill=(50, 55, 66), width=2)
    src = f"Source: {item.get('source', '')}"
    if item.get("translated_from"):
        src += f"  ·  Translated from {item['translated_from']}"
    d.text((pad, fy + 30), _wrap(d, src, _font("SemiBold", 28), W - 2 * pad, 1)[0],
           font=_font("SemiBold", 28), fill=MUTE)
    d.text((pad, fy + 80), "Full report → link in bio", font=_font("Bold", 34), fill=INK)
    d.text((pad, fy + 130), brand, font=_font("Regular", 26), fill=MUTE)
    badge_path = ROOT / "assets" / "gvei_badge.png"
    if badge_path.exists():
        b = Image.open(badge_path).convert("RGBA").resize((140, 140), Image.LANCZOS)
        img.paste(b, (W - pad - 140, 44), b)
    img.save(out, "JPEG", quality=88, optimize=True)


def clean_summary(s: str) -> str:
    """Drop a trailing fragment the source cut off ("... investigators probe a ...")."""
    s = s.strip()
    if s.endswith(("...", "…")):
        cut = max(s.rfind(". "), s.rfind("! "), s.rfind("? "))
        if cut > 60:
            s = s[: cut + 1]
    return s


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def hashtags(item: dict) -> str:
    region = re.sub(r"[^A-Za-z]", "", item["region"])
    tags = ["#vehicleextrication", "#extrication", "#entrapment", "#vehiclerescue", "#mvc",
            "#firerescue", "#firefighter", "#technicalrescue", f"#{region.lower()}"]
    return " ".join(tags)


def ig_caption(item: dict) -> str:
    parts = [f"🚨 MVC with entrapment, {item['region']}", "", item["title"]]
    summ = item.get("summary") or ""
    if summ and not norm(summ).startswith(norm(item["title"])[:40]):
        parts += ["", clean_summary(summ[:600])]
    credit = f"Source: {item.get('source', '')}"
    if item.get("translated_from"):
        credit += f" (translated from {item['translated_from']})"
    parts += ["", credit, "Full report: link in bio.",
              "", "What would your tool sequence be? Comment below. 👇", "", hashtags(item)]
    return "\n".join(parts)[:2150]


def fb_message(item: dict) -> str:
    lines = [f"🚨 MVC with entrapment, {item['region']}", item["title"]]
    summ = item.get("summary") or ""
    if summ and not norm(summ).startswith(norm(item["title"])[:40]):
        lines += ["", summ[:500]]
    credit = f"Source: {item.get('source', '')}"
    if item.get("translated_from"):
        credit += f" (translated from {item['translated_from']})"
    lines += ["", credit]
    return "\n".join(lines)


def _rss(path: Path, cfg: dict, title: str, entries: list[str]) -> None:
    e = html.escape
    path.write_text("\n".join([
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/"><channel>',
        f"<title>{e(title)}</title><link>{e(cfg['site_url'])}</link>",
        f"<description>{e(cfg['feed_description'])}</description>",
        f"<lastBuildDate>{format_datetime(datetime.now(timezone.utc))}</lastBuildDate>",
        *entries, "</channel></rss>"]), encoding="utf-8")


def build_social(items: list[dict], cfg: dict, docs: Path) -> None:
    e = html.escape
    min_s = cfg.get("social_min_score", 8)
    brand = cfg.get("social_brand", cfg["feed_title"])
    cards = docs / "cards"
    cards.mkdir(exist_ok=True)
    # Only items that link straight to the publisher: Google News redirect links
    # give Facebook a Google preview instead of the incident photo.
    picked = [i for i in items
              if i["score"] >= min_s and "news.google." not in i["url"]][: cfg.get("social_max_items", 60)]

    ig, fb = [], []
    for i in picked:
        card = cards / f"{i['id']}.jpg"
        if not card.exists():
            make_card(i, card, brand)
        card_url = f"{cfg['site_url']}cards/{i['id']}.jpg"
        pub = format_datetime(datetime.fromisoformat(i["published"]))
        ig.append(f"<item><title>{e(i['title'])}</title><link>{e(i['url'])}</link>"
                  f'<guid isPermaLink="false">ig-{i["id"]}</guid><pubDate>{pub}</pubDate>'
                  f"<description>{e(ig_caption(i))}</description>"
                  f'<enclosure url="{e(card_url)}" type="image/jpeg" length="0"/>'
                  f'<media:content url="{e(card_url)}" medium="image" type="image/jpeg"/></item>')
        fb.append(f"<item><title>{e(i['title'])}</title><link>{e(i['url'])}</link>"
                  f'<guid isPermaLink="false">fb-{i["id"]}</guid><pubDate>{pub}</pubDate>'
                  f"<description>{e(fb_message(i))}</description></item>")

    _rss(docs / "feed-instagram.xml", cfg, cfg["feed_title"] + " (Instagram)", ig)
    _rss(docs / "feed-facebook.xml", cfg, cfg["feed_title"] + " (Facebook)", fb)

    # Keep every card for at least CARD_KEEP_DAYS after it first appeared, even if the
    # item has dropped out of the feed. Zapier's Delay queue can publish an item
    # days after it was picked up, and Instagram fetches the image at that moment;
    # deleting the card early makes the publish fail with "Not Found".
    # File mtimes are reset on every Actions checkout, so first-seen dates are
    # tracked in cards/index.json instead.
    keep_days = cfg.get("card_keep_days", 21)
    idx_path = cards / "index.json"
    try:
        seen = json.loads(idx_path.read_text(encoding="utf-8"))
    except Exception:
        seen = {}
    now = datetime.now(timezone.utc)
    for f in cards.glob("*.jpg"):
        seen.setdefault(f.name, now.isoformat())
    current = {f"{i['id']}.jpg" for i in items}
    for name in list(seen):
        path = cards / name
        age = (now - datetime.fromisoformat(seen[name])).days
        if name not in current and age > keep_days:
            path.unlink(missing_ok=True)
            del seen[name]
        elif not path.exists():
            del seen[name]
    idx_path.write_text(json.dumps(seen, indent=0, sort_keys=True), encoding="utf-8")
    print(f"✓ social: {len(picked)} items → feed-instagram.xml, feed-facebook.xml, cards/")
