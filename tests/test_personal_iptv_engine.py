import importlib.util
import unittest
from unittest.mock import patch
from pathlib import Path

spec = importlib.util.spec_from_file_location("engine", Path(__file__).parents[1] / ".github/scripts/personal_iptv_engine.py")
engine = importlib.util.module_from_spec(spec)
spec.loader.exec_module(engine)

class ParserTests(unittest.TestCase):
    def test_candidate_selection_round_robins_across_feeds(self):
        feeds = [
            [{"name": "A1"}, {"name": "A2"}, {"name": "A3"}],
            [{"name": "B1"}, {"name": "B2"}],
            [{"name": "C1"}],
        ]
        selected = engine.select_candidates(feeds, 4)
        self.assertEqual([x["name"] for x in selected], ["A1", "B1", "C1", "A2"])

    def test_candidate_selection_respects_limit(self):
        feeds = [[{"name": f"A{i}"} for i in range(5)], [{"name": "B1"}]]
        self.assertEqual(len(engine.select_candidates(feeds, 3)), 3)

    def test_country_aware_sampling_reserves_bangladesh_and_india_capacity(self):
        feeds = [[
            {"name": "BD One", "tvg_id": "BDOne.bd@HD", "url": "https://a.example/bd1.m3u8"},
            {"name": "IN One", "tvg_id": "INOne.in@HD", "url": "https://a.example/in1.m3u8"},
            {"name": "Other One", "tvg_id": "Other.us@HD", "url": "https://a.example/us1.m3u8"},
            {"name": "BD Two", "tvg_id": "BDTwo.bd@HD", "url": "https://a.example/bd2.m3u8"},
            {"name": "IN Two", "tvg_id": "INTwo.in@HD", "url": "https://a.example/in2.m3u8"},
        ], [
            {"name": "BD Three", "tvg_id": "BDThree.bd@HD", "url": "https://b.example/bd3.m3u8"},
            {"name": "IN Three", "tvg_id": "INThree.in@HD", "url": "https://b.example/in3.m3u8"},
        ]]
        selected = engine.select_candidates(feeds, 8)
        codes = [engine.country_code(item) for item in selected]
        self.assertGreaterEqual(codes.count("bd"), 2)
        self.assertGreaterEqual(codes.count("in"), 2)
        self.assertEqual(len(selected), 7)

    def test_country_code_reads_tvg_id_suffix(self):
        self.assertEqual(engine.country_code({"tvg_id": "Channel.bd@HD"}), "bd")
        self.assertEqual(engine.country_code({"tvg_id": "Channel.in@SD"}), "in")
        self.assertEqual(engine.country_code({"tvg_id": "unknown"}), "")

    def test_parse_multiple_channels(self):
        data = '#EXTM3U\n#EXTINF:-1 tvg-id="abc" group-title="News",Example News\nhttps://example.com/live.m3u8\n#EXTINF:-1,Radio One\nhttps://radio.example.org/live.mp3\n'
        rows = list(engine.parse_m3u(data))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["name"], "Example News")
        self.assertEqual(rows[0]["tvg_id"], "abc")
        self.assertEqual(rows[1]["name"], "Radio One")

    def test_parse_extinf_with_commas_inside_quoted_attributes(self):
        data = '#EXTINF:-1 tvg-logo="https://example.com/a,b.png" group-title="Movies" x-type="movie",A Film, 2024\nhttps://example.com/movie.mp4\n'
        row = list(engine.parse_m3u(data))[0]
        self.assertEqual(row["name"], "A Film, 2024")
        self.assertEqual(row["logo"], "https://example.com/a,b.png")
        self.assertTrue(row["is_vod"])

    def test_classify_explicit_vod_separately_from_live_tv(self):
        movie = {"group": "Movies", "attrs": {"x-type": "movie"}}
        live = {"group": "News", "attrs": {"tvg-id": "news.in@HD"}}
        self.assertTrue(engine.is_vod_item(movie))
        self.assertFalse(engine.is_vod_item(live))

    def test_classify_multilabel_vod_group_titles(self):
        for group in ("Movies;Series", "Series;Auto", "General;Movies", "News;VOD"):
            with self.subTest(group=group):
                self.assertTrue(engine.is_vod_item({"group": group, "attrs": {}}))

    def test_recover_nested_extinf_metadata_after_first_comma(self):
        data = '#EXTM3U\n#EXTINF:-1 group-title="klowdtv",-1 tvg-id="CineSony.us@SD",Cine Sony (720p)\nhttps://example.com/live.m3u8\n'
        row = list(engine.parse_m3u(data))[0]
        self.assertEqual(row["name"], "Cine Sony (720p)")
        self.assertEqual(row["tvg_id"], "CineSony.us@SD")
        self.assertEqual(row["group"], "klowdtv")

    def test_adult_content_labels_are_flagged(self):
        samples = [
            {"name": "Adult Movies", "group": "Movies", "attrs": {}},
            {"name": "Premium", "group": "XXX", "attrs": {}},
            {"name": "Late Night", "group": "Entertainment", "attrs": {"rating": "18+"}},
            {"name": "Channel", "group": "General", "attrs": {"description": "NSFW content"}},
            {"name": "Channel", "group": "General", "attrs": {}, "url": "https://adult.example/live.m3u8"},
        ]
        for item in samples:
            with self.subTest(item=item):
                self.assertTrue(engine.is_adult_item(item))

    def test_adult_entries_are_written_only_to_quarantine_playlist(self):
        from tempfile import TemporaryDirectory
        import json
        feed_text = (
            '#EXTM3U\n'
            '#EXTINF:-1 group-title="News",Safe News\n'
            'https://safe.example/live.m3u8\n'
            '#EXTINF:-1 group-title="XXX",Adult Channel\n'
            'https://adult.example/live.m3u8\n'
            '#EXTINF:-1 group-title="18+",Tokenized Adult\n'
            'https://adult.example/live.m3u8?token=secret\n'
        )
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(engine, "fetch_text", return_value=feed_text), patch.object(
                engine, "probe", return_value=350.0
            ), patch.object(engine, "safe_url", return_value=True):
                engine.build(["https://feed.example/list.m3u"], root / "Personal-PlayON.m3u", root / "report.json")
            live = (root / "Personal-PlayON.m3u").read_text()
            vod = (root / "Personal-PlayON-VOD.m3u").read_text()
            quarantine = (root / "Quarantined-Adult-PlayON.m3u").read_text()
            report = json.loads((root / "report.json").read_text())
            self.assertIn("Safe News", live)
            self.assertNotIn("Adult Channel", live)
            self.assertNotIn("Adult Channel", vod)
            self.assertIn("Adult Channel", quarantine)
            self.assertIn("https://adult.example/live.m3u8", quarantine)
            self.assertNotIn("secret", quarantine)
            self.assertEqual(report["adult_quarantined_candidate_count"], 2)

    def test_adult_filter_avoids_common_false_positive_substrings(self):
        self.assertFalse(engine.is_adult_item({
            "name": "Essex News", "group": "News", "attrs": {},
            "url": "https://news.example/live.m3u8"
        }))
        self.assertFalse(engine.is_adult_item({
            "name": "Sports HD", "group": "Sports", "attrs": {},
            "url": "https://sports.example/live.m3u8"
        }))

    def test_reject_credentials_query_and_non_http(self):
        self.assertFalse(engine.safe_url("https://user:pass@example.com/live.m3u8"))
        self.assertFalse(engine.safe_url("https://example.com/live.m3u8?token=secret"))
        self.assertFalse(engine.safe_url("file:///etc/passwd"))
        self.assertFalse(engine.safe_url("https://example.com/live/\x02bad.m3u8"))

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



