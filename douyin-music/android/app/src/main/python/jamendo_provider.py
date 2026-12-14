"""Jamendo catalogue access and licensed streaming for Android."""

import ipaddress
import json
import re
import socket
import threading
import time
from collections import OrderedDict
from urllib.parse import urljoin, urlsplit

import requests
from playback_budget import BudgetSession

from music_provider import Lyrics, SearchResult, Track


API_URL = "https://api.jamendo.com/v3.0/tracks/"
JAMENDO_TRACK_ID = re.compile(r"jamendo-([1-9][0-9]{0,14})")
_CLIENT_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
_CC_PATH = re.compile(
    r"/(?:licenses/by(?:-sa|-nd|-nc(?:-sa|-nd)?)?/(?:1\.0|2\.0|2\.5|3\.0|4\.0)|publicdomain/zero/1\.0)/?"
)
_TIME_TAG = re.compile(r"(?m)^\[\d{1,3}:[0-5]\d(?:[.:]\d{1,3})?\]")
_UNSAFE_URL = re.compile(r"[\x00-\x20\x7f\\]")
_STORAGE = "storage.jamendo.com"
_COVER = "usercontent.jamendo.com"
_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}
_AUDIO_TYPES = {"audio/mpeg", "audio/mp3"}
_REDIRECTS = {301, 302, 303, 307, 308}
_HTTP_ERRORS = {401: "invalid_client_id", 403: "forbidden", 429: "rate_limited"}
_API_ERRORS = {"5": "invalid_client_id", "6": "rate_limited", "11": "suspended"}
_MESSAGES = {
    "setup_required": "请在网络设置中填写 Jamendo Client ID",
    "invalid_client_id": "Jamendo Client ID 无效，请检查网络设置",
    "rate_limited": "Jamendo 请求受限，请稍后重试",
    "suspended": "Jamendo 已停用此 Client ID",
    "forbidden": "Jamendo 拒绝了此请求，请检查应用权限",
    "not_found": "Jamendo 中没有找到这首曲目",
    "restricted": "无法确认此 Jamendo 曲目的播放许可",
    "unavailable": "Jamendo 暂时不可用，请稍后重试",
    "unsupported": "Jamendo 支持歌曲搜索及单曲歌词查询",
}
_cover_refs = OrderedDict()
_cover_lock = threading.Lock()


class JamendoError(RuntimeError):
    def __init__(self, status: str, message: str | None = None):
        super().__init__(message or _MESSAGES[status])
        self.status = status


class _Session(BudgetSession):
    def get_redirect_target(self, response):
        # The provider validates media redirects before any request is sent.
        return None


def _session(proxy_url):
    session = _Session()
    session.trust_env = False
    session.headers["User-Agent"] = "DouyinMusicAndroid/3.6"
    if proxy_url:
        session.proxies.update({"http": proxy_url, "https": proxy_url})
    return session


def _url_parts(value):
    if not isinstance(value, str) or not value or _UNSAFE_URL.search(value):
        return None
    try:
        parsed = urlsplit(value)
        if parsed.username is None and parsed.password is None and not parsed.fragment:
            return parsed
    except ValueError:
        pass
    return None


def _license_url(value):
    parsed = _url_parts(value)
    if (parsed and parsed.scheme in {"http", "https"} and parsed.netloc == "creativecommons.org"
            and not parsed.query and _CC_PATH.fullmatch(parsed.path)):
        return "https://creativecommons.org" + parsed.path.rstrip("/") + "/"
    return ""


def _media_host(url, *, image):
    parsed = _url_parts(url)
    if not parsed or parsed.scheme != "https":
        return None
    try:
        host, port = parsed.hostname, parsed.port
    except ValueError:
        return None
    if not host or port not in (None, 443):
        return None
    if host == _STORAGE or host.endswith("." + _STORAGE) or (image and host == _COVER):
        return host
    return None


def _check_public(host):
    try:
        addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        ips = [ipaddress.ip_address(address[4][0]) for address in addresses]
    except (OSError, ValueError):
        raise JamendoError("unavailable", "无法验证 Jamendo 媒体服务器地址") from None
    if not ips or any(not ip.is_global or ip.is_multicast for ip in ips):
        raise JamendoError("unavailable", "Jamendo 媒体服务器地址无效")


def _read_bounded(response, maximum):
    data = bytearray()
    for chunk in response.iter_content(chunk_size=32768):
        if len(data) + len(chunk) > maximum:
            raise JamendoError("unavailable", "Jamendo 响应过大")
        data.extend(chunk)
    return bytes(data)


def _content_type(response):
    return response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()


