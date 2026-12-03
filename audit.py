#!/usr/bin/env python3
"""seo-aeo-audit: a small, honest site checker for SEO and answer-engine (AEO) basics.

Give it a sitemap or a list of URLs. For every page it records the things search
engines and AI answer engines read first (title, description, H1, canonical,
robots, structured data, share image) and flags concrete problems you can go and
fix: duplicates, missing tags, broken JSON-LD, broken links.

It only reports what it actually fetched. Nothing is guessed.

Usage:
  python audit.py --sitemap https://example.com/sitemap.xml --out report
  python audit.py --urls urls.txt --out report --check-links
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field, asdict
from urllib.parse import urljoin, urlparse
from xml.etree import ElementTree

import requests
from bs4 import BeautifulSoup

UA = "seo-aeo-audit/1.0 (+https://github.com)"
TIMEOUT = 20
TITLE_MAX, DESC_MIN, DESC_MAX = 60, 70, 160


@dataclass
class Page:
    url: str
    status: int = 0
    final_url: str = ""
    title: str = ""
    description: str = ""
    h1_count: int = 0
    h1: str = ""
    canonical: str = ""
    robots: str = ""
    og_image: str = ""
    jsonld_types: list[str] = field(default_factory=list)
    jsonld_errors: int = 0
    internal_links: int = 0
    external_links: int = 0
    images_without_alt: int = 0
    issues: list[str] = field(default_factory=list)


def get(session: requests.Session, url: str) -> requests.Response | None:
    try:
        return session.get(url, timeout=TIMEOUT, headers={"User-Agent": UA}, allow_redirects=True)
    except requests.RequestException:
        return None


def urls_from_sitemap(session: requests.Session, sitemap_url: str, limit: int) -> list[str]:
    out: list[str] = []
    queue = [sitemap_url]
    while queue and len(out) < limit:
        r = get(session, queue.pop(0))
        if not r or r.status_code != 200:
            continue
        try:
            root = ElementTree.fromstring(r.content)
        except ElementTree.ParseError:
            continue
        ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        for loc in root.findall(".//s:sitemap/s:loc", ns):
            queue.append(loc.text.strip())
        for loc in root.findall(".//s:url/s:loc", ns):
            out.append(loc.text.strip())
    return out[:limit]


def jsonld_types(node, found: list[str]) -> None:
    if isinstance(node, dict):
        t = node.get("@type")
        if isinstance(t, str):
            found.append(t)
        elif isinstance(t, list):
            found.extend(str(x) for x in t)
        for v in node.values():
            jsonld_types(v, found)
    elif isinstance(node, list):
        for v in node:
            jsonld_types(v, found)


def audit_page(session: requests.Session, url: str) -> tuple[Page, list[str]]:
    p = Page(url=url)
    r = get(session, url)
    if r is None:
        p.issues.append("could not fetch")
        return p, []
    p.status, p.final_url = r.status_code, r.url
    if r.status_code != 200:
        p.issues.append(f"HTTP {r.status_code}")
        return p, []
    soup = BeautifulSoup(r.text, "html.parser")
    p.title = (soup.title.string or "").strip() if soup.title else ""
    m = soup.find("meta", attrs={"name": "description"})
    p.description = (m.get("content") or "").strip() if m else ""
    h1s = soup.find_all("h1")
    p.h1_count, p.h1 = len(h1s), (h1s[0].get_text(" ", strip=True) if h1s else "")
    c = soup.find("link", rel=lambda v: v and "canonical" in v)
    p.canonical = c.get("href", "") if c else ""
    rb = soup.find("meta", attrs={"name": "robots"})
    p.robots = (rb.get("content") or "") if rb else ""
    og = soup.find("meta", attrs={"property": "og:image"})
    p.og_image = (og.get("content") or "") if og else ""
    for s in soup.find_all("script", type="application/ld+json"):
        try:
            jsonld_types(json.loads(s.string or ""), p.jsonld_types)
        except (json.JSONDecodeError, TypeError):
            p.jsonld_errors += 1
    host = urlparse(r.url).netloc
    links: list[str] = []
    for a in soup.find_all("a", href=True):
        href = urljoin(r.url, a["href"]).split("#")[0]
        if not href.startswith("http"):
            continue
        links.append(href)
        if urlparse(href).netloc == host:
            p.internal_links += 1
        else:
            p.external_links += 1
    p.images_without_alt = sum(1 for i in soup.find_all("img") if not (i.get("alt") or "").strip())

    if not p.title:
        p.issues.append("missing <title>")
    elif len(p.title) > TITLE_MAX:
        p.issues.append(f"title is {len(p.title)} chars (over {TITLE_MAX})")
    if not p.description:
        p.issues.append("missing meta description")
    elif not DESC_MIN <= len(p.description) <= DESC_MAX:
        p.issues.append(f"meta description is {len(p.description)} chars ({DESC_MIN}-{DESC_MAX} is typical)")
    if p.h1_count != 1:
        p.issues.append(f"{p.h1_count} <h1> tags")
    if not p.canonical:
        p.issues.append("no canonical link")
    if "noindex" in p.robots.lower():
        p.issues.append("page is noindex")
    if not p.og_image:
        p.issues.append("no og:image (share preview)")
    if not p.jsonld_types:
        p.issues.append("no structured data (JSON-LD)")
    if p.jsonld_errors:
        p.issues.append(f"{p.jsonld_errors} JSON-LD block(s) do not parse")
    if p.images_without_alt:
        p.issues.append(f"{p.images_without_alt} image(s) without alt text")
    return p, links


def site_checks(session: requests.Session, base: str) -> list[str]:
    notes = []
    for path, label in (("/robots.txt", "robots.txt"), ("/sitemap.xml", "sitemap.xml"), ("/llms.txt", "llms.txt")):
        r = get(session, urljoin(base, path))
        ok = bool(r and r.status_code == 200 and r.text.strip())
        notes.append(f"{label}: {'found' if ok else 'not found'}")
    return notes


def check_links(session: requests.Session, links: set[str], pause: float) -> dict[str, int]:
    results = {}
    for href in sorted(links):
        try:
            r = session.head(href, timeout=TIMEOUT, headers={"User-Agent": UA}, allow_redirects=True)
            if r.status_code in (403, 405, 501):
                r = session.get(href, timeout=TIMEOUT, headers={"User-Agent": UA}, allow_redirects=True)
            results[href] = r.status_code
        except requests.RequestException:
            results[href] = 0
        time.sleep(pause)
    return results


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--sitemap", help="sitemap.xml URL (sitemap indexes are followed)")
    src.add_argument("--urls", help="text file with one URL per line")
    ap.add_argument("--out", default="report", help="output file prefix (default: report)")
    ap.add_argument("--limit", type=int, default=200, help="max pages (default: 200)")
    ap.add_argument("--check-links", action="store_true", help="also check every linked URL for errors")
    ap.add_argument("--pause", type=float, default=0.3, help="seconds between requests (be polite)")
    args = ap.parse_args(argv)

    session = requests.Session()
    if args.sitemap:
        urls = urls_from_sitemap(session, args.sitemap, args.limit)
    else:
        with open(args.urls, encoding="utf-8") as fh:
            urls = [u.strip() for u in fh if u.strip() and not u.startswith("#")][: args.limit]
    if not urls:
        print("No URLs found.", file=sys.stderr)
        return 1

    pages: list[Page] = []
    all_links: dict[str, set[str]] = defaultdict(set)
    for u in urls:
        p, links = audit_page(session, u)
        pages.append(p)
        for link in links:
            all_links[link].add(u)
        time.sleep(args.pause)

    by_title, by_desc = defaultdict(list), defaultdict(list)
    for p in pages:
        if p.title:
            by_title[p.title].append(p.url)
        if p.description:
            by_desc[p.description].append(p.url)
    for p in pages:
        if p.title and len(by_title[p.title]) > 1:
            p.issues.append(f"title shared with {len(by_title[p.title]) - 1} other page(s)")
        if p.description and len(by_desc[p.description]) > 1:
            p.issues.append(f"description shared with {len(by_desc[p.description]) - 1} other page(s)")

    broken = {}
    if args.check_links:
        status = check_links(session, set(all_links), args.pause)
        broken = {h: s for h, s in status.items() if s == 0 or s >= 400}

    with open(f"{args.out}.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        cols = [k for k in asdict(pages[0]).keys()]
        w.writerow(cols)
        for p in pages:
            row = asdict(p)
            row["jsonld_types"] = ", ".join(sorted(set(p.jsonld_types)))
            row["issues"] = "; ".join(p.issues)
            w.writerow([row[c] for c in cols])

    base = f"{urlparse(urls[0]).scheme}://{urlparse(urls[0]).netloc}"
    counts = defaultdict(int)
    for p in pages:
        for i in p.issues:
            counts[i.split(" (")[0] if "chars" not in i else i.split(" is ")[0] + " length"] += 1
    with open(f"{args.out}.md", "w", encoding="utf-8") as fh:
        fh.write(f"# SEO / AEO audit: {base}\n\n")
        fh.write(f"Pages checked: {len(pages)}  \nGenerated: {time.strftime('%Y-%m-%d %H:%M')}\n\n")
        fh.write("## Site files\n\n" + "\n".join(f"- {n}" for n in site_checks(session, base)) + "\n\n")
        fh.write("## Most common issues\n\n")
        for issue, n in sorted(counts.items(), key=lambda x: -x[1]):
            fh.write(f"- {issue}: {n} page(s)\n")
        if args.check_links:
            fh.write(f"\n## Broken links ({len(broken)})\n\n")
            for h, s in sorted(broken.items()):
                fh.write(f"- {h} -> {'no response' if s == 0 else s} (linked from {len(all_links[h])} page(s), e.g. {sorted(all_links[h])[0]})\n")
        fh.write("\n## Pages with the most issues\n\n")
        for p in sorted(pages, key=lambda p: -len(p.issues))[:15]:
            if p.issues:
                fh.write(f"- {p.url}: " + "; ".join(p.issues) + "\n")
    print(f"Wrote {args.out}.csv and {args.out}.md ({len(pages)} pages, {len(broken)} broken links)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
