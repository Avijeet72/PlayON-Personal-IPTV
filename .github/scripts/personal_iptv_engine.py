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
PROBE_WORKERS = 40
MAX_CANDIDATES = 6000
MAX_FEED_BYTES = 8 * 1024 * 1024
# Reserve sampling capacity for the user's priority regions. Unused quota is
# automatically returned to the global fair sampler.
COUNTRY_SAMPLE_SHARES = {"bd": 0.25, "in": 0.30}

def safe_url(url: str) -> bool:
    try:
        if not isinstance(url, str) or any(ord(ch) <= 32 or ord(ch) == 127 for ch in url):
            return False
        p = urlsplit(url)
        if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password:
            return False
        if p.query or p.fragment:
            return False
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

def _extinf_parts(line: str):
    """Split EXTINF metadata and display name at the first comma outside quotes."""
    quoted = False
    for index, char in enumerate(line):
        if char == '"':
            quoted = not quoted
        elif char == "," and not quoted:
            return line[:index], line[index + 1:].strip()
    return line, "Unknown"

def is_vod_item(item: dict) -> bool:
    """Identify explicitly labelled VOD entries without guessing from channel names."""
    attrs = item.get("attrs", {})
    kind = str(attrs.get("x-type", "")).strip().lower()
    tier = str(attrs.get("x-tier", "")).strip().lower()
    group = str(item.get("group", "")).strip().lower()
    group_tokens = {
        re.sub(r"\s+", " ", token).strip()
        for token in re.split(r"[;,|/]+", group)
        if token.strip()
    }
    vod_groups = {"movie", "movies", "vod", "video", "video on demand", "series", "episode", "episodes", "tv shows"}
    return (
        kind in {"movie", "movies", "series", "episode", "episodes", "vod", "video"}
        or tier in {"vod", "free-vod", "paid-vod"}
        or bool(group_tokens & vod_groups)
    )

def is_adult_item(item: dict) -> bool:
    """Conservatively flag explicit adult-content labels for exclusion from all outputs."""
    attrs = item.get("attrs", {})
    fields = [
        item.get("name", ""),
        item.get("group", ""),
        item.get("url", ""),
        " ".join(f"{key} {value}" for key, value in attrs.items()),
    ]
    text = " ".join(str(value) for value in fields).lower()
    patterns = (
        r"\badult\b", r"\bxxx\b", r"\bporn(?:ography)?\b",
        r"\berotic\b", r"\bnsfw\b", r"\b18\s*\+",
        r"\b18plus\b", r"\bx[ -]?rated\b", r"\bsex(?:ual)?\b",
        r"\bmature\s*(?:content|only)\b", r"\bexplicit\s*(?:content)?\b",
    )
    return any(re.search(pattern, text, re.IGNORECASE) for pattern in patterns)

def parse_m3u(text: str):
    name, attrs = None, {}
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("#EXTINF:"):
            metadata, title = _extinf_parts(line)
            attrs = {
                key.lower(): value
                for key, value in re.findall(r'([\w-]+)="([^"]*)"', metadata)
            }
            name = title or "Unknown"
            # Recover upstream feeds that accidentally place a second EXTINF
            # metadata fragment after the first comma.
            if re.match(r'^\s*-?\d+(?:\.\d+)?\s+[\w-]+="', name):
                nested_metadata, nested_title = _extinf_parts("#EXTINF:" + name)
                nested_attrs = {
                    key.lower(): value
                    for key, value in re.findall(r'([\w-]+)="([^"]*)"', nested_metadata)
                }
                attrs.update(nested_attrs)
                name = nested_title or "Unknown"
        elif line and not line.startswith("#") and name:
            item = {
                "name": name,
                "tvg_id": attrs.get("tvg-id", ""),
                "logo": attrs.get("tvg-logo", ""),
                "group": attrs.get("group-title", ""),
                "attrs": attrs.copy(),
                "url": line,
            }
            item["is_vod"] = is_vod_item(item)
            item["is_adult"] = is_adult_item(item)
            yield item
            name, attrs = None, {}

def country_code(item: dict) -> str:
    """Read the two-letter country suffix used by common tvg-id conventions."""
    tvg_id = str(item.get("tvg_id", "")).strip()
    match = re.search(r"(?:^|\.)([a-z]{2})@", tvg_id, re.IGNORECASE)
    return match.group(1).lower() if match else ""

def _round_robin_batches(feed_batches, limit: int, used_urls: set[str]):
    selected = []
    if limit <= 0:
        return selected
    for round_items in zip_longest(*feed_batches, fillvalue=None):
        for item in round_items:
            if item is None:
                continue
            url = str(item.get("url", "")).strip()
            identity = url or f"item:{id(item)}"
            if identity in used_urls:
                continue
            used_urls.add(identity)
            selected.append(item)
            if len(selected) >= limit:
                return selected
    return selected

