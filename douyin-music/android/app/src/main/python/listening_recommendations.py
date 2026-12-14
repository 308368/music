"""Rank chart songs by on-device listening and match them to existing sources."""

import json
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, wait
from functools import lru_cache, partial
from itertools import zip_longest

import requests

import phone_music as music
from gd_provider import GD_UPSTREAMS, recording_name
from song_search import merge_results, recording_editions


_ARTIST_SEPARATOR = re.compile(r"\s*(?:[/／、;,，；]|\s[&＆]\s|\s(?:feat\.?|ft\.?)\s)\s*", re.I)
_CHART_WORKERS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="listening-charts")
_ARTIST_WORKERS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="listening-artists")
_MATCH_WORKERS = ThreadPoolExecutor(max_workers=5, thread_name_prefix="listening-match")
_CANDIDATE_LIMIT = 25
_PLAYLIST_LIMIT = 14
_FALLBACK_LIMIT = 4
_HEART_CANDIDATE_LIMIT = 50
_HEART_CHART_LIMIT = 250
_HEART_EXCLUSION_LIMIT = 250
_EDITION_SUFFIX = re.compile(r"\s*(?:\(([^()]*)\)|\[([^\[\]]*)\]|[-–—]\s+(.+))$")


def _clean_text(value, limit=120):
    return value.strip() if isinstance(value, str) and len(value) <= limit and not music.CONTROL.search(value) else ""


def _artist_names(value):
    return frozenset(recording_name(name) for name in _ARTIST_SEPARATOR.split(value) if name.strip())


def _track_key(title, artist):
    return recording_name(title), _artist_names(artist)


def _heart_title(title):
    title = recording_name(title)
    qualifier = _EDITION_SUFFIX.search(title)
    if qualifier and any(recording_editions(suffix, "") for suffix in qualifier.groups() if suffix):
        return title[:qualifier.start()] or title
    return title


class _HeartExclusions:
    """Suppress the same song across supported source IDs and known title editions."""

    def __init__(self):
        self.ids = set()
        self.artists_by_title = {}

    @staticmethod
    def _ids(track):
        aliases = track.get("alternateIds")
        ids = (track.get("id"), *(aliases[:8] if isinstance(aliases, list) else ()))
        return {value for value in ids if isinstance(value, str) and 0 < len(value) <= 100}

    @staticmethod
    def _song(track):
        return (_heart_title(_clean_text(track.get("title") or track.get("_title"))),
                _artist_names(_clean_text(track.get("channel") or track.get("artist"))))

    def contains(self, track):
        title, artists = self._song(track)
        return bool(self.ids & self._ids(track) or not artists.isdisjoint(self.artists_by_title.get(title, ())))

    def add(self, track):
        self.ids.update(self._ids(track))
        title, artists = self._song(track)
        if title and artists:
            self.artists_by_title.setdefault(title, set()).update(artists)


def _qishui_chart(today, proxy, cache_dir):
    cached = music._cached_daily_chart(today, proxy, cache_dir)
    chart = cached.get("chart")
    if isinstance(chart, list) and chart:
        return cached.get("source") or "汽水音乐热歌榜", chart
    try:
        return music._public_hot_chart(today, proxy)
    except (OSError, ValueError, requests.RequestException):
        # Previous builds cached playable chart entries without raw metadata.
        chart = [(row.get("title"), row.get("channel")) for row in (cached.get("results") or [])
                 if isinstance(row, dict)]
        if not chart:
            raise
        return cached.get("source") or "汽水音乐热歌榜", chart


@lru_cache(maxsize=8)
def _netease_chart(today, proxy):
    from playlist_search import netease_hot_chart

    with music._session(proxy) as session:
        return netease_hot_chart(session)


def _hot_candidates(today, proxy, cache_dir):
    jobs = [_CHART_WORKERS.submit(_qishui_chart, today, proxy, cache_dir),
            _CHART_WORKERS.submit(_netease_chart, today, proxy)]
    done, pending = wait(jobs, timeout=20)
    for job in pending:
        job.cancel()
    labels, charts = [], []
    for job in jobs:
        if job not in done:
            continue
        try:
            label, tracks = job.result()
        except (OSError, ValueError, requests.RequestException):
            continue
        if tracks:
            labels.append(label)
            charts.append(tracks)
    songs = [song for batch in zip_longest(*charts) for song in batch if song]
    return " / ".join(labels), songs, len(charts) != len(jobs)


@lru_cache(maxsize=24)
def _netease_artist_chart(today, proxy, artist, *, limit=10):
    from playlist_search import netease_artist_hot_chart

    with music._session(proxy) as session:
        return netease_artist_hot_chart(session, artist, limit)


