package local.douyin.music;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;
import org.junit.Test;

public class PlaybackFavoritesTest {
    @Test public void migrationIsOneTimeEvenIfTheListIsEmpty() throws Exception {
        PlaybackFavorites favorites = new PlaybackFavorites();
        JSONObject song = song("neko-1");
        assertFalse(favorites.isInitialized());
        assertNull(favorites.toggle(song));
        assertFalse(favorites.initialize(null));
        assertTrue(favorites.initialize(new JSONArray()));
        assertTrue(favorites.isInitialized());
        assertEquals(Boolean.TRUE, favorites.toggle(song));
        assertFalse(favorites.initialize(new JSONArray().put(song("neko-2"))));
        assertTrue(favorites.contains(song));
        assertFalse(favorites.contains(song("neko-2")));

        PlaybackFavorites restored = new PlaybackFavorites();
        restored.restore(new JSONArray(favorites.snapshot().toString()), true);
        assertEquals(Boolean.FALSE, restored.toggle(song));
        assertFalse(restored.initialize(new JSONArray().put(song)));
        assertEquals(0, restored.snapshot().length());
    }

    @Test public void migrationKeepsNewestDisplayAndAllConfirmedAliases() throws Exception {
        JSONObject newest = song("neko-1", "jamendo-2")
                .put("album", "专辑").put("thumbnail", "https://music.nekocore.cn/api/music/cover/1")
                .put("preferredSourceId", "jamendo-2").put("preferredSourceVerifiedAt", 123L);
        JSONObject anotherVersion = song("neko-9").put("version", "live");
        JSONObject older = song("gd-netease-3", "gd-joox-different", "neko-4").put("album", "旧资料");
        JSONObject link = song("neko-5", "jamendo-2", "gd-joox-different");
        PlaybackFavorites favorites = new PlaybackFavorites();
        assertTrue(favorites.initialize(new JSONArray().put(newest).put(anotherVersion).put(older).put(link)));
        JSONArray stored = favorites.snapshot();
        assertEquals(2, stored.length());
        JSONObject selected = stored.getJSONObject(0);
        assertEquals("neko-1", selected.getString("id"));
        assertEquals("专辑", selected.getString("album"));
        assertEquals("jamendo-2", selected.getString("preferredSourceId"));
        assertEquals(123L, selected.getLong("preferredSourceVerifiedAt"));
        assertEquals("https://music.nekocore.cn/api/music/cover/1", selected.getString("thumbnail"));
        assertEquals(5, selected.getJSONArray("alternateIds").length());
        assertTrue(favorites.contains(song("gd-netease-3")));
        assertTrue(favorites.contains(song("neko-4")));
        assertEquals(Boolean.FALSE, favorites.toggle(link));
        assertFalse(favorites.contains(newest));
        assertTrue(favorites.contains(anotherVersion));
    }

    @Test public void keepsMoreLibraryAliasesThanQueuePlaybackAlternates() throws Exception {
        JSONArray input = new JSONArray();
        String[] aliases = new String[12];
        for (int i = 0; i < aliases.length; i++) aliases[i] = "neko-" + (i + 2);
        input.put(song("neko-1", aliases));

        PlaybackFavorites favorites = new PlaybackFavorites();
        assertTrue(favorites.initialize(input));
        assertEquals(12, favorites.snapshot().getJSONObject(0).getJSONArray("alternateIds").length());
        assertEquals(Boolean.FALSE, favorites.toggle(song("neko-13")));
        assertEquals(0, favorites.snapshot().length());
    }

    @Test public void favoriteAdditionsKeepTheSameCapAndValidateIdentity() throws Exception {
        PlaybackFavorites favorites = new PlaybackFavorites();
        assertTrue(favorites.initialize(new JSONArray()));
        assertNull(favorites.toggle(song("invalid")));
        for (int i = 1; i <= 201; i++) assertEquals(Boolean.TRUE, favorites.toggle(song("neko-" + i)));
        assertEquals(200, favorites.snapshot().length());
        assertEquals("neko-201", favorites.snapshot().getJSONObject(0).getString("id"));
        assertFalse(favorites.contains(song("neko-1")));
    }

    private static JSONObject song(String id, String... aliases) throws JSONException {
        JSONObject song = new JSONObject().put("id", id).put("title", "同名歌曲").put("channel", "歌手");
        if (aliases.length != 0) song.put("alternateIds", new JSONArray(aliases));
        return song;
    }
}
