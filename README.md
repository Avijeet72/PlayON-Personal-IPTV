# PlayON-Personal-IPTV

A private personal IPTV discovery, testing, ranking, and playlist-generation project.

## Discovery coverage
The scheduled discovery job combines:
- Your configured GitHub repositories, user profiles, and topics in `config/source_repositories.txt`.
- Public playlist links found on the configured public websites.
- Best-effort public web search for public M3U/M3U8 playlist pages.
- Public Telegram channel preview pages (`t.me/s/...`) surfaced by public web search or explicitly configured as website seeds.
- Direct public M3U feed URLs you add to `config/source_feeds.txt`.

This is broad, best-effort discovery, not a claim that every website, search engine, or Telegram channel on the internet is covered. Search engines may omit pages, rate-limit requests, or return stale results. Private Telegram groups, invite-only content, login-protected pages, and authenticated APIs are not accessed.

## Processing
- Parses channel metadata (including recovery from malformed nested EXTINF fragments) and groups duplicate channel names.\n- Recognizes VOD categories within multi-label group titles such as `Movies;Series`, keeping those entries out of the Live TV playlist.
- Repeatedly probes public HTTP(S) stream endpoints and ranks sources by median response time.
- Samples up to 6,000 candidates per build (up from 2,000), reserving 25% of sampling capacity for Bangladesh-tagged entries and 30% for India-tagged entries when available; unused capacity returns to fair sampling across all feeds.
- Adds country-code channel totals and selected-candidate counts to the diagnostic report.
- Rejects credentials, query-string URLs, non-public DNS/IP targets, unsupported schemes, and unsafe redirects.
- Excludes entries explicitly labelled as adult/XXX/porn/erotic/NSFW/18+ in names, group titles, metadata, or URLs from both approved playlists. Writes flagged entries to a separate `playlists/Quarantined-Adult-PlayON.m3u` file and records names/groups in the diagnostic report. Unsafe/tokenized stream URLs are omitted from quarantine output. This heuristic cannot detect unlabeled or deliberately disguised content.\n- Writes a live-TV-only playlist to `playlists/Personal-PlayON.m3u` and explicitly labelled VOD entries to `playlists/Personal-PlayON-VOD.m3u`.
- Writes a diagnostic report to `reports/personal-engine-latest.json`, with separate live-TV and VOD totals.
- Refreshes every six hours; manual run is also available.

## Configure sources
Add one permitted, public, non-tokenized M3U feed URL per line to `config/source_feeds.txt`. Add public GitHub repositories, profiles, topics, or website URLs to `config/source_repositories.txt`. Do not add credentials, private links, or session tokens.

## Output and limitations
The engine preserves multiple working source URLs under one channel entry, ordered by measured response time. HTTP/HLS probes are preliminary transport checks; they do not guarantee real playback, regional availability, stability, or rights to use or redistribute a stream. A private repository does not create redistribution rights.

## Safety and scope
- This repository is intended for personal playlist management and remains private.
- No changes are made to the public `my-playlist` repository, `Active-PlayON.m3u`, or the PlayON player.
- It does not bypass geo-blocks, DRM, authentication, or other access restrictions.
- Tokenized URLs are rejected so secrets are not persisted in generated artifacts or reports.

## Run locally
```bash
python -m unittest discover -s tests -v
python .github/scripts/discover_github_playlists.py
python .github/scripts/personal_iptv_engine.py
```

## Bangladesh official broadcaster discovery
The discovery seeds include the official Bangladesh Television live portal (`https://www.btvlive.gov.bd/`) and the broadcaster's official website (`https://btv.gov.bd/`). The live portal currently lists BTV, BTV News, BTV Chattogram, and Sangsad Television. These are discovery/reference pages, not direct M3U stream URLs; they are not inserted into the generated IPTV playlist unless a public, non-tokenized, directly playable stream URL is independently published and passes the engine checks. See the official portal for live viewing: https://www.btvlive.gov.bd/.
