import json
import sys
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/src/main/python"))

import listening_recommendations as listener
import phone_music
import playlist_search


class ListeningRecommendationsTests(unittest.TestCase):
    def test_chart_rank_favors_frequent_artist_with_at_most_two_hot_repeats(self):
        evidence = [
            {"title": "常听一", "channel": "甲", "playCount": 8, "completedCount": 5},
            {"title": "常听二", "channel": "甲", "playCount": 4},
            {"title": "常听三", "channel": "甲", "playCount": 2},
            {"title": "冷门常听", "channel": "甲", "playCount": 30},
            {"title": "跳过这首", "channel": "乙", "playCount": 1, "skips": 4},
        ]
        artists, history = listener._similarity_and_history(json.dumps(evidence), "[]")
        chart = [("热榜第一", "乙"), ("新歌甲", "甲 / 嘉宾"), ("常听二", "甲"),
                 ("常听一", "甲"), ("常听三", "甲"), ("跳过这首", "乙"),
                 *[(f"新歌{index}", "丙") for index in range(8)]]
        result = listener._ranked_chart(chart, artists, history)
        self.assertEqual(result[0]["title"], "新歌甲")
        self.assertEqual(result[0]["recommendationReason"], "artist_hot")
        self.assertEqual([song["title"] for song in result if song["recommendationReason"] == "familiar"],
                         ["常听一", "常听二"])
        self.assertNotIn("冷门常听", [song["title"] for song in result])
        self.assertNotIn("跳过这首", [song["title"] for song in result])

    def test_old_recent_tracks_bootstrap_and_do_not_override_durable_taste(self):
        recent = json.dumps([{"_title": "最近播放", "channel": "旧歌手"}])
        chart = [("大热单曲", "流行歌手"), ("其他歌", "旧歌手"), ("新偏好作品", "新歌手")]
        artists, history = listener._similarity_and_history("[]", recent)
        self.assertEqual(listener._ranked_chart(chart, artists, history)[0]["title"], "其他歌")
        history_rows = [{"title": f"新偏好{i}", "channel": "新歌手", "playCount": 4} for i in range(3)]
        artists, history = listener._similarity_and_history(json.dumps(history_rows), recent)
        self.assertEqual(listener._ranked_chart(chart, artists, history)[0]["title"], "新偏好作品")
        self.assertIn(listener._track_key("最近播放", "旧歌手"), history)

    def test_public_sources_join_and_netease_still_works_without_qishui(self):
        today = date(2026, 12, 5)
        qishui = ("汽水热歌", [("甲一", "艺人"), ("甲二", "艺人")])
        netease = ("网易云音乐热歌榜", [("乙一", "艺人")])
        with (patch.object(listener, "_qishui_chart", return_value=qishui) as first,
              patch.object(listener, "_netease_chart", return_value=netease)):
            source, chart, partial = listener._hot_candidates(today, "", "")
            self.assertEqual(source, "汽水热歌 / 网易云音乐热歌榜")
            self.assertEqual([song[0] for song in chart], ["甲一", "乙一", "甲二"])
            self.assertFalse(partial)
            first.side_effect = OSError
            source, chart, partial = listener._hot_candidates(today, "", "")
            self.assertEqual((source, chart, partial), ("网易云音乐热歌榜", netease[1], True))

    def test_fallback_searches_enabled_catalogues_and_keeps_matching_alternates(self):
        candidate = {"title": "同一首", "channel": "歌手", "recommendationReason": "artist_hot"}
        gd = SimpleNamespace(key="gd", upstream="netease",
                             with_upstream=lambda key: SimpleNamespace(key="gd", upstream=key))
        jamendo = SimpleNamespace(key="jamendo", upstream="jamendo", status=lambda: "configured")
        made = {"joox": "gd-joox-j123", "bilibili": "gd-bilibili-BVabcdefghij", "jamendo": "jamendo-2"}

        def lookup(provider, query, proxy, limit):
            upstream = provider.upstream
            if upstream not in made:
                return [], "ready"
            artist = "其他歌手" if upstream == "bilibili" else "歌手"
            return [{"id": made[upstream], "title": "同一首", "channel": artist,
                     "source": provider.key, "upstream": upstream, "album": "同专辑", "duration": "3:28"}], "ready"

        matched = {}
        with patch.object(phone_music, "_search_song_catalogue", side_effect=lookup) as search:
            partial = listener._match_other_catalogues([candidate], matched, "", {"gd": gd, "jamendo": jamendo})
        self.assertFalse(partial)
        self.assertEqual({call.args[0].upstream for call in search.call_args_list},
                         {"netease", "joox", "bilibili", "jamendo"})
        self.assertEqual({matched[0]["id"], *matched[0]["alternateIds"]}, {"gd-joox-j123", "jamendo-2"})
        self.assertEqual(matched[0]["recommendationReason"], "artist_hot")

    def test_netease_hot_chart_metadata_uses_expected_playlist_and_edition(self):
        album = {"name": "录音室专辑"}
        smart = {"name": "公开热歌", "ar": [{"name": "歌手"}], "al": album}
        live = dict(smart, al={"name": "Live 专场"})
        with patch.object(playlist_search, "_netease_playlist", return_value={"name": "热歌榜", "tracks": [smart, live]}) as fetch:
            self.assertEqual(playlist_search.netease_hot_chart(None), ("网易云音乐热歌榜", [("公开热歌", "歌手")]))
        fetch.assert_called_once_with(None, "3778678", 100)

    def test_android_entry_point_returns_playable_chart_items_in_order(self):
        source = "已有公开榜单"
        chart = [("榜单热歌", "乙"), ("同歌手新歌", "甲")]
        raw = [
            {"id": 22, "title": "同歌手新歌", "artist": "甲", "duration": 202},
            {"id": 10, "title": "榜单热歌", "artist": "乙", "duration": 180},
        ]
        evidence = json.dumps([{"title": "常听种子", "channel": "甲", "playCount": 6}])
        with (patch.object(listener, "_hot_candidates", return_value=(source, chart, False)),
              patch.object(listener, "_artist_hot_candidates", return_value=([], False)),
              patch.object(phone_music, "_request", return_value={"results": raw}) as catalogue):
            payload = json.loads(phone_music.local_recommendations(evidence, "", "2026-12-05"))
        self.assertEqual(payload["status"], "ok")
        self.assertTrue(payload["personalized"])
        self.assertEqual([song["id"] for song in payload["results"]], ["neko-22", "neko-10"])
        self.assertNotIn("常听种子", str(catalogue.call_args))

    def test_artist_hot_catalogue_rejects_songwriter_only_and_live_credits(self):
        album = {"name": "录音室专辑"}
        studio = {"name": "歌手新作", "artists": [{"name": "目标歌手"}], "album": album}
        covers = [dict(studio, name=f"其他歌手作品{i}", artists=[{"name": "别的歌手"}]) for i in range(9)]
        raw = [
            {"result": {"artists": [{"id": 21, "name": "目标歌手."}, {"id": 208, "name": "目标歌手"}]}},
            {"artist": {"id": 208, "name": "目标歌手"},
             "hotSongs": [*covers, dict(studio, name="歌手新作 (Live)"), studio]},
        ]
        with patch.object(playlist_search, "_json", side_effect=raw) as fetch:
            self.assertEqual(playlist_search.netease_artist_hot_chart(None, "目标歌手", 10),
                             [("歌手新作", "目标歌手")])
        self.assertEqual(fetch.call_args_list[1].args[1], "https://music.163.com/api/artist/208")

    def test_artist_hot_supplement_personalizes_when_main_chart_has_no_favorite_artist(self):
        chart = [("榜单热歌", "乙")]
        raw = [
            {"id": 22, "title": "歌手热门新歌", "artist": "甲", "duration": 202},
            {"id": 10, "title": "榜单热歌", "artist": "乙", "duration": 180},
        ]
        evidence = json.dumps([{"title": "常听种子", "channel": "甲", "playCount": 6}])
        with (patch.object(listener, "_hot_candidates", return_value=("榜单", chart, False)),
              patch.object(listener, "_netease_artist_chart", return_value=[("歌手热门新歌", "甲")]) as artist,
              patch.object(phone_music, "_request", return_value={"results": raw})):
            payload = json.loads(phone_music.local_recommendations(evidence, "", "2026-12-05"))
        self.assertEqual(payload["status"], "ok")
        self.assertTrue(payload["personalized"])
        self.assertEqual([song["id"] for song in payload["results"]], ["neko-22", "neko-10"])
        self.assertIn("网易云音乐歌手热门作品", payload["source"])
        artist.assert_called_once_with(date(2026, 12, 5), "", "甲")

    def test_heart_batch_reacts_to_recent_skips_and_finishes_and_excludes_editions(self):
        chart = [("甲的新歌", "甲"), ("乙的新歌", "乙"), ("甲的旧歌 (Live)", "甲 / 嘉宾"),
                 ("第一批乙", "乙"), ("榜单热歌", "丙")]
        old_taste = json.dumps([{"title": "长期最爱", "channel": "甲", "playCount": 40}])
        feedback = json.dumps([
            {"title": "甲的旧歌", "channel": "甲", "skips": 1},
            {"title": "第一批乙", "channel": "乙", "playCount": 1, "completedCount": 1},
        ])
        excluded = json.dumps([
            {"id": "neko-90", "title": "甲的旧歌", "channel": "甲"},
            {"id": "neko-91", "title": "第一批乙", "channel": "乙", "alternateIds": ["neko-92"]},
        ])

        def match(items, proxy):
            ids = {"乙的新歌": "neko-12", "榜单热歌": "neko-92", "甲的新歌": "neko-14"}
            return {index: dict(song, id=ids[song["title"]]) for index, song in items}, False

        with (patch.object(listener, "_hot_candidates", return_value=("热榜", chart, False)),
              patch.object(listener, "_artist_hot_candidates", return_value=([], False)),
              patch.object(listener, "_match_other_catalogues", return_value=False),
              patch.object(phone_music, "_match_neko_catalogue_batch", side_effect=match)):
            result = json.loads(phone_music.heart_recommendations(
                old_taste, device_date="2026-12-06", exclusions_json=excluded,
                session_evidence_json=feedback,
            ))
        self.assertEqual(result["status"], "ok")
        self.assertEqual([row["title"] for row in result["results"]], ["乙的新歌", "甲的新歌"])

    def test_heart_uses_audible_time_even_without_another_completed_play(self):
        artists = {"甲": 20, "乙": 0}
        feedback = json.dumps([{"title": "仍在试听", "channel": "乙", "listenedMs": 60_000}])
        updated = listener._heart_taste(artists, feedback)
        self.assertGreater(updated["乙"], updated["甲"])

    def test_heart_fills_a_short_batch_from_more_chart_candidates(self):
        chart = [(f"榜单歌曲{index}", "艺人") for index in range(40)]

        def match(items, proxy):
            return {
                index: dict(song, id=f"neko-{index + 1}") for index, song in items if index >= 26
            }, False

        with (patch.object(listener, "_hot_candidates", return_value=("热榜", chart, False)),
              patch.object(listener, "_match_other_catalogues", return_value=False),
              patch.object(phone_music, "_match_neko_catalogue_batch", side_effect=match) as fetch):
            result = json.loads(phone_music.heart_recommendations("[]", device_date="2026-12-06"))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(len(result["results"]), 14)
        self.assertEqual(result["results"][0]["title"], "榜单歌曲26")
        self.assertEqual(result["results"][-1]["title"], "榜单歌曲39")
        self.assertEqual([len(call.args[0]) for call in fetch.call_args_list], [25, 15])

    def test_heart_leaves_exhausted_chart_for_retry_instead_of_repeating_the_session(self):
        chart = [("上一批的歌曲", "甲")]
        recent = json.dumps([{"title": "上一批的歌曲", "channel": "甲"}])
        with (patch.object(listener, "_hot_candidates", return_value=("热榜", chart, False)),
              patch.object(phone_music, "_match_neko_catalogue_batch") as match):
            result = json.loads(phone_music.heart_recommendations(
                "[]", device_date="2026-12-06", exclusions_json=recent,
            ))
        self.assertEqual(result["status"], "exhausted")
        self.assertEqual(result["results"], [])
        match.assert_not_called()


if __name__ == "__main__":
    unittest.main()