def select_candidates(feed_batches, limit: int):
    """Sample BD and IN first, then fairly sample all feeds for remaining capacity."""
    if limit <= 0:
        return []
    selected, used_urls = [], set()
    for code, share in COUNTRY_SAMPLE_SHARES.items():
        country_batches = [
            [item for item in batch if country_code(item) == code]
            for batch in feed_batches
        ]
        quota = int(limit * share)
        chosen = _round_robin_batches(country_batches, quota, used_urls)
        selected.extend(chosen)
    remaining = limit - len(selected)
    if remaining > 0:
        selected.extend(_round_robin_batches(feed_batches, remaining, used_urls))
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
    candidate_count_before_limit = sum(len(batch) for batch in feed_batches)
    parsed_candidates = [item for batch in feed_batches for item in batch]
    adult_items = [
        item for item in parsed_candidates
        if item.get("is_adult") or is_adult_item(item)
    ]
    adult_quarantine = [
        {"name": item.get("name", "Unknown"), "group": item.get("group", "")}
        for item in adult_items
    ]
    # Quarantined items never enter probing, ranking, merging, or approved outputs.
    quarantine_lines = ["#EXTM3U"]
    for item in adult_items:
        name = str(item.get("name", "Unknown")).replace("\\n", " ").replace("\\r", " ").strip()
        group = str(item.get("group", "")).replace('"', "'").replace("\\n", " ").replace("\\r", " ").strip()
        quarantine_lines.append(f'#EXTINF:-1 group-title="{group}",{name}')
        quarantine_lines.append("#PLAYON-QUARANTINE:ADULT_LABEL")
        url = str(item.get("url", "")).strip()
        try:
            parsed_url = urlsplit(url)
            safe_to_store = (parsed_url.scheme in ("http", "https") and bool(parsed_url.hostname)
                             and not parsed_url.username and not parsed_url.password
                             and not parsed_url.query and not parsed_url.fragment)
        except ValueError:
            safe_to_store = False
        quarantine_lines.append(url if safe_to_store else "#PLAYON-QUARANTINE:STREAM_URL_OMITTED_UNSAFE")
    safe_batches = [[item for item in batch if not (item.get("is_adult") or is_adult_item(item))]
                    for batch in feed_batches]
    candidates = select_candidates(safe_batches, MAX_CANDIDATES)
    grouped = {}
    seen = set()
    probe_candidates = []
    for item in candidates:
        key = re.sub(r"[^a-z0-9]+", " ", item["name"].lower()).strip()
        url = item["url"].strip()
        if not key or url in seen:
            continue
        seen.add(url)
        probe_candidates.append(((bool(item.get("is_vod")), key), item))
    with ThreadPoolExecutor(max_workers=PROBE_WORKERS) as executor:
        latencies = executor.map(lambda pair: probe(pair[1]["url"]), probe_candidates)
        for (key, item), latency in zip(probe_candidates, latencies):
            if latency is None:
                continue
            item["latency_ms"] = latency
            grouped.setdefault(key, []).append(item)
    lines = ["#EXTM3U"]
    vod_lines = ["#EXTM3U"]
    channels, vod_channels = [], []
    country_counts = {}
    for (is_vod, key), sources in sorted(grouped.items()):
        sources.sort(key=lambda x: x["latency_ms"])
        best = sources[0]
        code = country_code(best) if not is_vod else ""
        if code:
            country_counts[code] = country_counts.get(code, 0) + 1
        target_lines = vod_lines if is_vod else lines
        target_lines.append(f'#EXTINF:-1 tvg-id="{best["tvg_id"]}" tvg-logo="{best["logo"]}" group-title="{best["group"]}",{best["name"]}')
        for source in sources:
            latency = source["latency_ms"]
            tier = "STRONG" if latency <= 1000 else ("MEDIUM" if latency <= 2500 else "SLOW")
            target_lines.append(f'#PLAYON-SOURCE:{tier} {source["url"]}')
        entry = {
            "name": best["name"],
            "country_code": code,
            "source_count": len(sources),
            "best_latency_ms": best["latency_ms"],
            "source_tiers": [
                {"tier": ("STRONG" if x["latency_ms"] <= 1000 else ("MEDIUM" if x["latency_ms"] <= 2500 else "SLOW")),
                 "latency_ms": x["latency_ms"], "host": urlsplit(x["url"]).hostname or ""}
                for x in sources
            ],
            "hosts": sorted({urlsplit(x["url"]).hostname or "" for x in sources})
        }
        (vod_channels if is_vod else channels).append(entry)
    output.parent.mkdir(parents=True, exist_ok=True)
    report.parent.mkdir(parents=True, exist_ok=True)
    vod_output = output.with_name("Personal-PlayON-VOD.m3u")
    quarantine_output = output.with_name("Quarantined-Adult-PlayON.m3u")
    report_data = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "feed_count": len(feeds),
        "candidate_count": candidate_count_before_limit,
        "adult_quarantined_candidate_count": len(adult_quarantine),
        "adult_quarantine": adult_quarantine,
        "adult_quarantine_playlist": quarantine_output.name,
        "candidate_limit": MAX_CANDIDATES,
        "candidate_limit_applied": candidate_count_before_limit > MAX_CANDIDATES,
        "selected_candidate_count": len(candidates),
        "country_sample_shares": COUNTRY_SAMPLE_SHARES,
        "approved_channels": len(channels),
        "approved_sources": sum(x["source_count"] for x in channels),
        "approved_vod_channels": len(vod_channels),
        "approved_vod_sources": sum(x["source_count"] for x in vod_channels),
        "country_channel_counts": dict(sorted(country_counts.items())),
        "feed_errors": feed_errors,
        "channels": channels,
        "vod_channels": vod_channels,
        "content_safety_note": "Explicit adult-content labels found in channel names, group titles, metadata, or URLs are excluded from approved live/VOD playlists and written to a separate quarantine M3U plus adult_quarantine report. Quarantine URLs containing credentials, query strings, or fragments are omitted. This heuristic cannot identify unlabeled or deliberately disguised content.",
        "validation_note": "Tier labels reflect measured median HTTP response latency only; they do not guarantee buffer-free playback, licensing, or availability in every region. PlayON must explicitly support #PLAYON-SOURCE directives and retry/failover logic."
    }
    output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    vod_output.write_text("\n".join(vod_lines) + "\n", encoding="utf-8")
    quarantine_output.write_text("\n".join(quarantine_lines) + "\n", encoding="utf-8")
    report.write_text(json.dumps(report_data, indent=2), encoding="utf-8")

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
