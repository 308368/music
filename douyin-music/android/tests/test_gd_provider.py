import json
import sys
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/src/main/python"))
import gd_provider as gd


def response(status=200, *, payload=None, headers=None, body=b""):
    result = MagicMock(status_code=status, headers=headers or {})
    result.__enter__.return_value = result
    content = json.dumps(payload).encode() if payload is not None else body
    result.iter_content.return_value = iter((content,))
    return result


class GDProviderTests(unittest.TestCase):
    def setUp(self):
        patches = (
            patch.object(gd, "_QUOTA", gd._Quota()),
            patch.object(gd, "_memory", gd.OrderedDict()),
        )
        for replacement in patches:
            replacement.start()
            self.addCleanup(replacement.stop)
        self.row = {
            "id": "4321", "name": "曲名", "artist": ["甲", "乙"], "source": "netease",
            "album": "专辑", "pic_id": "123", "lyric_id": "789",
        }

    def test_normalizes_sources_and_round_trips_joox_ids(self):
        fixtures = {
            "netease": (self.row["id"], self.row["pic_id"], "https://music.163.com/song?id=4321"),
            "joox": ("bLnv0PqDX_qAlIqapc+Okw==", "aaf707b7fa2e2c8c", gd.ATTRIBUTION_URL),
            "bilibili": ("BV1BZbSzZEGT", "//i0.hdslb.com/bfs/archive/cover.jpg",
                         "https://www.bilibili.com/video/BV1BZbSzZEGT/"),
        }
        for upstream, (raw, pic, source_page) in fixtures.items():
            with self.subTest(upstream=upstream):
                provider = gd.GDProvider(upstream)
                row = dict(self.row, source=upstream, id=raw, pic_id=pic, lyric_id=raw)
                with patch.object(provider, "_request", return_value=[row, row, dict(row, source="other")]) as api:
                    tracks = provider.search("song", "晴天", "proxy", 3)["results"]
                api.assert_called_once_with(upstream, "search", "proxy", name="晴天", count=3, pages=1)
                self.assertEqual(len(tracks), 1)
                track = tracks[0]
                self.assertEqual(track["channel"], "甲 / 乙")
                self.assertEqual(track["sourceTrackId"], raw)
                self.assertEqual(gd._track_parts(track["id"]), (upstream, raw))
                self.assertEqual(track["thumbnail"], "/api/cover?id=" + track["id"])
                self.assertEqual(track["sourcePageUrl"], source_page)
                self.assertEqual(track["availabilityReason"], "")
                self.assertIs(track["playable"], True)
        for invalid in ("gd-joox-Zh", "gd-joox-AA", "gd-joox-Zg=", "gd-netease-0002", "gd-bilibili-AV123"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                gd._track_parts(invalid)

    def test_independent_resource_ids_survive_a_new_process(self):
        with tempfile.TemporaryDirectory() as directory:
            provider = gd.GDProvider(metadata_dir=directory)
            with patch.object(provider, "_request", return_value=[self.row]):
                track_id = provider.search("song", "曲名", "", 1)["results"][0]["id"]
            gd._memory.clear()
            fresh = gd.GDProvider("bilibili", metadata_dir=directory)
            with patch.object(fresh, "_request", return_value={"lyric": "[00:03.00]行"}) as api:
                lyrics = fresh.lyrics(track_id, "")
            api.assert_called_once_with("netease", "lyric", "", id="789")
            self.assertEqual(lyrics["syncedLyrics"], "[00:03.00]行")
            self.assertEqual(lyrics["trackName"], "曲名")

            icon_url = "https://p2.music.126.net/art.jpg"
            image = response(headers={"Content-Type": "image/jpg"}, body=b"image")
            with patch.object(fresh, "_request", return_value={"url": icon_url}) as api, \
                    patch.object(gd, "_open_media", return_value=nullcontext(image)):
                self.assertEqual(fresh.cover(track_id, ""), ("image/jpeg", b"image"))
            api.assert_called_once_with("netease", "pic", "", id="123", size=300)

    def test_no_resource_id_is_not_replaced_with_track_id(self):
        provider = gd.GDProvider()
        with patch.object(provider, "_request", return_value=[dict(self.row, lyric_id="", pic_id="")]) as api:
            item = provider.search("song", "曲名", "", 1)["results"][0]
            self.assertEqual(item["thumbnail"], "")
            self.assertFalse(provider.lyrics(item["id"], "")["found"])
            with self.assertRaises(gd.GDError) as raised:
                provider.cover(item["id"], "")
            self.assertEqual(raised.exception.status, "not_found")
            self.assertEqual(api.call_count, 1)

    def test_quota_is_shared_and_reserves_requests_for_metadata(self):
        with patch.object(gd.time, "monotonic", return_value=10) as clock:
            for _ in range(30):
                gd._QUOTA.take(cover=True)
            with self.assertRaises(gd.GDError):
                gd._QUOTA.take(cover=True)
            self.assertEqual(gd.GDProvider("joox").status(), "configured")
            for _ in range(20):
                gd._QUOTA.take(cover=False)
            self.assertEqual(gd.GDProvider("joox").status(), "rate_limited")
            with self.assertRaises(gd.GDError):
                gd._QUOTA.take(cover=False)
            clock.return_value = 310
            self.assertEqual(gd.GDProvider("netease").status(), "configured")
            gd._QUOTA.take(cover=False)

    def test_http_retry_after_prevents_calls_to_other_upstreams(self):
        api = Mock()
        api.get.return_value = nullcontext(response(429, headers={"Retry-After": "45"}))
        with patch.object(gd, "_session", return_value=nullcontext(api)), \
                patch.object(gd.time, "monotonic", return_value=10) as clock:
            with self.assertRaises(gd.GDError) as first:
                gd.GDProvider().search("song", "关键词", "", 1)
            self.assertEqual(first.exception.status, "rate_limited")
            clock.return_value = 54
            with self.assertRaises(gd.GDError):
                gd.GDProvider("joox").search("song", "关键词", "", 1)
            self.assertEqual(api.get.call_count, 1)
            clock.return_value = 55
            self.assertEqual(gd.GDProvider("bilibili").status(), "configured")

    def test_malformed_response_sets_recent_unavailable_state(self):
        api = Mock()
        api.get.return_value = nullcontext(response(body=b"<!DOCTYPE html>"))
        with patch.object(gd, "_session", return_value=nullcontext(api)):
            with self.assertRaises(gd.GDError) as caught:
                gd.GDProvider().search("song", "关键词", "", 1)
        self.assertEqual(caught.exception.status, "upstream_unavailable")
        self.assertEqual(gd.GDProvider().status(), "upstream_unavailable")
        self.assertEqual(gd.GDProvider("joox").status(), "configured")

    def test_upstream_restricted_track_never_requests_audio_url(self):
        provider = gd.GDProvider()
        track_id = "gd-netease-4321"
        with patch.object(provider, "_request", return_value=[dict(self.row, vip=True)]) as api, \
                patch("audio_gateway.register") as register:
            item = provider.search("song", "曲名", "", 1)["results"][0]
            self.assertIs(item["playable"], False)
            self.assertTrue(item["availabilityReason"])
            with self.assertRaises(gd.GDError) as restricted:
                provider.playback_url(track_id, "", "", "")
            self.assertEqual(restricted.exception.status, "restricted")
            self.assertEqual(api.call_count, 1)
            register.assert_not_called()

    def test_unverified_track_uses_gateway_and_checks_returned_stream(self):
        provider = gd.GDProvider()
        track_id = "gd-netease-4321"
        with patch.object(provider, "_request", return_value=[self.row]) as api, \
                patch("audio_gateway.register", return_value="http://127.0.0.1/track/example") as register:
            item = provider.search("song", "曲名", "proxy", 1)["results"][0]
            self.assertTrue(item["playable"])
            self.assertEqual(provider.playback_url(track_id, "proxy", "", ""), register.return_value)
            self.assertEqual(api.call_count, 1)
            resolve = register.call_args.args[0]
            api.return_value = {"url": "https://m701.music.126.net/song.mp3"}
            stream = resolve()
            self.assertEqual(stream["url"], api.return_value["url"])
            self.assertEqual(stream["attribution"]["upstream"], "netease")
            self.assertEqual(stream["attribution"]["id"], track_id)
            api.assert_called_with("netease", "url", "proxy", id="4321", br=128)

            open_stream = register.call_args.kwargs["open_stream"]
            session = Mock()
            headers = {"Range": "bytes=0-1023"}
            audio = response(206, headers={"Content-Type": "audio/mpeg"})
            session.get.return_value = audio
            with patch.object(gd, "_check_public"):
                self.assertIs(open_stream(session, stream["url"], headers), audio)
            self.assertEqual(session.get.call_args.kwargs["headers"], headers)

            api.return_value["preview"] = True
            with self.assertRaises(gd.GDError) as preview:
                resolve()
            self.assertEqual(preview.exception.status, "restricted")
            api.assert_called_with("netease", "url", "proxy", id="4321", br=128)
            api.return_value = {"url": "https://m701.music.126.net.invalid/song.mp3"}
            with self.assertRaises(gd.GDError) as disallowed:
                resolve()
            self.assertEqual(disallowed.exception.status, "unavailable")

    def test_public_api_without_audio_url_reports_no_audio(self):
        provider = gd.GDProvider()
        with patch.object(provider, "_request", return_value=[self.row]) as api, \
                patch("audio_gateway.register") as register:
            item = provider.search("song", "曲名", "", 1)["results"][0]
            provider.playback_url(item["id"], "", item["title"], item["channel"])
            resolve = register.call_args.args[0]
            api.reset_mock()
            api.side_effect = lambda source, kind, proxy, **params: (
                [] if kind == "search" else {"url": None, "br": 0, "size": 0}
            )
            with self.assertRaises(gd.GDError) as unavailable:
                resolve()
        self.assertEqual(unavailable.exception.status, "no_audio")
        self.assertEqual(api.call_args_list[0].args, ("netease", "url", ""))
        self.assertEqual(api.call_args_list[0].kwargs, {"id": "4321", "br": 128})

    def test_missing_audio_uses_the_same_recording_on_joox(self):
        provider = gd.GDProvider()
        candidate = dict(self.row, source="joox", id="match", pic_id="", lyric_id="")
        stream_url = "https://stream.joox.com/song.mp3"

        def request(source, kind, proxy, **params):
            if kind == "search":
                if source == "netease":
                    return [self.row]
                self.assertEqual(source, "joox")
                return [
                    dict(candidate, id="live", name="曲名 (Live)"),
                    dict(candidate, id="cover", artist=["甲"]),
                    dict(candidate, id="other", album="别的专辑"),
                    dict(candidate, id="restricted", vip=True),
                    candidate,
                ]
            if source == "netease":
                return {"url": None, "br": 0, "size": 0}
            self.assertEqual((source, params["id"]), ("joox", "match"))
            return {"url": stream_url}

        with patch.object(provider, "_request", side_effect=request) as api, \
                patch("audio_gateway.register") as register, \
                patch("music_trove._resolve", side_effect=gd.GDError("no_audio")) as trove:
            item = provider.search("song", "曲名", "proxy", 1)["results"][0]
            def fallback():
                return provider.match_playback_url(item["title"], item["channel"], item["album"], "proxy",
                                                   exclude_upstreams={"netease"})

            provider.playback_url(item["id"], "proxy", item["title"], item["channel"], next_url=fallback)
            resolve = register.call_args.args[0]
            api.reset_mock()
            with self.assertRaises(gd.GDError) as missing:
                resolve()
            self.assertEqual(missing.exception.status, "no_audio")
            register.call_args.kwargs["next_url"]()
            with self.assertRaises(gd.GDError):
                register.call_args.args[0]()
            trove.assert_called_once()
            register.call_args.kwargs["next_url"]()
            resolve = register.call_args.args[0]
            self.assertEqual(resolve()["url"], stream_url)
            self.assertEqual([call.args for call in api.call_args_list], [
                ("netease", "url", "proxy"),
                ("joox", "search", "proxy"),
                ("joox", "url", "proxy"),
            ])
            register.call_args.kwargs["next_url"]()  # JOOX returned bytes but the decoder rejected them.
            self.assertIsNone(register.call_args.kwargs["next_url"])
            with patch.object(provider, "_alternate_track", return_value=None) as choose:
                with self.assertRaises(gd.GDError):
                    register.call_args.args[0]()
                self.assertEqual(choose.call_args.args[0], "bilibili")

    def test_exact_track_metadata_reaches_trove_after_netease_then_continues_to_joox(self):
        provider = gd.GDProvider()
        with patch.object(provider, "_request", return_value={"url": None}) as api, \
                patch("audio_gateway.register") as register, \
                patch("music_trove._resolve", return_value={"url": "matched-audio"}) as resolve_trove:
            def fallback():
                return provider.match_playback_url("曲名", "甲", "专辑", "proxy", duration_ms=200000,
                                                   exclude_upstreams={"netease"})

            provider.playback_url("gd-netease-4321", "proxy", "曲名", "甲", "专辑", duration_ms=200000,
                                  next_url=fallback)
            netease = register.call_args
            with self.assertRaises(gd.GDError):
                netease.args[0]()
            api.assert_called_once_with("netease", "url", "proxy", id="4321", br=128)

            netease.kwargs["next_url"]()
            trove = register.call_args
            self.assertEqual(trove.args[0]()["url"], "matched-audio")
            entry, duration, proxy = resolve_trove.call_args.args
            self.assertEqual((entry.title, entry.artist, entry.album, duration, proxy),
                             ("曲名", "甲", "专辑", 200000, "proxy"))
            self.assertEqual(api.call_count, 1)

            trove.kwargs["next_url"]()
            with patch.object(provider, "_alternate_joox_tracks", return_value=[]) as choose:
                with self.assertRaises(gd.GDError):
                    register.call_args.args[0]()
                choose.assert_called_once()

    def test_joox_tries_another_same_album_listing_when_the_first_has_no_audio(self):
        provider = gd.GDProvider()
        entry = gd._Recording("关键词", "林俊杰", "", "", False, "和自己对话")
        first = dict(self.row, id="original", source="joox", name="关键词", artist=["林俊杰"],
                     album='"和自己对话" 实验专辑')
        second = dict(first, id="standard", album="和自己对话")
        live = dict(first, id="live", name="关键词 (Live)")
        edit = dict(first, id="short", duration=60)
        with patch.object(provider, "_request", return_value=[live, edit, first, second]) as api, \
                patch.object(provider, "_resolve", side_effect=[gd.GDError("no_audio"), {"url": "full"}]) as resolve, \
                patch("audio_gateway.register") as register:
            provider._register_candidate(["joox"], entry, "proxy", duration_ms=210000)
            with self.assertRaises(gd.GDError):
                register.call_args.args[0]()
            register.call_args.kwargs["next_url"]()
            self.assertEqual(register.call_args.args[0](), {"url": "full", "expectedDurationMs": 210000})
            self.assertEqual([call.args[1] for call in resolve.call_args_list], ["original", "standard"])
            api.assert_called_once()
            self.assertIsNone(register.call_args.kwargs["next_url"])

    def test_trove_is_skipped_without_album_or_duration(self):
        provider = gd.GDProvider()
        with patch("audio_gateway.register") as register:
            provider.match_playback_url("曲名", "甲", "", "", exclude_upstreams={"netease"})
            self.assertEqual(register.call_args.kwargs["open_stream"].args, ("joox",))

    def test_cover_transport_rejects_off_domain_redirect_and_nonpublic_dns(self):
        session = Mock()
        redirected = response(302, headers={"Location": "https://p2.music.126.net.evil.example/art.jpg"})
        session.get.return_value = redirected
        allow = gd._COVER_HOSTS["netease"].fullmatch
        url = "https://p2.music.126.net/art.jpg"
        with patch.object(gd.socket, "getaddrinfo", return_value=[(0, 0, 0, "", ("8.8.8.8", 443))]):
            with self.assertRaises(gd.GDError):
                gd._open_media(session, url, {}, allow)
        self.assertEqual(session.get.call_count, 1)
        session.reset_mock()
        with patch.object(gd.socket, "getaddrinfo", return_value=[(0, 0, 0, "", ("127.0.0.1", 443))]):
            with self.assertRaises(gd.GDError):
                gd._open_media(session, url, {}, allow)
        session.get.assert_not_called()
