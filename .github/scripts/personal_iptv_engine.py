#!/usr/bin/env python3
"""Private personal IPTV playlist builder. Probes public, non-authenticated sources only."""
from __future__ import annotations
import argparse, json, re, socket, statistics, time, http.client
from concurrent.futures import ThreadPoolExecutor
from itertools import zip_longest
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen
from urllib.error import URLError, HTTPError
import ipaddress

ROOT = Path(__file__).resolve().parents[2]
USER_AGENT = "PlayON-Personal-IPTV/1.0"
TIMEOUT = 4
REPEATS = 2
PROBE_WORKERS = 20
MAX_CANDIDATES = 2000
MAX_FEED_BYTES = 8 * 1024 * 1024

def safe_url(url: str) -> bool:
    try:
        # Reject control characters and whitespace before urlsplit/urlopen.
        # Some upstream playlists contain corrupted binary bytes in URL paths.
        if not isinstance(url, str) or any(ord(ch) <= 32 or ord(ch) == 127 for ch in url):
            return False
        p = urlsplit(url)
        if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password:
            return False
        if p.query or p.fragment:
            return False  # avoid persisting tokenized or session-specific URLs
        addresses = socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == "https" else 80), type=socket.SOCK_STREAM)
        return bool(addresses) and all(ipaddress.ip_address(x[4][0]).is_global for x in addresses)
    except (ValueError, OSError):
        return False

def fetch_text(url: str) -> str:
    if not safe_url(url):
        raise ValueError("unsafe, private, tokenized, or unsupported URL")
    req = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.apple.mpegurl, audio/*, video/*, */*"})
    with urlopen(req, timeout=TIMEOUT) as response:
        final = response.geturl()
        if not safe_url(final):
            raise ValueError("redirect target rejected")
        data = response.read(MAX_FEED_BYTES + 1)
        if len(data) > MAX_FEED_BYTES:
            raise ValueError("feed exceeds size limit")
        return data.decode("utf-8-sig", errors="replace")

def parse_m3u(text: str):
    name, attrs = None, {}
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("#EXTINF:"):
            title = line.split(",", 1)[1].strip() if "," in line else "Unknown"
            name = title or "Unknown"
            attrs = {}
            for key, value in re.findall(r'([\w-]+)="([^"]*)"', line):
                attrs[key.lower()] = value
        elif line and not line.startswith("#") and name:
            yield {"name": name, "tvg_id": attrs.get("tvg-id", ""), "logo": attrs.get("tvg-logo", ""), "group": attrs.get("group-title", ""), "url": line}
            name, attrs = None, {}

def select_candidates(feed_batches, limit: int):
    """Select candidates round-robin so large early feeds cannot crowd out others."""
    selected = []
    if limit <= 0:
        return selected
    for round_items in zip_longest(*feed_batches, fillvalue=None):
        for item in round_items:
            if item is not None:
                selected.append(item)
                if len(selected) >= limit:
                    return selected
    return selected

def probe(url: str):
    if not safe_url(url):
        return None
    samples = []
    for _ in range(REPEATS):
        started = time.monotonic()
        try:
            req = Request(url, headers={"User-Agent": USER_AGENT, "Range": "bytes=0-2047", "Accept": "*/*"})
            with urlopen(req, timeout=TIMEOUT) as response:
                final = response.geturl()
                if not safe_url(final):
                    return None
                status = response.status
                content_type = response.headers.get("Content-Type", "").lower()
                body = response.read(2048)
                if status not in (200, 206) or not body:
                    return None
                if "text/html" in content_type:
                    return None
                if "mpegurl" in content_type or body.lstrip().startswith(b"#EXTM3U"):
                    playlist = body.decode("utf-8", errors="ignore")
                    first = next((x.strip() for x in playlist.splitlines() if x.strip() and not x.lstrip().startswith("#")), None)
                    if first:
                        segment_url = urljoin(final, first)
                        if not safe_url(segment_url):
                            return None
                        seg_req = Request(segment_url, headers={"User-Agent": USER_AGENT, "Range": "bytes=0-1023"})
                        with urlopen(seg_req, timeout=TIMEOUT) as seg:
                            if seg.status not in (200, 206) or not seg.read(1024):
                                return None
                samples.append((time.monotonic() - started) * 1000)
        except (URLError, HTTPError, OSError, ValueError, http.client.HTTPException):
            return None
    return round(statistics.median(samples), 1) if len(samples) == REPEATS else None

