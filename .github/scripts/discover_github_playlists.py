#!/usr/bin/env python3
"""Discover public M3U files from curated GitHub repository/user/topic seeds."""
from __future__ import annotations
import json
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]
SEEDS = ROOT / "config/source_repositories.txt"
OUTPUT = ROOT / "config/discovered_feeds.txt"
HEADERS = {"User-Agent": "PlayON-Personal-IPTV/1.0", "Accept": "application/vnd.github+json"}
TIMEOUT = 12
MAX_REPOS = 60
MAX_M3U_PER_REPO = 12

def api(url):
    req = Request(url, headers=HEADERS)
    with urlopen(req, timeout=TIMEOUT) as res:
        return json.loads(res.read(4 * 1024 * 1024).decode("utf-8"))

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
    urls, truncated = set(), []
    for name in dict.fromkeys(repos):
        try:
            found, was_truncated = discover_repo(name)
            urls.update(found)
            if was_truncated:
                truncated.append(name)
        except Exception as exc:
            errors.append({"seed": name, "error": type(exc).__name__})
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text("# Auto-discovered public raw M3U URLs; regenerated each run.\n" +
                      "".join(x + "\n" for x in sorted(urls)), encoding="utf-8")
    print(json.dumps({"repositories_considered": len(set(repos)), "m3u_feeds_found": len(urls),
                      "errors": errors, "truncated_repositories": truncated,
                      "web_seeds_recorded_only": web_seeds}, indent=2))

if __name__ == "__main__":
    main()