def _artist_hot_candidates(today, proxy, artists, *, limit=10):
    lookup = _netease_artist_chart if limit == 10 else partial(_netease_artist_chart, limit=limit)
    jobs = [
        _ARTIST_WORKERS.submit(lookup, today, proxy, artist)
        for artist, weight in artists.most_common(2) if weight > 0 and artist
    ]
    done, pending = wait(jobs, timeout=16)
    for job in pending:
        job.cancel()
    charts = []
    incomplete = bool(pending)
    for job in jobs:
        if job in done:
            try:
                charts.append(job.result())
            except (OSError, ValueError, requests.RequestException):
                incomplete = True
    return [song for batch in zip_longest(*charts) for song in batch if song], incomplete


def _counter(row, *names, maximum=40):
    for name in names:
        value = row.get(name)
        if type(value) is int:
            return min(max(value, 0), maximum)
    return 0


def _track_rows(value, limit):
    if not isinstance(value, str) or len(value) > 250_000:
        return []
    try:
        rows = json.loads(value)
    except (ValueError, RecursionError):
        return []
    if isinstance(rows, dict):
        rows = rows.get("tracks")
    return [row for row in rows[:limit] if isinstance(row, dict)] if isinstance(rows, list) else []


def _evidence(value, limit, *, legacy=False, include_duration=False):
    records = {}
    for row in _track_rows(value, limit):
        track = row.get("track") if isinstance(row.get("track"), dict) else row
        title = _clean_text(track.get("title") or track.get("_title"))
        artist = _clean_text(track.get("channel") or track.get("artist"))
        if not title or not artist:
            continue
        plays = _counter(row, "playCount", "plays")
        completed = _counter(row, "completedCount", "completionCount", "completions", "completed")
        skips = _counter(row, "skipCount", "quickSkips", "skips")
        weight = 1 if legacy else plays + 2 * completed - 2 * skips
        if include_duration:
            weight += _counter(row, "listenedMs", maximum=135_000) // 45_000
        key = _track_key(title, artist)
        if key not in records or weight > records[key]:
            records[key] = weight
    return records


def _similarity_and_history(evidence_json, legacy_json):
    evidence = _evidence(evidence_json, 100)
    legacy = _evidence(legacy_json, 12, legacy=True)
    taste = dict(evidence)
    if sum(weight > 0 for weight in taste.values()) < 3:
        for key, weight in legacy.items():
            taste.setdefault(key, weight)

    artists = Counter()
    for (_, names), weight in taste.items():
        for artist in names:
            artists[artist] += weight
    # Older rows still count as familiar when the durable data is rich enough to
    # choose the user's favorite artists by itself.
    return artists, {**legacy, **evidence}


def _heart_taste(artists, session_evidence_json):
    feedback = _evidence(session_evidence_json, _PLAYLIST_LIMIT, include_duration=True)
    if not any(feedback.values()):
        return artists
    scores = Counter({artist: max(-4, min(weight, 4)) for artist, weight in artists.items()})
    for (_, names), weight in feedback.items():
        for artist in names:
            scores[artist] += 5 * max(-6, min(weight, 6))
    return scores


def _ranked_chart(chart, artists, history, exclusions=None):
    fresh = []
    familiar = []
    seen = set()
    chart_limit = _HEART_CHART_LIMIT if exclusions is not None else 100
    for entry in chart[:chart_limit]:
        if not isinstance(entry, (list, tuple)) or len(entry) != 2:
            continue
        title, artist = map(_clean_text, entry)
        if not title or not artist:
            continue
        key = _track_key(title, artist)
        if key in seen:
            continue
        seen.add(key)
        affinity = max((artists.get(name, 0) for name in key[1]), default=0)
        song = {"title": title, "channel": artist,
                "recommendationReason": "artist_hot" if affinity > 0 else "hot"}
        if exclusions is not None and exclusions.contains(song):
            continue
        if key not in history:
            fresh.append((affinity, song))
        elif history[key] > 0:
            familiar.append((history[key], dict(song, recommendationReason="familiar")))

    new_hits = [song for _, song in sorted(fresh, key=lambda pair: -pair[0])]
    old_hits = [song for _, song in sorted(familiar, key=lambda pair: -pair[0])]
    # Reserve only a few slots for songs that are themselves present on the chart.
    repeat_count = 2 if len(new_hits) >= 5 else 1
    for index, song in zip((4, 10), old_hits[:repeat_count]):
        new_hits.insert(index, song)
    if exclusions is not None:
        # A song heard before this heart session is still preferable to an empty tail.
        new_hits.extend(old_hits[repeat_count:])
    return new_hits[:_HEART_CANDIDATE_LIMIT if exclusions is not None else _CANDIDATE_LIMIT]


def _match_catalogue_track(provider, song, proxy):
    query = f"{song['title']} {song['channel']}"
    rows, status = music._search_song_catalogue(provider, query, proxy, 5)
    expected = _track_key(song["title"], song["channel"])
    editions = recording_editions(song["title"], "")
    match = next(
        (row for row in rows
         if row.get("playable") is not False
         and _track_key(row.get("title", ""), row.get("channel", "")) == expected
         and recording_editions(row["title"], row.get("album", "")) == editions),
        None,
    )
    return match, status != "ready"


