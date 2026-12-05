import json
import sys
import unittest
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from urllib.parse import urlencode
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/src/main/python"))
import availability
import phone_music


class SongSearchProgressTests(unittest.TestCase):
    def setUp(self):
        availability.clear_cache()
        self.addCleanup(availability.clear_cache)
        self.params = {"q": "测试歌曲", "progress": 1, "searchId": self._testMethodName}

    def call(self, **params):
        return json.loads(phone_music.api("/api/search", urlencode(dict(self.params, **params))))

    def until(self, predicate):
        deadline = monotonic() + 3
        while monotonic() < deadline:
            state = self.call()
            if predicate(state):
                return state
            sleep(0.01)
        self.fail(f"Search snapshot did not advance: {state}")

    def test_verified_song_arrives_while_other_catalogue_is_pending(self):
        release_gd = Event()
        row = {"id": 42, "title": "测试歌曲", "artist": "歌手"}

        def slow_gd(*args):
            release_gd.wait(5)
            return {"results": []}

        with patch.object(phone_music, "_search", return_value=[row]), \
                patch.object(phone_music.GDProvider, "search", side_effect=slow_gd) as gd, \
                patch("media_probe.check_track", return_value=True) as check:
            try:
                initial = self.call(start=1)
                self.assertFalse(initial["complete"])
                first_result = self.until(lambda state: bool(state["results"]))
                self.assertFalse(first_result["complete"])
                self.assertGreater(first_result["revision"], initial["revision"])
                self.assertEqual(first_result["results"][0]["preferredSourceId"], "neko-42")
                self.assertEqual(self.call(), first_result)
            finally:
                release_gd.set()
            final = self.until(lambda state: state["complete"])
            self.assertGreater(final["revision"], first_result["revision"])
            self.assertEqual(final["results"], first_result["results"])
            gd.assert_called_once()
            check.assert_called_once()

    def test_verified_exact_match_arrives_before_neko_expansion(self):
        self.params["q"] = "七里香"
        exact = {"id": 71, "title": "七里香", "artist": "周杰伦"}
        similar = {"id": 72, "title": "七里乡", "artist": "歌手"}
        expansion_started, release_expansion = Event(), Event()
        probe_started, release_probe = Event(), Event()

        def search(query, *_):
            if query == "七里香":
                return [exact]
            expansion_started.set()
            release_expansion.wait(5)
            return [exact, similar]

        def verify(track_id, *_):
            if track_id == "neko-71":
                probe_started.set()
                release_probe.wait(5)
            return True

        with patch.object(phone_music, "_search", side_effect=search) as lookup, \
                patch("track_search._variants", return_value=["qilixiang"]), \
                patch.object(phone_music.GDProvider, "search", return_value={"results": []}), \
                patch("media_probe.check_track", side_effect=verify) as probe:
            try:
                self.call(start=1)
                self.assertTrue(expansion_started.wait(3))
                self.assertTrue(probe_started.wait(3))
                self.assertEqual(self.call()["results"], [])
                self.assertFalse(self.call()["complete"])
                release_probe.set()
                first = self.until(lambda state: bool(state["results"]))
                self.assertFalse(first["complete"])
                self.assertEqual([row["id"] for row in first["results"]], ["neko-71"])
                self.assertEqual(first["results"][0]["preferredSourceId"], "neko-71")
                self.assertGreater(first["results"][0]["preferredSourceVerifiedAt"], 0)
            finally:
                release_probe.set()
                release_expansion.set()

            final = self.until(lambda state: state["complete"])
            self.assertEqual([(row["id"], row["rank"]) for row in final["results"]],
                             [("neko-71", 1), ("neko-72", 2)])
            self.assertFalse(final["partial"])
            self.assertEqual([call.args[0] for call in lookup.call_args_list], ["七里香", "qilixiang"])
            self.assertCountEqual([call.args[0] for call in probe.call_args_list], ["neko-71", "neko-72"])

    def test_failed_or_timed_out_neko_expansion_preserves_verified_song(self):
        row = {"id": 81, "title": "测试歌曲", "artist": "歌手"}
        for failure in ("request", "deadline"):
            with self.subTest(failure=failure):
                self.params["searchId"] = f"failed-expansion-{failure}"
                release_expansion = Event()

                def search(query, *_):
                    if query == self.params["q"]:
                        return [row]
                    release_expansion.wait(5)
                    if failure == "request":
                        raise phone_music.requests.Timeout()
                    return []

                with patch.object(phone_music, "_search", side_effect=search), \
                        patch("track_search._variants", return_value=["variant"]), \
                        patch.object(phone_music, "_CATALOGUE_TIMEOUT_SECONDS", 1 if failure == "deadline" else 22), \
                        patch.object(phone_music.GDProvider, "search", return_value={"results": []}), \
                        patch("media_probe.check_track", return_value=True):
                    try:
                        self.call(start=1)
                        first = self.until(lambda state: bool(state["results"]))
                        self.assertFalse(first["complete"])
                        if failure == "request":
                            release_expansion.set()
                        final = self.until(lambda state: state["complete"])
                        self.assertTrue(final["partial"])
                        self.assertEqual(final["results"], first["results"])
                    finally:
                        release_expansion.set()

    def test_cancelled_neko_expansion_cannot_update_a_new_search(self):
        old_query = self.params["q"]
        old_id = self.params["searchId"]
        expansion_started, release_expansion, expansion_finished = Event(), Event(), Event()

        def search(query, *_):
            if query == "old-variant":
                expansion_started.set()
                release_expansion.wait(5)
                expansion_finished.set()
                return [{"id": 93, "title": "测试歌曲 (Live)", "artist": "歌手"}]
            track_id = 91 if query == old_query else 92
            return [{"id": track_id, "title": query, "artist": "歌手"}]

        with patch.object(phone_music, "_search", side_effect=search), \
                patch("track_search._variants", side_effect=lambda query: ["old-variant"] if query == old_query else []), \
                patch.object(phone_music.GDProvider, "search", return_value={"results": []}), \
                patch("media_probe.check_track", return_value=True):
            try:
                self.call(start=1)
                self.assertTrue(expansion_started.wait(3))
                first = self.until(lambda state: bool(state["results"]))
                self.assertFalse(first["complete"])
                cancelled = self.call(cancel=1)
                self.assertTrue(cancelled["cancelled"])
                self.params.update(q="下一首歌", searchId="replacement-neko-search")
                self.call(start=1)
                final = self.until(lambda state: state["complete"])
                self.assertEqual([row["id"] for row in final["results"]], ["neko-92"])
                release_expansion.set()
                self.assertTrue(expansion_finished.wait(3))
                self.assertEqual(self.call(), final)
                self.assertEqual(self.call(q=old_query, searchId=old_id), cancelled)
            finally:
                release_expansion.set()

    def test_cancelled_search_stays_cancelled_and_polls_cannot_start_work(self):
        started, stopped = Event(), Event()

        def search(*args, cancelled, **kwargs):
            started.set()
            deadline = monotonic() + 5
            while not cancelled() and monotonic() < deadline:
                sleep(0.01)
            if cancelled():
                stopped.set()
            return {"results": []}

        with patch.object(phone_music, "_search_song_sources", side_effect=search) as worker:
            self.assertTrue(self.call()["expired"])
            self.call(start=1)
            try:
                self.assertTrue(started.wait(3))
            finally:
                cancelled = self.call(cancel=1)
            self.assertTrue(cancelled["complete"])
            self.assertTrue(cancelled["cancelled"])
            self.assertTrue(stopped.wait(3))
            self.assertEqual(self.call(start=1), cancelled)
            self.assertEqual(self.call(), cancelled)
            worker.assert_called_once()

    def test_cancel_request_before_start_creates_a_tombstone(self):
        with patch.object(phone_music, "_search_song_sources") as worker:
            cancelled = self.call(cancel=1)
            self.assertTrue(cancelled["cancelled"])
            self.assertEqual(self.call(start=1), cancelled)
            worker.assert_not_called()
