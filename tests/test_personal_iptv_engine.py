import importlib.util
import unittest
from unittest.mock import patch
from pathlib import Path

spec = importlib.util.spec_from_file_location("engine", Path(__file__).parents[1] / ".github/scripts/personal_iptv_engine.py")
engine = importlib.util.module_from_spec(spec)
spec.loader.exec_module(engine)

class ParserTests(unittest.TestCase):
    def test_parse_multiple_channels(self):
        data = '#EXTM3U\n#EXTINF:-1 tvg-id="abc" group-title="News",Example News\nhttps://example.com/live.m3u8\n#EXTINF:-1,Radio One\nhttps://radio.example.org/live.mp3\n'
        rows = list(engine.parse_m3u(data))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["name"], "Example News")
        self.assertEqual(rows[0]["tvg_id"], "abc")
        self.assertEqual(rows[1]["name"], "Radio One")

    def test_reject_credentials_query_and_non_http(self):
        self.assertFalse(engine.safe_url("https://user:pass@example.com/live.m3u8"))
        self.assertFalse(engine.safe_url("https://example.com/live.m3u8?token=secret"))
        self.assertFalse(engine.safe_url("file:///etc/passwd"))
        self.assertFalse(engine.safe_url("https://example.com/live\\x14.m3u8"))

class ProbeSafetyTests(unittest.TestCase):
    def test_probe_skips_control_character_urls_without_network_access(self):
        with patch.object(engine, "safe_url", return_value=False):
            self.assertIsNone(engine.probe("https://example.com/live\\x14.m3u8"))


discovery_spec = importlib.util.spec_from_file_location(
    "discovery", Path(__file__).parents[1] / ".github/scripts/discover_github_playlists.py"
)
discovery = importlib.util.module_from_spec(discovery_spec)
discovery_spec.loader.exec_module(discovery)


class DiscoveryTests(unittest.TestCase):
    @patch.object(discovery.socket, "getaddrinfo", return_value=[(None, None, None, None, ("8.8.8.8", 443))])
    def test_query_allowed_only_for_allowlisted_host(self, _dns):
        self.assertTrue(discovery.safe_public_url(
            "https://html.duckduckgo.com/html/?q=public+playlist",
            allow_query_hosts=("html.duckduckgo.com",),
        ))
        self.assertFalse(discovery.safe_public_url("https://example.com/list.m3u?token=x"))

    @patch.object(discovery, "safe_public_url", return_value=True)
    @patch.object(discovery, "fetch", return_value=(
        '<a href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Flist.m3u">result</a>',
        "https://html.duckduckgo.com/html/?q=playlist",
    ))
    def test_search_web_extracts_wrapped_playlist_link(self, fetch_mock, _safe):
        found = discovery.search_web("public playlist")
        self.assertIn("https://example.org/list.m3u", found)
        self.assertEqual(fetch_mock.call_args.kwargs["allow_query_hosts"], ("html.duckduckgo.com",))


if __name__ == "__main__":
    unittest.main()
