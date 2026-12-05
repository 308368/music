import json
import sys
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/src/main/python"))
import music_trove as trove
from gd_provider import GDError, _Recording


class MusicTroveTests(unittest.TestCase):
    entry = _Recording("曲名", "歌手", "", "", False, "同名专辑")
    origin = "https://www.musictrove.cn"
    stream = origin + "/srm/" + "a" * 32 + ".mp3"

    def test_parses_highlighted_links_and_verifies_tags(self):
        search = '''
          <a href="/123.htm">《 <em>曲</em> <em>名</em> 》 - 歌手 [无损FLAC/MP3]</a>
          <a href="/124.htm">《曲名 (Live)》 - 歌手 [无损FLAC/MP3]</a>
          <a href="/125.htm">《曲名》 - 别的歌手 [无损FLAC/MP3]</a>
          <a href="https://example.com/126.htm">《曲名》 - 歌手 [无损FLAC/MP3]</a>
        '''
        page = 'new APlayer({ audio: {name:"曲名",artist:"歌手",url:' + json.dumps(self.stream) + '} });'
        tags = SimpleNamespace(title="曲名", artist="歌手;歌手", album="同名专辑", duration=243.18)
        with patch.object(trove, "_session", return_value=nullcontext(Mock())), \
                patch.object(trove, "_html", side_effect=[search, page]) as html, \
                patch.object(trove, "_read_tags", return_value=(123456, tags)):
            resolved = trove._resolve(self.entry, 243000, "proxy")
        self.assertEqual(resolved["url"], self.stream)
        self.assertEqual(resolved["expectedDurationMs"], 243000)
        self.assertEqual(resolved["attribution"]["sourcePageUrl"], self.origin + "/123.htm")
        self.assertEqual([call.args[1] for call in html.call_args_list], ["/search", "/123.htm"])

    def test_rejects_wrong_album_time_and_preview_path(self):
        search = '<a href="/123.htm">《曲名》 - 歌手 [MP3]</a>'
        candidates = [
            (self.stream, "原声现场", 243.0),
            (self.stream, "同名专辑", 60.0),
            (self.stream.replace(".mp3", "_s.mp3"), "同名专辑", 243.0),
        ]
        for url, album, duration in candidates:
            with self.subTest(url=url, album=album, duration=duration):
                page = 'new APlayer({audio:{name:"曲名",artist:"歌手",url:' + json.dumps(url) + '}});'
                tags = SimpleNamespace(title="曲名", artist="歌手", album=album, duration=duration)
                with patch.object(trove, "_session", return_value=nullcontext(Mock())), \
                        patch.object(trove, "_html", side_effect=[search, page]), \
                        patch.object(trove, "_read_tags", return_value=(123456, tags)) as probe:
                    with self.assertRaises(GDError):
                        trove._resolve(self.entry, 243000, "proxy")
                    if "_s.mp3" in url:
                        probe.assert_not_called()

    def test_preserves_ranges_and_refuses_a_changed_file(self):
        headers = {"Range": "bytes=200000-"}
        session = Mock()
        segment = Mock(status_code=206, headers={
            "Content-Type": "audio/mpeg", "Content-Range": "bytes 200000-2337908/2337909",
        })
        session.get.return_value = segment
        self.assertIs(trove._open_audio(session, self.stream, headers, size=2337909), segment)
        session.get.assert_called_once_with(self.stream, headers=headers, timeout=(4, 5), stream=True,
                                            allow_redirects=False)
        with self.assertRaises(GDError):
            trove._open_audio(session, self.stream, headers, size=3000000)
        segment.close.assert_called_once()
