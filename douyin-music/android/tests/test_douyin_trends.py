import base64
import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/src/main/python"))

import douyin_trends as trends
import phone_music


class PlaylistTests(unittest.TestCase):
    def test_search_accepts_only_public_qishui_playlist_links(self):
        target = "https://music.douyin.com/qishui/share/playlist?playlist_id=7200303561195061287"
        token = base64.urlsafe_b64encode(target.encode()).decode().rstrip("=")
        html = f"""
            <a href="/ck/a?u=a1{token}&amp;x=1">Bing result</a>
            <a href="https://m.douyin.com/qishui/playlist/7453605210947242024">Share</a>
            <a href="https://music.douyin.com.fake.invalid/qishui/share/playlist?playlist_id=7200000000000000000">Fake</a>
            <a href="https://music.douyin.com/qishui/share/track?track_id=7220000000000000000">Song</a>
        """
        self.assertEqual(
            set(trends._playlist_ids(html)),
            {"7200303561195061287", "7453605210947242024"},
        )

    def test_fetch_uses_the_single_best_playlist_and_its_order(self):
        first_id, second_id = "7200303561195061287", "7188047799517904953"
        third_id = "7203983736064622592"
        titles = {
            first_id: "2018-2026抖音热歌",
            second_id: "2026抖音爆款热歌丨好听到可以单曲循环",
            third_id: "2026抖音热歌排行榜【持续更新】",
        }

        def fetch(_session, url, params):
            if url != trends.METADATA_URL:
                return f'<a href="https://m.douyin.com/qishui/playlist/{third_id}">热歌榜</a>'
            playlist_id = params["playlist_id"]
            return json.dumps({"success": True, "data": {
                "playlist_id": playlist_id,
                "name": titles[playlist_id],
                "owner": "艾君子",
                "songlist": [
                    {"name": playlist_id, "singer": [{"name": "原唱"}]},
                    {"name": "榜单第二首", "singer": [{"name": "甲"}, {"name": "乙"}]},
                ],
            }})

        with patch.object(trends, "_get", side_effect=fetch):
            title, owner, songs = trends.fetch_playlist(None, 2026, 11)

        self.assertEqual(title, titles[third_id])
        self.assertEqual(owner, "艾君子")
        self.assertEqual(songs, [(third_id, "原唱"), ("榜单第二首", "甲 / 乙")])


class RecommendationsCacheTests(unittest.TestCase):
    def setUp(self):
        self.cache_dir = self.enterContext(TemporaryDirectory())
        self.cache_path = Path(self.cache_dir) / "douyin-recommendations.json"
        self.previous = {"source": "旧榜单", "results": [{"id": "neko-1", "title": "第一首"}]}
        self.updated = {"source": "新榜单", "results": [{"id": "neko-2", "title": "第二首"}]}
        self.monthly = self.enterContext(patch.object(phone_music, "_monthly_recommendations"))

    def call(self, *, refresh=False, day="2026-12-03", proxy=""):
        query = "n=20&refresh=1" if refresh else "n=20"
        return json.loads(phone_music.api("/api/playlist", query, proxy, day, self.cache_dir))

    def test_failed_and_empty_refresh_preserve_disk_cache_then_success_replaces_it(self):
        self.monthly.side_effect = [self.previous, phone_music.requests.Timeout(),
                                    {"source": "空榜单", "results": []}, self.updated]
        self.assertEqual(self.call()["results"], self.previous["results"])
        original_file = self.cache_path.read_bytes()
        with self.assertLogs(level="WARNING"):
            failed = self.call(refresh=True)
        self.assertEqual(failed["source"], self.previous["source"])
        self.assertEqual(failed["results"], self.previous["results"])
        self.assertTrue(failed["refreshFailed"])
        self.assertEqual(self.cache_path.read_bytes(), original_file)

        empty = self.call(refresh=True)
        self.assertEqual(empty, failed)
        self.assertEqual(self.cache_path.read_bytes(), original_file)

        reopened = self.call()
        self.assertEqual(reopened["results"], self.previous["results"])
        self.assertNotIn("refreshFailed", reopened)
        self.assertEqual(self.monthly.call_count, 3)

        replaced = self.call(refresh=True)
        self.assertEqual(replaced["source"], self.updated["source"])
        self.assertNotIn("refreshFailed", replaced)
        self.assertEqual(self.call()["results"], self.updated["results"])
        self.assertEqual(self.monthly.call_count, 4)

    def test_failed_refresh_does_not_reuse_a_different_day_or_proxy_cache(self):
        self.monthly.return_value = self.previous
        self.call()
        self.monthly.side_effect = phone_music.requests.Timeout()
        for options in ({"day": "2026-12-04"}, {"proxy": "http://proxy.example:8080"}):
            with self.subTest(**options), self.assertLogs(level="WARNING"):
                response = self.call(refresh=True, **options)
                self.assertEqual(response["results"], [])
                self.assertTrue(response["message"])
        self.assertEqual(self.call()["results"], self.previous["results"])

    def test_empty_first_load_can_fetch_again_without_caching_the_empty_response(self):
        self.monthly.side_effect = [{"source": "空榜单", "results": []}, self.updated]
        self.assertEqual(self.call()["results"], [])
        self.assertFalse(self.cache_path.exists())
        self.assertEqual(self.call()["results"], self.updated["results"])


if __name__ == "__main__":
    unittest.main()