def _open_media(session, url, headers, *, image):
    for _ in range(4):
        host = _media_host(url, image=image)
        if not host:
            raise JamendoError("unavailable", "Jamendo 媒体链接无效")
        _check_public(host)
        response = session.get(url, headers=headers, stream=True, timeout=(7, 12), allow_redirects=False)
        if response.status_code not in _REDIRECTS:
            return response
        with response:
            location = response.headers.get("Location")
            if not location or _UNSAFE_URL.search(location):
                raise JamendoError("unavailable", "Jamendo 媒体跳转无效")
            try:
                url = urljoin(url, location)
            except ValueError:
                raise JamendoError("unavailable", "Jamendo 媒体跳转无效") from None
    raise JamendoError("unavailable", "Jamendo 媒体跳转次数过多")


def _number(track_id):
    match = JAMENDO_TRACK_ID.fullmatch(track_id or "")
    if not match:
        raise ValueError("无效的 Jamendo 曲目标识")
    return match[1]


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _cover_url(row):
    return next((url for url in (row.get("image"), row.get("album_image")) if _media_host(url, image=True)), "")


def _availability(row, license_url):
    if not license_url or any(row.get(key) is True for key in ("restricted", "drm", "vip", "paid")):
        return "license_unverified"
    if row.get("preview") is True or row.get("available") is False or not _media_host(row.get("audio"), image=False):
        return "stream_unavailable"
    return ""


def _playable_stream(row, track_id):
    license_url = _license_url(row.get("license_ccurl"))
    reason = _availability(row, license_url)
    if reason:
        raise JamendoError("restricted" if reason == "license_unverified" else "unavailable")
    stream = {"url": row["audio"], "headers": {}, "attribution": {
        "id": track_id, "source": "jamendo", "title": _text(row.get("name")),
        "channel": _text(row.get("artist_name")),
        "sourcePageUrl": f"https://www.jamendo.com/track/{_number(track_id)}",
        "licenseUrl": license_url,
    }}
    duration = row.get("duration")
    if type(duration) is int and 0 < duration <= 86400:
        stream["expectedDurationMs"] = duration * 1000
    return stream


