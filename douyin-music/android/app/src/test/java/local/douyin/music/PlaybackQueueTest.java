package local.douyin.music;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import java.util.Random;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;
import org.junit.Test;

public class PlaybackQueueTest {
    @Test public void sequenceStopsAtEndAndPreviousRestartsAfterFourSeconds() throws Exception {
        PlaybackQueue queue = new PlaybackQueue();
        assertTrue(queue.seedQueue(songs(1, 2, 3)));
        assertNull(queue.current());
        assertSameTrack(queue, -1, null);
        assertEquals(PlaybackQueue.Action.NONE, queue.next(false));

        assertTrue(queue.playIndex(1));
        queue.setPositionMs(4_001);
        assertEquals(PlaybackQueue.Action.RESTART, queue.previous(4_001));
        assertSameTrack(queue, 1, "neko-2");
        assertEquals(0L, queue.positionMs());
        assertEquals(PlaybackQueue.Action.LOAD, queue.previous(4_000));
        assertSameTrack(queue, 0, "neko-1");
        assertEquals(PlaybackQueue.Action.NONE, queue.previous(0));
        assertTrue(queue.playIndex(2));
        queue.setPositionMs(60_000);
        assertEquals(PlaybackQueue.Action.NONE, queue.next(false));
        assertEquals(60_000L, queue.positionMs());
        assertEquals(PlaybackQueue.Action.NONE, queue.next(true));
        assertSameTrack(queue, 2, "neko-3");
        assertEquals(0L, queue.positionMs());
    }

    @Test public void repeatAllWrapsAndRepeatOneOnlyRestartsOnCompletion() throws Exception {
        PlaybackQueue queue = new PlaybackQueue();
        assertTrue(queue.playQueue(songs(1, 2, 3), 2));
        assertEquals("repeat-all", queue.cycleMode());
        assertEquals(PlaybackQueue.Action.LOAD, queue.next(true));
        assertSameTrack(queue, 0, "neko-1");
        assertEquals(PlaybackQueue.Action.LOAD, queue.previous(0));
        assertSameTrack(queue, 2, "neko-3");
        assertEquals("repeat-one", queue.cycleMode());
        assertEquals(PlaybackQueue.Action.RESTART, queue.next(true));
        assertSameTrack(queue, 2, "neko-3");
        assertEquals(PlaybackQueue.Action.NONE, queue.next(false));
        assertTrue(queue.playIndex(0));
        assertEquals(PlaybackQueue.Action.LOAD, queue.next(false));
        assertSameTrack(queue, 1, "neko-2");
    }

    @Test public void shuffleHistoryFollowsReorderAndSurvivesRestore() throws Exception {
        PlaybackQueue queue = new PlaybackQueue(new Random(0));
        queue.playQueue(songs(1, 2, 3), 1);
        queue.cycleMode();
        queue.cycleMode();
        assertEquals("shuffle", queue.cycleMode());
        assertEquals(PlaybackQueue.Action.LOAD, queue.next(false));
        assertSameTrack(queue, 2, "neko-3");
        assertTrue(queue.moveQueueItem(1, 0));
        assertSameTrack(queue, 2, "neko-3");

        PlaybackQueue restored = new PlaybackQueue();
        assertTrue(restored.restore(new JSONObject(queue.snapshot().toString())));
        assertEquals(PlaybackQueue.Action.LOAD, restored.previous(0));
        assertSameTrack(restored, 0, "neko-2");
        assertEquals(PlaybackQueue.Action.NONE, restored.previous(0));
    }

