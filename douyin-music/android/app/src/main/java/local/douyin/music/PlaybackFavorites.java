package local.douyin.music;

import java.util.ArrayList;
import java.util.Collections;
import java.util.Iterator;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** Android favorites and their confirmed recording IDs, owned by the playback worker. */
final class PlaybackFavorites {
    private static final int MAX_FAVORITES = 200;
    // Old lists may have connected multiple favorites into one recording with many aliases.
    private static final int MAX_RECORDING_IDS = MAX_FAVORITES * 9;

    private static final class Favorite {
        final PlaybackQueue.Track track;
        final Set<String> ids;

        Favorite(PlaybackQueue.Track track, Set<String> ids) {
            this.track = track;
            this.ids = ids;
        }

        JSONObject snapshot() {
            JSONObject song = track.displayCopy();
            if (ids.size() > 1) {
                JSONArray aliases = new JSONArray();
                for (String id : ids) {
                    if (!track.id.equals(id)) aliases.put(id);
                }
                try { song.put("alternateIds", aliases); }
                catch (JSONException impossible) { throw new AssertionError(impossible); }
            }
            return song;
        }
    }

    private final List<Favorite> favorites = new ArrayList<>();
    private boolean initialized;

    void restore(JSONArray songs, boolean initialized) {
        this.initialized = initialized;
        favorites.clear();
        if (songs == null) return;
        for (int i = 0; i < Math.min(songs.length(), MAX_FAVORITES); i++) {
            JSONObject song = songs.optJSONObject(i);
            PlaybackQueue.Track track = PlaybackQueue.parseTrack(song);
            if (track != null) mergeOlderFavorite(track, recordingIds(song));
        }
    }

    boolean initialize(JSONArray songs) {
        if (initialized || songs == null) return false;
        restore(songs, true);
        return true;
    }

    boolean isInitialized() { return initialized; }

    JSONArray snapshot() {
        JSONArray songs = new JSONArray();
        for (Favorite favorite : favorites) songs.put(favorite.snapshot());
        return songs;
    }

    boolean contains(JSONObject song) {
        Set<String> ids = recordingIds(song);
        for (Favorite favorite : favorites) {
            if (!Collections.disjoint(favorite.ids, ids)) return true;
        }
        return false;
    }

    Boolean toggle(JSONObject song) {
        if (!initialized) return null;
        Set<String> ids = recordingIds(song);
        if (ids.isEmpty()) return null;
        if (favorites.removeIf(favorite -> !Collections.disjoint(favorite.ids, ids))) return false;
        favorites.add(0, new Favorite(PlaybackQueue.parseTrack(song), ids));
        if (favorites.size() > MAX_FAVORITES) favorites.remove(favorites.size() - 1);
        return true;
    }

    private void mergeOlderFavorite(PlaybackQueue.Track track, Set<String> incomingIds) {
        // A legacy entry can connect multiple previously separate groups. The list is newest first.
        Favorite newest = null;
        for (Iterator<Favorite> entries = favorites.iterator(); entries.hasNext();) {
            Favorite candidate = entries.next();
            if (Collections.disjoint(candidate.ids, incomingIds)) continue;
            if (newest == null) {
                newest = candidate;
                addAliases(newest.ids, incomingIds);
            } else {
                addAliases(newest.ids, candidate.ids);
                entries.remove();
            }
        }
        if (newest == null) favorites.add(new Favorite(track, incomingIds));
    }

    private static Set<String> recordingIds(JSONObject song) {
        String id = song != null && song.opt("id") instanceof String ? song.optString("id") : null;
        if (!PlaybackQueue.isValidTrackId(id)) return Collections.emptySet();
        Set<String> ids = new LinkedHashSet<>();
        ids.add(id);
        JSONArray aliases = song.optJSONArray("alternateIds");
        for (int i = 0; aliases != null && i < Math.min(aliases.length(), MAX_RECORDING_IDS - 1); i++) {
            Object alias = aliases.opt(i);
            if (alias instanceof String && PlaybackQueue.isValidTrackId((String) alias)) ids.add((String) alias);
        }
        return ids;
    }

    private static void addAliases(Set<String> ids, Set<String> aliases) {
        for (String alias : aliases) {
            if (ids.size() >= MAX_RECORDING_IDS) return;
            ids.add(alias);
        }
    }
}
