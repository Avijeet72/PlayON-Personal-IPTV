# PlayON-Personal-IPTV
Personal Intelligent IPTV Engine for worldwide channel discovery, stream testing, speed ranking, multi-source backup, and automated private playlist generation.
PlayON Personal IPTV Engine

A private, intelligent IPTV playlist discovery, validation, monitoring, and generation system.

Core Features

- 🌍 Worldwide IPTV channel discovery
- 🇧🇩 Bangladesh and 🇮🇳 India channel discovery
- 🔎 Automatic playlist and stream source collection
- ⚡ Stream response-time and latency testing
- 📡 HLS and supported media stream validation
- 🔄 Multiple sources per channel with automatic ranking
- 🛡️ Dead, unstable, duplicate, and invalid source detection
- 📊 Detailed testing reports
- 🔁 Scheduled automatic playlist updates
- 📁 Personal M3U playlist generation
- 🔐 Private repository and personal-use workflow

Intelligent Engine

The engine will:

1. Discover candidate channel sources.
2. Normalize channel names and identify duplicates.
3. Test candidate streams repeatedly.
4. Measure response time and stability.
5. Rank working sources.
6. Organize alternative sources for each channel.
7. Generate an updated personal playlist.
8. Save reports for every update cycle.

Publishing Policy

- Generate playlists separately from the public PlayON playlist.
- Keep the personal playlist in this private repository.
- Never modify the existing "Active-PlayON.m3u".
- Never modify the PlayON player.
- Keep detailed reports of rejected and unavailable sources.
- Respect source licensing, redistribution permissions, authentication, and access restrictions.

Automation

The engine is intended to support scheduled discovery, validation, reporting, and playlist generation through GitHub Actions.

Important

A successful HTTP or HLS response does not guarantee uninterrupted playback, worldwide availability, or redistribution permission.

Project: PlayON Personal IPTV Engine
Purpose: Personal IPTV playlist management
Visibility: Private