    @Test public void editsKeepCurrentAndProgressUntilCurrentIsRemoved() throws Exception {
        PlaybackQueue queue = new PlaybackQueue();
        queue.playQueue(songs(1, 2, 3), 1);
        queue.setPositionMs(6_001);
        assertEquals(PlaybackQueue.Action.UPDATE, queue.appendNext(song(1)));
        assertSameTrack(queue, 0, "neko-2");
        assertTrue(queue.moveQueueItem(0, 1));
        assertSameTrack(queue, 1, "neko-2");
        assertEquals(PlaybackQueue.Action.UPDATE, queue.removeQueueItem(0));
        assertSameTrack(queue, 0, "neko-2");
        assertEquals(6_001L, queue.positionMs());
        assertEquals(PlaybackQueue.Action.LOAD, queue.removeQueueItem(0));
        assertSameTrack(queue, 0, "neko-3");
        assertEquals(0L, queue.positionMs());
        assertEquals(PlaybackQueue.Action.CLEAR, queue.removeQueueItem(0));
        assertNull(queue.current());
        assertTrue(queue.snapshot().getBoolean("queueCleared"));
        assertFalse(queue.seedQueue(songs(1, 2)));
        assertEquals(PlaybackQueue.Action.LOAD, queue.appendNext(song(1)));
        assertSameTrack(queue, 0, "neko-1");
        assertFalse(queue.snapshot().getBoolean("queueCleared"));
    }

    @Test public void playingOneSongInsertsAfterCurrentAndKeepsTheRestOfTheQueue() throws Exception {
        PlaybackQueue queue = new PlaybackQueue();
        assertTrue(queue.playQueue(songs(1, 2, 3), 1));
        assertEquals(PlaybackQueue.Action.LOAD, queue.playSong(song(4)));
        assertSameTrack(queue, 2, "neko-4");
        assertTrackOrder(queue, 1, 2, 4, 3);
        assertEquals(PlaybackQueue.Action.LOAD, queue.playSong(song(1)));
        assertSameTrack(queue, 0, "neko-1");
        assertTrackOrder(queue, 1, 2, 4, 3);

        queue.setPositionMs(2_500);
        assertEquals(PlaybackQueue.Action.PLAY, queue.playSong(song(1)));
        assertEquals(2_500L, queue.positionMs());
        assertTrackOrder(queue, 1, 2, 4, 3);
        assertTrue(queue.playQueue(songs(8, 9), 0));
        assertTrackOrder(queue, 8, 9);
    }

    @Test public void playingOneSongWorksWithEmptyOrUnselectedQueues() throws Exception {
        PlaybackQueue emptyQueue = new PlaybackQueue();
        assertEquals(PlaybackQueue.Action.LOAD, emptyQueue.playSong(song(4)));
        assertSameTrack(emptyQueue, 0, "neko-4");
        assertTrackOrder(emptyQueue, 4);

        PlaybackQueue seededQueue = new PlaybackQueue();
        assertTrue(seededQueue.seedQueue(songs(1, 2, 3)));
        assertFalse(seededQueue.seedQueue(songs(5, 6)));
        assertEquals(PlaybackQueue.Action.LOAD, seededQueue.playSong(song(4)));
        assertSameTrack(seededQueue, 0, "neko-4");
        assertTrackOrder(seededQueue, 4, 1, 2, 3);
    }

    @Test public void fullQueuePreservesPlaybackAndCanStillJumpToConfirmedRecording() throws Exception {
        PlaybackQueue queue = new PlaybackQueue();
        JSONArray full = new JSONArray();
        full.put(song(1).put("alternateIds", new JSONArray().put("neko-251")));
        full.put(song(2).put("alternateIds", new JSONArray().put("neko-252")));
        for (int i = 3; i <= 250; i++) full.put(song(i));
        assertTrue(queue.playQueue(full, 3));
        queue.setPositionMs(5_000);
        String before = queue.snapshot().toString();
        assertEquals(PlaybackQueue.Action.FULL, queue.playSong(song(255)));
        assertEquals(before, queue.snapshot().toString());

        assertEquals(PlaybackQueue.Action.LOAD, queue.playSong(song(251)));
        assertSameTrack(queue, 0, "neko-1");
        assertEquals(PlaybackQueue.Action.LOAD, queue.playSong(song(254)
                .put("alternateIds", new JSONArray().put("neko-252"))));
        assertSameTrack(queue, 1, "neko-2");
        assertEquals(PlaybackQueue.Action.LOAD, queue.playSong(song(3)
                .put("alternateIds", new JSONArray().put("neko-251"))));
        assertSameTrack(queue, 2, "neko-3");
        assertEquals(250, queue.snapshot().getJSONArray("queue").length());
    }

