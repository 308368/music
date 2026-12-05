import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/src/main/python"))
import availability
import music_trove
import phone_music


class SearchRecordingFallbackTests(unittest.TestCase):
    title = "黑夜问白天"
    artist = "林俊杰"
    media_url = "https://www.musictrove.cn/srm/" + "a" * 32 + ".mp3"

    def setUp(self):
        availability.clear_cache()
        self.addCleanup(availability.clear_cache)

    def search(self, *, restricted=False, recording_album="伟大的渺小", recording_duration=292,
               reject_large_page=False, gd_unavailable=False):
        row = {"id": "86312", "name": self.title, "artist": [self.artist],
               "album": self.title, "duration": 292, "restricted": restricted}

        netease_counts = []

        def gd_request(upstream, kind, proxy, **params):
            if kind == "search":
                if upstream == "netease":
                    netease_counts.append(params["count"])
                    if gd_unavailable or (reject_large_page and params["count"] > 6):
                        raise phone_music.GDError("upstream_unavailable")
                return [row] if upstream == "netease" else []
            self.assertEqual((upstream, kind, restricted), ("netease", "url", False))
            return {"url": ""}

        def trove_html(session, path, params=None):
            if path == "/search":
                return f'<a href="/26.htm">《{self.title}》 - {self.artist} [MP3]</a>'
            self.assertEqual(path, "/26.htm")
            return f'new APlayer({{audio:{{name:"{self.title}",artist:"{self.artist}",url:"{self.media_url}"}}}});'

        tags = SimpleNamespace(title=self.title, artist=self.artist, album=recording_album, duration=recording_duration)
        audio = MagicMock(status_code=206, headers={"Content-Type": "audio/mpeg",
                                                   "Content-Range": "bytes 0-511/4670000"})
        audio.__enter__.return_value = audio
        audio.iter_content.return_value = [bytes.fromhex("ff fb 90 64") + bytes(508)]
        with patch.object(phone_music.NekoProvider, "search", return_value={"results": []}), \
                patch.object(phone_music.GDProvider, "_request", side_effect=gd_request), \
                patch.object(music_trove, "_html", side_effect=trove_html), \
                patch.object(music_trove, "_read_tags", return_value=(4670000, tags)) as read_tags, \
                patch.object(music_trove, "_get_audio", return_value=audio):
            response = json.loads(phone_music.api("/api/search", urlencode({"q": self.title, "limit": 50}), ""))
        if reject_large_page:
            self.assertEqual(netease_counts, [6])
        read_tags.assert_called()
        return response["results"]

    def test_search_keeps_recording_when_only_music_trove_can_play(self):
        for restricted in (False, True):
            with self.subTest(restricted=restricted):
                availability.clear_cache()
                rows = self.search(restricted=restricted)
                self.assertEqual([(row["id"], row["title"], row["channel"]) for row in rows],
                                 [("gd-netease-86312", self.title, self.artist)])
                self.assertEqual(rows[0]["preferredSourceId"], "trove")
                self.assertGreater(rows[0]["preferredSourceVerifiedAt"], 0)

    def test_search_rejects_music_trove_recording_with_wrong_album_or_duration(self):
        for album, duration in (("现场专辑", 292), ("伟大的渺小", 220)):
            with self.subTest(album=album, duration=duration):
                availability.clear_cache()
                self.assertEqual(self.search(recording_album=album, recording_duration=duration), [])

    def test_large_ui_limit_uses_supported_page_size_and_keeps_playable_recording(self):
        rows = self.search(reject_large_page=True)
        self.assertEqual([(row["title"], row["channel"]) for row in rows], [(self.title, self.artist)])

    def test_music_trove_matches_official_metadata_during_gd_outage(self):
        metadata = [{"id": 78421, "name": self.title, "artists": [{"name": self.artist}],
                     "album": {"name": self.title}, "duration": 292200}]
        with patch("lyric_candidates.netease_song_metadata", return_value=metadata) as search:
            rows = self.search(gd_unavailable=True)
        search.assert_called_once()
        self.assertEqual([(row["id"], row["title"], row["channel"], row["duration"]) for row in rows],
                         [("gd-netease-78421", self.title, self.artist, "4:52")])
