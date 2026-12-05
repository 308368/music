import json
import sys
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlencode
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/src/main/python"))
import audio_gateway
import availability
import media_probe
import phone_music


class MusicSourceTests(unittest.TestCase):
    proxy = "http://proxy.example:8080"
    local_playback = "http://127.0.0.1:12345/track/local-test-token"

    def api(self, path, *, client_id="", gd_upstream="netease", **params):
        return json.loads(phone_music.api(path, urlencode(params), self.proxy,
                                         jamendo_client_id=client_id, gd_upstream=gd_upstream))

    def mock_playable_ids(self, *ids):
        availability.clear_cache()
        self.addCleanup(availability.clear_cache)
        patcher = patch("media_probe.check_track", side_effect=lambda track_id, proxy, providers: track_id in ids)
        probe = patcher.start()
        self.addCleanup(patcher.stop)
        fallback = patch("media_probe.check_trove", return_value=False)
        fallback.start()
        self.addCleanup(fallback.stop)
        return probe

    def follow_until(self, register, sentinel):
        for _ in range(len(phone_music.GD_UPSTREAMS) + 3):
            registration = register.call_args
            if registration.kwargs["next_url"]() == sentinel:
                return
            self.assertIsNot(register.call_args, registration, "Fallback stopped before registering the next source")
        self.fail(f"Fallback did not reach {sentinel}")

    def test_default_and_explicit_neko_search_preserve_ranking_and_limit(self):
        self.mock_playable_ids("neko-2", "neko-7", "neko-8", "neko-21")
        rows = [
            {"id": 21, "title": "七里乡", "artist": "甲"},
            {"id": 2, "title": "七里香", "artist": "乙", "album": "专辑", "duration": 221},
            {"id": 7, "title": "七里香", "artist": "丙"},
            {"id": 8, "title": "七里香", "artist": "丁"},
        ]
        with patch.object(phone_music, "_search", return_value=rows) as search, \
                patch.object(phone_music.GDProvider, "search", return_value={"results": []}):
            default = self.api("/api/search", q="七里香", limit=2)
            explicit = self.api("/api/search", q="七里香", limit=2, source="neko")["results"]
            verification_fields = {"preferredSourceId", "preferredSourceVerifiedAt"}
            self.assertEqual(explicit, [{key: value for key, value in row.items() if key not in verification_fields}
                                        for row in default["results"]])
            combined = self.api("/api/search", q="七里香", limit=2, source="all")
            self.assertEqual(combined["results"], default["results"])
            self.assertEqual(combined["sourceStatus"], {"neko": "ready", "gd": "ready"})
            self.assertFalse(combined["partial"])
        self.assertEqual(search.call_count, 3)
        self.assertEqual(search.call_args.args[:2], ("七里香", self.proxy))
        self.assertEqual(default["query"], "七里香")
        tracks = default["results"]
        self.assertEqual([(track["id"], track["rank"]) for track in tracks], [("neko-2", 1), ("neko-7", 2)])
        expected = {
            "source": "neko",
            "upstream": "neko",
            "sourceTrackId": "2",
            "title": "七里香",
            "channel": "乙",
            "album": "专辑",
            "duration": "3:41",
            "thumbnail": phone_music.ORIGIN + "/api/music/cover/2",
            "resultType": "song",
        }
        self.assertEqual({key: tracks[0][key] for key in expected}, expected)

    def test_playlist_site_is_dispatched_separately_from_song_sources(self):
        with patch("playlist_search.search", return_value={"results": []}) as playlists, \
                patch.object(phone_music, "_search", return_value=[{
                    "id": 3, "title": "精选", "artist": "歌手",
                }]) as search:
            result = self.api("/api/search", q="精选", type="playlist", source="netease", limit=5)
            self.assertEqual(result, {"query": "精选", "results": []})
            playlists.assert_called_once_with("netease", "精选", self.proxy, 5)
            with self.assertRaises(ValueError):
                self.api("/api/search", q="精选", source="netease")
            search.assert_not_called()

    def test_unified_results_merge_before_limiting_and_preserve_other_versions(self):
        self.mock_playable_ids("neko-531", "gd-netease-21", "gd-netease-22")
        neko = {"id": 531, "title": "曲名", "artist": "歌手", "album": "专辑", "duration": 180}
        gd = {"id": "gd-netease-21", "source": "gd", "upstream": "netease",
              "title": "曲名", "channel": "歌手", "album": "专辑", "duration": "3:01"}
        live = dict(gd, id="gd-netease-22", title="曲名 (Live)", duration="3:31")
        with patch.object(phone_music, "_search", return_value=[neko]), \
                patch.object(phone_music.GDProvider, "search", return_value={"results": [gd, live]}) as search:
            result = self.api("/api/search", q="曲名", limit=2)
        self.assertEqual([row["id"] for row in result["results"]], ["neko-531", live["id"]])
        self.assertEqual(result["results"][0]["alternateIds"], [gd["id"]])
        search.assert_called_once()

    def test_unified_search_uses_other_gd_catalogues_when_first_round_misses(self):
        self.mock_playable_ids("gd-bilibili-BV1Az411q7Y8")
        def search(provider, kind, query, proxy, limit):
            if provider.upstream != "bilibili":
                return {"results": []}
            return {"results": [{"id": "gd-bilibili-BV1Az411q7Y8", "source": "gd",
                                 "upstream": "bilibili", "title": query, "channel": "歌手"}]}

        with patch.object(phone_music.NekoProvider, "search", return_value={"results": []}), \
                patch.object(phone_music.GDProvider, "search", autospec=True, side_effect=search) as gd:
            result = self.api("/api/search", q="曲名", gd_upstream="joox")
        self.assertEqual([row["id"] for row in result["results"]], ["gd-bilibili-BV1Az411q7Y8"])
        self.assertEqual(gd.call_args_list[0].args[0].upstream, "joox")
        self.assertEqual({call.args[0].upstream for call in gd.call_args_list}, set(phone_music.GD_UPSTREAMS))

    def test_unified_search_omits_failed_recordings_and_uses_negative_cache(self):
        probe = self.mock_playable_ids()
        rows = [{"id": 531, "title": "曲名", "artist": "歌手"}]
        with patch.object(phone_music, "_search", return_value=rows), \
                patch.object(phone_music.GDProvider, "search", return_value={"results": []}):
            for _ in range(2):
                self.assertEqual(self.api("/api/search", q="曲名")["results"], [])
        self.assertEqual([call.args[0] for call in probe.call_args_list], ["neko-531"])

    def test_unfinished_check_is_hidden_and_can_be_retried(self):
        probe = self.mock_playable_ids()
        probe.side_effect = [media_probe.ProbeDeferred("timeout"), True]
        rows = [{"id": 531, "title": "曲名", "artist": "歌手"}]
        with patch.object(phone_music, "_search", return_value=rows), \
                patch.object(phone_music.GDProvider, "search", return_value={"results": []}):
            first = self.api("/api/search", q="曲名")
            self.assertEqual(first["results"], [])
            self.assertTrue(first["verificationPartial"])
            second = self.api("/api/search", q="曲名")
            self.assertEqual([row["id"] for row in second["results"]], ["neko-531"])

    def test_verified_alternate_keeps_only_the_matching_recording(self):
        probe = self.mock_playable_ids("gd-netease-21")
        neko = {"id": 531, "title": "曲名", "artist": "歌手", "album": "专辑", "duration": 180}
        gd = {"id": "gd-netease-21", "source": "gd", "upstream": "netease", "title": "曲名",
              "channel": "歌手", "album": "专辑", "duration": "3:01", "playable": True}
        other_version = dict(neko, id=77, album="演唱会", duration=230)
        with patch.object(phone_music, "_search", return_value=[other_version, neko]), \
                patch.object(phone_music.GDProvider, "search", return_value={"results": [gd]}) as search:
            result = self.api("/api/search", q="曲名", source="all", limit=2)["results"]
        self.assertEqual(len(result), 1)
        row = result[0]
        self.assertEqual((row["album"], row["rank"]), ("专辑", 1))
        self.assertEqual(row["id"], "neko-531")
        self.assertEqual(row["preferredSourceId"], "gd-netease-21")
        self.assertGreater(row["preferredSourceVerifiedAt"], 0)
        self.assertIn("gd-netease-21", [row["id"], *row.get("alternateIds", [])])
        self.assertNotIn("neko-77", [row["id"], *row.get("alternateIds", [])])
        self.assertTrue(row.get("playable", True))
        self.assertIn("gd-netease-21", [call.args[0] for call in probe.call_args_list])
        search.assert_called_once()

    def test_first_round_unplayable_match_triggers_other_catalogues(self):
        good_id = "gd-bilibili-BV1Az411q7Y8"
        probe = self.mock_playable_ids(good_id)
        neko = {"id": 531, "title": "曲名", "artist": "歌手甲"}

        def search(provider, kind, query, proxy, limit):
            if provider.upstream == "bilibili":
                return {"results": [{"id": good_id, "source": "gd", "upstream": "bilibili",
                                     "title": query, "channel": "歌手乙"}]}
            return {"results": []}

        with patch.object(phone_music, "_search", return_value=[neko]), \
                patch.object(phone_music.GDProvider, "search", autospec=True, side_effect=search) as gd:
            rows = self.api("/api/search", q="曲名", limit=1)["results"]
        self.assertEqual([(row["id"], row["rank"]) for row in rows], [(good_id, 1)])
        self.assertEqual({call.args[0] for call in probe.call_args_list}, {"neko-531", good_id})
        self.assertEqual({call.args[0].upstream for call in gd.call_args_list}, set(phone_music.GD_UPSTREAMS))

    def test_known_neko_id_precedes_jamendo_and_duplicate_candidates_are_skipped(self):
        with patch("audio_gateway.register", return_value=self.local_playback) as register, \
                patch.object(phone_music, "_resolve", return_value={"url": "neko"}) as resolve, \
                patch.object(phone_music, "_search") as find_neko, \
                patch.object(phone_music.JamendoProvider, "playback_url", return_value="jamendo") as jamendo:
            phone_music.playback_url("jamendo-1", self.proxy, "曲名", "歌手", "local-id",
                                     alternate_ids_json='["neko-531","neko-531","jamendo-1","bad/id"]')
            self.assertEqual(register.call_args.args[0](), {"url": "neko"})
            self.assertEqual(register.call_args.kwargs["next_url"](), "jamendo")
            resolve.assert_called_once_with("531", self.proxy)
            find_neko.assert_not_called()
            jamendo.assert_called_once()

    def test_neko_lyrics_keep_original_synced_response(self):
        lyrics = "[00:15.20]歌词"
        upstream = {"success": True, "data": {"title": "歌名", "artist": "歌手", "lyrics": lyrics}}
        with patch.object(phone_music, "_request", return_value=upstream) as request:
            result = self.api("/api/lyrics", id="neko-531")
        request.assert_called_once_with("/api/music/info/531", self.proxy)
        self.assertEqual(result, {"found": True, "instrumental": False, "trackName": "歌名", "artistName": "歌手",
                                  "syncedLyrics": lyrics, "plainLyrics": ""})

    def test_neko_playback_registers_lazy_local_gateway(self):
        upstream = {"success": True, "data": {"url": "/media/music/song.mp3"}}
        with patch("audio_gateway.register", return_value=self.local_playback) as register, \
                patch.object(phone_music, "_request", return_value=upstream) as request:
            self.assertEqual(phone_music.playback_url("neko-531", self.proxy), self.local_playback)
            request.assert_not_called()
            self.assertEqual(register.call_args.args[0](), {
                "url": phone_music.ORIGIN + "/media/music/song.mp3", "headers": {},
                "attribution": {"source": "neko", "id": "neko-531"},
            })
            request.assert_called_once_with("/api/music/file/531", self.proxy, params={"quality": "standard"})

    def test_legacy_saved_tracks_still_require_an_exact_unique_match(self):
        rows = [{"id": 531, "title": "歌名", "artist": "歌手"}, {"id": 2, "title": "歌名", "artist": "别人"}]
        with patch("audio_gateway.register", return_value=self.local_playback) as register, \
                patch.object(phone_music, "_search", return_value=rows) as search, \
                patch.object(phone_music, "_resolve", return_value={"url": "resolved"}) as resolve:
            self.assertEqual(phone_music.playback_url("dQw4w9WgXcQ", self.proxy, " 歌名 ", "歌手"), self.local_playback)
            load = register.call_args.args[0]
            self.assertEqual(load(), {"url": "resolved"})
            self.assertEqual(search.call_args.args[:2], ("歌名 歌手", self.proxy))
            resolve.assert_called_once_with("531", self.proxy)
            search.return_value = [*rows, {"id": 9, "title": "歌名", "artist": "歌手"}]
            with self.assertRaises(RuntimeError):
                load()
            resolve.assert_called_once()

    def test_failed_neko_decoder_tries_selected_gd_catalogue_with_album(self):
        with patch("audio_gateway.register", return_value=self.local_playback) as register, \
                patch.object(phone_music.GDProvider, "_alternate_joox_tracks", return_value=["test-id"]) as search, \
                patch.object(phone_music.GDProvider, "_resolve", return_value={"url": "audio"}) as resolve:
            phone_music.playback_url("neko-531", self.proxy, "曲名", "歌手", gd_upstream="joox", album="专辑")
            register.call_args.kwargs["next_url"]()
            search.assert_not_called()
            self.assertEqual(register.call_args.args[0](), {"url": "audio"})
            entry, proxy, duration = search.call_args.args
            self.assertEqual((entry.title, entry.artist, entry.album, proxy, duration),
                             ("曲名", "歌手", "专辑", self.proxy, 0))
            resolve.assert_called_once_with("joox", "test-id", self.proxy)

    def test_saved_gd_track_first_tries_unique_neko_recording(self):
        rows = [{"id": 531, "title": "曲名", "artist": "歌手", "album": "专辑"}]
        rows += [dict(rows[0], id=2, title="曲名 (Live)"), dict(rows[0], id=3, artist="别人"),
                 dict(rows[0], id=4, album="其他专辑")]
        with patch("audio_gateway.register", return_value=self.local_playback) as register, \
                patch.object(phone_music.GDProvider, "_record", side_effect=phone_music.GDError("not_found")), \
                patch.object(phone_music, "_search", return_value=rows) as search, \
                patch.object(phone_music, "_resolve", return_value={"url": "audio"}) as resolve:
            phone_music.playback_url("gd-netease-423581", self.proxy, "曲名", "歌手",
                                     album="专辑", duration_ms=184000)
            search.assert_not_called()
            self.assertIsNotNone(register.call_args.kwargs["next_url"])
            match = register.call_args.args[0]
            self.assertEqual(match(), {"url": "audio", "expectedDurationMs": 184000})
            resolve.assert_called_once_with("531", self.proxy)
            search.return_value = rows + [dict(rows[0], id=9)]
            with self.assertRaises(RuntimeError):
                match()
            resolve.assert_called_once()

    def test_gd_quota_skips_remaining_gd_sources_but_tries_neko(self):
        with patch("audio_gateway.register", return_value=self.local_playback) as register, \
                patch("gd_provider._QUOTA.status", return_value="rate_limited"), \
                patch.object(phone_music.NekoProvider, "match_playback_url", return_value="neko") as match:
            self.assertEqual(phone_music.playback_url("gd-netease-423581", self.proxy, "曲名", "歌手",
                                                      album="专辑"), "neko")
            register.assert_not_called()
            match.assert_called_once()

    def test_invalid_track_ids_are_rejected_before_gateway_registration(self):
        with patch("audio_gateway.register") as register:
            with self.assertRaises(ValueError):
                phone_music.playback_url("https://example.invalid/song")
            register.assert_not_called()

    def test_configured_jamendo_can_follow_neko_gd_chain_without_looping(self):
        with patch("audio_gateway.register", return_value=self.local_playback) as register, \
                patch.object(phone_music.GDProvider, "match_playback_url", return_value="gd") as gd, \
                patch.object(phone_music.JamendoProvider, "match_playback_url", return_value="jamendo") as jamendo:
            phone_music.playback_url("neko-531", self.proxy, "曲名", "歌手", "local-id",
                                     album="专辑", duration_ms=184000)
            self.assertEqual(register.call_args.kwargs["next_url"](), "gd")
            jamendo.assert_not_called()
            self.assertEqual(gd.call_args.args, ("曲名", "歌手", "专辑", self.proxy))
            self.assertEqual(gd.call_args.kwargs["duration_ms"], 184000)
            self.assertEqual(gd.call_args.kwargs["next_url"](), "jamendo")
            jamendo.assert_called_once_with("曲名", "歌手", "专辑", self.proxy, duration_ms=184000, next_url=None)

    def test_configured_jamendo_can_follow_gd_neko_chain_without_looping(self):
        with patch("audio_gateway.register", return_value=self.local_playback) as register, \
                patch("gd_provider._QUOTA.status", return_value="rate_limited"), \
                patch.object(phone_music.GDProvider, "_record", side_effect=phone_music.GDError("not_found")), \
                patch.object(phone_music.JamendoProvider, "match_playback_url", return_value="jamendo") as jamendo:
            phone_music.playback_url("gd-joox-dGVzdA", self.proxy, "曲名", "歌手", "local-id",
                                     album="专辑", duration_ms=184000)
            jamendo.assert_not_called()
            self.follow_until(register, "jamendo")
            jamendo.assert_called_once_with("曲名", "歌手", "专辑", self.proxy, duration_ms=184000, next_url=None)

    def test_playback_metadata_exposes_only_cached_attribution_and_duration(self):
        source = {"url": "https://local.invalid/audio", "headers": {"Secret": "credential"},
                  "attribution": {"source": "jamendo"}, "expectedDurationMs": 184000}
        resolve = Mock(return_value=source)
        track = audio_gateway._Track(resolve, nullcontext, Mock())
        with patch.dict(audio_gateway._tracks, {"/track/known": track}):
            self.assertEqual(audio_gateway.playback_metadata("/track/unknown"), "{}")
            self.assertEqual(audio_gateway.playback_metadata("/track/known"), "{}")
            resolve.assert_not_called()
            track.source()
            self.assertEqual(json.loads(audio_gateway.playback_metadata("/track/known")), {
                "attribution": {"source": "jamendo"}, "expectedDurationMs": 184000,
            })
            resolve.assert_called_once()

    def test_jamendo_is_selected_independently_and_reports_configuration(self):
        self.assertEqual(self.api("/api/source-status")["jamendo"], "setup_required")
        self.assertEqual(self.api("/api/source-status", client_id="local-id")["jamendo"], "configured")
        with patch.object(phone_music, "_search") as neko:
            empty = self.api("/api/search", q="acoustic", source="jamendo")
            self.assertEqual(empty["sourceStatus"], {"jamendo": "setup_required"})
            self.assertEqual(empty["results"], [])
            neko.assert_not_called()

    def test_jamendo_failure_preserves_neko_results_in_combined_search(self):
        self.mock_playable_ids("neko-5")
        with patch.object(phone_music, "_search", return_value=[{"id": 5, "title": "Hello", "artist": "Artist"}]), \
                patch.object(phone_music.JamendoProvider, "search",
                             side_effect=phone_music.JamendoError("rate_limited", "Jamendo 暂时限流")), \
                patch.object(phone_music.GDProvider, "search", return_value={"results": []}):
            result = self.api("/api/search", client_id="local-id", q="Hello", source="all", limit=1)
        self.assertEqual(result["sourceStatus"], {"neko": "ready", "jamendo": "rate_limited", "gd": "ready"})
        self.assertEqual([row["id"] for row in result["results"]], ["neko-5"])
        self.assertTrue(result["partial"])

    def test_jamendo_track_id_routes_lyrics_cover_and_playback(self):
        track_id = "jamendo-123"
        lyrics = {"found": True, "syncedLyrics": "", "plainLyrics": "Hello"}
        with patch.object(phone_music.NekoProvider, "match_playback_url", return_value=""), \
                patch.object(phone_music.JamendoProvider, "lyrics", return_value=lyrics) as get_lyrics, \
                patch.object(phone_music.JamendoProvider, "cover", return_value=("image/jpeg", b"\xff")) as get_cover, \
                patch.object(phone_music.JamendoProvider, "playback_url", return_value=self.local_playback) as play:
            self.assertEqual(self.api("/api/lyrics", client_id="local-id", id=track_id), lyrics)
            self.assertEqual(phone_music.cover("id=" + track_id, self.proxy, "local-id"), ("image/jpeg", b"\xff"))
            self.assertEqual(phone_music.playback_url(track_id, self.proxy, "Title", "Artist", "local-id"),
                             self.local_playback)
        get_lyrics.assert_called_once_with(track_id, self.proxy)
        get_cover.assert_called_once_with(track_id, self.proxy)
        play.assert_called_once()
        self.assertEqual(play.call_args.args, (track_id, self.proxy, "Title", "Artist"))
        self.assertTrue(callable(play.call_args.kwargs["next_url"]))

    def test_gd_search_uses_the_selected_upstream_and_has_independent_status(self):
        track = {"id": "gd-bilibili-BV1Az411q7Y8", "source": "gd", "playable": False}
        with patch.object(phone_music.GDProvider, "search", autospec=True, return_value={"results": [track]}) as gd, \
                patch.object(phone_music, "_search") as neko:
            result = self.api("/api/search", q="公演", source="gd", gd_upstream="bilibili")
        self.assertEqual(result["results"], [track])
        self.assertEqual(result["sourceStatus"], {"gd": "ready"})
        self.assertEqual(gd.call_args.args[1:], ("song", "公演", self.proxy, 20))
        neko.assert_not_called()
        status = self.api("/api/source-status", gd_upstream="bilibili")
        self.assertEqual(status["gdUpstream"], "bilibili")
        self.assertEqual(status["gdUpstreams"], ["netease", "joox", "bilibili"])

    def test_gd_failure_leaves_neko_and_jamendo_results_visible(self):
        self.mock_playable_ids("neko-5", "jamendo-17")
        jamendo = {"id": "jamendo-17", "title": "Hello", "channel": "Band", "source": "jamendo"}
        with patch.object(phone_music, "_search", return_value=[{"id": 5, "title": "Hello", "artist": "Artist"}]), \
                patch.object(phone_music.JamendoProvider, "search", return_value={"results": [jamendo]}), \
                patch.object(phone_music.GDProvider, "search", side_effect=phone_music.GDError("rate_limited")):
            result = self.api("/api/search", client_id="local-id", q="Hello", source="all", limit=2)
        self.assertEqual(result["sourceStatus"], {"neko": "ready", "jamendo": "ready", "gd": "rate_limited"})
        self.assertEqual([row["id"] for row in result["results"]], ["neko-5", "jamendo-17"])
        self.assertTrue(result["partial"])

    def test_gd_track_id_routes_independently_of_selected_catalogue(self):
        track_id = "gd-netease-12345"
        lyrics = {"found": True, "syncedLyrics": "", "plainLyrics": "GD lyric"}
        with patch.object(phone_music.NekoProvider, "match_playback_url", return_value=""), \
                patch.object(phone_music.GDProvider, "lyrics", return_value=lyrics) as get_lyrics, \
                patch.object(phone_music.GDProvider, "cover", return_value=("image/jpeg", b"\xff")) as get_cover, \
                patch.object(phone_music.GDProvider, "playback_url", return_value=self.local_playback) as play:
            self.assertEqual(self.api("/api/lyrics", gd_upstream="joox", id=track_id), lyrics)
            self.assertEqual(phone_music.cover("id=" + track_id, self.proxy, gd_upstream="joox"),
                             ("image/jpeg", b"\xff"))
            self.assertEqual(phone_music.playback_url(track_id, self.proxy, "Title", "Artist", gd_upstream="joox"),
                             self.local_playback)
        get_lyrics.assert_called_once_with(track_id, self.proxy)
        get_cover.assert_called_once_with(track_id, self.proxy)
        play.assert_called_once()
        self.assertEqual(play.call_args.args, (track_id, self.proxy, "Title", "Artist", ""))

    def test_stream_hook_preserves_ranges_and_suppresses_upstream_error_body(self):
        upstream = SimpleNamespace(
            status_code=416,
            headers={"Content-Range": "bytes */120", "Content-Length": "42", "Content-Type": "text/html"},
            iter_content=Mock(),
        )
        opener = Mock(return_value=nullcontext(upstream))
        url = "https://prod-1.storage.jamendo.com/"
        track = audio_gateway._Track(lambda: {"url": url, "headers": {}}, nullcontext, opener)
        handler = Mock(path="/track/test", headers={"Range": "bytes=500-", "If-Range": '"etag"'})
        with patch.dict(audio_gateway._tracks, {handler.path: track}):
            audio_gateway._Handler.forward(handler, send_body=True)
        opener.assert_called_once_with(None, url, {"Accept-Encoding": "identity", "Range": "bytes=500-",
                                                   "If-Range": '"etag"'})
        handler.send_response.assert_called_once_with(416)
        handler.send_header.assert_any_call("Content-Range", "bytes */120")
        handler.send_header.assert_any_call("Content-Length", "0")
        upstream.iter_content.assert_not_called()
