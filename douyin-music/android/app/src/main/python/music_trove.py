"""Match MusicTrove's public web player to a selected recording."""

import io
import json
import re
from functools import partial
from html.parser import HTMLParser

from tinytag import TinyTag, TinyTagException

import audio_gateway
from gd_provider import GDError, _mime, _read_bounded, _session, recording_name

_ORIGIN = "https://www.musictrove.cn"
_PAGE_PATH = re.compile(r"/[1-9]\d{0,7}\.htm")
_TRACK_LINK = re.compile(r"《(.+?)》\s*-\s*(.+?)\s+\[[^\]]+\]")
_MP3_URL = re.compile(r"https://www\.musictrove\.cn/srm/[a-f0-9]{32}\.mp3")
_PLAYER_AUDIO = re.compile(r"\bnew\s+APlayer\s*\(\s*\{.*?\baudio\s*:\s*\{([^{}]{1,4096})\}", re.S)
_PLAYER_FIELD = re.compile(r'\b(name|artist|url)\s*:\s*("(?:[^"\\]|\\.)*")')
_CONTENT_RANGE = re.compile(r"bytes (\d+)-(\d+)/(\d+)")
_TAG_BYTES = 128 * 1024
_MAX_FILE_SIZE = 12 * 1024 * 1024
_MAX_HTML = 384 * 1024
_MIME_TYPES = {"audio/mpeg", "audio/mp3"}


def _track_name(value):
    normal = recording_name(value or "")
    # The search page places separate highlights around Chinese search terms.
    return re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", normal)


def _artists(value):
    return tuple(dict.fromkeys(filter(None, map(_track_name, re.split(r"\s*[/;；]\s*", value or "")))))


def _album_name(value):
    album = _track_name(value)
    return "" if album in {"未知专辑", "unknown album"} else album


class _SearchLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.path = ""
        self.label = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.path = dict(attrs).get("href") or ""
            self.label.clear()

    def handle_data(self, data):
        if self.path:
            self.label.append(data)

    def handle_endtag(self, tag):
        if tag != "a":
            return
        if _PAGE_PATH.fullmatch(self.path):
            match = _TRACK_LINK.fullmatch("".join(self.label).strip())
            if match:
                self.links.append((self.path, *match.groups()))
        self.path = ""


def _html(session, path, params=None):
    with session.get(_ORIGIN + path, params=params, timeout=(4, 5), stream=True,
                     allow_redirects=False) as response:
        if response.status_code != 200 or _mime(response) != "text/html":
            raise GDError("unavailable")
        return _read_bounded(response, _MAX_HTML).decode("utf-8", errors="replace")


def _player_fields(page):
    match = _PLAYER_AUDIO.search(page)
    if not match:
        return {}
    try:
        return {field: json.loads(value) for field, value in _PLAYER_FIELD.findall(match[1])}
    except ValueError:
        return {}


def _media_size(response):
    if response.status_code == 200:
        size = response.headers.get("Content-Length", "")
        return int(size) if re.fullmatch(r"\d{1,8}", size) else 0
    if response.status_code != 206:
        return 0
    match = _CONTENT_RANGE.fullmatch(response.headers.get("Content-Range", ""))
    if not match or any(len(value) > 8 for value in match.groups()):
        return 0
    start, end, total = map(int, match.groups())
    return total if start <= end < total else 0


def _get_audio(session, url, headers):
    if not _MP3_URL.fullmatch(url):
        raise GDError("unavailable")
    return session.get(url, headers=headers, timeout=(4, 5), stream=True, allow_redirects=False)


def _read_tags(session, url):
    headers = {"Range": f"bytes=0-{_TAG_BYTES - 1}", "Accept-Encoding": "identity"}
    with _get_audio(session, url, headers) as response:
        size = _media_size(response)
        if _mime(response) not in _MIME_TYPES or not 0 < size <= _MAX_FILE_SIZE:
            return None
        if response.status_code == 206 and not response.headers["Content-Range"].startswith("bytes 0-"):
            return None
        prefix = response.raw.read(min(size, _TAG_BYTES))
    if not prefix:
        return None
    # TinyTag needs the full length for constant-bitrate MP3s. Only read the opening frames over HTTP.
    try:
        data = io.BytesIO(prefix)
        data.seek(size - 1)
        if size > len(prefix):
            data.write(b"\0")
        data.seek(0)
        tags = TinyTag.get("track.mp3", file_obj=data)
    except TinyTagException:
        return None
    return size, tags


def _open_audio(session, url, headers, *, size):
    response = _get_audio(session, url, headers)
    if response.status_code == 416 and "Range" in headers:
        return response
    if _media_size(response) == size and _mime(response) in _MIME_TYPES:
        return response
    response.close()
    raise GDError("unavailable")


def _resolve(entry, duration_ms, proxy_url):
    title, artists, album = _track_name(entry.title), _artists(entry.artist), _album_name(entry.album)
    if not title or not artists or (not album and not duration_ms):
        raise GDError("no_audio")
    albums = {album}
    if (title, artists, album) == ("黑夜问白天", ("林俊杰",), "黑夜问白天"):
        # The original single and album versions use the previously verified 4:52 recording.
        albums.add("伟大的渺小")
        duration_ms = duration_ms or 292000

    with _session(proxy_url) as session:
        links = _SearchLinks()
        links.feed(_html(session, "/search", {"keyWord": f"{entry.title} {entry.artist}"}))
        paths = list(dict.fromkeys(path for path, name, artist in links.links
                                   if _track_name(name) == title and _artists(artist) == artists))
        if not 1 <= len(paths) <= 3:
            raise GDError("no_audio")

        matches = {}
        for path in paths:
            fields = _player_fields(_html(session, path))
            url = fields.get("url", "")
            if _track_name(fields.get("name")) != title or _artists(fields.get("artist")) != artists:
                continue
            if not _MP3_URL.fullmatch(url):
                continue
            media = _read_tags(session, url)
            if not media:
                continue
            size, tags = media
            if _track_name(tags.title) != title or _artists(tags.artist) != artists:
                continue
            if album and _album_name(tags.album) not in albums:
                continue
            measured_ms = round((tags.duration or 0) * 1000)
            if duration_ms:
                if abs(measured_ms - duration_ms) > 2000:
                    continue
            elif measured_ms < 60000:
                continue
            matches[url] = {
                "url": url,
                "headers": {},
                "open_stream": partial(_open_audio, size=size),
                "expectedDurationMs": duration_ms or measured_ms,
                "attribution": {"id": "trove-" + path[1:-4], "source": "trove",
                                "channel": entry.artist, "sourcePageUrl": _ORIGIN + path},
            }

    if len(matches) != 1:
        raise GDError("no_audio")
    return next(iter(matches.values()))


def register_playback(entry, proxy_url, duration_ms, next_url):
    return audio_gateway.register(lambda: _resolve(entry, duration_ms, proxy_url), lambda: _session(proxy_url),
                                  next_url=next_url)
