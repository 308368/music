"""Read account-bound recommendations from the official QQ Music gateway."""

import re

import requests


GATEWAY = "https://a.y.qq.com"
SKILL_VERSION = "0.0.3"
MODES = {"radio", "daily-mix"}
MID = re.compile(r"[A-Za-z0-9]{1,64}")
INVALID_KEY = 11534343


def recommendations(session, mode, key):
    if mode not in MODES:
        return "unavailable", []
    if not key:
        return "not_configured", []
    try:
        response = session.post(
            f"{GATEWAY}/discover/{mode}",
            json={"params": {}, "comm": {"skill_version": SKILL_VERSION}},
            headers={"Authorization": f"Bearer {key}"},
            timeout=(5, 10),
            allow_redirects=False,
        )
        if response.status_code in (401, 403):
            return "unauthorized", []
        if response.status_code != 200:
            return "unavailable", []
        payload = response.json()
    except (requests.RequestException, ValueError):
        return "unavailable", []
    if not isinstance(payload, dict):
        return "unavailable", []
    if payload.get("ret") == INVALID_KEY or payload.get("sub_ret") == INVALID_KEY:
        return "unauthorized", []
    if payload.get("ret") or payload.get("sub_ret") or not isinstance(payload.get("songlist"), list):
        return "unavailable", []

    results = []
    seen = set()
    for song in payload["songlist"]:
        if not isinstance(song, dict):
            continue
        mid, title, artist = song.get("songMid"), song.get("songName"), song.get("singerName")
        if not isinstance(mid, str) or not MID.fullmatch(mid) or mid in seen:
            continue
        if not isinstance(title, str) or not title.strip():
            continue
        results.append({
            "qqId": mid,
            "title": title.strip(),
            "channel": artist.strip() if isinstance(artist, str) else "",
            "detailUrl": f"https://i2.y.qq.com/a/song/{mid}",
        })
        seen.add(mid)
    return "ok", results
