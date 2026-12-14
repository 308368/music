"""GD Studio catalogue and Android audio streaming."""

import base64
import binascii
import ipaddress
import json
import re
import socket
import sqlite3
import threading
import time
import unicodedata
from collections import OrderedDict, deque
from contextlib import closing
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from functools import lru_cache, partial
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests
from playback_budget import BudgetSession

from music_provider import Lyrics, SearchResult, Track


GD_UPSTREAMS = ("netease", "joox", "bilibili")
GD_TRACK_ID = re.compile(r"gd-(?:netease-[1-9][0-9]{0,19}|joox-[A-Za-z0-9_-]{2,86}|bilibili-BV[A-Za-z0-9]{10})")
API_URL = "https://music-api.gdstudio.xyz/api.php"
ATTRIBUTION_URL = "https://music.gdstudio.xyz/"

_NETEASE_ID = re.compile(r"[1-9][0-9]{0,19}")
_BILIBILI_ID = re.compile(r"BV[A-Za-z0-9]{10}")
_JOOX_ID = re.compile(r"[A-Za-z0-9_+/-]{1,62}={0,2}")
_TRACK_TYPES = {"netease": _NETEASE_ID, "joox": _JOOX_ID, "bilibili": _BILIBILI_ID}
_COVER_HOSTS = {
    "netease": re.compile(r"p[0-9]{1,2}\.music\.126\.net"),
    "joox": re.compile(r"image\.joox\.com"),
    "bilibili": re.compile(r"i[0-9]{1,2}\.hdslb\.com"),
}
_AUDIO_HOSTS = {
    "netease": ("music.126.net",),
    "joox": ("joox.com", "joox.hk", "music.tc.qq.com", "stream.qqmusic.qq.com"),
    "bilibili": ("bilivideo.com", "bilivideo.cn", "hdslb.com"),
}
_GD_AUDIO_HOSTS = ("gdstudio.xyz",)
_TROVE = "trove"
_UNSAFE_URL = re.compile(r"[\x00-\x20\x7f\\]")
_TIME_TAG = re.compile(r"(?m)^\[\d{1,3}:[0-5]\d(?:[.:]\d{1,3})?\]")
_IMAGE_TYPES = {"image/jpeg", "image/jpg", "image/png", "image/webp", "image/gif"}
_AUDIO_TYPES = {"audio/mpeg", "audio/mp3", "audio/aac", "audio/mp4", "audio/x-m4a"}
_REDIRECTS = {301, 302, 303, 307, 308}
_WINDOW = 300
_REQUEST_LIMIT = 50
_PLAYBACK_RESERVE = 6
_COVER_REQUEST_LIMIT = 30
_METADATA_LIMIT = 2000


class GDError(RuntimeError):
    _MESSAGES = {
        "unsupported": "GD 音乐台暂不支持这个来源或搜索分类",
        "rate_limited": "GD 音乐台请求过多，请稍后重试",
        "upstream_unavailable": "GD 音乐台暂时无法访问，请稍后重试",
        "restricted": "GD 音乐台或上游曲库限制了此内容的播放",
        "no_audio": "GD 公开接口未提供这首歌的音频地址",
        "not_found": "没有找到这首 GD 曲目的资源，请重新搜索",
        "unavailable": "GD 音乐台暂时无法提供该媒体",
    }

    def __init__(self, status: str, message: str | None = None):
        super().__init__(message or self._MESSAGES[status])
        self.status = status


class _Quota:
    def __init__(self):
        self.lock = threading.Lock()
        self.calls = deque()
        self.covers = deque()
        self.retry_until = 0.0
        self.recent = {}

    def _expire(self, now):
        for bucket in (self.calls, self.covers):
            while bucket and now - bucket[0] >= _WINDOW:
                bucket.popleft()

    def take(self, *, cover, probe=False):
        with self.lock:
            now = time.monotonic()
            self._expire(now)
            limit = _REQUEST_LIMIT - _PLAYBACK_RESERVE if probe else _REQUEST_LIMIT
            if now < self.retry_until or len(self.calls) >= limit:
                raise GDError("rate_limited")
            if cover and len(self.covers) >= _COVER_REQUEST_LIMIT:
                raise GDError("rate_limited")
            self.calls.append(now)
            if cover:
                self.covers.append(now)

    def backoff(self, value):
        seconds = _WINDOW
        try:
            if re.fullmatch(r"[0-9]{1,12}", value):
                seconds = int(value)
            elif value:
                seconds = parsedate_to_datetime(value).timestamp() - time.time()
        except (ValueError, OverflowError, OSError, TypeError):
            pass
        with self.lock:
            self.retry_until = max(self.retry_until, time.monotonic() + max(1, seconds))

    def remember(self, upstream, status):
        with self.lock:
            self.recent[upstream] = (time.monotonic() + 60, status)

    def status(self, upstream):
        with self.lock:
            now = time.monotonic()
            self._expire(now)
            if now < self.retry_until or len(self.calls) >= _REQUEST_LIMIT:
                return "rate_limited"
            expires, status = self.recent.get(upstream, (0, "configured"))
            return status if now < expires else "configured"