    @Test public void insertingASongKeepsShuffleHistoryForShiftedTracks() throws Exception {
        PlaybackQueue queue = new PlaybackQueue();
        assertTrue(queue.playQueue(songs(1, 2, 3), 2));
        queue.cycleMode();
        queue.cycleMode();
        queue.cycleMode();
        assertTrue(queue.playIndex(0));
        assertEquals(PlaybackQueue.Action.LOAD, queue.playSong(song(4)));
        assertSameTrack(queue, 1, "neko-4");
        assertEquals(PlaybackQueue.Action.LOAD, queue.previous(0));
        assertSameTrack(queue, 0, "neko-1");
        assertEquals(PlaybackQueue.Action.LOAD, queue.previous(0));
        assertSameTrack(queue, 3, "neko-3");
    }

    @Test public void appendNextDistinguishesFullAndCurrentAndMovesKnownRecordings() throws Exception {
        PlaybackQueue queue = new PlaybackQueue();
        JSONArray full = new JSONArray();
        full.put(song(1).put("alternateIds", new JSONArray().put("neko-251")));
        full.put(song(2).put("alternateIds", new JSONArray().put("neko-252")));
        for (int i = 3; i <= 250; i++) full.put(song(i));
        assertTrue(queue.playQueue(full, 1));
        queue.setPositionMs(6_100);
        String before = queue.snapshot().toString();

        assertEquals(PlaybackQueue.Action.FULL, queue.appendNext(song(255)));
        assertEquals(PlaybackQueue.Action.CURRENT, queue.appendNext(song(252)));
        assertEquals(PlaybackQueue.Action.NONE, queue.appendNext(new JSONObject()));
        assertEquals(before, queue.snapshot().toString());

        assertEquals(PlaybackQueue.Action.UPDATE, queue.appendNext(song(251)));
        assertSameTrack(queue, 0, "neko-2");
        assertEquals(6_100L, queue.positionMs());
        JSONArray updated = queue.snapshot().getJSONArray("queue");
        assertEquals(250, updated.length());
        assertEquals("neko-1", updated.getJSONObject(1).getString("id"));
        assertEquals("neko-251", updated.getJSONObject(1).getJSONArray("alternateIds").getString(0));

        assertEquals(PlaybackQueue.Action.UPDATE, queue.appendNext(song(3)
                .put("alternateIds", new JSONArray().put("neko-252"))));
        assertEquals("neko-3", queue.snapshot().getJSONArray("queue").getJSONObject(1).getString("id"));
        assertSameTrack(queue, 0, "neko-2");
        assertEquals(6_100L, queue.positionMs());
    }

    @Test public void migrationRemapsSelectionAndPreservesPreferenceAndDisplay() throws Exception {
        JSONObject display = new JSONObject()
                .put("id", "jamendo-123").put("title", "曲名").put("_title", "展示曲名")
                .put("channel", "歌手").put("album", "专辑").put("duration", "3:21")
                .put("thumbnail", "/api/cover?id=jamendo-123").put("source", "jamendo")
                .put("sourcePageUrl", "https://www.jamendo.com/track/123")
                .put("licenseUrl", "https://creativecommons.org/licenses/by/4.0/")
                .put("alternateIds", new JSONArray().put("neko-9").put("invalid!").put("neko-9"))
                .put("preferredSourceId", "trove").put("preferredSourceVerifiedAt", 1_785_000_000_000L)
                .put("playable", false).put("streamUrl", "https://example.test/private");
        JSONObject saved = new JSONObject().put("queue", new JSONArray().put("bad item").put(display))
                .put("index", 1).put("mode", "repeat-one").put("position", 1.001);
        PlaybackQueue queue = new PlaybackQueue();
        assertFalse(queue.isInitialized());
        assertFalse(queue.initialize(new JSONObject()));
        assertTrue(queue.initialize(saved));
        assertTrue(queue.isInitialized());
        assertSameTrack(queue, 0, "jamendo-123");
        assertEquals("展示曲名", queue.current().title);
        assertEquals("歌手", queue.current().artist);
        assertEquals("专辑", queue.current().album);
        assertEquals("/api/cover?id=jamendo-123", queue.current().thumbnail);
        assertEquals(201_000L, queue.current().durationMs);
        assertEquals("trove", queue.current().preferredSourceId);
        assertEquals(1_785_000_000_000L, queue.current().preferredSourceVerifiedAt);
        assertEquals("[\"neko-9\"]", queue.current().alternateIds);
        assertEquals(1_001L, queue.positionMs());

        JSONObject snapshot = queue.snapshot();
        JSONObject echoed = snapshot.getJSONArray("queue").getJSONObject(0);
        assertEquals("https://creativecommons.org/licenses/by/4.0/", echoed.getString("licenseUrl"));
        assertEquals("https://www.jamendo.com/track/123", echoed.getString("sourcePageUrl"));
        assertEquals("/api/cover?id=jamendo-123", echoed.getString("thumbnail"));
        assertFalse(echoed.getBoolean("playable"));
        assertFalse(echoed.has("streamUrl"));
        assertEquals("repeat-one", snapshot.getString("mode"));
        echoed.put("title", "modified copy");
        echoed.getJSONArray("alternateIds").put("neko-10");
        assertEquals("曲名", queue.snapshot().getJSONArray("queue").getJSONObject(0).getString("title"));
        assertEquals("[\"neko-9\"]", queue.current().alternateIds);
        assertFalse(queue.initialize(new JSONObject().put("queue", songs(1)).put("index", 0)));
        assertSameTrack(queue, 0, "jamendo-123");
    }

