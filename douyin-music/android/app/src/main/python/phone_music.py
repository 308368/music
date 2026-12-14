"""Android catalogue and media access through the public Neko Music API."""

import json
import logging
import os
import re
import threading
import time
import unicodedata
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import date
from functools import lru_cache, partial
from hashlib import sha256
from urllib.parse import parse_qs, urljoin, urlsplit

import requests
from playback_budget import BudgetSession

from gd_provider import GD_TRACK_ID, GD_UPSTREAMS, GDError, GDProvider, recording_name
from jamendo_provider import JAMENDO_TRACK_ID, JamendoError, JamendoProvider
from music_provider import Lyrics, MusicProvider, SearchResult, Track


ORIGIN = "https://music.nekocore.cn"
TRACK_ID = re.compile(r"neko-([1-9][0-9]{0,14})")
CONTROL = re.compile(r"[\x00-\x1f\x7f]")
LEGACY_ID = re.compile(r"[A-Za-z0-9_-]{11}")
TIME_TAG = re.compile(r"(?m)^\[\d{1,3}:\d{2}(?:[.:]\d{1,3})?\]")
RECOMMENDATIONS_LOCK = threading.Lock()
_HOT_CHART_LOCK = threading.Lock()
_QQ_MATCH_WORKERS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="qq-track-match")
_LYRICS_WORKERS = ThreadPoolExecutor(max_workers=4, thread_name_prefix="song-lyrics")
_LYRICS_SLOTS = threading.BoundedSemaphore(4)
_LYRICS_LOOKUP_SECONDS = 18


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _limit(value, default, maximum):
    try:
        return max(1, min(int(value), maximum))
    except (TypeError, ValueError):
        return default


def _track_number(track_id):
    match = TRACK_ID.fullmatch(track_id or "")
    if not match:
        raise ValueError("无效的曲目标识")
    return match[1]


def _session(proxy):
    session = BudgetSession()
    session.trust_env = False
    session.headers["User-Agent"] = "DouyinMusicAndroid/2.2"
    if proxy:
        session.proxies.update({"http": proxy, "https": proxy})
    return session


def _request(path, proxy, *, payload=None, params=None):
    with _session(proxy) as session:
        if payload is not None:
            response = session.post(ORIGIN + path, json=payload, timeout=(7, 12))
        else:
            response = session.get(ORIGIN + path, params=params, timeout=(7, 16))
        response.raise_for_status()
        body = response.json()
    if not isinstance(body, dict):
        raise ValueError("音源响应格式无效")
    return body


def _track_items(source, limit) -> list[Track]:
    items: list[Track] = []
    seen = set()
    for raw in source:
        if not isinstance(raw, dict):
            continue
        track_id = f"neko-{raw.get('id')}"
        match = TRACK_ID.fullmatch(track_id)
        if not match or track_id in seen:
            continue
        title, artist = raw.get("title"), raw.get("artist")
        if not isinstance(title, str) or not title.strip() or not isinstance(artist, str) or not artist.strip():
            continue
        seconds = raw.get("duration")
        duration = ""
        if type(seconds) is int and seconds > 0:
            minutes, remainder = divmod(seconds, 60)
            duration = f"{minutes}:{remainder:02d}"
        album = raw.get("album")
        items.append({
            "id": track_id,
            "source": "neko",
            "upstream": "neko",
            "sourceTrackId": match[1],
            "title": title,
            "channel": artist,
            "album": album if isinstance(album, str) else "",
            "duration": duration,
            "thumbnail": f"{ORIGIN}/api/music/cover/{match[1]}",
            "rank": len(items) + 1,
            "resultType": "song",
            "version": "unknown",
        })
        seen.add(track_id)
        if len(items) == limit:
            break
    return items


@lru_cache(maxsize=48)
def _search(query, proxy, cache_period):
    response = _request("/api/music/search", proxy, payload={"query": query})
    if response.get("success") is False and "results" in response and response["results"] is None:
        return []
    results = response.get("results")
    if response.get("success") is not True or not isinstance(results, list):
        raise ValueError("搜索结果格式无效")
    return results


@lru_cache(maxsize=8)
def _fetch_public_hot_chart(day, proxy):
    from douyin_trends import fetch_playlist

    with _session(proxy) as session:
        playlist_name, playlist_owner, candidates = fetch_playlist(session, day.year, day.month)
    return f"汽水音乐 · {playlist_name}" + (f" · {playlist_owner}" if playlist_owner else ""), candidates


def _public_hot_chart(day, proxy, refresh=False):
    with _HOT_CHART_LOCK:
        if refresh:
            _fetch_public_hot_chart.cache_clear()
        return _fetch_public_hot_chart(day, proxy)


