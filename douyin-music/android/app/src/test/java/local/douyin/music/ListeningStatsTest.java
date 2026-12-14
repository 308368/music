package local.douyin.music;

import org.json.JSONArray;
import org.json.JSONObject;
import org.junit.Test;

import java.util.concurrent.atomic.AtomicReference;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertTrue;

public class ListeningStatsTest {
    private final AtomicReference<String> saved = new AtomicReference<>("[]");
    private final ListeningStats stats = new ListeningStats("[]", saved::set);
    private final long songDuration = 60_000;

    @Test public void countsAudibleTimeAcrossPauseOnceAndRecordsACompletedRepeat() throws Exception {
        stats.select(track("neko-123"), false);
        stats.sample(1_000, 0, songDuration, true);
        stats.sample(11_000, 10_000, songDuration, true);
        stats.discontinuity();
        stats.sample(40_000, 10_000, songDuration, false);
        assertEquals("[]", saved.get());

        stats.sample(41_000, 10_000, songDuration, true);
        stats.sample(47_000, 16_000, songDuration, true);
        assertEquals(1, last().getInt("playCount"));
        assertEquals(16_000, last().getLong("listenedMs"));

        stats.sample(91_000, 60_000, songDuration, true);
        stats.complete();
        assertEquals(1, last().getInt("completedCount"));

        stats.sample(92_000, 0, songDuration, true);
        stats.sample(152_000, 60_000, songDuration, true);
        stats.complete();
        assertEquals(2, last().getInt("playCount"));
        assertEquals(2, last().getInt("completedCount"));
        assertEquals(120_000, last().getLong("listenedMs"));
    }

    @Test public void aSeekToTheEndDoesNotCountAsListeningOrCompletion() throws Exception {
        stats.select(track("neko-123"), false);
        stats.sample(0, 0, songDuration, true);
        stats.sample(16_000, 16_000, songDuration, true);
        stats.sample(17_000, 59_000, songDuration, true);
        stats.sample(18_000, 60_000, songDuration, true);
        stats.complete();

        assertEquals(1, last().getInt("playCount"));
        assertEquals(17_000, last().getLong("listenedMs"));
        assertEquals(0, last().getInt("completedCount"));
    }

    @Test public void onlyAnAudiblyHeardQuickUserChangeCountsAsASkip() throws Exception {
        stats.select(track("neko-123"), false);
        stats.sample(0, 0, songDuration, true);
        stats.sample(3_000, 3_000, songDuration, true);
        stats.select(track("neko-456"), true);
        assertEquals(1, last().getInt("skips"));
        assertEquals(0, last().getInt("playCount"));

        stats.sample(4_000, 0, songDuration, true);
        stats.sample(6_000, 2_000, songDuration, true);
        stats.failure();
        stats.select(track("neko-789"), true);
        stats.sample(7_000, 50_000, songDuration, true);
        stats.sample(8_000, 51_000, songDuration, true);
        stats.select(track("neko-987"), true);

        assertEquals(1, new JSONArray(saved.get()).length());
        assertEquals("neko-123", last().getString("id"));
    }

    @Test public void restoresCountsAndCombinesConfirmedSourceAliases() throws Exception {
        stats.select(track("neko-123"), false);
        stats.sample(0, 0, songDuration, true);
        stats.sample(16_000, 16_000, songDuration, true);

        ListeningStats reopened = new ListeningStats(saved.get(), saved::set);
        PlaybackQueue.Track alias = PlaybackQueue.parseTrack(
                new JSONObject().put("id", "gd-netease-456").put("title", "Listen")
                        .put("alternateIds", new JSONArray().put("neko-123")));
        reopened.select(alias, false);
        reopened.sample(0, 0, songDuration, true);
        reopened.sample(16_000, 16_000, songDuration, true);

        assertEquals(1, new JSONArray(saved.get()).length());
        assertEquals("gd-netease-456", last().getString("id"));
        assertEquals("neko-123", last().getJSONArray("alternateIds").getString(0));
        assertEquals(2, last().getInt("playCount"));
        assertEquals(32_000, last().getLong("listenedMs"));
        assertTrue(last().getLong("lastPlayed") > 0);
    }

    @Test public void combinesPreviouslySeparateHistoryWhenThePlayerConfirmsAnAlias() throws Exception {
        stats.select(track("neko-123"), false);
        stats.sample(0, 0, songDuration, true);
        stats.sample(16_000, 16_000, songDuration, true);
        stats.select(track("gd-netease-456"), false);
        stats.sample(17_000, 0, songDuration, true);
        stats.sample(33_000, 16_000, songDuration, true);
        assertEquals(2, new JSONArray(saved.get()).length());

        stats.select(PlaybackQueue.parseTrack(new JSONObject().put("id", "neko-123")
                .put("title", "Listen").put("alternateIds", new JSONArray().put("gd-netease-456"))), false);
        stats.sample(34_000, 0, songDuration, true);
        stats.sample(42_000, 0, songDuration, true);
        stats.sample(50_000, 16_000, songDuration, true);
        assertEquals(1, new JSONArray(saved.get()).length());
        assertEquals(3, last().getInt("playCount"));
        assertEquals(48_000, last().getLong("listenedMs"));
    }

    private JSONObject last() throws Exception {
        return new JSONArray(saved.get()).getJSONObject(0);
    }

    private static PlaybackQueue.Track track(String id) throws Exception {
        return PlaybackQueue.parseTrack(new JSONObject().put("id", id).put("title", "Listen"));
    }
}
