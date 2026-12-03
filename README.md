# seo-aeo-audit

A small site checker for the basics that search engines **and AI answer engines** read first. Point it at a sitemap and you get a CSV with one row per page, plus a short Markdown summary of what to fix first.

I use it before I touch anything on a marketing site: it tells me where the quick wins are, and it gives a before/after I can show the founder.

## What it checks

Per page:
- `<title>`: missing, too long, or shared with other pages
- meta description: missing, very short or long, or duplicated
- `<h1>`: none or more than one
- canonical link and `noindex`
- `og:image` (the share preview)
- JSON-LD structured data: which types are present, and blocks that don't parse
- images without alt text

Per site:
- `robots.txt`, `sitemap.xml` and `llms.txt`
- with `--check-links`: every linked URL, with which page links to it

It only reports what it actually fetched. Nothing is guessed or "scored".

## Run it

```bash
pip install -r requirements.txt
python audit.py --sitemap https://example.com/sitemap.xml --out report --check-links
```

This writes `report.csv` (every page, every field) and `report.md` (the summary). Use `--urls urls.txt` instead of a sitemap, `--limit` to cap pages, and `--pause` to stay polite to the server.

## Tests

```bash
python -m pytest tests
```

The tests start a tiny local site with known problems (a duplicate title, broken JSON-LD, two H1s, a `noindex` page, a 404 link) and check that every one is caught.

MIT licensed.
