package local.douyin.music;

import org.junit.Test;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNull;

public class PlaybackArtworkTest {
    @Test public void nekoCoverUsesTheTrackIdEvenForOlderQueueEntries() {
        assertEquals("https://music.nekocore.cn/api/music/cover/45",
                PlaybackArtwork.coverRoute("neko-45", ""));
        assertEquals("https://music.nekocore.cn/api/music/cover/45",
                PlaybackArtwork.coverRoute("neko-45", "https://example.com/another-cover.png"));
        assertNull(PlaybackArtwork.coverRoute("neko-abcdef", ""));
    }

    @Test public void providerArtworkRequiresTheSelectedTracksCoverPath() {
        String gdCover = "/api/cover?id=gd-netease-45";
        String jamendoCover = "/api/cover?id=jamendo-23";
        assertEquals(gdCover, PlaybackArtwork.coverRoute("gd-netease-45", gdCover));
        assertEquals(jamendoCover, PlaybackArtwork.coverRoute("jamendo-23", jamendoCover));
        assertNull(PlaybackArtwork.coverRoute("gd-netease-45", jamendoCover));
        assertNull(PlaybackArtwork.coverRoute("gd-netease-45", ""));
        assertNull(PlaybackArtwork.coverRoute("jamendo-23", "https://example.com/cover.png"));
        assertNull(PlaybackArtwork.coverRoute("abcdefghijk", ""));
    }
}