_QUOTA = _Quota()
_memory = OrderedDict()
_metadata_lock = threading.Lock()


class _Session(BudgetSession):
    def get_redirect_target(self, response):
        return None


def _session(proxy_url):
    session = _Session()
    session.trust_env = False
    session.headers["User-Agent"] = "DouyinMusicAndroid/3.6"
    if proxy_url:
        session.proxies.update({"http": proxy_url, "https": proxy_url})
    return session


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _artist(value):
    return " / ".join(filter(None, map(_text, value))) if isinstance(value, list) else _text(value)


def _raw_value(value):
    return str(value) if type(value) is int else value if isinstance(value, str) else ""


def _source_track(upstream, value):
    value = _raw_value(value)
    pattern = _TRACK_TYPES.get(upstream)
    return value if pattern and pattern.fullmatch(value) else ""


def _track_key(upstream, number):
    if upstream == "joox":
        number = base64.urlsafe_b64encode(number.encode("ascii")).decode("ascii").rstrip("=")
    return f"gd-{upstream}-{number}"


def _track_parts(track_id):
    if not GD_TRACK_ID.fullmatch(track_id or ""):
        raise ValueError("无效的 GD 曲目标识")
    _, upstream, number = track_id.split("-", 2)
    if upstream == "joox":
        encoded = number
        try:
            number = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode("ascii")
        except (binascii.Error, UnicodeError) as error:
            raise ValueError("无效的 GD 曲目标识") from error
    if not _source_track(upstream, number) or _track_key(upstream, number) != track_id:
        raise ValueError("无效的 GD 曲目标识")
    return upstream, number


def _safe_url(url):
    if not isinstance(url, str) or not url or len(url) > 2048 or _UNSAFE_URL.search(url):
        return None
    try:
        parsed = urlsplit(url)
        if (parsed.scheme == "https" and parsed.hostname and parsed.port in (None, 443)
                and parsed.username is None and parsed.password is None and not parsed.fragment):
            return parsed
    except ValueError:
        pass
    return None


def _audio_host_allowed(upstream, hostname):
    return any(hostname == domain or hostname.endswith("." + domain)
               for domain in _AUDIO_HOSTS[upstream] + _GD_AUDIO_HOSTS)


def _cover_id(upstream, value):
    candidate = _raw_value(value)
    if upstream == "netease":
        return candidate if _NETEASE_ID.fullmatch(candidate) else ""
    if upstream == "joox":
        return candidate if re.fullmatch(r"[A-Za-z0-9_-]{1,80}", candidate) else ""
    parsed = _safe_url("https:" + candidate if candidate.startswith("//") else candidate)
    if (parsed and _COVER_HOSTS[upstream].fullmatch(parsed.hostname)
            and re.fullmatch(r"/bfs/[A-Za-z0-9._/-]{1,250}", parsed.path)
            and ".." not in parsed.path.split("/") and not parsed.query):
        return candidate
    return ""


def _source_page(upstream, number):
    if upstream == "netease":
        return "https://music.163.com/song?id=" + number
    if upstream == "bilibili":
        return "https://www.bilibili.com/video/" + number + "/"
    return ATTRIBUTION_URL


def _restricted(row):
    flags = (row.get(key) for key in ("restricted", "vip", "paid", "drm", "preview"))
    denied = any(value and str(value).lower() not in ("0", "false", "no") for value in flags)
    return denied or row.get("available") is False or row.get("playable") is False


def _read_bounded(response, limit):
    data = bytearray()
    for chunk in response.iter_content(chunk_size=32768):
        if len(data) + len(chunk) > limit:
            raise GDError("unavailable", "GD 音乐台响应过大")
        data.extend(chunk)
    return bytes(data)


def _mime(response):
    return response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()


