import json
import sys
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch
from urllib.parse import urlencode

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/src/main/python"))
import phone_music


def lyrics(*, synced="", plain=""):
    return {"found": bool(synced or plain), "instrumental": False,
            "trackName": "测试歌曲", "artistName": "歌手", "syncedLyrics": synced, "plainLyrics": plain}


class LyricsFallbackTests(unittest.TestCase):
    def call(self, **params):
        return json.loads(phone_music.api("/api/lyrics", urlencode({"id": "neko-42", **params})))

    def test_primary_synced_lyrics_do_not_trigger_alternate_or_catalogue_lookup(self):
        primary = lyrics(synced="[00:02.50]主源歌词")
        with patch.object(phone_music.NekoProvider, "lyrics", return_value=primary) as neko, \
                patch.object(phone_music.GDProvider, "lyrics") as gd, \
                patch.object(phone_music, "_search") as catalogue:
            result = self.call(alternateIds=json.dumps(["gd-netease-23"]), title="测试歌曲", artist="歌手",
                               album="测试专辑", duration="3:30")
        self.assertEqual(result, primary)
        neko.assert_called_once_with("neko-42", "")
        gd.assert_not_called()
        catalogue.assert_not_called()

    def test_verified_alternate_synced_lyrics_precede_primary_plain_and_skip_duplicates(self):
        alternate = lyrics(synced="[00:01.50]备用歌词")
        with patch.object(phone_music.NekoProvider, "lyrics", return_value=lyrics(plain="主源歌词")) as neko, \
                patch.object(phone_music.GDProvider, "lyrics", return_value=alternate) as gd, \
                patch.object(phone_music, "_search") as catalogue:
            result = self.call(alternateIds=json.dumps(["neko-42", "gd-netease-23", "gd-netease-23", "invalid-id"]),
                               title="测试歌曲", artist="歌手", album="测试专辑")
        self.assertEqual(result, alternate)
        neko.assert_called_once_with("neko-42", "")
        gd.assert_called_once_with("gd-netease-23", "")
        catalogue.assert_not_called()

    def test_timeout_in_alternate_keeps_existing_plain_lyrics(self):
        primary = lyrics(plain="保留主源纯文本")
        started, release = Event(), Event()

        def slow_lyrics(*args):
            started.set()
            release.wait(3)
            return lyrics()

        with patch.object(phone_music, "_LYRICS_LOOKUP_SECONDS", 0.1), \
                patch.object(phone_music.NekoProvider, "lyrics", return_value=primary), \
                patch.object(phone_music.GDProvider, "lyrics", side_effect=slow_lyrics):
            try:
                self.assertEqual(self.call(alternateIds=json.dumps(["gd-netease-23"])), primary)
                self.assertTrue(started.is_set())
            finally:
                release.set()

    def test_catalogue_fallback_requires_unique_matching_recording(self):
        requested = {"title": "测试歌曲", "artist": "歌手", "album": "原专辑", "duration": "3:30"}
        matching = {"id": 43, "title": "测试歌曲", "artist": "歌手", "album": "原专辑", "duration": 211}
        wrong_version = {"id": 44, "title": "测试歌曲（Live）", "artist": "歌手", "album": "原专辑", "duration": 210}
        wrong_artist = dict(matching, id=45, artist="另一位歌手")
        wrong_album = dict(matching, id=46, album="现场专辑")
        wrong_duration = dict(matching, id=47, duration=230)
        no_evidence = dict(matching, id=48, album="未知专辑", duration=None)
        primary = lyrics()
        fallback = lyrics(synced="[00:12]同版本歌词")
        lookups = [wrong_version, wrong_artist, wrong_album, wrong_duration, no_evidence]
        with patch.object(phone_music.NekoProvider, "lyrics", side_effect=[primary, fallback, primary, primary]) as neko, \
                patch.object(phone_music.GDProvider, "search", side_effect=requests.Timeout), \
                patch.object(phone_music, "_search", side_effect=[[*lookups, matching],
                             [matching, dict(matching, id=49)], lookups]) as catalogue:
            self.assertEqual(self.call(**requested), fallback)
            self.assertEqual(self.call(**requested), primary)
            self.assertEqual(self.call(**requested), primary)
        self.assertEqual([call.args[0] for call in neko.call_args_list], ["neko-42", "neko-43", "neko-42", "neko-42"])
        self.assertEqual([call.args[0] for call in catalogue.call_args_list], ["测试歌曲 歌手"] * 3)


if __name__ == "__main__":
    unittest.main()
