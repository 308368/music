"""Bounded, shared audio checks for unified song search."""

from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from threading import Lock
from time import monotonic, time
from typing import NamedTuple

import media_probe
from gd_provider import recording_name
from song_search import duration_seconds, query_score


VERIFIED_SOURCE_TTL_SECONDS = 120
_CHECK_SLOTS = 6
_workers = ThreadPoolExecutor(max_workers=_CHECK_SLOTS, thread_name_prefix="audio-check")
_lock = Lock()
_cache = OrderedDict()
_inflight = {}


class TroveRecording(NamedTuple):
    title: str
    artist: str
    album: str
    duration_ms: int


def clear_cache():
    with _lock:
        _cache.clear()


def _check(key, candidate, proxy, providers):
    try:
        try:
            if isinstance(candidate, TroveRecording):
                available = media_probe.check_trove(*candidate, proxy)
            else:
                available = media_probe.check_track(candidate, proxy, providers)
        except media_probe.ProbeDeferred:
            return None
        verified_at = int(time() * 1000) if available else False
        with _lock:
            ttl = VERIFIED_SOURCE_TTL_SECONDS if available else 12
            _cache[key] = (monotonic() + ttl, verified_at)
            _cache.move_to_end(key)
            if len(_cache) > 512:
                _cache.popitem(last=False)
        return verified_at
    finally:
        with _lock:
            _inflight.pop(key, None)


class SearchChecks:
    def __init__(self, proxy, providers, query):
        self.proxy = proxy
        self.providers = providers
        self.query = recording_name(query)
        self.trove_remaining = 6
        self.confirmed = {}
        self.failed = set()
        self.deferred = set()
        self.started = {}

    def _request(self, candidate, budget):
        source = candidate.partition("-")[0] if isinstance(candidate, str) else "trove"
        credential = self.providers["jamendo"]._client_id if source == "jamendo" else ""
        key = (self.proxy, credential, candidate)
        with _lock:
            cached = _cache.get(key)
            if cached and cached[0] > monotonic():
                return cached[1]
            if key in _inflight:
                return _inflight[key]
            if budget["total"] <= 0 or (source == "gd" and budget["gd"] <= 0):
                return None
            if source == "trove" and self.trove_remaining <= 0:
                return None
            if len(_inflight) >= _CHECK_SLOTS:
                # Older searches may still be reading. Wait for a slot before skipping this id.
                return tuple(_inflight.values())
            budget["total"] -= 1
            budget["gd"] -= int(source == "gd")
            self.trove_remaining -= int(source == "trove")
            job = _workers.submit(_check, key, candidate, self.proxy, self.providers)
            _inflight[key] = job
            return job

    @staticmethod
    def track_ids(row):
        ids = [] if row.get("playable") is False else [row["id"]]
        return list(dict.fromkeys([*ids, *row.get("alternateIds", [])]))

    def candidates(self, row):
        candidates = self.track_ids(row)
        title, artist = row.get("title", ""), row.get("channel", "")
        album = row.get("album", "")
        if album == "未知专辑":
            album = ""
        duration_ms = duration_seconds(row.get("duration", "")) * 1000
        if title and artist and (album or duration_ms) and query_score(self.query, row):
            candidates.append(TroveRecording(title, artist, album, duration_ms))
        return candidates

    def _record(self, candidate, outcome):
        if outcome is False:
            self.failed.add(candidate)
        elif outcome is None:
            self.deferred.add(candidate)
        else:
            self.confirmed[candidate] = outcome

    def collect(self):
        for candidate, job in list(self.started.items()):
            if job.done():
                del self.started[candidate]
                self._record(candidate, job.result())

    def schedule(self, planned, limit, budget, cancelled):
        """Start at most one candidate per recording and return work to wait on."""
        matched = 0
        for _, candidates in planned:
            if cancelled():
                break
            if any(candidate in self.confirmed for candidate in candidates):
                matched += 1
                if matched >= limit:
                    break
                continue
            if len(self.started) >= 4:
                break
            for candidate in candidates:
                if candidate in self.failed or candidate in self.deferred:
                    continue
                if candidate in self.started or cancelled():
                    break
                outcome = self._request(candidate, budget)
                if isinstance(outcome, tuple):
                    return outcome
                if isinstance(outcome, Future):
                    self.started[candidate] = outcome
                    break
                if outcome is not None:
                    self._record(candidate, outcome)
                    if outcome is not False:
                        matched += 1
                        break
            if matched >= limit:
                break
        return tuple(self.started.values())

    def results(self, planned, limit):
        results = []
        partial = False
        for row, candidates in planned:
            verified = next((candidate for candidate in candidates if candidate in self.confirmed), None)
            if verified is not None:
                preferred = verified if isinstance(verified, str) else "trove"
                results.append(dict(row, rank=len(results) + 1, preferredSourceId=preferred,
                                    preferredSourceVerifiedAt=self.confirmed[verified]))
                if len(results) == limit:
                    break
            elif any(candidate not in self.failed for candidate in candidates):
                partial = True
        return results, partial