class MultiSourceOutputTests(unittest.TestCase):
    def test_build_writes_extinf_then_tiered_source_directives(self):
        from tempfile import TemporaryDirectory
        feed_text = (
            '#EXTM3U\n'
            '#EXTINF:-1 tvg-id="news.one" tvg-logo="https://logo.example/news.png",News One\n'
            'https://fast.example/live.m3u8\n'
            '#EXTINF:-1 tvg-id="news.one" tvg-logo="https://logo.example/news.png",News One\n'
            'https://backup.example/live.m3u8\n'
            '#EXTINF:-1 tvg-id="news.one" tvg-logo="https://logo.example/news.png",News One\n'
            'https://slow.example/live.m3u8\n'
        )
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(engine, "fetch_text", return_value=feed_text), patch.object(
                engine, "probe", side_effect=[350.0, 1400.0, 3200.0]
            ):
                engine.build(["https://feed.example/list.m3u"], root / "out.m3u", root / "report.json")
            output = (root / "out.m3u").read_text()
            self.assertIn('tvg-id="news.one" tvg-logo="https://logo.example/news.png"', output)
            self.assertIn('#PLAYON-SOURCE:STRONG https://fast.example/live.m3u8', output)
            self.assertIn('#PLAYON-SOURCE:MEDIUM https://backup.example/live.m3u8', output)
            self.assertIn('#PLAYON-SOURCE:SLOW https://slow.example/live.m3u8', output)
            self.assertEqual(output.count("#EXTINF:"), 1)


if __name__ == "__main__":
    unittest.main()