def _check_public(host):
    try:
        records = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        addresses = [ipaddress.ip_address(record[4][0]) for record in records]
    except (OSError, ValueError):
        raise GDError("unavailable", "无法确认 GD 媒体服务器地址") from None
    if not addresses or any(not ip.is_global or ip.is_multicast for ip in addresses):
        raise GDError("unavailable", "GD 媒体服务器地址无效")


def _open_media(session, url, headers, host_allowed):
    for _ in range(4):
        parsed = _safe_url(url)
        if not parsed or not host_allowed(parsed.hostname):
            raise GDError("unavailable", "GD 媒体地址无效")
        _check_public(parsed.hostname)
        response = session.get(url, headers=headers, stream=True, timeout=(7, 12), allow_redirects=False)
        if response.status_code not in _REDIRECTS:
            return response
        with response:
            location = response.headers.get("Location", "")
            if not location or _UNSAFE_URL.search(location):
                raise GDError("unavailable", "GD 媒体跳转无效")
            try:
                url = urljoin(url, location)
            except ValueError:
                raise GDError("unavailable", "GD 媒体跳转无效") from None
    raise GDError("unavailable", "GD 媒体跳转次数过多")


@dataclass(frozen=True)
class _Recording:
    title: str
    artist: str
    pic_id: str
    lyric_id: str
    restricted: bool
    album: str = ""


@lru_cache(maxsize=2)
def _chinese_transliterator(direction="Traditional-Simplified"):
    try:
        from java import jclass
    except ImportError:
        return None
    if jclass("android.os.Build$VERSION").SDK_INT < 29:
        return None
    cls = jclass("android.icu.text.Transliterator")
    try:
        return cls.getInstance(direction)
    except jclass("java.lang.IllegalArgumentException"):
        return None


def _simplified_chinese(value):
    transliterator = _chinese_transliterator()
    return str(transliterator.transliterate(value)) if transliterator is not None else value


def recording_name(value):
    folded = unicodedata.normalize("NFKC", _simplified_chinese(value)).casefold()
    return " ".join(folded.split())


def _joox_album(value):
    name = recording_name(value)
    # JOOX lists some studio albums again with a quoted title and a marketing suffix.
    quoted = re.fullmatch(r'["“「『](.+?)["”」』]\s*(?:实验专辑|實驗專輯)', name)
    return quoted[1].strip() if quoted else name


def _with_trove(sources, entry, duration_ms):
    if not entry.title or not entry.artist or (not entry.album and not duration_ms):
        return sources
    index = sources.index("netease") + 1 if "netease" in sources else 0
    return [*sources[:index], _TROVE, *sources[index:]]


