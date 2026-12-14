import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/src/main/python"))
import audio_gateway
import playback_budget


class PlaybackBudgetTests(unittest.TestCase):
    def test_fallback_receives_only_remaining_time_and_failure_stops_network(self):
        session = playback_budget.BudgetSession()
        request = requests.Request("GET", "https://fixture.invalid/").prepare()
        now = [100.0]
        with patch.object(playback_budget.time, "monotonic", side_effect=lambda: now[0]), \
                patch.object(requests.Session, "send", return_value="fixture audio") as transport:
            def candidates():
                first = audio_gateway._Track(None, None, None)
                self.assertEqual(109, first.deadline)
                now[0] += 4
                self.assertEqual("fixture audio", session.send(request, timeout=(7, 15)))
                self.assertEqual(5, transport.call_args.kwargs["timeout"].total)
                now[0] += 5
                with self.assertRaises(requests.Timeout):
                    session.send(request, timeout=(7, 15))
                self.assertEqual(1, transport.call_count)
            playback_budget.within_budget(9000, candidates)
            self.assertIsNone(playback_budget.deadline.get())
            session.send(request, timeout=(7, 15))
            self.assertEqual((7, 15), transport.call_args.kwargs["timeout"])

    def test_expired_work_in_executor_queue_never_calls_provider(self):
        with self.assertRaises(requests.Timeout):
            playback_budget.within_budget(0, self.fail, "late provider call")