    @Test public void malformedFieldsStayBoundedAndClearedQueueWinsMigration() throws Exception {
        PlaybackQueue queue = new PlaybackQueue();
        JSONObject unsafe = song(1).put("thumbnail", "javascript:alert(1)")
                .put("sourcePageUrl", "https://u:p@example.test/")
                .put("preferredSourceId", "neko-99").put("preferredSourceVerifiedAt", 1000)
                .put("title", "海".repeat(500));
        assertTrue(queue.playQueue(new JSONArray().put(unsafe), 0));
        assertEquals(256, queue.current().title.length());
        assertEquals("", queue.current().preferredSourceId);
        assertEquals("", queue.current().thumbnail);
        JSONObject sanitized = queue.snapshot().getJSONArray("queue").getJSONObject(0);
        assertFalse(sanitized.has("thumbnail"));
        assertFalse(sanitized.has("sourcePageUrl"));

        JSONArray longList = new JSONArray();
        for (int i = 1; i <= 300; i++) longList.put(song(i));
        assertTrue(queue.playQueue(longList, 299));
        assertSameTrack(queue, 249, "neko-300");
        assertEquals(250, queue.snapshot().getJSONArray("queue").length());
        assertEquals(PlaybackQueue.Action.FULL, queue.appendNext(song(301)));
        assertTrue(queue.clearQueue());
        assertFalse(queue.clearQueue());

        PlaybackQueue restored = new PlaybackQueue();
        assertTrue(restored.restore(new JSONObject(queue.snapshot().toString())));
        assertFalse(restored.initialize(new JSONObject().put("queue", songs(1)).put("index", 0)));
        assertFalse(restored.seedQueue(songs(1)));
        assertNull(restored.current());
    }

    private static JSONObject song(int number) throws JSONException {
        return new JSONObject().put("id", "neko-" + number).put("title", "Track " + number);
    }

    private static JSONArray songs(int... numbers) throws JSONException {
        JSONArray result = new JSONArray();
        for (int number : numbers) result.put(song(number));
        return result;
    }

    private static void assertSameTrack(PlaybackQueue queue, int index, String id) {
        assertEquals(index, queue.index());
        assertEquals(id, queue.hasCurrent() ? queue.current().id : null);
    }

    private static void assertTrackOrder(PlaybackQueue queue, int... numbers) throws JSONException {
        JSONArray tracks = queue.snapshot().getJSONArray("queue");
        assertEquals(numbers.length, tracks.length());
        for (int i = 0; i < numbers.length; i++) {
            assertEquals("neko-" + numbers[i], tracks.getJSONObject(i).getString("id"));
        }
    }
}
