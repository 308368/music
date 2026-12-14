"""Merge catalogue results only when they identify the same recording."""

import re
from collections import defaultdict
from itertools import zip_longest

from gd_provider import recording_name


_VERSION_MARKER = re.compile(
    r"(?<![a-z])(live|remix|acoustic|instrumental|demo|dj)(?![a-z])|现场|伴奏|翻唱|不插电|重制",
    re.I,
)


def recording_editions(title, album):
    return {match.group().casefold() for match in _VERSION_MARKER.finditer(f"{title} {album}")}


def duration_seconds(value):
    match = re.fullmatch(r"(\d{1,4}):([0-5]\d)", value)
    return int(match[1]) * 60 + int(match[2]) if match else 0


def _same_recording(left, right):
    if (left.get("upstream") or left.get("source")) == (right.get("upstream") or right.get("source")):
        return False
    a, b = (recording_name(row.get("album", "")) for row in (left, right))
    a, b = ("" if name == "未知专辑" else name for name in (a, b))
    x, y = (duration_seconds(row.get("duration", "")) for row in (left, right))
    versions = {recording_name(row.get("version", "")) for row in (left, right)} - {"", "unknown"}
    if len(versions) > 1 or (a and b and a != b) or (x and y and abs(x - y) > 2):
        return False
    return bool((a and b) or (x and y))


def _key(row):
    return tuple(recording_name(row.get(field, "")) for field in ("title", "channel"))


def query_score(query, row):
    title, artist = _key(row)
    compact = lambda value: "".join(char for char in value if char.isalnum())
    query, title, artist = map(compact, (query, title, artist))
    if not query or not title:
        return 0
    if query in (title, title + artist, artist + title):
        return 2
    return int(query in title or query in title + artist)


def has_match(query, rows):
    query = recording_name(query)
    return any(query_score(query, row) for row in rows)


def merge_results(query, groups, limit):
    rows = list({row["id"]: row for batch in zip_longest(*groups) for row in batch if row}.values())
    buckets = defaultdict(list)
    for index, row in enumerate(rows):
        key = _key(row)
        if all(key):
            buckets[key].append(index)

    matches = {}
    for bucket in buckets.values():
        for index in bucket:
            matching = [other for other in bucket if _same_recording(rows[index], rows[other])]
            upstreams = [rows[other].get("upstream") or rows[other].get("source") for other in matching]
            if len(set(upstreams)) == len(upstreams):
                matches[index] = matching

    merged = []
    consumed = set()
    for index, row in enumerate(rows):
        if index in consumed:
            continue
        group = [index, *matches.get(index, [])]
        # Every member has to agree on the same group. Missing fields cannot bridge versions.
        if not all({other, *matches.get(other, [])} == set(group) for other in group):
            group = [index]
        consumed.update(group)
        variants = [rows[other] for other in sorted(group)]
        primary = next((item for item in variants if item.get("source") == "neko"), variants[0])
        alternates = [item["id"] for item in variants if item is not primary and item.get("playable", True)]
        merged.append(dict(primary, alternateIds=alternates) if alternates else primary)

    folded = recording_name(query)
    merged.sort(key=lambda row: -query_score(folded, row))
    return [dict(row, rank=rank) for rank, row in enumerate(merged[:limit], 1)]
