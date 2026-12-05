import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src" / "main" / "python"))

import phone_music
from availability import VERIFIED_SOURCE_TTL_SECONDS


class PlaybackPreferenceTests(unittest.TestCase):
    NOW = 1_790_000_000

    def play(self, preferred, age=30, **options):
        with patch.object(phone_music.time, "time", return_value=self.NOW):
            return phone_music.playback_url(
                "neko-531", title="曲名", artist="歌手", album="专辑", duration_ms=184000,
                preferred_source_id=preferred, preferred_source_verified_at=(self.NOW - age) * 1000, **options,
            )

    def test_fresh_verified_alternate_is_tried_first_and_can_fall_back_to_canonical(self):
        with patch.object(phone_music.JamendoProvider, "playback_url", return_value="jamendo") as alternate, \
                patch.object(phone_music.NekoProvider, "playback_url", return_value="neko") as canonical:
            self.assertEqual(self.play("jamendo-42", jamendo_client_id="local-id",
                                       alternate_ids_json='["jamendo-42"]'), "jamendo")
            alternate.assert_called_once()
            self.assertEqual(alternate.call_args.args[0], "jamendo-42")
            self.assertEqual(alternate.call_args.kwargs["duration_ms"], 184000)
            canonical.assert_not_called()
            self.assertEqual(alternate.call_args.kwargs["next_url"](), "neko")
            canonical.assert_called_once()
            self.assertEqual(canonical.call_args.args[0], "neko-531")

    def test_stale_future_unknown_or_unconfigured_alternate_keeps_normal_order(self):
        for age, client, alternates in (
                (VERIFIED_SOURCE_TTL_SECONDS, "local-id", '["jamendo-42"]'),
                (-10, "local-id", '["jamendo-42"]'),
                (30, "local-id", '["jamendo-99"]'),
                (30, "", '["jamendo-42"]'),
        ):
            with self.subTest(age=age, client=client, alternates=alternates), \
                    patch.object(phone_music.JamendoProvider, "playback_url") as alternate, \
                    patch.object(phone_music.NekoProvider, "playback_url", return_value="neko"):
                self.assertEqual(self.play("jamendo-42", age, jamendo_client_id=client,
                                           alternate_ids_json=alternates), "neko")
                alternate.assert_not_called()

    def test_fresh_trove_runs_checked_resolver_then_falls_back_without_duplicate(self):
        with patch("audio_gateway.register", return_value="trove-stream") as register, \
                patch("music_trove._resolve", side_effect=phone_music.GDError("no_audio")) as resolve, \
                patch.object(phone_music.NekoProvider, "playback_url", return_value="neko") as canonical, \
                patch.object(phone_music.GDProvider, "match_playback_url", return_value="gd") as gd:
            self.assertEqual(self.play("trove"), "trove-stream")
            with self.assertRaises(phone_music.GDError):
                register.call_args.args[0]()
            recording, duration, proxy = resolve.call_args.args
            self.assertEqual((recording.title, recording.artist, recording.album, duration, proxy),
                             ("曲名", "歌手", "专辑", 184000, ""))
            self.assertEqual(register.call_args.kwargs["next_url"](), "neko")
            self.assertEqual(canonical.call_args.kwargs["next_url"](), "gd")
            self.assertFalse(gd.call_args.kwargs["include_trove"])
