package local.douyin.music;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Deque;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.concurrent.FutureTask;

/** A private sequential queue and the normal queue parked for this listening session. */
final class HeartPlayback {
    private static final int BATCH_SIZE = 14;
    private static final int RECENT_LIMIT = BATCH_SIZE * 5;
    final PlaybackQueue normalQueue;
    final PlaybackQueue queue = new PlaybackQueue();
    final boolean resumeNormal;
    final String legacy;
    String batchBaseline;
    String error = "";
    FutureTask<Void> request;
    long retryAfter;
    int failures;
    int unplayable;
    boolean awaitingTrack = true;
    private final Deque<PlaybackQueue.Track> recent = new ArrayDeque<>();
    private final Set<String> latestBatch = new HashSet<>();
    private PlaybackQueue.Track latestBatchStart;

    HeartPlayback(PlaybackQueue normalQueue, boolean resumeNormal, String baseline, JSONArray legacy) {
        this.normalQueue = normalQueue;
        this.resumeNormal = resumeNormal;
        this.batchBaseline = baseline;
        String saved = legacy == null ? "[]" : legacy.toString();
        this.legacy = saved.length() <= 8192 ? saved : "[]";
    }

    boolean nearingBatchEnd() {
        return queue.hasCurrent() && queue.remaining() <= 1;
    }

    PlaybackQueue.Track upcomingBatchStart() {
        return queue.isUpcoming(latestBatchStart) ? latestBatchStart : null;
    }

    boolean append(JSONArray rows, String baseline) {
        if (rows == null) return false;
        Set<String> ids = new HashSet<>();
        for (PlaybackQueue.Track song : recent) rememberIds(song, ids);
        List<PlaybackQueue.Track> batch = new ArrayList<>();
        for (int i = 0; i < rows.length() && batch.size() < BATCH_SIZE; i++) {
            PlaybackQueue.Track song = PlaybackQueue.parseTrack(rows.optJSONObject(i));
            if (song == null || rememberIds(song, ids)) continue;
            batch.add(song);
        }
        if (batch.isEmpty()) return false;
        queue.appendHeartBatch(batch);
        latestBatchStart = batch.get(0);
        latestBatch.clear();
        for (PlaybackQueue.Track song : batch) {
            recent.addLast(song);
            latestBatch.add(song.id);
        }
        while (recent.size() > RECENT_LIMIT) recent.removeFirst();
        batchBaseline = baseline;
        return true;
    }

    String exclusions() {
        JSONArray result = new JSONArray();
        for (PlaybackQueue.Track song : recent) {
            try {
                result.put(new JSONObject().put("id", song.id).put("title", song.title)
                        .put("channel", song.artist).put("alternateIds", new JSONArray(song.alternateIds))
                        .put("inLatestBatch", latestBatch.contains(song.id)));
            } catch (JSONException impossible) { throw new AssertionError(impossible); }
        }
        return result.toString();
    }

    private static boolean rememberIds(PlaybackQueue.Track song, Set<String> ids) {
        boolean seen = !ids.add(song.id);
        try {
            JSONArray aliases = new JSONArray(song.alternateIds);
            for (int i = 0; i < aliases.length(); i++) seen |= !ids.add(aliases.optString(i));
        } catch (JSONException impossible) { throw new AssertionError(impossible); }
        return seen;
    }
}