def _monthly_recommendations(year, month, proxy, *, day=None, refresh=False):
    source, candidates = _public_hot_chart(day or date(year, month, 1), proxy, refresh)

    queries = []
    seen = set()
    for title, artist in candidates:
        if not title or not artist or len(title) > 120 or len(artist) > 120:
            continue
        key = _name(title), _name(artist)
        if key not in seen:
            seen.add(key)
            queries.append({"title": title, "artist": artist})
        if len(queries) == 75:
            break
    if not queries:
        raise ValueError("榜单中没有可识别的歌曲")

    results = []
    for offset in range(0, len(queries), 25):
        batch = queries[offset:offset + 25]
        response = _request("/api/music/search", proxy, payload={"items": batch})
        tracks = response.get("results")
        if not isinstance(tracks, list) or len(tracks) != len(batch):
            raise ValueError("曲库批量搜索结果格式无效")
        for item, track in zip(batch, tracks):
            if not isinstance(track, dict):
                continue
            title, artist = track.get("title"), track.get("artist")
            if (isinstance(title, str) and isinstance(artist, str)
                    and _name(item["title"]) == _name(title)
                    and _name(item["artist"]) == _name(artist)):
                results.append(track)
        if len(results) >= 20:
            break
    return {
        "source": source,
        "chart": candidates[:100],
        "results": _track_items(results, 20),
    }


def _daily_chart_cache_key(day, proxy):
    return [day.isoformat(), sha256(proxy.encode("utf-8")).hexdigest(), "qishui-single-playlist"]


def _cached_daily_chart(day, proxy, cache_dir):
    if not cache_dir:
        return {}
    try:
        with open(os.path.join(cache_dir, "douyin-recommendations.json"), encoding="utf-8") as handle:
            cached = json.load(handle)
        if isinstance(cached, dict) and cached.get("key") == _daily_chart_cache_key(day, proxy):
            data = cached.get("data")
            if isinstance(data, dict):
                return data
    except (OSError, ValueError):
        pass
    return {}


def _daily_recommendations(day, proxy, cache_dir, refresh):
    if not cache_dir:
        return _monthly_recommendations(day.year, day.month, proxy, day=day, refresh=refresh)
    cache_path = os.path.join(cache_dir, "douyin-recommendations.json")
    temp_path = cache_path + ".tmp"
    key = _daily_chart_cache_key(day, proxy)
    with RECOMMENDATIONS_LOCK:
        data = _cached_daily_chart(day, proxy, cache_dir)
        previous = data if isinstance(data.get("source"), str) and isinstance(data.get("results"), list) and data["results"] else None
        if previous is not None and not refresh:
            return previous

        try:
            results = _monthly_recommendations(day.year, day.month, proxy, day=day, refresh=refresh)
        except (OSError, ValueError, requests.RequestException) as error:
            if previous is None:
                raise
            logging.warning("Monthly trends refresh failed: %s", type(error).__name__)
            return dict(previous, refreshFailed=True)
        if not results["results"]:
            return dict(previous, refreshFailed=True) if previous is not None else results

        try:
            with open(temp_path, "w", encoding="utf-8") as handle:
                json.dump({"key": key, "data": results}, handle, ensure_ascii=False)
            os.replace(temp_path, cache_path)
        except OSError:
            logging.warning("Cannot cache monthly recommendations")
        return results


@lru_cache(maxsize=48)
def _lyrics(track_number, proxy, cache_period) -> Lyrics:
    response = _request(f"/api/music/info/{track_number}", proxy)
    data = response.get("data")
    if response.get("success") is not True or not isinstance(data, dict):
        raise ValueError("歌曲详情格式无效")
    text = data.get("lyrics")
    text = text.strip()[:200000] if isinstance(text, str) else ""
    has_timing = bool(TIME_TAG.search(text))
    return {
        "found": bool(text),
        "instrumental": False,
        "trackName": data.get("title") or "",
        "artistName": data.get("artist") or "",
        "syncedLyrics": text if has_timing else "",
        "plainLyrics": text if not has_timing else "",
    }