class GDProvider:
    key = "gd"

    def __init__(self, upstream="netease", metadata_dir=""):
        self.upstream = upstream
        self._database = Path(metadata_dir) / "gd-metadata.sqlite3" if metadata_dir else None

    def status(self):
        return _QUOTA.status(self.upstream) if self.upstream in GD_UPSTREAMS else "unsupported"

    def with_upstream(self, upstream):
        return GDProvider(upstream, metadata_dir=self._database.parent if self._database is not None else "")

    def _request(self, upstream, kind, proxy_url, *, probe=False, **params):
        if upstream not in GD_UPSTREAMS:
            raise GDError("unsupported")
        _QUOTA.take(cover=kind == "pic", probe=probe)
        try:
            with _session(proxy_url) as session, session.get(
                API_URL, params={"types": kind, "source": upstream, **params}, timeout=(7, 12),
                stream=True, allow_redirects=False,
            ) as response:
                if response.status_code == 429:
                    _QUOTA.backoff(response.headers.get("Retry-After", ""))
                    raise GDError("rate_limited")
                if response.status_code in (401, 403):
                    raise GDError("restricted", "GD 音乐台拒绝了此请求")
                if response.status_code != 200:
                    raise GDError("upstream_unavailable")
                payload = json.loads(_read_bounded(response, 2 * 1024 * 1024))
                if isinstance(payload, dict) and str(payload.get("code")) == "429":
                    _QUOTA.backoff(response.headers.get("Retry-After", ""))
                    raise GDError("rate_limited")
                if kind == "search" and not isinstance(payload, list):
                    raise GDError("upstream_unavailable")
                if kind != "search" and not isinstance(payload, dict):
                    raise GDError("upstream_unavailable")
        except (requests.RequestException, ValueError):
            _QUOTA.remember(upstream, "upstream_unavailable")
            raise GDError("upstream_unavailable") from None
        except GDError as error:
            if error.status not in ("rate_limited", "unsupported"):
                _QUOTA.remember(upstream, error.status)
            raise
        _QUOTA.remember(upstream, "configured")
        return payload

    def _connect(self):
        database = sqlite3.connect(self._database)
        try:
            database.execute(
                "CREATE TABLE IF NOT EXISTS recording "
                "(id TEXT PRIMARY KEY, title TEXT, artist TEXT, pic TEXT, lyric TEXT, restricted INTEGER, "
                "seen INTEGER, album TEXT NOT NULL DEFAULT '')"
            )
            if not any(column[1] == "album" for column in database.execute("PRAGMA table_info(recording)")):
                database.execute("BEGIN IMMEDIATE")
                if not any(column[1] == "album" for column in database.execute("PRAGMA table_info(recording)")):
                    database.execute("ALTER TABLE recording ADD COLUMN album TEXT NOT NULL DEFAULT ''")
                database.commit()
        except sqlite3.Error:
            database.close()
            raise
        return database

    def _remember(self, entries):
        if not entries:
            return
        with _metadata_lock:
            for track_id, entry in entries.items():
                _memory[track_id] = entry
                _memory.move_to_end(track_id)
                if len(_memory) > _METADATA_LIMIT:
                    _memory.popitem(last=False)
        if self._database is not None:
            try:
                with closing(self._connect()) as database, database:
                    now = time.time_ns()
                    database.executemany(
                        "INSERT OR REPLACE INTO recording (id, title, artist, pic, lyric, restricted, seen, album) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        [(key, item.title, item.artist, item.pic_id, item.lyric_id, int(item.restricted), now, item.album)
                         for key, item in entries.items()],
                    )
                    database.execute(
                        "DELETE FROM recording WHERE id IN "
                        "(SELECT id FROM recording ORDER BY seen DESC LIMIT -1 OFFSET ?)",
                        (_METADATA_LIMIT,),
                    )
            except sqlite3.Error:
                pass  # The in-memory record still supports the current session.

    def _record(self, track_id):
        with _metadata_lock:
            entry = _memory.get(track_id)
            if entry is not None:
                _memory.move_to_end(track_id)
                return entry
        if self._database is not None:
            try:
                with closing(self._connect()) as database:
                    row = database.execute(
                        "SELECT title, artist, pic, lyric, restricted, album FROM recording WHERE id = ?", (track_id,)
                    ).fetchone()
                    if row:
                        return _Recording(*row[:4], bool(row[4]), row[5])
            except sqlite3.Error:
                pass
        raise GDError("not_found")

    def search(self, kind: str, query: str, proxy_url: str, limit: int) -> SearchResult:
        if kind != "song":
            raise GDError("unsupported")
        rows = self._request(self.upstream, "search", proxy_url, name=query, count=limit, pages=1)
        return self._search_results(query, rows, limit)

    def search_netease_metadata(self, query, proxy_url, limit):
        from lyric_candidates import netease_song_metadata

        tracks = []
        for row in netease_song_metadata(query, proxy_url, limit=limit):
            if not isinstance(row, dict):
                continue
            artists = row.get("artists")
            album = row.get("album")
            duration = row.get("duration")
            tracks.append({
                "id": row.get("id"), "lyric_id": row.get("id"), "name": row.get("name"),
                "artist": [artist.get("name") for artist in artists if isinstance(artist, dict)]
                if isinstance(artists, list) else [],
                "album": album.get("name") if isinstance(album, dict) else "",
                "duration": duration // 1000 if type(duration) is int and duration > 0 else None,
            })
        return self._search_results(query, tracks, limit)

    def _search_results(self, query, rows, limit):
        tracks: list[Track] = []
        entries = {}
        for row in rows:
            if not isinstance(row, dict) or row.get("source", self.upstream) != self.upstream:
                continue
            number = _source_track(self.upstream, row.get("id"))
            title = _text(row.get("name"))[:200]
            artist = _artist(row.get("artist"))[:200]
            if not number or not title:
                continue
            track_id = _track_key(self.upstream, number)
            if track_id in entries:
                continue
            pic = _cover_id(self.upstream, row.get("pic_id"))
            lyric = _source_track(self.upstream, row.get("lyric_id"))
            entry = _Recording(title, artist, pic, lyric, _restricted(row), _text(row.get("album"))[:200])
            entries[track_id] = entry
            seconds = row.get("duration")
            duration = ""
            if type(seconds) is int and seconds >= 0:
                minutes, remainder = divmod(seconds, 60)
                duration = f"{minutes}:{remainder:02d}"
            tracks.append({
                "id": track_id, "source": self.key, "upstream": self.upstream, "sourceTrackId": number,
                "title": title, "channel": artist, "album": entry.album, "duration": duration,
                "thumbnail": f"/api/cover?id={track_id}" if pic else "", "rank": len(tracks) + 1,
                "resultType": "song", "version": "unknown", "sourcePageUrl": _source_page(self.upstream, number),
                "playable": not entry.restricted,
                "availabilityReason": "upstream_restricted" if entry.restricted else "",
            })
            if len(tracks) >= limit:
                break
        self._remember(entries)
        return {"query": query, "results": tracks}

    def lyrics(self, track_id: str, proxy_url: str) -> Lyrics:
        upstream, _ = _track_parts(track_id)
        entry = self._record(track_id)
        lyric = ""
        if entry.lyric_id:
            payload = self._request(upstream, "lyric", proxy_url, id=entry.lyric_id)
            if "lyric" not in payload:
                raise GDError("upstream_unavailable")
            lyric = _text(payload["lyric"])[:200000]
        timed = bool(_TIME_TAG.search(lyric))
        return {
            "found": bool(lyric), "instrumental": False, "trackName": entry.title, "artistName": entry.artist,
            "syncedLyrics": lyric if timed else "", "plainLyrics": "" if timed else lyric,
        }

    def cover(self, track_id: str, proxy_url: str) -> tuple[str, bytes]:
        upstream, _ = _track_parts(track_id)
        entry = self._record(track_id)
        if not entry.pic_id:
            raise GDError("not_found")
        payload = self._request(upstream, "pic", proxy_url, id=entry.pic_id, size=300)
        try:
            with _session(proxy_url) as session, _open_media(
                session, payload.get("url"), {"Accept": "image/*"}, _COVER_HOSTS[upstream].fullmatch
            ) as response:
                mime = _mime(response)
                if response.status_code != 200 or mime not in _IMAGE_TYPES:
                    raise GDError("unavailable")
                return "image/jpeg" if mime == "image/jpg" else mime, _read_bounded(response, 1024 * 1024)
        except requests.RequestException:
            raise GDError("unavailable") from None

    def _resolve(self, upstream, number, proxy_url, **quota_options):
        payload = self._request(upstream, "url", proxy_url, id=number, br=128, **quota_options)
        if _restricted(payload):
            raise GDError("restricted")
        url = payload.get("url")
        if not url:
            raise GDError("no_audio")
        parsed = _safe_url(url)
        if not parsed or not _audio_host_allowed(upstream, parsed.hostname):
            raise GDError("unavailable")
        return {"url": url, "headers": {}, "attribution": {
            "source": self.key, "upstream": upstream, "id": _track_key(upstream, number),
            "sourcePageUrl": _source_page(upstream, number),
        }}

    def _alternate_track(self, upstream, entry, proxy_url, duration_ms=0):
        query = f"{entry.title} {entry.artist}"
        rows = self._request(upstream, "search", proxy_url, name=query, count=8, pages=1)
        title, artist, album = map(recording_name, (entry.title, entry.artist, entry.album))
        matches = set()
        for row in rows[:8]:
            if not isinstance(row, dict) or row.get("source", upstream) != upstream or _restricted(row):
                continue
            seconds = row.get("duration")
            if duration_ms and type(seconds) is int and seconds > 0 and abs(seconds * 1000 - duration_ms) > 2000:
                continue
            number = _source_track(upstream, row.get("id"))
            if (number and recording_name(_text(row.get("name"))) == title
                    and recording_name(_artist(row.get("artist"))) == artist
                    and (not album or recording_name(_text(row.get("album"))) == album)):
                matches.add(number)
        return matches.pop() if len(matches) == 1 else None

    def _alternate_joox_tracks(self, entry, proxy_url, duration_ms):
        title, artist = map(recording_name, (entry.title, entry.artist))
        album = _joox_album(entry.album)
        query = f"{entry.title} {entry.artist}"
        transliterator = _chinese_transliterator("Simplified-Traditional")
        traditional = str(transliterator.transliterate(query)) if transliterator is not None else query
        for search in dict.fromkeys((traditional, query)):
            try:
                rows = self._request("joox", "search", proxy_url, name=search, count=8, pages=1)
            except GDError as error:
                if error.status != "upstream_unavailable" or search == query:
                    raise
                continue
            matches = []
            for row in rows[:8]:
                if not isinstance(row, dict) or row.get("source", "joox") != "joox" or _restricted(row):
                    continue
                number = _source_track("joox", row.get("id"))
                if (not number or recording_name(_text(row.get("name"))) != title
                        or recording_name(_artist(row.get("artist"))) != artist
                        or (album and _joox_album(_text(row.get("album"))) != album)):
                    continue
                seconds = row.get("duration")
                if duration_ms and type(seconds) is int and seconds > 0 and abs(seconds * 1000 - duration_ms) > 2000:
                    continue
                if number not in matches:
                    matches.append(number)
            if matches:
                if not album and not duration_ms and len(matches) != 1:
                    return []
                return matches[:3]
        return []

    def _register_candidate(self, sources, entry, proxy_url, number="", after_gd=None, *, duration_ms=0,
                            joox_matches=()):
        from audio_gateway import register

        if not sources:
            return after_gd() if after_gd else ""
        upstream, *remaining = sources
        pending_joox = list(joox_matches)
        find_joox = upstream == "joox" and not number

        def next_url():
            # GD's request quota is shared by its upstreams, not by independent providers.
            available = remaining
            if _QUOTA.status("netease") == "rate_limited":
                available = [source for source in available if source not in GD_UPSTREAMS]
            elif pending_joox:
                return self._register_candidate(sources, entry, proxy_url, pending_joox[0], after_gd,
                                                duration_ms=duration_ms, joox_matches=pending_joox[1:])
            return self._register_candidate(available, entry, proxy_url, after_gd=after_gd,
                                            duration_ms=duration_ms)

        next_candidate = next_url if remaining or after_gd or find_joox or pending_joox else None
        if upstream == _TROVE:
            from music_trove import register_playback
            return register_playback(entry, proxy_url, duration_ms, next_candidate)

        def resolve():
            matched = number
            if find_joox:
                matches = self._alternate_joox_tracks(entry, proxy_url, duration_ms)
                if matches:
                    matched = matches[0]
                    pending_joox[:] = matches[1:]
            elif not matched:
                matched = self._alternate_track(upstream, entry, proxy_url, duration_ms)
            if not matched:
                raise GDError("no_audio")
            stream = self._resolve(upstream, matched, proxy_url)
            if duration_ms:
                stream["expectedDurationMs"] = duration_ms
            return stream

        return register(resolve, lambda: _session(proxy_url), open_stream=partial(self._open_audio, upstream),
                        next_url=next_candidate)

    def match_playback_url(self, title, artist, album, proxy_url, *, next_url=None, duration_ms=0,
                           exclude_upstreams=(), include_trove=True):
        if not title or not artist:
            return ""
        first = self.upstream if self.upstream in GD_UPSTREAMS else GD_UPSTREAMS[0]
        sources = [first, *(other for other in GD_UPSTREAMS if other != first)]
        gd_limited = _QUOTA.status("netease") == "rate_limited"
        sources = [source for source in sources if not gd_limited and source not in exclude_upstreams]
        entry = _Recording(title, artist, "", "", False, album)
        if include_trove:
            sources = _with_trove(sources, entry, duration_ms)
        return self._register_candidate(sources, entry, proxy_url,
                                        after_gd=next_url, duration_ms=duration_ms)

    def playback_url(self, track_id: str, proxy_url: str, title: str, artist: str, album: str = "",
                     *, next_url=None, duration_ms=0) -> str:
        upstream, number = _track_parts(track_id)
        if _QUOTA.status(upstream) == "rate_limited":
            raise GDError("rate_limited")
        try:
            entry = self._record(track_id)
        except GDError as error:
            if error.status != "not_found" or not title or not artist:
                raise
            # Favorites may outlive the bounded local search metadata cache.
            entry = _Recording(title, artist, "", "", False, album)
        if entry.restricted:
            raise GDError("restricted")
        return self._register_candidate([upstream], entry, proxy_url, number, next_url, duration_ms=duration_ms)

    @staticmethod
    def _open_audio(upstream, session, url, headers):
        response = _open_media(session, url, headers, lambda host: _audio_host_allowed(upstream, host))
        if response.status_code == 416 and "Range" in headers:
            return response
        if response.status_code in (200, 206) and _mime(response) in _AUDIO_TYPES:
            return response
        response.close()
        raise GDError("unavailable")
