"""Carry the active startup budget across local gateway registrations and reads."""
from contextvars import ContextVar
import time

import requests
from urllib3.util import Timeout

deadline = ContextVar("playback_deadline", default=None)


def within_budget(remaining_ms, callback, *args):
    if remaining_ms <= 0:
        raise requests.Timeout("Startup deadline reached")
    token = deadline.set(time.monotonic() + remaining_ms / 1000)
    try:
        return callback(*args)
    finally:
        deadline.reset(token)


class BudgetSession(requests.Session):
    def send(self, request, **kwargs):
        end = deadline.get()
        if end is not None:
            remaining = end - time.monotonic()
            if remaining <= 0:
                raise requests.Timeout("Startup deadline reached")
            configured = kwargs.get("timeout")
            if isinstance(configured, Timeout):
                connect, read = configured.connect_timeout, None
            else:
                connect, read = configured if isinstance(configured, tuple) else (configured, configured)
            kwargs["timeout"] = Timeout(total=remaining, connect=connect, read=read)
        return super().send(request, **kwargs)
