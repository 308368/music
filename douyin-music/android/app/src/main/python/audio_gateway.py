"""Loopback-only adapter from Android MediaPlayer Range reads to the selected proxy."""

import json
import re
import secrets
import threading
import time
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import requests
from playback_budget import deadline, within_budget


class _Track:
    def __init__(self, resolve, session, open_stream, next_url=None):
        self.deadline = deadline.get()
        self.resolve = resolve
        self.session = session
        self.open_stream = open_stream
        self.next_url = next_url
        self.lock = threading.Lock()
        self.stream = None
        self.error = None
        self.error_status = ""
        self.expiry = 0

    def source(self):
        with self.lock:
            if self.error and time.monotonic() < self.expiry:
                raise RuntimeError(self.error)
            if not self.stream or time.monotonic() >= self.expiry:
                try:
                    self.stream = self.resolve()
                except RuntimeError as error:
                    self.error = str(error)
                    self.error_status = getattr(error, "status", "")
                    self.expiry = time.monotonic() + 60
                    raise
                self.error = None
                self.error_status = ""
                self.expiry = time.monotonic() + 600
            return self.stream


class _Server(ThreadingHTTPServer):
    # Mobile decoders may overlap an old HTTP read with the next one while seeking.
    def __init__(self):
        self.slots = threading.BoundedSemaphore(8)
        super().__init__(("127.0.0.1", 0), _Handler)

    def process_request(self, request, address):
        if self.slots.acquire(blocking=False):
            try:
                super().process_request(request, address)
            except Exception:
                self.slots.release()
                raise
        else:
            self.shutdown_request(request)

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()


class _Handler(BaseHTTPRequestHandler):
    timeout = 15

    def log_message(self, fmt, *args):
        pass  # Request paths contain per-playback tokens.

    def do_GET(self):
        self.forward(True)

    def do_HEAD(self):
        self.forward(False)

    def forward(self, send_body):
        with _lock:
            track = _tracks.get(self.path)
        if track is None:
            self.send_error(404)
            return
        byte_range = self.headers.get("Range")
        if byte_range and not re.fullmatch(r"bytes=(?:\d+-\d*|-\d+)", byte_range):
            self.send_error(416)
            return
        started = False
        token = deadline.set(track.deadline)
        try:
            stream = track.source()
            headers = dict(stream["headers"], **{"Accept-Encoding": "identity"})
            if byte_range:
                headers["Range"] = byte_range
                if_range = self.headers.get("If-Range", "")
                if re.fullmatch(r"[ -~]{1,256}", if_range):
                    headers["If-Range"] = if_range
            open_stream = stream.get("open_stream", track.open_stream)
            with track.session() as session, open_stream(session, stream["url"], headers) as response:
                self.send_response(response.status_code)
                for name in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
                    if response.status_code == 416 and name in ("Content-Type", "Content-Length"):
                        continue
                    if name in response.headers:
                        self.send_header(name, response.headers[name])
                if response.status_code == 416:
                    self.send_header("Content-Length", "0")
                self.send_header("Connection", "close")
                self.end_headers()
                started = True
                if send_body and response.status_code != 416:
                    for chunk in response.iter_content(32768):
                        self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass  # Seek, pause and track changes close active reads.
        except (requests.RequestException, RuntimeError, OSError):
            if not started:
                self.send_error(502)
        finally:
            deadline.reset(token)


_lock = threading.Lock()
_tracks = OrderedDict()
_server = None


def resolve_status(path):
    with _lock:
        track = _tracks.get(path)
        return track.error_status if track else ""


def playback_metadata(path):
    # The MediaPlayer can only prepare after the gateway has resolved this track.
    # Inspect the cached response without starting a new lookup.
    with _lock:
        track = _tracks.get(path)
        if track is not None:
            track.deadline = None  # Subsequent Range requests use normal buffering timeouts.
        stream = track.stream if track and track.stream is not None else {}
        metadata = {key: stream[key] for key in ("attribution", "expectedDurationMs") if key in stream}
    return json.dumps(metadata, ensure_ascii=False)


def next_playback_url(path):
    with _lock:
        track = _tracks.get(path)
    if not track or not track.next_url:
        return ""
    # Registration is local. Resolution happens only when the new decoder reads its URL.
    return track.next_url()


def timed_next_playback_url(remaining_ms, path):
    return within_budget(remaining_ms, next_playback_url, path)


def _open_stream(session, url, headers):
    return session.get(url, headers=headers, stream=True, timeout=(7, 15))


def register(resolve, session, *, open_stream=_open_stream, next_url=None):
    global _server
    path = "/track/" + secrets.token_urlsafe(24)
    with _lock:
        if _server is None:
            _server = _Server()
            threading.Thread(target=_server.serve_forever, name="audio-range", daemon=True).start()
        _tracks[path] = _Track(resolve, session, open_stream, next_url)
        if len(_tracks) > 8:
            _tracks.popitem(last=False)
        return f"http://127.0.0.1:{_server.server_port}{path}"
