import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/src/main/python"))

import phone_music
import qq_music


class QqMusicTests(unittest.TestCase):
    def setUp(self):
        self.session = Mock()
        self.session.post.return_value.status_code = 200
        self.response = self.session.post.return_value

    def test_no_key_or_unknown_mode_makes_no_request(self):
        self.assertEqual(qq_music.recommendations(self.session, "radio", ""), ("not_configured", []))
        self.assertEqual(qq_music.recommendations(self.session, "../search", "qmk-test"), ("unavailable", []))
        self.session.post.assert_not_called()

    def test_business_authorization_error_despite_http_success(self):
        self.response.json.return_value = {"ret": 11534343, "traceId": "sample"}
        self.assertEqual(qq_music.recommendations(self.session, "daily-mix", "qmk-test"), ("unauthorized", []))
        self.session.post.assert_called_once_with(
            "https://a.y.qq.com/discover/daily-mix",
            json={"params": {}, "comm": {"skill_version": "0.0.3"}},
            headers={"Authorization": "Bearer qmk-test"},
            timeout=(5, 10),
            allow_redirects=False,
        )

    def test_gateway_redirect_is_not_followed_or_parsed(self):
        self.response.status_code = 302
        self.assertEqual(qq_music.recommendations(self.session, "radio", "qmk-test"), ("unavailable", []))
        self.response.json.assert_not_called()

    def test_songlist_uses_valid_ids_and_does_not_treat_gateway_links_as_audio(self):
        song = {"songMid": "x123", "songName": " Song ", "singerName": "Artist",
                "songH5Url": "https://bad.example/asset"}
        self.response.json.return_value = {"songlist": [None, song, song, dict(song, songMid="../bad"),
                                                       dict(song, songMid="a4", songName=" ")]}
        self.assertEqual(qq_music.recommendations(self.session, "radio", "qmk-test"), ("ok", [{
            "qqId": "x123", "title": "Song", "channel": "Artist",
            "detailUrl": "https://i2.y.qq.com/a/song/x123",
        }]))

    def test_batch_catalogue_matches_only_exact_tracks_and_keeps_qq_order(self):
        songs = [
            {"qqId": "a1", "title": "Same", "channel": "Artist"},
            {"qqId": "b1", "title": "Wrong version", "channel": "Artist"},
            {"qqId": "c1", "title": "Same name", "channel": "Another"},
            {"qqId": "d1", "title": "Wrong album edition", "channel": "Artist"},
        ]
        catalogue = {"results": [
            {"id": 123, "title": " SAME ", "artist": "artist", "duration": 89},
            {"id": 456, "title": "Wrong version (Live)", "artist": "Artist"},
            {"id": 789, "title": "Same name", "artist": "Other"},
            {"id": 891, "title": "Wrong album edition", "artist": "Artist", "album": "Live at the Theatre"},
        ]}
        with (
            patch.object(qq_music, "recommendations", return_value=("ok", songs)),
            patch.object(phone_music, "_request", return_value=catalogue) as request,
        ):
            payload = json.loads(phone_music.qq_recommendations("radio", "qmk-test", "http://localhost:7890"))
        self.assertEqual(payload["status"], "ok")
        self.assertEqual([song["qqId"] for song in payload["results"]], ["a1", "b1", "c1", "d1"])
        self.assertEqual([song.get("id") for song in payload["results"]], ["neko-123", None, None, None])
        request.assert_called_once_with("/api/music/search", "http://localhost:7890", payload={"items": [
            {"title": "Same", "artist": "Artist"},
            {"title": "Wrong version", "artist": "Artist"},
            {"title": "Same name", "artist": "Another"},
            {"title": "Wrong album edition", "artist": "Artist"},
        ]})

    def test_catalogue_failure_leaves_recommendations_visible_for_a_retry(self):
        songs = [{"qqId": "a", "title": "Title", "channel": "Artist"}]
        with (
            patch.object(qq_music, "recommendations", return_value=("ok", songs)),
            patch.object(phone_music, "_request", side_effect=OSError),
        ):
            payload = json.loads(phone_music.qq_recommendations("daily-mix", "qmk-test"))
        self.assertEqual(payload, {"status": "ok", "results": songs, "matchingIncomplete": True})


if __name__ == "__main__":
    unittest.main()
