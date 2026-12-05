import sys
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/src/main/python"))
import gd_provider as gd
import jamendo_provider as jamendo
import media_probe as probe
import phone_music


MP3 = bytes.fromhex("ff fb 90 64") + bytes(20)


def audio_response(status=206, mime="audio/mpeg", chunks=(MP3,)):
    response = MagicMock(status_code=status, headers={"Content-Type": mime})
    response.__enter__.return_value = response
    response.iter_content.return_value = iter(chunks)
    return response


class MediaProbeTests(unittest.TestCase):
    def test_neko_checks_media_bytes_through_requested_proxy_and_closes(self):
        def chunks():
            yield MP3[:2]
            yield MP3[2:]
            self.fail("probe continued reading a full response after checking the header")

        response = audio_response(status=200, chunks=chunks())
        session = Mock()
        session.get.return_value = response
        url = "https://music.nekocore.cn/audio/song.mp3"
        with patch.object(phone_music, "_resolve", return_value={"url": url}) as resolve, \
                patch.object(phone_music, "_session", return_value=nullcontext(session)) as open_session:
            self.assertTrue(probe.check_track("neko-42", "proxy", {}))
        resolve.assert_called_once_with("42", "proxy")
        open_session.assert_called_once_with("proxy")
        self.assertEqual(session.get.call_args.kwargs["headers"]["Range"], "bytes=0-511")
        self.assertTrue(session.get.call_args.kwargs["stream"])
        response.__exit__.assert_called_once()

    def test_rejects_empty_errors_and_disguised_bodies(self):
        for status, mime, content in (
            (200, "audio/mpeg", b""),
            (416, "audio/mpeg", MP3),
            (200, "text/html", MP3),
            (206, "audio/mpeg", b"<!DOCTYPE html>"),
            (200, "application/octet-stream", b'{"error":"denied"}'),
            (206, "audio/mpeg", b"\xff" * 20),
        ):
            with self.subTest(status=status, mime=mime, content=content):
                self.assertFalse(probe._readable(audio_response(status, mime, (content,))))

    def test_jamendo_resolves_licensed_audio_and_checks_provider_stream(self):
        provider = Mock()
        provider._resolve.return_value = {"url": "https://example.invalid/music"}
        response = audio_response(mime="audio/mp4", chunks=(b"\x00\x00\x00\x18ftypM4A ",))
        provider._open_audio.return_value = response
        with patch.object(jamendo, "_session", return_value=nullcontext("session")):
            self.assertTrue(probe.check_track("jamendo-123", "px", {"jamendo": provider}))
        provider._resolve.assert_called_once_with("jamendo-123", "px")
        self.assertEqual(provider._open_audio.call_args.args[:2], ("session", provider._resolve.return_value["url"]))
        response.__exit__.assert_called_once()
        provider._open_audio.reset_mock()
        provider._resolve.side_effect = jamendo.JamendoError("restricted")
        self.assertFalse(probe.check_track("jamendo-123", "", {"jamendo": provider}))
        provider._open_audio.assert_not_called()

    def test_restricted_gd_never_resolves(self):
        provider = Mock()
        provider._record.return_value.restricted = True
        self.assertFalse(probe.check_track("gd-netease-42", "", {"gd": provider}))
        provider._resolve.assert_not_called()

    def test_gd_media_and_quota_reserve(self):
        provider = gd.GDProvider()
        quota = gd._Quota()
        api_session = Mock()
        url = "https://m701.music.126.net/music.mp3"
        api_session.get.return_value = audio_response(200, "application/json", (('{"url":"%s"}' % url).encode(),))
        with patch.object(gd, "_QUOTA", quota), patch.object(provider, "_record", return_value=Mock(restricted=False)), \
                patch.object(gd, "_session", return_value=nullcontext(api_session)), \
                patch.object(provider, "_open_audio", return_value=audio_response()) as open_audio:
            for _ in range(gd._REQUEST_LIMIT - gd._PLAYBACK_RESERVE - 1):
                quota.take(cover=False)
            self.assertTrue(probe.check_track("gd-netease-42", "", {"gd": provider}))
            self.assertEqual(open_audio.call_args.args[:3], ("netease", api_session, url))
            with self.assertRaises(probe.ProbeDeferred):
                probe.check_track("gd-netease-42", "", {"gd": provider})
            for _ in range(6):
                quota.take(cover=False)
            api_session.get.assert_called_once()

    def test_gd_backoff_defers_even_with_normal_budget(self):
        provider = gd.GDProvider()
        quota = gd._Quota()
        quota.backoff("60")
        with patch.object(gd, "_QUOTA", quota), patch.object(provider, "_record", return_value=Mock(restricted=False)), \
                patch.object(gd, "_session") as session:
            with self.assertRaises(probe.ProbeDeferred):
                probe.check_track("gd-netease-42", "", {"gd": provider})
            session.assert_not_called()

    def test_unknown_ids_and_retryable_network_failure(self):
        with patch.object(phone_music, "_resolve", side_effect=probe.requests.Timeout()) as resolve:
            self.assertFalse(probe.check_track("unknown-42", "", {}))
            resolve.assert_not_called()
            with self.assertRaises(probe.ProbeDeferred):
                probe.check_track("neko-42", "", {})

    def test_temporary_responses_defer_and_gone_media_does_not(self):
        for status in (408, 429, 500, 503):
            with self.subTest(status=status), self.assertRaises(probe.ProbeDeferred):
                probe._readable(audio_response(status))
        self.assertFalse(probe._readable(audio_response(404)))

    def test_temporary_provider_errors_defer_verification(self):
        for track_id, provider_key, error in (
            ("gd-netease-42", "gd", gd.GDError("upstream_unavailable")),
            ("jamendo-42", "jamendo", jamendo.JamendoError("rate_limited")),
        ):
            with self.subTest(track_id=track_id):
                provider = Mock()
                provider._record.return_value.restricted = False
                provider._resolve.side_effect = error
                with self.assertRaises(probe.ProbeDeferred):
                    probe.check_track(track_id, "", {provider_key: provider})
