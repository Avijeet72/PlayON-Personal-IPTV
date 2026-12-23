#!/usr/bin/env python3
"""Discover public M3U feeds from GitHub, indexed public web pages and public Telegram previews.

This is best-effort discovery, not an exhaustive internet crawler. It does not access
private Telegram groups, authenticated pages, DRM, or geo-restricted streams.
"""
from __future__ import annotations
import json
import re
import socket
import ipaddress
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, urljoin, urlsplit, parse_qs
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]
SEEDS = ROOT / "config/source_repositories.txt"
OUTPUT = ROOT / "config/discovered_feeds.txt"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; PlayON-Personal-IPTV/1.0)", "Accept": "text/html,application/json,*/*"}
TIMEOUT = 12
MAX_REPOS = 60
MAX_M3U_PER_REPO = 12
MAX_WEB_PAGES = 8
MAX_SEARCH_RESULTS = 20
SEARCH_TERMS = [
    'public IPTV M3U playlist',
    'Bangladesh official broadcaster live stream public M3U8',
    'Bangladesh free-to-air television official live stream playlist',
    'Bangladesh public TV channel live stream M3U',
    'Bangladesh India public M3U playlist',
    'site:t.me/s Bangladesh public TV live M3U playlist',
    'site:t.me/s IPTV M3U playlist',
    'site:github.com public .m3u IPTV playlist',
    'official broadcaster free live TV stream M3U public',
    'public broadcaster official live stream playlist M3U',
    'openly licensed free-to-air IPTV playlist official streams',
    'India Bangladesh official free live TV broadcaster stream',
]

def safe_public_url(url: str, allow_query_hosts: tuple[str, ...] = ()) -> bool:
    try:
        p = urlsplit(url.strip())
        host = (p.hostname or "").lower()
        if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password or p.fragment:
            return False
        # Query strings are permitted only for fixed, trusted discovery/API hosts.
        if p.query and host not in allow_query_hosts:
            return False
        if p.port and p.port not in (80, 443, 8080, 8443):
            return False
        ips = socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == "https" else 80), type=socket.SOCK_STREAM)
        return bool(ips) and all(ipaddress.ip_address(x[4][0]).is_global for x in ips)
    except (ValueError, OSError):
        return False

def fetch(url: str, limit: int = 2 * 1024 * 1024, allow_query_hosts: tuple[str, ...] = ()) -> tuple[str, str]:
    if not safe_public_url(url, allow_query_hosts):
        raise ValueError("unsafe URL")
    req = Request(url, headers=HEADERS)
    with urlopen(req, timeout=TIMEOUT) as res:
        final = res.geturl()
        if not safe_public_url(final, allow_query_hosts):
            raise ValueError("unsafe redirect")
        data = res.read(limit + 1)
        if len(data) > limit:
            raise ValueError("page too large")
        return data.decode("utf-8", "replace"), final

def api(url):
    body, _ = fetch(url, 4 * 1024 * 1024, allow_query_hosts=("api.github.com",))
    return json.loads(body)

def repo_info(full_name):
    return api("https://api.github.com/repos/" + quote(full_name, safe="/"))

def list_user_repos(user):
    data = api(f"https://api.github.com/users/{quote(user)}/repos?per_page=100&sort=updated")
    return [x["full_name"] for x in data if not x.get("fork") is True][:MAX_REPOS]

def topic_repos(topic):
    data = api("https://api.github.com/search/repositories?q=" + quote("topic:" + topic) + "&per_page=30")
    return [x["full_name"] for x in data.get("items", [])]

def discover_repo(full_name):
    info = repo_info(full_name)
    branch = info.get("default_branch") or "main"
    tree = api(f"https://api.github.com/repos/{full_name}/git/trees/{quote(branch, safe='')}?recursive=1")
    found = []
    for item in tree.get("tree", []):
        path = item.get("path", "")
        if item.get("type") == "blob" and path.lower().endswith(".m3u") and len(path) < 220:
            found.append(f"https://raw.githubusercontent.com/{full_name}/{quote(branch, safe='')}/{quote(path, safe='/')}")
            if len(found) >= MAX_M3U_PER_REPO:
                break
    return found, bool(tree.get("truncated"))

class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hrefs = []
    def handle_starttag(self, tag, attrs):
        if tag.lower() == "a":
            href = dict(attrs).get("href")
            if href:
                self.hrefs.append(href)

def playlist_links(html: str, base: str) -> set[str]:
    parser = Links()
    parser.feed(html)
    candidates = set()
    for href in parser.hrefs:
        u = urljoin(base, href)
        if urlsplit(u).path.lower().endswith((".m3u", ".m3u8")) and safe_public_url(u):
            candidates.add(u)
    for match in re.findall(r'https?://[^\s\"\'<>]+', html):
        u = match.rstrip("),;]")
        if urlsplit(u).path.lower().endswith((".m3u", ".m3u8")) and safe_public_url(u):
            candidates.add(u)
    return candidates

def search_web(query: str) -> set[str]:
    url = "https://html.duckduckgo.com/html/?q=" + quote(query)
    html, final = fetch(url, allow_query_hosts=("html.duckduckgo.com",))
    parser = Links()
    parser.feed(html)
    out = set()
    for href in parser.hrefs:
        # DDG result links sometimes wrap the destination in uddg.
        p = urlsplit(href)
        target = parse_qs(p.query).get("uddg", [href])[0]
        target = urljoin(final, target)
        if safe_public_url(target) and (urlsplit(target).hostname or "").lower() not in ("html.duckduckgo.com", "duckduckgo.com"):
            out.add(target)
        if len(out) >= MAX_SEARCH_RESULTS:
            break
    return out

def crawl_public_site(seed: str) -> set[str]:
    found = set()
    html, final = fetch(seed)
    found.update(playlist_links(html, final))
    base_host = (urlsplit(final).hostname or "").lower()
    parser = Links()
    parser.feed(html)
    pages = []
    for href in parser.hrefs:
        page = urljoin(final, href)
        p = urlsplit(page)
        if p.scheme in ("http", "https") and (p.hostname or "").lower() == base_host and not p.query and not p.fragment:
            if page not in pages and not p.path.lower().endswith((".pdf", ".jpg", ".png", ".zip")):
                pages.append(page)
        if len(pages) >= MAX_WEB_PAGES:
            break
    for page in pages:
        try:
            body, resolved = fetch(page)
            found.update(playlist_links(body, resolved))
        except Exception:
            continue
    return found

def main():
    repos, web_seeds, errors = [], [], []
    for raw in SEEDS.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        kind, value = line.split("=", 1)
        value = value.strip()
        try:
            if kind == "repo":
                repos.append(value)
            elif kind == "user":
                repos.extend(list_user_repos(value))
            elif kind == "topic":
                repos.extend(topic_repos(value))
            elif kind == "web":
                web_seeds.append(value)
        except Exception as exc:
            errors.append({"seed": value, "error": type(exc).__name__})
    feeds, truncated = set(), []
    for name in dict.fromkeys(repos):
        try:
            found, was_truncated = discover_repo(name)
            feeds.update(found)
            if was_truncated:
                truncated.append(name)
        except Exception as exc:
            errors.append({"seed": name, "error": type(exc).__name__})
    web_pages, telegram_pages = set(), set()
    for seed in web_seeds:
        try:
            found = crawl_public_site(seed)
            feeds.update(found)
            if "t.me" in (urlsplit(seed).hostname or ""):
                telegram_pages.add(seed)
            else:
                web_pages.add(seed)
        except Exception as exc:
            errors.append({"seed": seed, "error": type(exc).__name__})
    search_hits = set()
    for term in SEARCH_TERMS:
        try:
            hits = search_web(term)
            search_hits.update(hits)
        except Exception as exc:
            errors.append({"seed": "web-search:" + term, "error": type(exc).__name__})
    # Inspect public Telegram preview pages and public web results for direct playlist links.
    for page in sorted(search_hits):
        host = (urlsplit(page).hostname or "").lower()
        if host.endswith("t.me"):
            telegram_pages.add(page)
        elif urlsplit(page).path.lower().endswith((".m3u", ".m3u8")):
            if safe_public_url(page):
                feeds.add(page)
        else:
            try:
                body, resolved = fetch(page)
                feeds.update(playlist_links(body, resolved))
                web_pages.add(page)
            except Exception:
                continue
    for page in sorted(telegram_pages):
        # t.me/s/<public-channel> is a public preview; private chats/invites are not followed.
        p = urlsplit(page)
        if not p.path.startswith("/s/"):
            continue
        try:
            body, resolved = fetch(page)
            feeds.update(playlist_links(body, resolved))
        except Exception as exc:
            errors.append({"seed": page, "error": type(exc).__name__})
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text("# Auto-discovered public M3U/M3U8 feed URLs; regenerated each run.\n" +
                      "".join(x + "\n" for x in sorted(feeds)), encoding="utf-8")
    print(json.dumps({
        "repositories_considered": len(set(repos)),
        "github_m3u_feeds_found": len([x for x in feeds if "raw.githubusercontent.com" in x]),
        "total_public_playlist_urls_found": len(feeds),
        "public_web_pages_inspected": len(web_pages),
        "public_telegram_previews_inspected": len(telegram_pages),
        "search_result_pages_found": len(search_hits),
        "truncated_repositories": truncated,
        "errors": errors,
        "scope_note": "Best-effort public discovery only; not exhaustive and not proof of permission, playback, or regional availability."
    }, indent=2))

if __name__ == "__main__":
    main()
