# PlayON-Personal-IPTV

A private personal IPTV discovery, testing, ranking, and playlist-generation project.

## Current engine
- Imports M3U feeds explicitly listed in `config/source_feeds.txt`.
- Parses channel metadata and groups duplicate channel names.
- Repeatedly probes public HTTP(S) stream endpoints and ranks sources by median response time.
- Rejects credentials, query-string URLs, non-public DNS/IP targets, unsupported schemes, and unsafe redirects.
- Writes a separate personal playlist to `playlists/Personal-PlayON.m3u`.
- Writes a diagnostic report to `reports/personal-engine-latest.json`.
- Scheduled private playlist refresh every six hours; manual run is also available.

## Configure sources
Add one public, non-tokenized M3U feed URL per line to `config/source_feeds.txt`. Keep credentials, private URLs, and access tokens out of the repository and workflow logs. The engine does not bypass geo-blocks, DRM, authentication, or other access restrictions.

## Output
The engine preserves multiple working source URLs under one channel entry, ordered by measured response time. HTTP/HLS probes are preliminary transport checks; they do not guarantee real playback, regional availability, stability, or rights to use or redistribute a stream.

## Safety and scope
- This repository is intended for personal playlist management and remains private.
- No changes are made to the public `my-playlist` repository, `Active-PlayON.m3u`, or the PlayON player.
- Only use sources you are permitted to access and use. A private repository does not create redistribution rights.
- Tokenized URLs are rejected so secrets are not persisted in generated artifacts or reports.

## Run locally
```bash
python -m unittest discover -s tests -v
python .github/scripts/personal_iptv_engine.py
```