def build(feeds, output: Path, report: Path):
    feed_batches, feed_errors = [], []
    for feed in feeds:
        try:
            feed_batches.append(list(parse_m3u(fetch_text(feed))))
        except Exception as exc:
            feed_errors.append({"feed_host": urlsplit(feed).hostname or "invalid", "reason": str(exc)[:120]})
    # Bound work while sampling every feed fairly instead of taking only the
    # first N entries from the earliest feeds.
    candidate_count_before_limit = sum(len(batch) for batch in feed_batches)
    candidates = select_candidates(feed_batches, MAX_CANDIDATES)
    grouped = {}
    seen = set()
    probe_candidates = []
    for item in candidates:
        key = re.sub(r"[^a-z0-9]+", " ", item["name"].lower()).strip()
        url = item["url"].strip()
        if not key or url in seen:
            continue
        seen.add(url)
        probe_candidates.append((key, item))
    # Probe independent streams concurrently while retaining deterministic result order.
    with ThreadPoolExecutor(max_workers=PROBE_WORKERS) as executor:
        latencies = executor.map(lambda pair: probe(pair[1]["url"]), probe_candidates)
        for (key, item), latency in zip(probe_candidates, latencies):
            if latency is None:
                continue
            item["latency_ms"] = latency
            grouped.setdefault(key, []).append(item)
    lines = ["#EXTM3U"]
    channels = []
    for key, sources in sorted(grouped.items()):
        sources.sort(key=lambda x: x["latency_ms"])
        best = sources[0]
        lines.append(f'#EXTINF:-1 tvg-id="{best["tvg_id"]}" tvg-logo="{best["logo"]}" group-title="{best["group"]}",{best["name"]}')
        for index, source in enumerate(sources):
            # Tier is based on measured median response time, not a guarantee of
            # uninterrupted playback. Keep ordering fastest-first within each tier.
            latency = source["latency_ms"]
            tier = "STRONG" if latency <= 1000 else ("MEDIUM" if latency <= 2500 else "SLOW")
            lines.append(f'#PLAYON-SOURCE:{tier} {source["url"]}')
        channels.append({
            "name": best["name"],
            "source_count": len(sources),
            "best_latency_ms": best["latency_ms"],
            "source_tiers": [
                {"tier": ("STRONG" if x["latency_ms"] <= 1000 else ("MEDIUM" if x["latency_ms"] <= 2500 else "SLOW")),
                 "latency_ms": x["latency_ms"], "host": urlsplit(x["url"]).hostname or ""}
                for x in sources
            ],
            "hosts": sorted({urlsplit(x["url"]).hostname or "" for x in sources})
        })
    output.parent.mkdir(parents=True, exist_ok=True)
    report.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    report.write_text(json.dumps({"generated_at": datetime.now(timezone.utc).isoformat(), "feed_count": len(feeds), "candidate_count": candidate_count_before_limit, "candidate_limit": MAX_CANDIDATES, "candidate_limit_applied": candidate_count_before_limit > MAX_CANDIDATES, "approved_channels": len(channels), "approved_sources": sum(x["source_count"] for x in channels), "feed_errors": feed_errors, "channels": channels, "validation_note": "Tier labels reflect measured HTTP response latency only; they do not guarantee buffer-free playback, licensing, or availability in every region. PlayON must explicitly support #PLAYON-SOURCE directives and retry/failover logic."}, indent=2), encoding="utf-8")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--feeds", default=str(ROOT / "config/source_feeds.txt"))
    ap.add_argument("--output", default=str(ROOT / "playlists/Personal-PlayON.m3u"))
    ap.add_argument("--report", default=str(ROOT / "reports/personal-engine-latest.json"))
    args = ap.parse_args()
    feeds = [x.strip() for x in Path(args.feeds).read_text().splitlines() if x.strip() and not x.lstrip().startswith("#")]
    discovered = ROOT / "config/discovered_feeds.txt"
    if discovered.exists():
        feeds.extend(x.strip() for x in discovered.read_text(encoding="utf-8").splitlines()
                     if x.strip() and not x.lstrip().startswith("#"))
    feeds = list(dict.fromkeys(feeds))
    if not feeds:
        raise SystemExit("No M3U feeds found. Check config/source_repositories.txt and config/source_feeds.txt")
    build(feeds, Path(args.output), Path(args.report))

if __name__ == "__main__":
    main()