def api(path, query_string, proxy_url="", device_date="", cache_dir="", jamendo_client_id="",
        gd_upstream="netease", gd_metadata_dir=""):
    params = {key: values[0] for key, values in parse_qs(query_string or "", max_num_fields=12).items()}
    try:
        if path == "/health":
            return _json({"ok": True})
        if path == "/api/search":
            query = params.get("q", "").strip()
            if len(query) > 120 or CONTROL.search(query):
                raise ValueError("搜索词过长或含有无效字符")
            kind = params.get("type", "song")
            limit = _limit(params.get("limit"), 20, 50)
            if params.get("progress") == "1" or params.get("cancel") == "1":
                if kind != "song" or params.get("source", "all") != "all":
                    raise ValueError("此搜索不支持分批返回结果")
                return _json(_progress_search(params, query, proxy_url, limit, jamendo_client_id,
                                              gd_upstream, gd_metadata_dir))
            if not query:
                return _json({"query": "", "results": []})
            if kind == "playlist":
                from playlist_search import search
                result = search(params.get("source", "neko"), query, proxy_url, limit)
            elif kind in ("song", "lyric", "artist", "artistTracks"):
                result = _search_sources(params.get("source", "all" if kind == "song" else "neko"), kind, query, proxy_url, limit,
                                         _providers(jamendo_client_id, gd_upstream, gd_metadata_dir))
            else:
                raise ValueError("无效的搜索分类")
            return _json({"query": query, **result})
        if path == "/api/playlist-detail":
            from playlist_search import detail
            return _json(detail(params.get("source", ""), params.get("id", ""), proxy_url))
        if path == "/api/playlist":
            today = date.fromisoformat(device_date) if device_date else date.today()
            year, month = today.year, today.month
            title = f"{year}年{month}月抖音热曲"
            try:
                recommendations = _daily_recommendations(today, proxy_url, cache_dir, params.get("refresh") == "1")
            except (OSError, ValueError, requests.RequestException) as error:
                logging.warning("Monthly trends unavailable for %s-%s: %s", year, month, type(error).__name__)
                return _json({"title": title, "results": [], "message": "暂时无法找到合适的汽水音乐歌单，请稍后重试"})
            tracks = recommendations["results"]
            response = {
                "title": title,
                "source": recommendations["source"],
                "results": tracks[:_limit(params.get("n"), 20, 20)],
                "message": "" if tracks else "所选歌单暂未在 Neko 曲库中匹配到原版",
            }
            if recommendations.get("refreshFailed"):
                response["refreshFailed"] = True
            return _json(response)
        if path == "/api/lyrics":
            track_id = params.get("id", "")
            providers = _providers(jamendo_client_id, gd_upstream, gd_metadata_dir)
            if any(key in params for key in ("alternateIds", "title", "artist")):
                return _json(_lyrics_with_fallback(track_id, params, proxy_url, providers))
            return _json(_provider_for_track(track_id, providers).lyrics(track_id, proxy_url))
        if path == "/api/source-status":
            return _json({"neko": "configured", "jamendo": JamendoProvider(jamendo_client_id).status(),
                          "gd": GDProvider(gd_upstream, metadata_dir=gd_metadata_dir).status(),
                          "gdUpstream": gd_upstream, "gdUpstreams": GD_UPSTREAMS})
    except GDError as error:
        # Song search returns sourceStatus. A direct track request can fail independently.
        return _json({"error": str(error), "status": error.status})
    except requests.RequestException as error:
        logging.warning("Neko API request failed for %s: %s", path, type(error).__name__)
        raise RuntimeError("无法获取音乐数据，请检查网络后重试") from error
    raise ValueError("未知的音乐请求")


def _resolve(track_number, proxy_url):
    try:
        response = _request(f"/api/music/file/{track_number}", proxy_url, params={"quality": "standard"})
        data = response.get("data")
        media_path = data.get("url") if isinstance(data, dict) else None
        if response.get("success") is not True or not isinstance(media_path, str):
            raise ValueError("没有可播放音频")
        url = urljoin(ORIGIN, media_path)
        parsed = urlsplit(url)
        if parsed.scheme != "https" or parsed.netloc != "music.nekocore.cn" or not parsed.path.startswith("/media/music/"):
            raise ValueError("音频地址格式无效")
        return {"url": url, "headers": {}, "attribution": {"source": "neko", "id": f"neko-{track_number}"}}
    except (requests.RequestException, ValueError) as error:
        raise RuntimeError("这首歌的音源暂时不可用") from error


