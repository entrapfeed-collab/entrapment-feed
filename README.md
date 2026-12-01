# Global MVC Entrapment Feed

This tool collects reports of motor vehicle collisions with entrapment or extrication from around the world. The reports come from fire and rescue services and news outlets. It scores each report for relevance, pulls the incident photo and summary from the source page, removes duplicates, and publishes:

| Output | Use |
|---|---|
| `docs/index.html` | A feed page you can browse, with search and filters for region, date and photo. Each card has a **Copy post** button that copies text ready to paste into the group. |
| `docs/feed.xml` | An RSS 2.0 feed with image enclosures, for auto-posting to a group. |
| `docs/feed.json` | A JSON Feed, for any other integration. |
| `data/items.json` | The stored items. They carry over between runs and are kept for 30 days by default. |

## Sources
- Google News and Bing News searches in 20 markets and 10 languages (EN, DE, FR, NL, ES, IT, PT, PL, SV)
- Native-language extrication terms in each language: *eingeklemmt*, *désincarcération*, *beknelling*, *excarcelación*, *incastrato*, *preso às ferragens*, *zakleszczony*, *fastklämd*, and others.
- Any fire department, county, or press-portal RSS feeds you add to `rss_feeds` in `config.json`.

## English translation
Every item that isn't in English is translated automatically: title, summary, and keyword tags. Each card shows *"Translated from German"* (or the source language) with a **Show original** toggle. The search box matches both the English and the original text. Copied posts say which language the story was translated from.
- **Default:** the free Google Translate endpoint. You don't need a key. Each hourly run only translates the new items, so this works well at that volume.
- **More reliable:** add a free DeepL API key (500k characters a month). Put it in your GitHub repo under **Settings → Secrets → Actions** as `DEEPL_API_KEY`, and the tool will use DeepL instead.
- If the translator rate-limits a run, the items it missed are translated on the next run.
- To turn translation off, set `"translate_to_english": false` in `config.json`.

## Relevance filter
To get into the feed, an item must match an **entrapment term** and a **vehicle term**. A **fire service term** raises its score. The filter drops negations ("no one was trapped"), animal rescues, elevators, trench collapses and similar. You can tune it with `min_score` and the term lists in `config.json`.

## Deploy (free, hourly, hands-off) on GitHub Pages
1. Create a GitHub repo called `entrapment-feed` and push this folder to it.
2. Go to **Settings → Pages → Source: Deploy from branch → `main` / `docs`**.
3. In `config.json`, set `site_url` to `https://<user>.github.io/entrapment-feed/`.
4. Go to **Actions → Build entrapment feed → Run workflow**. After that it runs every hour on its own.

Your feed page is at `https://<user>.github.io/entrapment-feed/` and the RSS is at `.../feed.xml`.

## Social outputs (Facebook Page + Instagram)
Every run also builds:
- `docs/feed-facebook.xml`: a ready-made Page post for each incident. The link points to the original report, so Facebook builds the photo preview itself.
- `docs/feed-instagram.xml`: a finished IG caption with hashtags for each incident, and a 1080×1350 **incident card** (`docs/cards/<id>.jpg`) attached as the image.
- The cards are original graphics with text only and a source credit. They contain no publisher photos, so they're safe to post on Instagram.
- Only high-confidence items go into the social feeds (`social_min_score`, default 8). That works out to about 5–15 a day.

### Zap 1: Facebook Page
Trigger: **RSS by Zapier → New Item in Feed**, using `.../feed-facebook.xml`.
Action: **Facebook Pages → Create Page Post**. Message = *Description*, Link URL = *Link*.

### Zap 2: Instagram
Requirement: an Instagram **Professional** account (Business or Creator) linked to the Facebook Page.
Trigger: **RSS by Zapier → New Item in Feed**, using `.../feed-instagram.xml`.
Action: **Instagram for Business → Publish Photo**. Photo = *Enclosure URL* (or *Media URL*), Caption = *Description*.
Set the IG bio link to the feed page (`site_url`).

## Getting it into the group
- **Platforms that take RSS or have a Zapier action:** create a Zapier Zap with the trigger *RSS by Zapier → New Item in Feed* pointed at `feed.xml`, and the action *post to your group/channel*. Each incident becomes its own post that members can comment on.
- **Facebook Groups:** Meta no longer allows third-party apps to auto-post to Groups. Pin the feed page link in the group, or use **Copy post** on each card and paste it in. A link preview with the photo will build itself.
- **Embed:** any site that allows HTML can show the feed page in an `<iframe>`.

## Run locally
```bash
pip install -r requirements.txt
python build_feed.py              # full run (~5–8 min including photo lookups)
python build_feed.py --no-images  # quick run without photos
python build_feed.py --fixture tests/sample_rss.xml   # offline test
```

## Notes
- Photos are **linked previews** from the original publisher, with credit and a link back. They are not copied or rehosted. Commenting and discussion stay attached to the source.
- The tool does not scrape Facebook or Instagram pages directly. Those platforms prohibit it and block scrapers. FD posts that local news picks up will still show up here.
- About 40% of Google-only results can't be resolved to the publisher page. They still link correctly but show no photo.