def _match_other_catalogues(candidates, matches, proxy, providers):
    gd = providers["gd"]
    sources = [gd, *(gd.with_upstream(key) for key in GD_UPSTREAMS if key != gd.upstream)]
    jamendo = providers["jamendo"]
    if jamendo.status() == "configured":
        sources.insert(1, jamendo)

    # A bounded number of missing chart titles can fall back to direct catalogue
    # lookups. Audio playback also checks alternate sources for every item.
    missing = [index for index in range(len(candidates)) if index not in matches][:_FALLBACK_LIMIT]
    jobs = {
        (index, part): _MATCH_WORKERS.submit(_match_catalogue_track, source, candidates[index], proxy)
        for index in missing
        for part, source in enumerate(sources)
    }
    done, pending = wait(jobs.values(), timeout=16)
    for job in pending:
        job.cancel()
    partial = bool(pending)
    for index in missing:
        groups = []
        for part in range(len(sources)):
            job = jobs[index, part]
            if job not in done:
                continue
            try:
                row, incomplete = job.result()
            except (OSError, RuntimeError, ValueError, requests.RequestException):
                partial = True
                continue
            partial |= incomplete
            if row:
                groups.append([row])
        if groups:
            song = candidates[index]
            match = merge_results(f"{song['title']} {song['channel']}", groups, 1)[0]
            matches[index] = dict(match, recommendationReason=song["recommendationReason"])
    return partial


def _matched_rows(candidates, matches, exclusions):
    rows = []
    selected = _HeartExclusions() if exclusions is not None else None
    for index in range(len(candidates)):
        track = matches.get(index)
        if not track:
            continue
        if selected is not None:
            if exclusions.contains(track) or selected.contains(track):
                continue
            selected.add(track)
        rows.append(dict(track, rank=len(rows) + 1))
        if len(rows) == _PLAYLIST_LIMIT:
            break
    return rows


def recommend(evidence_json, legacy_json, proxy, today, cache_dir, providers, *,
              exclusions_json=None, session_evidence_json="[]"):
    exclusions = None
    if exclusions_json is not None:
        exclusions = _HeartExclusions()
        for track in _track_rows(exclusions_json, _HEART_EXCLUSION_LIMIT):
            exclusions.add(track)

    source, chart, partial = _hot_candidates(today, proxy, cache_dir)
    artists, history = _similarity_and_history(evidence_json, legacy_json)
    if exclusions is not None:
        artists = _heart_taste(artists, session_evidence_json)
    candidates = _ranked_chart(chart, artists, history, exclusions)
    artist_hits = sum(song["recommendationReason"] == "artist_hot" for song in candidates)
    if artist_hits < 3 and any(weight > 0 for weight in artists.values()):
        if exclusions is None:
            hot_tracks, artist_partial = _artist_hot_candidates(today, proxy, artists)
        else:
            hot_tracks, artist_partial = _artist_hot_candidates(today, proxy, artists, limit=25)
        partial |= artist_partial
        if hot_tracks:
            chart = [*chart[:80 if exclusions is None else 200], *hot_tracks]
            candidates = _ranked_chart(chart, artists, history, exclusions)
            source = " / ".join(filter(None, (source, "网易云音乐歌手热门作品")))
    if not chart:
        return {"status": "unavailable", "results": [],
                "message": "暂时无法获取热歌榜，请稍后刷新"}

    if not candidates and exclusions is not None and not partial:
        return {"status": "exhausted", "results": [], "message": "暂时没有更多尚未播放的热门歌曲"}

    first = list(enumerate(candidates[:_CANDIDATE_LIMIT]))
    matches, missing_batch = music._match_neko_catalogue_batch(first, proxy) if first else ({}, False)
    partial |= missing_batch
    preferred_missing = any(song["recommendationReason"] != "hot" and index not in matches
                            for index, song in enumerate(candidates[:_PLAYLIST_LIMIT]))
    if preferred_missing or len(matches) < min(_PLAYLIST_LIMIT, len(candidates)):
        partial |= _match_other_catalogues(candidates, matches, proxy, providers)

    rows = _matched_rows(candidates, matches, exclusions)
    if len(rows) < _PLAYLIST_LIMIT and len(candidates) > _CANDIDATE_LIMIT:
        more = list(enumerate(candidates[_CANDIDATE_LIMIT:], _CANDIDATE_LIMIT))
        remaining_matches, incomplete = music._match_neko_catalogue_batch(more, proxy)
        matches.update(remaining_matches)
        partial |= incomplete
        rows = _matched_rows(candidates, matches, exclusions)
    return {
        "status": "ok" if rows else "unavailable",
        "results": rows,
        "personalized": any(row["recommendationReason"] != "hot" for row in rows),
        "partial": partial,
        "source": source,
        "message": "" if rows else "热歌榜暂时没有匹配到可播放的曲目",
    }