class JamendoProvider:
    key = "jamendo"

    def __init__(self, client_id):
        self._client_id = _text(client_id)

    def status(self):
        return "configured" if _CLIENT_ID.fullmatch(self._client_id) else "setup_required"

    def _require_client(self):
        if self.status() != "configured":
            raise JamendoError("setup_required")

    def _request(self, proxy_url, **params):
        self._require_client()
        query = {"client_id": self._client_id, "format": "json", "type": "single albumtrack", **params}
        try:
            with _session(proxy_url) as session, session.get(
                API_URL, params=query, timeout=(7, 12), allow_redirects=False, stream=True,
            ) as response:
                if response.status_code != 200:
                    raise JamendoError(_HTTP_ERRORS.get(response.status_code, "unavailable"))
                data = json.loads(_read_bounded(response, 2 * 1024 * 1024))
        except (requests.RequestException, ValueError):
            # Exception details may contain the credential in a URL.
            raise JamendoError("unavailable") from None
        headers = data.get("headers") if isinstance(data, dict) else None
        if not isinstance(headers, dict):
            raise JamendoError("unavailable")
        code = str(headers.get("code"))
        if code != "0" or headers.get("status") not in ("success", "succeed"):
            raise JamendoError(_API_ERRORS.get(code, "unavailable"))
        results = data.get("results")
        if not isinstance(results, list):
            raise JamendoError("unavailable")
        return results

    def _detail(self, track_id, proxy_url, **params):
        number = _number(track_id)
        rows = self._request(proxy_url, id=number, limit=1, **params)
        for row in rows:
            if isinstance(row, dict) and str(row.get("id")) == number:
                return row
        raise JamendoError("not_found")

    def _remember_cover(self, track_id, proxy_url, url):
        key = (self._client_id, proxy_url, track_id)
        with _cover_lock:
            _cover_refs[key] = (time.monotonic() + 300, url)
            _cover_refs.move_to_end(key)
            if len(_cover_refs) > 200:
                _cover_refs.popitem(last=False)

    def _cover_ref(self, track_id, proxy_url):
        key = (self._client_id, proxy_url, track_id)
        with _cover_lock:
            entry = _cover_refs.get(key)
            if entry and time.monotonic() < entry[0]:
                _cover_refs.move_to_end(key)
                return entry[1]
        return ""

    def search(self, kind: str, query: str, proxy_url: str, limit: int) -> SearchResult:
        if kind != "song":
            raise JamendoError("unsupported")
        rows = self._request(proxy_url, search=query, limit=limit, include="licenses", imagesize=300, audioformat="mp32")
        tracks: list[Track] = []
        seen = set()
        for row in rows:
            if not isinstance(row, dict):
                continue
            track_id = f"jamendo-{row.get('id')}"
            match = JAMENDO_TRACK_ID.fullmatch(track_id)
            title, artist = _text(row.get("name")), _text(row.get("artist_name"))
            if not match or not title or not artist or track_id in seen:
                continue
            seconds = row.get("duration")
            duration = ""
            if type(seconds) is int and seconds >= 0:
                minutes, remainder = divmod(seconds, 60)
                duration = f"{minutes}:{remainder:02d}"
            cover_url = _cover_url(row)
            if cover_url:
                self._remember_cover(track_id, proxy_url, cover_url)
            license_url = _license_url(row.get("license_ccurl"))
            reason = _availability(row, license_url)
            tracks.append({
                "id": track_id,
                "source": self.key,
                "upstream": self.key,
                "sourceTrackId": match[1],
                "title": title,
                "channel": artist,
                "album": _text(row.get("album_name")),
                "duration": duration,
                "thumbnail": f"/api/cover?id={track_id}" if cover_url else "",
                "rank": len(tracks) + 1,
                "resultType": "song",
                "version": "unknown",
                "sourcePageUrl": f"https://www.jamendo.com/track/{match[1]}",
                "licenseUrl": license_url,
                "playable": not reason,
                "availabilityReason": reason,
            })
            seen.add(track_id)
            if len(tracks) >= limit:
                break
        return {"query": query, "results": tracks}

    def lyrics(self, track_id: str, proxy_url: str) -> Lyrics:
        row = self._detail(track_id, proxy_url, include="lyrics")
        lyrics = _text(row.get("lyrics"))[:200000]
        synced = bool(_TIME_TAG.search(lyrics))
        return {
            "found": bool(lyrics),
            "instrumental": False,
            "trackName": _text(row.get("name")),
            "artistName": _text(row.get("artist_name")),
            "syncedLyrics": lyrics if synced else "",
            "plainLyrics": "" if synced else lyrics,
        }

    def cover(self, track_id: str, proxy_url: str) -> tuple[str, bytes]:
        _number(track_id)
        self._require_client()
        url = self._cover_ref(track_id, proxy_url)
        if not url:
            row = self._detail(track_id, proxy_url, imagesize=300)
            url = _cover_url(row)
            if not url:
                raise JamendoError("not_found", "找不到这首 Jamendo 曲目的封面")
            self._remember_cover(track_id, proxy_url, url)
        try:
            with _session(proxy_url) as session, _open_media(session, url, {"Accept": "image/*"}, image=True) as response:
                mime = _content_type(response)
                if response.status_code != 200 or mime not in _IMAGE_TYPES:
                    raise JamendoError("unavailable", "Jamendo 封面暂时不可用")
                return mime, _read_bounded(response, 1024 * 1024)
        except requests.RequestException:
            raise JamendoError("unavailable", "Jamendo 封面暂时不可用") from None

    def _resolve(self, track_id, proxy_url):
        row = self._detail(track_id, proxy_url, include="licenses", audioformat="mp32")
        return _playable_stream(row, track_id)

    def _resolve_match(self, title, artist, album, proxy_url, duration_ms):
        from gd_provider import recording_name

        rows = self._request(proxy_url, search=f"{title} {artist}", limit=8, include="licenses", audioformat="mp32")
        target = tuple(map(recording_name, (title, artist, album)))
        matches = {}
        for row in rows[:8]:
            if not isinstance(row, dict):
                continue
            track_id = f"jamendo-{row.get('id')}"
            metadata = tuple(recording_name(_text(row.get(field))) for field in ("name", "artist_name", "album_name"))
            if metadata != target or not JAMENDO_TRACK_ID.fullmatch(track_id):
                continue
            if _availability(row, _license_url(row.get("license_ccurl"))):
                continue
            stream = _playable_stream(row, track_id)
            candidate_duration = stream.get("expectedDurationMs")
            if candidate_duration and (not duration_ms or abs(candidate_duration - duration_ms) <= 2000):
                matches[track_id] = stream
        if len(matches) != 1:
            raise JamendoError("not_found", "Jamendo 未找到唯一匹配的完整录音")
        return next(iter(matches.values()))

    def match_playback_url(self, title, artist, album, proxy_url, *, next_url=None, duration_ms=0):
        from audio_gateway import register

        if self.status() != "configured" or not all(map(_text, (title, artist, album))) or album == "未知专辑":
            return ""
        return register(lambda: self._resolve_match(title, artist, album, proxy_url, duration_ms),
                        lambda: _session(proxy_url), open_stream=self._open_audio, next_url=next_url)

    def _open_audio(self, session, url, headers):
        response = _open_media(session, url, headers, image=False)
        if response.status_code == 416 and "Range" in headers:
            return response
        if response.status_code in (200, 206) and _content_type(response) in _AUDIO_TYPES:
            return response
        response.close()
        raise JamendoError("unavailable", "Jamendo 音频暂时不可用")

    def playback_url(self, track_id: str, proxy_url: str, title: str, artist: str, *,
                     next_url=None, duration_ms=0) -> str:
        from audio_gateway import register

        _number(track_id)
        self._require_client()
        def resolve():
            stream = self._resolve(track_id, proxy_url)
            if duration_ms and abs(stream.get("expectedDurationMs", 0) - duration_ms) > 2000:
                raise JamendoError("not_found", "Jamendo 未找到同版本的完整录音")
            return stream

        return register(resolve, lambda: _session(proxy_url), open_stream=self._open_audio, next_url=next_url)