def _name(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _match_neko_catalogue_batch(indexed_songs, proxy):
    from song_search import recording_editions

    batch = [{"title": song["title"], "artist": song["channel"]} for _, song in indexed_songs]
    try:
        response = _request("/api/music/search", proxy, payload={"items": batch})
        tracks = response.get("results")
        if not isinstance(tracks, list) or len(tracks) != len(batch):
            return {}, True
    except (OSError, ValueError, requests.RequestException):
        return {}, True

    matches = {}
    for (index, song), raw in zip(indexed_songs, tracks):
        if not isinstance(raw, dict):
            continue
        track = _track_items([raw], 1)
        if not track:
            continue
        track = track[0]
        edition = recording_editions(song["title"], "")
        if (_name(track["title"]) == _name(song["title"])
                and _name(track["channel"]) == _name(song["channel"])
                and edition == recording_editions(track["title"], track["album"])):
            matches[index] = {**track, **song, "rank": index + 1}
    return matches, False


def qq_recommendations(mode, key, proxy=""):
    from qq_music import recommendations

    with _session(proxy) as session:
        status, songs = recommendations(session, mode, key)
    payload = {"status": status, "results": songs}
    searchable = [
        (index, song) for index, song in enumerate(songs)
        if song["channel"] and len(song["title"]) <= 120 and len(song["channel"]) <= 120
        and not CONTROL.search(song["title"]) and not CONTROL.search(song["channel"])
    ]
    batches = [
        _QQ_MATCH_WORKERS.submit(_match_neko_catalogue_batch, searchable[offset:offset + 25], proxy)
        for offset in range(0, len(searchable), 25)
    ]
    for future in batches:
        matches, incomplete = future.result()
        for index, track in matches.items():
            songs[index] = track
        if incomplete:
            payload["matchingIncomplete"] = True
    return _json(payload)


def local_recommendations(evidence_json, proxy="", device_date="", cache_dir="",
                          jamendo_client_id="", gd_upstream="netease", files_dir="", legacy_json="[]"):
    from listening_recommendations import recommend

    today = date.fromisoformat(device_date) if device_date else date.today()
    providers = _providers(jamendo_client_id, gd_upstream, files_dir)
    return _json(recommend(evidence_json, legacy_json, proxy, today, cache_dir, providers))


def heart_recommendations(evidence_json, proxy="", device_date="", cache_dir="",
                          jamendo_client_id="", gd_upstream="netease", files_dir="",
                          exclusions_json="[]", session_evidence_json="[]", legacy_json="[]"):
    from listening_recommendations import recommend

    today = date.fromisoformat(device_date) if device_date else date.today()
    providers = _providers(jamendo_client_id, gd_upstream, files_dir)
    return _json(recommend(evidence_json, legacy_json, proxy, today, cache_dir, providers,
                           exclusions_json=exclusions_json, session_evidence_json=session_evidence_json))


def _resolve_neko_match(title, artist, album, proxy_url, duration_ms=0):
    if not isinstance(title, str) or not isinstance(artist, str):
        raise RuntimeError("缺少歌名或歌手")
    title, artist = title.strip(), artist.strip()
    query = f"{title} {artist}"
    if not title or not artist or len(query) > 120 or CONTROL.search(query):
        raise RuntimeError("缺少有效的歌名或歌手")
    try:
        results = _search(query, proxy_url, int(time.monotonic()) // 300)
    except (requests.RequestException, ValueError) as error:
        raise RuntimeError("暂时无法查找同版本音源") from error
    title, artist, album = map(recording_name, (title, artist, album))
    matches = []
    for song in _track_items(results, 50):
        if recording_name(song["title"]) != title or recording_name(song["channel"]) != artist:
            continue
        if album and recording_name(song["album"]) != album:
            continue
        if duration_ms and song["duration"]:
            minutes, seconds = map(int, song["duration"].split(":"))
            if abs((minutes * 60 + seconds) * 1000 - duration_ms) > 2000:
                continue
        matches.append(song)
    if len(matches) != 1:
        raise RuntimeError("未找到唯一匹配的同版本录音")
    stream = _resolve(_track_number(matches[0]["id"]), proxy_url)
    if duration_ms > 0:
        stream["expectedDurationMs"] = duration_ms
    return stream


class NekoProvider:
    key = "neko"

    def search(self, kind: str, query: str, proxy_url: str, limit: int, *,
               on_exact=None, cancelled=lambda: False) -> SearchResult:
        from track_search import search

        return search(kind, query, proxy_url, limit, on_exact=on_exact, cancelled=cancelled)

    def lyrics(self, track_id: str, proxy_url: str) -> Lyrics:
        return _lyrics(_track_number(track_id), proxy_url, int(time.monotonic()) // 300)

    def match_playback_url(self, title, artist, album, proxy_url, *, next_url=None, duration_ms=0):
        from audio_gateway import register

        return register(lambda: _resolve_neko_match(title, artist, album, proxy_url, duration_ms), lambda: _session(proxy_url),
                        next_url=next_url)

    def playback_url(self, track_id: str, proxy_url: str, title: str, artist: str, *,
                     next_url=None, duration_ms=0) -> str:
        from audio_gateway import register

        track_number = _track_number(track_id)

        def resolve():
            stream = _resolve(track_number, proxy_url)
            if duration_ms > 0:
                stream["expectedDurationMs"] = duration_ms
            return stream

        return register(resolve, lambda: _session(proxy_url), next_url=next_url)


_NEKO = NekoProvider()
_SEARCH_WORKERS = ThreadPoolExecutor(max_workers=4, thread_name_prefix="music-search")
_CATALOGUE_TIMEOUT_SECONDS = 22
_PROGRESS_WORKERS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="song-query")
_PROGRESS_LOCK = threading.Lock()
_PROGRESS_SEARCHES = {}
_PROGRESS_ID = re.compile(r"[A-Za-z0-9_-]{8,80}")
_PROGRESS_LIMIT = 16


def _providers(jamendo_client_id, gd_upstream, gd_metadata_dir) -> dict[str, MusicProvider]:
    return {
        _NEKO.key: _NEKO,
        JamendoProvider.key: JamendoProvider(jamendo_client_id),
        GDProvider.key: GDProvider(gd_upstream, metadata_dir=gd_metadata_dir),
    }


def _source_search(provider, kind, query, proxy_url, limit):
    try:
        return provider.search(kind, query, proxy_url, limit)["results"], "ready"
    except (JamendoError, GDError) as error:
        return [], error.status
    except (requests.RequestException, ValueError):
        return [], "unreachable"


def _search_song_catalogue(provider, query, proxy_url, limit, *, on_exact=None, cancelled=None):
    if on_exact is not None:
        if cancelled():
            return [], "unreachable"
        try:
            result = provider.search("song", query, proxy_url, limit, on_exact=on_exact, cancelled=cancelled)
        except (requests.RequestException, ValueError):
            return [], "unreachable"
        rows = result["results"]
        if result.get("partial"):
            return rows, "partial" if rows else "unreachable"
        return rows, "ready"

    # Keep GD's batch within the number of track probes this search round can make.
    count = min(limit, 6) if provider.key == "gd" else limit
    rows, status = _source_search(provider, "song", query, proxy_url, count)
    if provider.key == "gd" and provider.upstream == "netease" and status == "upstream_unavailable":
        try:
            return provider.search_netease_metadata(query, proxy_url, count)["results"], "ready"
        except (requests.RequestException, ValueError):
            pass
    return rows, status


def _search_sources(source, kind, query, proxy_url, limit, providers):
    if source == "neko" or (source == "all" and kind != "song"):
        return _NEKO.search(kind, query, proxy_url, limit)
    if kind != "song" or (source != "all" and source not in providers):
        raise ValueError("无效的曲库或搜索分类")

    if source != "all":
        rows, status = _source_search(providers[source], kind, query, proxy_url, limit)
        return {"query": query, "results": rows, "sourceStatus": {source: status}, "partial": status != "ready"}

    return _search_song_sources(query, proxy_url, limit, providers)


def _search_song_sources(query, proxy_url, limit, providers, *, progress=None, cancelled=lambda: False):

    from availability import SearchChecks
    from song_search import has_match, merge_results

    deadline = time.monotonic() + 58

    gd = providers["gd"]
    initial = {"neko": _NEKO, "gd": gd}
    if providers["jamendo"].status() == "configured":
        initial["jamendo"] = providers["jamendo"]
    extra = {key: gd.with_upstream(key) for key in GD_UPSTREAMS if key != gd.upstream}
    source_order = (*initial, *extra)
    checks = SearchChecks(proxy_url, providers, query)
    found = {}
    planned = []

    def snapshot():
        statuses = {key: found[key][1] for key in initial if key in found}
        if statuses.get("neko") == "partial":
            statuses["neko"] = "ready"
        if any(key in found and found[key][1] == "ready" for key in extra):
            statuses["gd"] = "ready"
        verified, incomplete = checks.results(planned, limit)
        return {"query": query, "results": verified, "sourceStatus": statuses,
                "hadCandidates": bool(planned), "verificationPartial": incomplete,
                "partial": any(status != "ready" for _, status in found.values())}

    def search_round(sources, first):
        nonlocal planned
        catalogue_deadline = min(time.monotonic() + _CATALOGUE_TIMEOUT_SECONDS, deadline - 6)
        if cancelled() or catalogue_deadline <= time.monotonic():
            return
        exact = Future() if first and progress is not None else None
        stop_catalogue = threading.Event()
        jobs = {}
        for key, provider in sources.items():
            options = {}
            if key == "neko" and exact is not None:
                options = {"on_exact": exact.set_result,
                           "cancelled": lambda: cancelled() or stop_catalogue.is_set()}
            jobs[key] = _SEARCH_WORKERS.submit(_search_song_catalogue, provider, query, proxy_url, limit, **options)
        budget = {"total": 48, "gd": 6}
        probe_deadline = min(catalogue_deadline + 9, deadline)
        eligible = []
        try:
            while not cancelled():
                now = time.monotonic()
                finished = [key for key, job in jobs.items() if job.done() or now >= catalogue_deadline]
                # Read the first batch after identifying finished jobs. A completed Neko
                # job has already sent its batch, even if expansion then raised an error.
                has_exact = exact is not None and exact.done()
                if has_exact:
                    found["neko"] = (exact.result(), "ready")
                    exact = None
                for key in finished:
                    job = jobs.pop(key)
                    rows, status = [], "unreachable"
                    try:
                        if job.done():
                            rows, status = job.result()
                    except Exception:
                        logging.exception("Song catalogue search failed for %s", key)
                    if key == "neko":
                        exact = None
                        stop_catalogue.set()
                        if status == "unreachable" and found.get(key):
                            rows, status = found[key][0], "partial"
                    found[key] = (rows, status)
                    job.cancel()
                if has_exact or finished:
                    groups = [found[key][0] for key in source_order if key in found]
                    rows = merge_results(query, groups, sum(map(len, groups)))
                    planned = [(row, checks.candidates(row)) for row in rows]
                    if first:
                        eligible = planned
                    else:
                        fresh_ids = {row["id"] for key in sources if key in found for row in found[key][0]}
                        eligible = [(row, candidates) for row, candidates in planned
                                    if row["id"] in fresh_ids or not fresh_ids.isdisjoint(candidates)]
                    if not jobs:
                        probe_deadline = min(now + 9, deadline)

                checks.collect()
                probes = checks.schedule(eligible, limit, budget, cancelled) if now < probe_deadline else ()
                if progress is not None:
                    progress(snapshot())
                pending = (*jobs.values(), *probes)
                if not pending or now >= deadline:
                    break
                if exact is not None:
                    pending += (exact,)
                wait(pending, timeout=0.15, return_when=FIRST_COMPLETED)
        finally:
            stop_catalogue.set()
            for job in jobs.values():
                job.cancel()

    search_round(initial, True)
    if (not cancelled() and found.get("gd", ([], ""))[1] != "rate_limited"
            and gd.status() != "rate_limited" and not has_match(query, snapshot()["results"])):
        search_round(extra, False)
    checks.collect()
    return snapshot()


def _progress_payload(search_id, query, *, complete=False, **status):
    return {"searchId": search_id, "query": query, "results": [], "revision": 0,
            "complete": complete, **status}


class _ProgressSearch:
    def __init__(self, search_id, key):
        self.key = key
        self.expires = time.monotonic() + 75
        self.cancelled = threading.Event()
        self.future = None
        self.snapshot = _progress_payload(search_id, key[0])

    def cancel(self):
        self.cancelled.set()
        if self.future is not None:
            self.future.cancel()
        if not self.snapshot["complete"]:
            self.snapshot = dict(self.snapshot, results=[], complete=True, cancelled=True,
                                 revision=self.snapshot["revision"] + 1)

    def publish(self, result, *, complete=False):
        with _PROGRESS_LOCK:
            if self.cancelled.is_set():
                return
            updated = dict(self.snapshot, **result, complete=complete)
            if updated != self.snapshot:
                updated["revision"] += 1
                self.snapshot = updated
            if complete:
                self.expires = time.monotonic() + 60

    def run(self):
        query, proxy, limit, jamendo_id, gd_upstream, gd_dir = self.key
        try:
            result = _search_song_sources(query, proxy, limit, _providers(jamendo_id, gd_upstream, gd_dir),
                                          progress=self.publish, cancelled=self.cancelled.is_set)
        except Exception:
            logging.exception("Progressive song search failed")
            result = {"sourceStatus": self.snapshot.get("sourceStatus") or {"neko": "unreachable"},
                      "verificationPartial": bool(self.snapshot.get("hadCandidates")), "partial": True}
        self.publish(result, complete=True)


def _progress_search(params, query, proxy, limit, jamendo_id, gd_upstream, gd_dir):
    search_id = params.get("searchId", "")
    if not _PROGRESS_ID.fullmatch(search_id):
        raise ValueError("无效的搜索标识")
    key = (query, proxy, limit, jamendo_id, gd_upstream, gd_dir)
    with _PROGRESS_LOCK:
        now = time.monotonic()
        for lookup_id, entry in list(_PROGRESS_SEARCHES.items()):
            if entry.expires <= now:
                entry.cancel()
                del _PROGRESS_SEARCHES[lookup_id]
        session = _PROGRESS_SEARCHES.get(search_id)
        cancel = params.get("cancel") == "1"
        if session is not None:
            if session.key != key and not (cancel and not query):
                return _progress_payload(search_id, query, complete=True, expired=True)
            if cancel:
                session.cancel()
            return session.snapshot
        if not cancel and (params.get("start") != "1" or not query):
            return _progress_payload(search_id, query, complete=True, expired=True)

        if len(_PROGRESS_SEARCHES) >= _PROGRESS_LIMIT:
            finished = next((lookup_id for lookup_id, entry in _PROGRESS_SEARCHES.items()
                             if entry.snapshot["complete"]), None)
            if finished is not None:
                del _PROGRESS_SEARCHES[finished]
        active = sum(entry.future is not None and not entry.future.done()
                     for entry in _PROGRESS_SEARCHES.values())
        if cancel and (not query or len(_PROGRESS_SEARCHES) >= _PROGRESS_LIMIT):
            return _progress_payload(search_id, query, complete=True, cancelled=True)
        if not cancel and (active >= 4 or len(_PROGRESS_SEARCHES) >= _PROGRESS_LIMIT):
            return _progress_payload(search_id, query, complete=True, partial=True,
                                     sourceStatus={"neko": "unreachable"})

        session = _ProgressSearch(search_id, key)
        _PROGRESS_SEARCHES[search_id] = session
        if cancel:
            # Fetch cancellation can race the original start request in WebView.
            session.cancel()
        else:
            session.future = _PROGRESS_WORKERS.submit(session.run)
        return session.snapshot


def _provider_for_track(track_id: str, providers: dict[str, MusicProvider]) -> MusicProvider:
    provider = providers.get(track_id.partition("-")[0])
    if provider is None:
        raise ValueError("无效的曲目标识")
    return provider


def cover(query_string, proxy_url="", jamendo_client_id="", gd_upstream="netease", gd_metadata_dir=""):
    params = parse_qs(query_string or "", max_num_fields=1)
    track_id = params.get("id", [""])[0]
    if JAMENDO_TRACK_ID.fullmatch(track_id):
        return JamendoProvider(jamendo_client_id).cover(track_id, proxy_url)
    if GD_TRACK_ID.fullmatch(track_id):
        return GDProvider(gd_upstream, metadata_dir=gd_metadata_dir).cover(track_id, proxy_url)
    raise ValueError("无效的封面标识")


def _track_source(track_id):
    for key, pattern in (("neko", TRACK_ID), ("gd", GD_TRACK_ID), ("jamendo", JAMENDO_TRACK_ID)):
        if pattern.fullmatch(track_id):
            return key
    return ""


def _alternate_ids(value):
    if not isinstance(value, str) or len(value) > 1024:
        return []
    try:
        items = json.loads(value)
    except (ValueError, RecursionError):
        return []
    if not isinstance(items, list):
        return []
    return [item for item in items[:8] if isinstance(item, str) and _track_source(item)]


def _lyrics_batch(lookups, deadline, best, failure):
    pending = set()
    try:
        for lookup in lookups:
            if deadline <= time.monotonic() or not _LYRICS_SLOTS.acquire(blocking=False):
                break
            try:
                job = _LYRICS_WORKERS.submit(lookup)
            except RuntimeError:
                _LYRICS_SLOTS.release()
                raise
            job.add_done_callback(lambda completed: _LYRICS_SLOTS.release())
            pending.add(job)
        while pending:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            done, pending = wait(pending, timeout=remaining, return_when=FIRST_COMPLETED)
            for job in done:
                try:
                    result = job.result()
                except (GDError, JamendoError, requests.RequestException, ValueError) as error:
                    failure = failure or error
                    continue
                if result is None:
                    continue
                if result.get("syncedLyrics"):
                    return result, failure
                if best is None or (not best.get("plainLyrics") and result.get("plainLyrics")):
                    best = result
    finally:
        for job in pending:
            job.cancel()
    return best, failure


def _matched_lyrics(provider, query, proxy, known_ids, metadata):
    from song_search import duration_seconds

    title, artist, album, duration, version = metadata
    if provider.key == "neko":
        raw = _search(query, proxy, int(time.monotonic()) // 300)
        candidates = _track_items(raw, 50)
    else:
        candidates = provider.search("song", query, proxy, 8)["results"]
    matches = set()
    for song in candidates:
        if (recording_name(song.get("title", "")) != title
                or recording_name(song.get("channel", "")) != artist):
            continue
        candidate_album = recording_name(song.get("album", ""))
        if candidate_album == "未知专辑":
            candidate_album = ""
        candidate_duration = duration_seconds(song.get("duration", ""))
        candidate_version = recording_name(song.get("version", ""))
        if candidate_version not in ("", "unknown", version):
            continue
        if album and candidate_album and album != candidate_album:
            continue
        if duration and candidate_duration and abs(duration - candidate_duration) > 2:
            continue
        if (album and candidate_album) or (duration and candidate_duration):
            matches.add(song["id"])
    if len(matches) != 1:
        return None
    match = matches.pop()
    if match not in known_ids:
        return provider.lyrics(match, proxy)
    return None


def _lyrics_with_fallback(track_id, params, proxy, providers):
    from song_search import duration_seconds

    primary = _track_source(track_id)
    if not primary and not LEGACY_ID.fullmatch(track_id):
        raise ValueError("无效的曲目标识")
    alternates = list(dict.fromkeys(_alternate_ids(params.get("alternateIds"))))
    if track_id in alternates:
        alternates.remove(track_id)
    known_ids = {track_id, *alternates}

    title, artist = (params.get(key, "").strip() for key in ("title", "artist"))
    query = f"{title} {artist}"
    album = recording_name(params.get("album", "")[:256])
    duration = duration_seconds(params.get("duration", ""))
    version = recording_name(params.get("version", "")[:256])
    album = "" if album == "未知专辑" else album
    can_match = bool(title and artist and len(query) <= 120 and not CONTROL.search(query) and (album or duration))
    started = time.monotonic()
    deadline = started + _LYRICS_LOOKUP_SECONDS
    best, failure = None, None

    if primary:
        primary_deadline = min(deadline, started + 6) if alternates or can_match else deadline
        best, failure = _lyrics_batch([partial(providers[primary].lyrics, track_id, proxy)],
                                      primary_deadline, best, failure)
        if best and best.get("syncedLyrics"):
            return best

    alternate_deadline = min(deadline, started + 12) if can_match else deadline
    for offset in range(0, len(alternates), 3):
        jobs = [partial(providers[_track_source(candidate)].lyrics, candidate, proxy)
                for candidate in alternates[offset:offset + 3]]
        best, failure = _lyrics_batch(jobs, alternate_deadline, best, failure)
        if best and best.get("syncedLyrics"):
            return best

    if can_match:
        metadata = (recording_name(title), recording_name(artist), album, duration, version)
        lookups = [partial(_matched_lyrics, provider, query, proxy, known_ids, metadata)
                   for provider in providers.values()
                   if provider.key != "jamendo" or provider.status() == "configured"]
        best, failure = _lyrics_batch(lookups, deadline, best, failure)
    if best is not None:
        return best
    if failure is not None:
        raise failure
    if primary:
        raise RuntimeError("暂时无法获取歌词，请稍后重试")
    return {"found": False, "instrumental": False, "trackName": title, "artistName": artist,
            "syncedLyrics": "", "plainLyrics": ""}


def _register_playback(factories, start=0):
    for index in range(start, len(factories)):
        next_url = partial(_register_playback, factories, index + 1) if index + 1 < len(factories) else None
        try:
            url = factories[index](next_url=next_url)
        except (GDError, JamendoError):
            continue
        if url:
            return url
    return ""


def _verified_preference(preferred_id, verified_at, known_ids, title, artist, album, duration_ms):
    if not preferred_id or not isinstance(preferred_id, str) or type(verified_at) is not int or verified_at <= 0:
        return ""
    from availability import VERIFIED_SOURCE_TTL_SECONDS

    age_ms = int(time.time() * 1000) - verified_at
    if not 0 <= age_ms < VERIFIED_SOURCE_TTL_SECONDS * 1000:
        return ""
    if preferred_id == "trove" and title and artist and (album or duration_ms):
        return preferred_id
    return preferred_id if preferred_id in known_ids else ""


def playback_url(track_id, proxy_url="", title="", artist="", jamendo_client_id="",
                 gd_upstream="netease", gd_metadata_dir="", album="", duration_ms=0, alternate_ids_json="",
                 preferred_source_id="", preferred_source_verified_at=0):
    track_id = track_id or ""
    providers = _providers(jamendo_client_id, gd_upstream, gd_metadata_dir)
    primary_source = _track_source(track_id)
    if not primary_source and not LEGACY_ID.fullmatch(track_id):
        raise ValueError("无效的曲目标识")

    gd = providers["gd"]
    jamendo = providers["jamendo"]
    known_ids = dict.fromkeys([*([track_id] if primary_source else []), *_alternate_ids(alternate_ids_json)])
    factories = {}
    neko_ids = [candidate for candidate in known_ids if TRACK_ID.fullmatch(candidate)]
    if primary_source == "gd" and not all((title, artist, album)):
        try:
            entry = gd._record(track_id)
        except GDError:
            pass  # Old favorites may outlive GD's local search metadata.
        else:
            title, artist, album = title or entry.title, artist or entry.artist, album or entry.album
    if album == "未知专辑":
        album = ""

    preferred = _verified_preference(preferred_source_id, preferred_source_verified_at, known_ids,
                                     title, artist, album, duration_ms)
    if preferred == "trove":
        from availability import TroveRecording
        from music_trove import register_playback

        entry = TroveRecording(title, artist, album, duration_ms)
        factories["trove"] = partial(register_playback, entry, proxy_url, duration_ms)

    for candidate in neko_ids:
        factories[candidate] = partial(_NEKO.playback_url, candidate, proxy_url, title, artist,
                                       duration_ms=duration_ms if candidate != track_id else 0)
    if not neko_ids and title and artist:
        factories["neko-match"] = partial(_NEKO.match_playback_url, title, artist, album, proxy_url,
                                          duration_ms=duration_ms)

    gd_upstreams = set()
    jamendo_known = False
    for candidate in known_ids:
        source = _track_source(candidate)
        if source == "gd":
            gd_upstreams.add(candidate.split("-", 2)[1])
            factories[candidate] = partial(gd.playback_url, candidate, proxy_url, title, artist, album,
                                           duration_ms=duration_ms)
        elif source == "jamendo" and jamendo.status() == "configured":
            jamendo_known = True
            factories[candidate] = partial(jamendo.playback_url, candidate, proxy_url, title, artist,
                                           duration_ms=duration_ms if candidate != track_id else 0)

    if title and artist:
        factories["gd-match"] = partial(gd.match_playback_url, title, artist, album, proxy_url,
                                        duration_ms=duration_ms, exclude_upstreams=gd_upstreams,
                                        include_trove=preferred != "trove")
        if not jamendo_known and jamendo.status() == "configured" and album:
            factories["jamendo-match"] = partial(jamendo.match_playback_url, title, artist, album, proxy_url,
                                                 duration_ms=duration_ms)

    preferred_factory = factories.pop(preferred, None)
    ordered_factories = list(factories.values())
    if preferred_factory:
        ordered_factories.insert(0, preferred_factory)
    url = _register_playback(ordered_factories)
    if not url:
        raise RuntimeError("可用音源均未能播放同版本录音")
    return url


def timed_playback_url(remaining_ms, *args):
    from playback_budget import within_budget
    return within_budget(remaining_ms, playback_url, *args)
