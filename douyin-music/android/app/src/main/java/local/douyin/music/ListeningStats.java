package local.douyin.music;

import android.content.Context;
import android.content.SharedPreferences;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Collections;
import java.util.Iterator;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import java.util.function.Consumer;

/** Records audible playback on the playback worker. The saved snapshot is also read by the catalogue. */
final class ListeningStats {
    private static final String STORE = "native_listening";
    private static final String KEY = "songs";
    private static final int MAX_TRACKS = 160;
    private static final int MAX_RECORDING_IDS = 9;
    private static final long MIN_PLAY_MS = 15_000;
    private static final long QUICK_SKIP_MS = 8_000;
    private static final long SAVE_INTERVAL_MS = 10_000;
    private static final long POSITION_TOLERANCE_MS = 750;

    private final List<Entry> tracks = new ArrayList<>();
    private final Consumer<String> save;
    private Visit visit;
    private long unsavedMs;
    private boolean dirty;

    ListeningStats(Context context) {
        this(context.getSharedPreferences(STORE, Context.MODE_PRIVATE));
    }

    private ListeningStats(SharedPreferences preferences) {
        this(preferences.getString(KEY, "[]"), value -> preferences.edit().putString(KEY, value).apply());
    }

    ListeningStats(String saved, Consumer<String> save) {
        this.save = save;
        JSONArray rows = readSnapshot(saved);
        for (int i = 0; i < rows.length() && tracks.size() < MAX_TRACKS; i++) {
            JSONObject row = rows.optJSONObject(i);
            PlaybackQueue.Track track = PlaybackQueue.parseTrack(row);
            if (track == null) continue;
            Entry entry = new Entry(track);
            entry.playCount = Math.max(0, row.optLong("playCount"));
            entry.completedCount = Math.max(0, row.optLong("completedCount"));
            entry.skips = Math.max(0, row.optLong("skips"));
            entry.listenedMs = Math.max(0, row.optLong("listenedMs"));
            entry.lastPlayed = Math.max(0, row.optLong("lastPlayed"));
            tracks.add(entry);
        }
    }

    static String evidence(Context context) {
        SharedPreferences preferences = context.getSharedPreferences(STORE, Context.MODE_PRIVATE);
        return readSnapshot(preferences.getString(KEY, "[]")).toString();
    }

    void select(PlaybackQueue.Track track, boolean userSkipped) {
        boolean different = visit != null && track != null
                && Collections.disjoint(visit.ids, ids(track));
        if (userSkipped && different && visit.maySkip && visit.listenedMs > 0
                && visit.listenedMs < Math.min(QUICK_SKIP_MS, visit.minimumPlayMs())) {
            recordVisit().skips++;
            dirty = true;
        }
        flush();
        visit = track == null ? null : new Visit(track);
    }

    void sample(long time, long position, long duration, boolean audible) {
        if (visit == null) return;
        if (!audible) {
            visit.lastSampleTime = -1;
            return;
        }
        if (duration > 0) visit.durationMs = duration;
        if (visit.lastSampleTime < 0 && visit.listenedMs == 0 && position > MIN_PLAY_MS) {
            // Restoration near the end, or a seek before a first play, says little about preference.
            visit.maySkip = false;
        }
        long elapsed = time - visit.lastSampleTime;
        long advanced = position - visit.lastPosition;
        if (visit.lastSampleTime >= 0 && advanced == 0) return;
        boolean continuous = visit.lastSampleTime >= 0 && elapsed > 0 && advanced > 0
                && advanced <= elapsed + POSITION_TOLERANCE_MS;
        visit.lastSampleTime = time;
        visit.lastPosition = position;
        if (!continuous) return;

        long listened = Math.min(elapsed, advanced);
        visit.listenedMs += listened;
        if (!visit.counted && visit.listenedMs < visit.minimumPlayMs()) return;

        Entry entry = recordVisit();
        entry.lastPlayed = System.currentTimeMillis();
        dirty = true;
        if (!visit.counted) {
            visit.counted = true;
            entry.playCount++;
            entry.listenedMs += visit.listenedMs;
            flush();
        } else {
            entry.listenedMs += listened;
            unsavedMs += listened;
            if (unsavedMs >= SAVE_INTERVAL_MS) flush();
        }
    }

