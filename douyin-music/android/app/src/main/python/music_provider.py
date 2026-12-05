"""Shared Android catalogue and playback interface."""

from typing import Literal, NotRequired, Protocol, TypedDict


class Track(TypedDict):
    id: str
    source: str
    upstream: str
    sourceTrackId: str
    title: str
    channel: str
    album: str
    duration: str
    thumbnail: str
    rank: int
    resultType: Literal["song"]
    version: str
    snippet: NotRequired[str]
    playable: NotRequired[bool]
    availabilityReason: NotRequired[str]
    licenseUrl: NotRequired[str]
    sourcePageUrl: NotRequired[str]


class ArtistResult(TypedDict):
    name: str
    resultType: Literal["artist"]


class SearchResult(TypedDict):
    query: str
    results: list[Track | ArtistResult]
    partial: NotRequired[bool]


class Lyrics(TypedDict):
    found: bool
    instrumental: bool
    trackName: str
    artistName: str
    syncedLyrics: str
    plainLyrics: str


class MusicProvider(Protocol):
    key: str

    def search(self, kind: str, query: str, proxy_url: str, limit: int) -> SearchResult: ...

    def lyrics(self, track_id: str, proxy_url: str) -> Lyrics: ...

    def playback_url(self, track_id: str, proxy_url: str, title: str, artist: str) -> str: ...
