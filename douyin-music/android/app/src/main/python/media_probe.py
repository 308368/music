"""Verify that a search candidate can start an audio stream without downloading the track."""

import requests
from urllib3.exceptions import HTTPError

import gd_provider
import jamendo_provider


_PREFIX_BYTES = 512
_HEADERS = {"Range": f"bytes=0-{_PREFIX_BYTES - 1}", "Accept-Encoding": "identity"}


class ProbeDeferred(RuntimeError):
    """The source could not be checked conclusively; retry later."""


def _audio_prefix(data):
    if len(data) < 12:
        return False
    if data.startswith(b"ID3"):
        return data[3] in (2, 3, 4) and all(byte < 128 for byte in data[6:10])
    if data[0] == 0xff and data[1] & 0xe0 == 0xe0:
        if data[1] & 0xf6 == 0xf0:  # ADTS AAC, layer zero
            return (data[2] >> 2) & 15 < 13
        return ((data[1] >> 3) & 3 != 1 and (data[1] >> 1) & 3 != 0
                and data[2] >> 4 != 15 and (data[2] >> 2) & 3 != 3)
    return (data.startswith((b"fLaC", b"OggS")) or data[4:8] == b"ftyp"
            or data.startswith(b"RIFF") and data[8:12] == b"WAVE")


def _readable(response):
    if _temporary_status(response.status_code):
        raise ProbeDeferred("音频服务器暂时无法响应")
    if response.status_code not in (200, 206):
        return False
    mime = response.headers.get("Content-Type", "").partition(";")[0].strip().lower()
    if mime not in ("", "application/octet-stream", "application/ogg") and not mime.startswith("audio/"):
        return False
    # A chunked CDN response can split a frame header over several small chunks.
    prefix = bytearray()
    for chunk in response.iter_content(chunk_size=_PREFIX_BYTES):
        prefix.extend(chunk[:12 - len(prefix)])
        if len(prefix) == 12:
            return _audio_prefix(prefix)
    return False


def _temporary_status(status):
    return status in (408, 425, 429) or 500 <= status < 600


def check_track(track_id, proxy_url, providers):
    import phone_music
    from audio_gateway import _open_stream

    if not isinstance(track_id, str):
        return False
    try:
        if phone_music.TRACK_ID.fullmatch(track_id):
            stream = phone_music._resolve(phone_music._track_number(track_id), proxy_url)
            with phone_music._session(proxy_url) as session, _open_stream(
                session, stream["url"], _HEADERS
            ) as response:
                return _readable(response)
        if gd_provider.GD_TRACK_ID.fullmatch(track_id):
            provider = providers["gd"]
            upstream, number = gd_provider._track_parts(track_id)
            if provider._record(track_id).restricted:
                return False
            stream = provider._resolve(upstream, number, proxy_url, probe=True)
            with gd_provider._session(proxy_url) as session, provider._open_audio(
                upstream, session, stream["url"], _HEADERS
            ) as response:
                return _readable(response)
        if jamendo_provider.JAMENDO_TRACK_ID.fullmatch(track_id):
            provider = providers["jamendo"]
            stream = provider._resolve(track_id, proxy_url)
            with jamendo_provider._session(proxy_url) as session, provider._open_audio(
                session, stream["url"], _HEADERS
            ) as response:
                return _readable(response)
    except ProbeDeferred:
        raise
    except (gd_provider.GDError, jamendo_provider.JamendoError) as error:
        if error.status in ("rate_limited", "upstream_unavailable", "unavailable"):
            raise ProbeDeferred(str(error)) from error
        return False
    except (requests.RequestException, HTTPError, OSError, RuntimeError) as error:
        # Neko wraps lookup errors. Preserve the underlying transport outcome.
        cause = error.__cause__ if isinstance(error, RuntimeError) else error
        if isinstance(cause, requests.HTTPError) and cause.response is not None:
            if not _temporary_status(cause.response.status_code):
                return False
        if isinstance(cause, (requests.RequestException, HTTPError, OSError)):
            raise ProbeDeferred(str(error)) from error
        return False
    except (ValueError, KeyError):
        return False
    return False


def check_trove(title, artist, album, duration_ms, proxy_url):
    import music_trove

    entry = gd_provider._Recording(title, artist, "", "", False, album)
    try:
        stream = music_trove._resolve(entry, duration_ms, proxy_url)
        with music_trove._session(proxy_url) as session, stream["open_stream"](
            session, stream["url"], dict(stream["headers"], **_HEADERS)
        ) as response:
            return _readable(response)
    except (requests.RequestException, HTTPError, OSError) as error:
        raise ProbeDeferred(str(error)) from error
    except gd_provider.GDError as error:
        if error.status == "unavailable":
            raise ProbeDeferred(str(error)) from error
        return False
