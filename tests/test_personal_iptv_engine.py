import importlib.util
import unittest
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

if __name__ == "__main__":
    unittest.main()