    void discontinuity() {
        if (visit != null) visit.lastSampleTime = -1;
    }

    void failure() {
        if (visit != null) visit.maySkip = false;
    }

    void complete() {
        if (visit == null) return;
        // A seek to the end can also trigger completion. Count only a substantially heard recording.
        if (visit.counted && (visit.durationMs <= 0 || visit.listenedMs * 10 >= visit.durationMs * 7)) {
            visit.entry.completedCount++;
            dirty = true;
        }
        select(visit.track, false);
    }

    void flush() {
        if (!dirty) return;
        JSONArray rows = new JSONArray();
        for (Entry entry : tracks) rows.put(entry.snapshot());
        save.accept(rows.toString());
        unsavedMs = 0;
        dirty = false;
    }

    private Entry recordVisit() {
        if (visit.entry != null) return visit.entry;
        Entry known = null;
        for (Iterator<Entry> entries = tracks.iterator(); entries.hasNext();) {
            Entry entry = entries.next();
            if (Collections.disjoint(visit.ids, entry.ids)) continue;
            if (known == null) known = entry;
            else known.merge(entry);
            entries.remove();
        }
        if (known == null) known = new Entry(visit.track);
        known.updateTrack(visit);
        known.lastPlayed = System.currentTimeMillis();
        tracks.add(0, known);
        if (tracks.size() > MAX_TRACKS) tracks.remove(tracks.size() - 1);
        visit.entry = known;
        return known;
    }

    private static Set<String> ids(PlaybackQueue.Track track) {
        Set<String> values = new LinkedHashSet<>();
        values.add(track.id);
        JSONArray aliases = readSnapshot(track.alternateIds);
        for (int i = 0; i < aliases.length(); i++) values.add(aliases.optString(i));
        return values;
    }

    private static JSONArray readSnapshot(String data) {
        try { return new JSONArray(data); }
        catch (JSONException invalid) { return new JSONArray(); }
    }

    private static final class Visit {
        final PlaybackQueue.Track track;
        final Set<String> ids;
        Entry entry;
        long listenedMs, lastSampleTime = -1, lastPosition, durationMs;
        boolean counted;
        boolean maySkip = true;

        Visit(PlaybackQueue.Track track) {
            this.track = track;
            ids = ids(track);
            durationMs = track.durationMs;
        }

        long minimumPlayMs() {
            return durationMs > 0 ? Math.min(MIN_PLAY_MS, Math.max(1_000, durationMs / 3)) : MIN_PLAY_MS;
        }
    }

    private static final class Entry {
        PlaybackQueue.Track track;
        final Set<String> ids;
        long playCount, completedCount, skips, listenedMs, lastPlayed;

        Entry(PlaybackQueue.Track track) {
            this.track = track;
            ids = ids(track);
        }

        void merge(Entry entry) {
            ids.addAll(entry.ids);
            playCount += entry.playCount;
            completedCount += entry.completedCount;
            skips += entry.skips;
            listenedMs += entry.listenedMs;
        }

        void updateTrack(Visit visit) {
            track = visit.track;
            Set<String> knownIds = new LinkedHashSet<>(ids);
            ids.clear();
            ids.addAll(visit.ids);
            for (String id : knownIds) {
                if (ids.size() >= MAX_RECORDING_IDS) break;
                ids.add(id);
            }
        }

        JSONObject snapshot() {
            JSONObject result = track.displayCopy();
            result.remove("snippet");
            JSONArray aliases = new JSONArray();
            for (String id : ids) {
                if (!track.id.equals(id)) aliases.put(id);
            }
            try {
                return result.put("alternateIds", aliases)
                        .put("playCount", playCount).put("completedCount", completedCount)
                        .put("skips", skips).put("listenedMs", listenedMs).put("lastPlayed", lastPlayed);
            } catch (JSONException impossible) { throw new AssertionError(impossible); }
        }
    }
}
