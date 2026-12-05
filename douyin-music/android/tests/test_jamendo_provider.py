import json
import socket
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests
from requests.structures import CaseInsensitiveDict

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/src/main/python"))
import jamendo_provider as jamendo


COVER = "https://usercontent.jamendo.com?type=track&id=42&width=300"
AUDIO = "https://prod-1.storage.jamendo.com/?trackid=42&format=mp32"
LICENSE = "http://creativecommons.org/licenses/by-nc-nd/3.0/"
CATALOGUE_ROW = {
    "id": "42", "name": "Original", "artist_name": "Artist", "album_name": "",
    "duration": 184, "image": COVER, "album_image": "", "audio": AUDIO,
    "audiodownload_allowed": False, "license_ccurl": LICENSE,
}


def response(status=200, *, headers=None, content=b""):
    result = requests.Response()
    result.status_code = status
    result.headers = CaseInsensitiveDict(headers or {})
    result._content = content
    result._content_consumed = True
    return result


def api_response(rows, *, code=0, status="success"):
    payload = {"headers": {"status": status, "code": code}, "results": rows}
    return response(content=json.dumps(payload).encode())


def fake_session(*responses):
    session = MagicMock()
    session.__enter__.return_value = session
    session.get.side_effect = responses
    return session


class JamendoProviderTests(unittest.TestCase):
    proxy = "http://proxy.example:8080"

    def setUp(self):
        self.provider = jamendo.JamendoProvider(" app_123 ")
        with jamendo._cover_lock:
            jamendo._cover_refs.clear()

    def test_search_keeps_singles_and_albums_and_marks_unverified_licences(self):
        album = {**CATALOGUE_ROW, "id": "43", "album_name": "Album", "license_ccurl": ""}
        with patch.object(jamendo, "_session", return_value=fake_session(
            api_response([None, CATALOGUE_ROW, CATALOGUE_ROW, album]),
        )) as session_factory:
            result = self.provider.search("song", "Original & Artist", self.proxy, 5)

        session_factory.assert_called_once_with(self.proxy)
        session = session_factory.return_value
        self.assertEqual(session.get.call_args.args, (jamendo.API_URL,))
        self.assertEqual(session.get.call_args.kwargs["params"], {
            "client_id": "app_123", "format": "json", "type": "single albumtrack",
            "search": "Original & Artist", "limit": 5, "include": "licenses",
            "imagesize": 300, "audioformat": "mp32",
        })
        self.assertFalse(session.get.call_args.kwargs["allow_redirects"])
        self.assertEqual(result["query"], "Original & Artist")
        first, second = result["results"]
        self.assertEqual(first, {
            "id": "jamendo-42", "source": "jamendo", "upstream": "jamendo", "sourceTrackId": "42",
            "title": "Original", "channel": "Artist", "album": "", "duration": "3:04",
            "thumbnail": "/api/cover?id=jamendo-42", "rank": 1, "resultType": "song", "version": "unknown",
            "sourcePageUrl": "https://www.jamendo.com/track/42", "playable": True, "availabilityReason": "",
            "licenseUrl": "https://creativecommons.org/licenses/by-nc-nd/3.0/",
        })
        self.assertEqual(second["album"], "Album")
        self.assertFalse(second["playable"])
        self.assertEqual(second["availabilityReason"], "license_unverified")

    def test_missing_id_never_opens_network_and_remote_business_errors_are_classified(self):
        with patch.object(jamendo, "_session") as session_factory:
            empty = jamendo.JamendoProvider("")
            self.assertEqual(empty.status(), "setup_required")
            with self.assertRaises(jamendo.JamendoError) as error:
                empty.search("song", "song", self.proxy, 5)
            self.assertEqual(error.exception.status, "setup_required")
            session_factory.assert_not_called()
        self.assertEqual(self.provider.status(), "configured")
        for code, expected in [(5, "invalid_client_id"), (6, "rate_limited"), (11, "suspended")]:
            with self.subTest(code=code), patch.object(jamendo, "_session", return_value=fake_session(
                api_response([], code=code, status="failed"),
            )):
                with self.assertRaises(jamendo.JamendoError) as error:
                    self.provider.search("song", "song", self.proxy, 5)
                self.assertEqual(error.exception.status, expected)
        session = fake_session(requests.RequestException("secret: app_123"))
        with patch.object(jamendo, "_session", return_value=session):
            with self.assertRaises(jamendo.JamendoError) as error:
                self.provider.search("song", "song", self.proxy, 5)
        self.assertEqual(error.exception.status, "unavailable")
        self.assertNotIn("app_123", str(error.exception))
        self.assertTrue(error.exception.__suppress_context__)

    def test_lyrics_use_single_track_and_distinguish_timed_plain_and_empty(self):
        for text, timed, plain in (
            ("Words only", "", "Words only"), ("[00:01.20]Words", "[00:01.20]Words", ""), (None, "", ""),
        ):
            with self.subTest(text=text), patch.object(self.provider, "_request", return_value=[
                {**CATALOGUE_ROW, "lyrics": text},
            ]) as request:
                self.assertEqual(self.provider.lyrics("jamendo-42", self.proxy), {
                    "found": bool(text), "instrumental": False, "trackName": "Original", "artistName": "Artist",
                    "syncedLyrics": timed, "plainLyrics": plain,
                })
                request.assert_called_once_with(self.proxy, id="42", limit=1, include="lyrics")

    def test_cover_ref_is_reused_from_search_and_response_is_bounded_and_typed(self):
        session = fake_session(response(headers={"Content-Type": "image/png"}, content=b"png"))
        with patch.object(self.provider, "_request", return_value=[CATALOGUE_ROW]) as request, \
                patch.object(jamendo, "_session", return_value=session), patch.object(jamendo, "_check_public") as dns:
            self.provider.search("song", "Original", self.proxy, 5)
            second_instance = jamendo.JamendoProvider("app_123")
            self.assertEqual(second_instance.cover("jamendo-42", self.proxy), ("image/png", b"png"))
            request.assert_called_once()
            self.assertEqual(session.get.call_args.args, (COVER,))
            dns.assert_called_once_with("usercontent.jamendo.com")

        for mime, data in (("image/svg+xml", b"<svg />"), ("image/png", b"x" * (1024 * 1024 + 1))):
            with self.subTest(mime=mime), patch.object(jamendo, "_check_public"), \
                    patch.object(jamendo, "_session", return_value=fake_session(response(
                        headers={"Content-Type": mime}, content=data,
                    ))):
                with self.assertRaises(jamendo.JamendoError):
                    self.provider.cover("jamendo-42", self.proxy)

    def test_playback_resolves_fresh_track_and_rejects_unknown_or_restricted_licence(self):
        with patch("audio_gateway.register", return_value="local-playback") as register, \
                patch.object(self.provider, "_request", return_value=[CATALOGUE_ROW]) as request:
            self.assertEqual(self.provider.playback_url("jamendo-42", self.proxy, "ignored", "ignored"), "local-playback")
            request.assert_not_called()
            resolve = register.call_args.args[0]
            self.assertEqual(resolve(), {
                "url": AUDIO, "headers": {}, "expectedDurationMs": 184000, "attribution": {
                    "id": "jamendo-42", "source": "jamendo", "title": "Original", "channel": "Artist",
                    "sourcePageUrl": "https://www.jamendo.com/track/42",
                    "licenseUrl": "https://creativecommons.org/licenses/by-nc-nd/3.0/",
                },
            })
            request.assert_called_once_with(self.proxy, id="42", limit=1, include="licenses", audioformat="mp32")

            for row in (
                {**CATALOGUE_ROW, "license_ccurl": "https://creativecommons.org.example/licenses/by/4.0/"},
                {**CATALOGUE_ROW, "restricted": True},
            ):
                request.return_value = [row]
                with self.assertRaises(jamendo.JamendoError) as error:
                    resolve()
                self.assertEqual(error.exception.status, "restricted")
            request.return_value = [{**CATALOGUE_ROW, "id": "43"}]
            with self.assertRaises(jamendo.JamendoError) as error:
                resolve()
            self.assertEqual(error.exception.status, "not_found")

    def test_fallback_accepts_only_one_matching_full_licensed_recording_with_credit(self):
        matching = dict(CATALOGUE_ROW, album_name="Album")
        alternatives = [
            dict(matching, id="43", name="Original (Live)"),
            dict(matching, id="44", artist_name="Cover singer"),
            dict(matching, id="45", album_name="Different album"),
            dict(matching, id="46", license_ccurl=""),
            dict(matching, id="47", preview=True),
            dict(matching, id="48", duration=None),
            dict(matching, id="50", duration=190),
        ]
        with patch("audio_gateway.register", return_value="local-playback") as register, \
                patch.object(self.provider, "_request", return_value=[*alternatives, matching]) as request:
            self.assertEqual(self.provider.match_playback_url(
                "Original", "Artist", "Album", self.proxy, duration_ms=184000,
            ), "local-playback")
            request.assert_not_called()
            load = register.call_args.args[0]
            stream = load()
            self.assertEqual(stream["url"], AUDIO)
            self.assertEqual(stream["attribution"]["sourcePageUrl"], "https://www.jamendo.com/track/42")
            self.assertEqual(stream["expectedDurationMs"], 184000)
            request.return_value = [matching, dict(matching, id="49")]
            with self.assertRaises(jamendo.JamendoError):
                load()

    def test_fallback_without_configuration_or_album_does_not_register_a_source(self):
        with patch("audio_gateway.register") as register:
            self.assertEqual(jamendo.JamendoProvider("").match_playback_url("Original", "Artist", "Album", ""), "")
            self.assertEqual(self.provider.match_playback_url("Original", "Artist", "", ""), "")
            register.assert_not_called()

    def test_audio_redirects_keep_range_and_reject_non_media_destinations(self):
        redirected = "https://prod-2.storage.jamendo.com/test.mp3"
        audio = response(206, headers={"Content-Type": "Audio/MPEG; name=test.mp3"})
        session = fake_session(response(302, headers={"Location": redirected}), audio)
        headers = {"Range": "bytes=500-"}
        with patch.object(jamendo, "_check_public") as dns:
            self.assertIs(self.provider._open_audio(session, AUDIO, headers), audio)
        self.assertEqual([call.args for call in dns.call_args_list], [
            ("prod-1.storage.jamendo.com",), ("prod-2.storage.jamendo.com",),
        ])
        self.assertEqual([call.args[0] for call in session.get.call_args_list], [AUDIO, redirected])
        self.assertTrue(all(call.kwargs["headers"] == headers for call in session.get.call_args_list))

        for bad in ("http://prod-2.storage.jamendo.com/", "https://127.0.0.1/", "https://storage.jamendo.com.evil/",
                    "https://user@prod-2.storage.jamendo.com/", "https://prod-2.storage.jamendo.com:444/",
                    "https://usercontent.jamendo.com/"):
            with self.subTest(bad=bad), patch.object(jamendo, "_check_public"):
                session = fake_session(response(302, headers={"Location": bad}))
                with self.assertRaises(jamendo.JamendoError):
                    self.provider._open_audio(session, AUDIO, headers)
                session.get.assert_called_once()

    def test_media_dns_rejects_any_nonpublic_address_before_request(self):
        for address in ("127.0.0.1", "169.254.169.254", "100.64.0.1", "224.0.0.2", "::ffff:127.0.0.1", "fc00::1"):
            with self.subTest(address=address), patch.object(jamendo.socket, "getaddrinfo", return_value=[
                (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("8.8.8.8", 443)),
                (socket.AF_INET6, socket.SOCK_STREAM, 0, "", (address, 443)),
            ]):
                session = fake_session()
                with self.assertRaises(jamendo.JamendoError):
                    self.provider._open_audio(session, AUDIO, {})
                session.get.assert_not_called()


if __name__ == "__main__":
    unittest.main()
