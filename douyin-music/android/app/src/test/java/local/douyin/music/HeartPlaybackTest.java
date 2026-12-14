package local.douyin.music;

import org.json.JSONArray;
import org.json.JSONObject;
import org.junit.Test;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertSame;
import static org.junit.Assert.assertTrue;

public class HeartPlaybackTest {
    private static JSONObject song(int id) throws Exception {
        return new JSONObject().put("id", "neko-" + id).put("title", "Song " + id)
                .put("channel", "Artist").put("duration", "4:00");
    }

    @Test public void privateQueueDoesNotChangeParkedQueueOrExposeFutureTracks() throws Exception {
        PlaybackQueue normal = new PlaybackQueue();
        normal.playQueue(new JSONArray().put(song(1)).put(song(2)), 1);
        normal.cycleMode();
        normal.cycleMode();
        normal.cycleMode();
        normal.setPositionMs(42_500);

        HeartPlayback playback = new HeartPlayback(normal, true, "[]", null);
        assertTrue(playback.append(new JSONArray().put(song(3)).put(song(4)), "[]"));
        assertEquals(1, playback.queue.currentOnlySnapshot().getJSONArray("queue").length());
        assertEquals("neko-3", playback.queue.currentOnlySnapshot().getJSONArray("queue").getJSONObject(0).getString("id"));
        assertEquals(PlaybackQueue.Action.LOAD, playback.queue.next(true));
        assertEquals("neko-4", playback.queue.current().id);
        assertSame(normal, playback.normalQueue);
        assertTrue(playback.resumeNormal);
        assertEquals("neko-2", playback.normalQueue.current().id);
        assertEquals(42_500L, playback.normalQueue.positionMs());
        assertEquals("shuffle", playback.normalQueue.snapshot().getString("mode"));
    }

    @Test public void refillKeepsCurrentTrackAndFiltersConfirmedDuplicateRecordings() throws Exception {
        HeartPlayback playback = new HeartPlayback(new PlaybackQueue(), false, "first", null);
        assertTrue(playback.append(new JSONArray().put(song(1)).put(song(2)), "first snapshot"));
        playback.queue.next(true);
        JSONObject alternate = song(3).put("alternateIds", new JSONArray().put("neko-1"));
        assertTrue(playback.append(new JSONArray().put(alternate).put(song(2)).put(song(4)), "second snapshot"));
        assertEquals("neko-2", playback.queue.current().id);
        assertEquals(1, playback.queue.remaining());
        assertEquals("second snapshot", playback.batchBaseline);
        JSONArray exclusions = new JSONArray(playback.exclusions());
        assertEquals(3, exclusions.length());
        assertFalse(exclusions.getJSONObject(0).getBoolean("inLatestBatch"));
        assertTrue(exclusions.getJSONObject(2).getBoolean("inLatestBatch"));
        playback.queue.next(true);
        assertEquals("neko-4", playback.queue.current().id);
    }

    @Test public void prefetchStartsWhenTheThirteenthTrackBegins() throws Exception {
        HeartPlayback playback = new HeartPlayback(new PlaybackQueue(), false, "[]", null);
        assertFalse(playback.nearingBatchEnd());
        JSONArray firstBatch = new JSONArray();
        JSONArray nextBatch = new JSONArray();
        for (int id = 1; id <= 14; id++) {
            firstBatch.put(song(id));
            nextBatch.put(song(id + 14));
        }
        assertTrue(playback.append(firstBatch, "first snapshot"));
        for (int id = 1; id < 13; id++) {
            assertFalse(playback.nearingBatchEnd());
            assertEquals(PlaybackQueue.Action.LOAD, playback.queue.next(true));
        }
        assertEquals("neko-13", playback.queue.current().id);
        assertTrue(playback.nearingBatchEnd());
        assertTrue(playback.append(nextBatch, "second snapshot"));
        assertFalse(playback.nearingBatchEnd());
        assertEquals(PlaybackQueue.Action.LOAD, playback.queue.next(true));
        assertEquals("neko-14", playback.queue.current().id);
        assertEquals(PlaybackQueue.Action.LOAD, playback.queue.next(true));
        assertEquals("neko-15", playback.queue.current().id);
    }

    @Test public void onlyTheFirstNewTrackIsEligibleForAudioPrebufferingUntilSelected() throws Exception {
        HeartPlayback playback = new HeartPlayback(new PlaybackQueue(), false, "[]", null);
        assertNull(playback.upcomingBatchStart());
        assertTrue(playback.append(new JSONArray().put(song(13)).put(song(14)), "first"));
        assertNull(playback.upcomingBatchStart());

        assertTrue(playback.append(new JSONArray().put(song(14)).put(song(15)).put(song(16)), "second"));
        PlaybackQueue.Track target = playback.upcomingBatchStart();
        assertEquals("neko-15", target.id);
        assertEquals(PlaybackQueue.Action.LOAD, playback.queue.next(true));
        assertEquals("neko-14", playback.queue.current().id);
        assertSame(target, playback.upcomingBatchStart());
        assertEquals(PlaybackQueue.Action.LOAD, playback.queue.next(true));
        assertSame(target, playback.queue.current());
        assertNull(playback.upcomingBatchStart());
        assertEquals(PlaybackQueue.Action.LOAD, playback.queue.next(true));
        assertNull(playback.upcomingBatchStart());
    }

    @Test public void continuingOverManyBatchesKeepsTheQueueBounded() throws Exception {
        HeartPlayback playback = new HeartPlayback(new PlaybackQueue(), false, "[]", null);
        for (int first = 1; first <= 280; first += 14) {
            JSONArray batch = new JSONArray();
            for (int id = first; id < first + 14; id++) batch.put(song(id));
            boolean wasEmpty = !playback.queue.hasCurrent();
            assertTrue(playback.append(batch, "[]"));
            for (int i = wasEmpty ? 1 : 0; i < 14; i++) {
                assertEquals(PlaybackQueue.Action.LOAD, playback.queue.next(true));
            }
        }
        assertEquals("neko-280", playback.queue.current().id);
        assertEquals(0, playback.queue.remaining());
        assertTrue(playback.queue.snapshot().getJSONArray("queue").length() <= 29);
        assertEquals(70, new JSONArray(playback.exclusions()).length());
    }
}
