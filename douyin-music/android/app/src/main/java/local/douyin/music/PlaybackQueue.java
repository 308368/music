package local.douyin.music;

import java.net.URI;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Random;
import java.util.Set;
import java.util.regex.Pattern;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** Queue and navigation state. All mutations belong to the playback worker. */
final class PlaybackQueue {
    enum Action { NONE, UPDATE, LOAD, PLAY, RESTART, CLEAR, FULL, CURRENT }

    private enum Mode {
        SEQUENCE("sequence"), REPEAT_ALL("repeat-all"), REPEAT_ONE("repeat-one"), SHUFFLE("shuffle");

        final String name;

        Mode(String name) { this.name = name; }
    }

    private static final Mode[] MODES = Mode.values();
    private static final Pattern TRACK_ID = Pattern.compile(
            "neko-[1-9][0-9]{0,14}|jamendo-[1-9][0-9]{0,14}"
            + "|gd-(?:netease-[1-9][0-9]{0,19}|bilibili-BV[A-Za-z0-9]{10}|joox-[A-Za-z0-9_-]{2,86})"
            + "|[A-Za-z0-9_-]{11}");
    private static final Pattern DURATION = Pattern.compile("[0-9]{1,4}:[0-5][0-9]");
    private static final int MAX_TRACKS = 250;
    private static final int MAX_HISTORY = 100;
    private static final long MAX_POSITION_MS = 86_400_000L;
    private static final long MAX_SAFE_INTEGER = 9_007_199_254_740_991L;

    static final class Track {
        private static final String[] TEXT_FIELDS = { "title", "_title", "channel", "album", "source", "upstream",
                "sourceTrackId", "duration", "resultType", "version", "availabilityReason", "query", "snippet" };
        private static final String[] LINK_FIELDS = { "thumbnail", "sourcePageUrl", "licenseUrl" };
        final String id, title, artist, album, thumbnail, alternateIds, preferredSourceId;
        final long durationMs, preferredSourceVerifiedAt;
        private final JSONObject display;
        private final Set<String> alternates;

        private Track(JSONObject song, String trackId) {
            id = trackId;
            display = new JSONObject();
            put(display, "id", id);
            for (String field : TEXT_FIELDS) {
                String value = string(song.opt(field));
                if (!value.isEmpty()) put(display, field, truncate(value, field.equals("snippet") ? 1024 : 256));
            }
            for (String field : LINK_FIELDS) {
                String link = safeLink(song.opt(field), field.equals("thumbnail"));
                if (!link.isEmpty()) put(display, field, link);
            }
            if (song.opt("playable") instanceof Boolean) put(display, "playable", song.opt("playable"));
            long rank = wholeNumber(song.opt("rank"), -1);
            if (rank >= 0 && rank <= Integer.MAX_VALUE) put(display, "rank", rank);

            title = display.optString("_title", display.optString("title"));
            artist = display.optString("channel");
            album = display.optString("album");
            thumbnail = display.optString("thumbnail");
            durationMs = durationMs(display.optString("duration"));
            alternates = new LinkedHashSet<>();
            JSONArray candidates = song.optJSONArray("alternateIds");
            if (candidates != null) {
                for (int i = 0; i < candidates.length() && i < 32 && alternates.size() < 8; i++) {
                    String candidate = string(candidates.opt(i));
                    if (!id.equals(candidate) && isValidTrackId(candidate)) alternates.add(candidate);
                }
            }
            alternateIds = new JSONArray(alternates).toString();
            String preferred = string(song.opt("preferredSourceId"));
            long verifiedAt = wholeNumber(song.opt("preferredSourceVerifiedAt"), 0);
            boolean known = id.equals(preferred) || alternates.contains(preferred)
                    || ("trove".equals(preferred) && !title.isEmpty() && !artist.isEmpty()
                        && (!album.isEmpty() || durationMs > 0));
            preferredSourceVerifiedAt = known && verifiedAt > 0 && verifiedAt <= MAX_SAFE_INTEGER ? verifiedAt : 0;
            preferredSourceId = preferredSourceVerifiedAt > 0 ? preferred : "";
            if (!preferredSourceId.isEmpty()) {
                put(display, "preferredSourceId", preferredSourceId);
                put(display, "preferredSourceVerifiedAt", preferredSourceVerifiedAt);
            }
        }

        JSONObject displayCopy() {
            JSONObject result = new JSONObject();
            display.keys().forEachRemaining(key -> put(result, key, display.opt(key)));
            if (!alternates.isEmpty()) put(result, "alternateIds", new JSONArray(alternates));
            return result;
        }
    }

    private static final class Selection {
        final List<Track> tracks = new ArrayList<>();
        final List<Integer> originalIndices = new ArrayList<>();

        void add(Track track, int originalIndex) {
            tracks.add(track);
            originalIndices.add(originalIndex);
        }
    }

    private final Random random;
    private final List<Integer> shuffleHistory = new ArrayList<>();
    private List<Track> tracks = new ArrayList<>();
    private int index = -1;
    private Mode mode = Mode.SEQUENCE;
    private long positionMs;
    private boolean initialized, queueCleared;

    PlaybackQueue() { this(new Random()); }

    PlaybackQueue(Random random) { this.random = random; }

    static boolean isValidTrackId(String id) {
        return id != null && id.length() <= 100 && TRACK_ID.matcher(id).matches();
    }

    boolean isInitialized() { return initialized; }

    boolean hasCurrent() { return validIndex(index); }

    int index() { return index; }

    Track current() { return hasCurrent() ? tracks.get(index) : null; }

    long positionMs() { return positionMs; }

    boolean hasNextTrack() {
        return remaining() > 0 || (tracks.size() > 1 && (mode == Mode.REPEAT_ALL || mode == Mode.SHUFFLE));
    }

    int remaining() { return tracks.size() - index - 1; }

    boolean isUpcoming(Track track) { return hasCurrent() && tracks.indexOf(track) > index; }

    void setPositionMs(long value) {
        positionMs = hasCurrent() ? Math.max(0, Math.min(value, MAX_POSITION_MS)) : 0;
    }

    boolean initialize(JSONObject legacy) {
        return !initialized && restore(legacy);
    }

    boolean restore(JSONObject state) {
        JSONArray savedTracks = state == null ? null : state.optJSONArray("queue");
        if (savedTracks == null) return false;
        int savedIndex = arrayIndex(state.opt("index"), savedTracks.length());
        Selection saved = readTracks(savedTracks, savedIndex);
        tracks = saved.tracks;
        index = saved.originalIndices.indexOf(savedIndex);
        mode = Mode.SEQUENCE;
        String modeName = string(state.opt("mode"));
        for (Mode candidate : MODES) {
            if (candidate.name.equals(modeName)) mode = candidate;
        }
        queueCleared = tracks.isEmpty() && Boolean.TRUE.equals(state.opt("queueCleared"));
        Object seconds = state.opt("position");
        setPositionMs(seconds instanceof Number ? Math.round(((Number) seconds).doubleValue() * 1000) : 0);
        initialized = true;
        shuffleHistory.clear();
        JSONArray savedHistory = state.optJSONArray("shuffleHistory");
        if (mode == Mode.SHUFFLE && hasCurrent() && savedHistory != null) {
            for (int i = Math.max(0, savedHistory.length() - MAX_HISTORY); i < savedHistory.length(); i++) {
                int old = arrayIndex(savedHistory.opt(i), savedTracks.length());
                int remapped = saved.originalIndices.indexOf(old);
                if (remapped >= 0) shuffleHistory.add(remapped);
            }
        }
        return true;
    }

    JSONObject snapshot() { return snapshot(false); }

    JSONObject currentOnlySnapshot() { return snapshot(true); }

    private JSONObject snapshot(boolean currentOnly) {
        JSONObject state = new JSONObject();
        JSONArray queue = new JSONArray();
        if (currentOnly) {
            if (hasCurrent()) queue.put(current().displayCopy());
        } else {
            for (Track track : tracks) queue.put(track.displayCopy());
        }
        put(state, "queue", queue);
        put(state, "index", currentOnly && hasCurrent() ? 0 : index);
        put(state, "mode", mode.name);
        put(state, "queueCleared", queueCleared);
        put(state, "position", positionMs / 1000.0);
        put(state, "initialized", currentOnly || initialized);
        if (!currentOnly) put(state, "shuffleHistory", new JSONArray(shuffleHistory));
        return state;
    }

    void appendHeartBatch(List<Track> batch) {
        if (batch.isEmpty()) return;
        int discard = Math.max(0, index - 14);
        if (discard > 0) {
            tracks.subList(0, discard).clear();
            index -= discard;
        }
        tracks.addAll(batch);
        initialized = true;
        if (!hasCurrent()) select(0, false);
    }

    boolean playQueue(JSONArray songs, int startIndex) {
        Selection loaded = readTracks(songs, startIndex);
        if (loaded.tracks.isEmpty()) return false;
        tracks = loaded.tracks;
        initialized = true;
        queueCleared = false;
        shuffleHistory.clear();
        return select(Math.max(0, loaded.originalIndices.indexOf(startIndex)), false);
    }

    boolean seedQueue(JSONArray songs) {
        if (queueCleared || !tracks.isEmpty()) return false;
        Selection loaded = readTracks(songs, -1);
        if (loaded.tracks.isEmpty()) return false;
        tracks = loaded.tracks;
        initialized = true;
        return true;
    }

    boolean playIndex(int next) { return select(next, true); }

    Action playSong(JSONObject song) {
        Track incoming = parseTrack(song);
        if (incoming == null) return Action.NONE;

        int next = findRecording(incoming);
        if (next == index && next >= 0) return Action.PLAY;
        if (next < 0) {
            if (tracks.size() >= MAX_TRACKS) return Action.FULL;
            next = index + 1;
            tracks.add(next, incoming);
            final int insertion = next;
            shuffleHistory.replaceAll(previous -> previous >= insertion ? previous + 1 : previous);
            initialized = true;
            queueCleared = false;
        }
        select(next, true);
        return Action.LOAD;
    }

    private int findRecording(Track incoming) {
        int exact = findTrack(incoming.id);
        if (exact >= 0) return exact;
        for (int i = 0; i < tracks.size(); i++) {
            Track queued = tracks.get(i);
            if (queued.alternates.contains(incoming.id) || incoming.alternates.contains(queued.id)) return i;
            for (String alternate : incoming.alternates) {
                if (queued.alternates.contains(alternate)) return i;
            }
        }
        return -1;
    }

    private int findTrack(String id) {
        for (int i = 0; i < tracks.size(); i++) {
            if (tracks.get(i).id.equals(id)) return i;
        }
        return -1;
    }

    private boolean select(int next, boolean remember) {
        if (!validIndex(next)) return false;
        if (mode == Mode.SHUFFLE && remember && hasCurrent() && index != next) {
            shuffleHistory.add(index);
            if (shuffleHistory.size() > MAX_HISTORY) shuffleHistory.remove(0);
        }
        index = next;
        positionMs = 0;
        return true;
    }

    Action appendNext(JSONObject song) {
        Track incoming = parseTrack(song);
        if (incoming == null) return Action.NONE;
        boolean hadCurrent = hasCurrent();
        int existing = findRecording(incoming);
        if (hadCurrent && existing == index) return Action.CURRENT;
        if (existing >= 0) {
            incoming = tracks.remove(existing);
            if (existing < index) index--;
        } else if (tracks.size() >= MAX_TRACKS) {
            return Action.FULL;
        }
        tracks.add(index + 1, incoming);
        if (index < 0) index = 0;
        initialized = true;
        queueCleared = false;
        shuffleHistory.clear();
        return hadCurrent ? Action.UPDATE : Action.LOAD;
    }

    boolean clearQueue() {
        if (tracks.isEmpty() && queueCleared) return false;
        tracks.clear();
        index = -1;
        positionMs = 0;
        queueCleared = initialized = true;
        shuffleHistory.clear();
        return true;
    }

    Action removeQueueItem(int at) {
        if (!validIndex(at)) return Action.NONE;
        if (tracks.size() == 1) {
            clearQueue();
            return Action.CLEAR;
        }
        tracks.remove(at);
        shuffleHistory.removeIf(previous -> previous == at);
        shuffleHistory.replaceAll(previous -> previous > at ? previous - 1 : previous);
        if (at == index) {
            int replacement = Math.min(at, tracks.size() - 1);
            while (!shuffleHistory.isEmpty() && shuffleHistory.get(shuffleHistory.size() - 1) == replacement) {
                shuffleHistory.remove(shuffleHistory.size() - 1);
            }
            select(replacement, false);
            return Action.LOAD;
        }
        if (at < index) index--;
        return Action.UPDATE;
    }

    boolean moveQueueItem(int from, int to) {
        if (!validIndex(from) || !validIndex(to) || from == to) return false;
        tracks.add(to, tracks.remove(from));
        index = shiftIndex(index, from, to);
        shuffleHistory.replaceAll(previous -> shiftIndex(previous, from, to));
        return true;
    }

    String cycleMode() {
        mode = MODES[(mode.ordinal() + 1) % MODES.length];
        initialized = true;
        shuffleHistory.clear();
        return mode.name;
    }

    Action next(boolean fromEnded) {
        if (!hasCurrent()) return Action.NONE;
        if (fromEnded) {
            positionMs = 0;
            if (mode == Mode.REPEAT_ONE) return Action.RESTART;
        }
        if (mode == Mode.SHUFFLE) {
            int next = index;
            if (tracks.size() > 1) {
                next = random.nextInt(tracks.size() - 1);
                if (next >= index) next++;
            }
            select(next, true);
            return Action.LOAD;
        }
        if (mode == Mode.REPEAT_ALL && index == tracks.size() - 1) {
            select(0, true);
            return Action.LOAD;
        }
        return select(index + 1, true) ? Action.LOAD : Action.NONE;
    }

    Action previous(long currentPositionMs) {
        if (!hasCurrent()) return Action.NONE;
        if (currentPositionMs > 4000) {
            positionMs = 0;
            return Action.RESTART;
        }
        if (mode == Mode.SHUFFLE && !shuffleHistory.isEmpty()) {
            select(shuffleHistory.remove(shuffleHistory.size() - 1), false);
            return Action.LOAD;
        }
        if (mode == Mode.REPEAT_ALL && index == 0) {
            select(tracks.size() - 1, true);
            return Action.LOAD;
        }
        return select(index - 1, true) ? Action.LOAD : Action.NONE;
    }

    private boolean validIndex(int at) { return at >= 0 && at < tracks.size(); }

    private static int shiftIndex(int at, int from, int to) {
        if (at == from) return to;
        if (at > from && at <= to) return at - 1;
        if (at >= to && at < from) return at + 1;
        return at;
    }

    private static Selection readTracks(JSONArray songs, int selected) {
        Selection result = new Selection();
        if (songs == null) return result;
        // Limit initial work while keeping a valid explicitly selected track even past the cap.
        int count = Math.min(songs.length(), MAX_TRACKS);
        for (int i = 0; i < count; i++) {
            Track track = parseTrack(songs.optJSONObject(i));
            if (track != null) result.add(track, i);
        }
        if (selected >= count) {
            Track track = parseTrack(songs.optJSONObject(selected));
            if (track != null) {
                if (result.tracks.size() == MAX_TRACKS) {
                    result.tracks.remove(MAX_TRACKS - 1);
                    result.originalIndices.remove(MAX_TRACKS - 1);
                }
                result.add(track, selected);
            }
        }
        return result;
    }

    static Track parseTrack(JSONObject song) {
        String id = song == null ? "" : string(song.opt("id"));
        return isValidTrackId(id) ? new Track(song, id) : null;
    }

    private static long durationMs(String value) {
        if (!DURATION.matcher(value).matches()) return 0;
        int separator = value.indexOf(':');
        int seconds = Integer.parseInt(value.substring(0, separator)) * 60
                + Integer.parseInt(value.substring(separator + 1));
        return Math.min(seconds * 1000L, MAX_POSITION_MS);
    }

    private static String safeLink(Object value, boolean allowCoverPath) {
        String url = string(value);
        if (url.isEmpty() || url.length() > 1024) return "";
        String coverPrefix = "/api/cover?id=";
        if (allowCoverPath && url.startsWith(coverPrefix) && isValidTrackId(url.substring(coverPrefix.length()))) {
            return url;
        }
        try {
            URI uri = URI.create(url);
            String scheme = uri.getScheme();
            boolean http = "https".equalsIgnoreCase(scheme) || (allowCoverPath && "http".equalsIgnoreCase(scheme));
            return http && uri.getHost() != null && uri.getRawUserInfo() == null ? url : "";
        } catch (IllegalArgumentException invalidUrl) {
            return "";
        }
    }

    private static int arrayIndex(Object value, int length) {
        long number = wholeNumber(value, -1);
        return number >= 0 && number < length ? (int) number : -1;
    }

    private static long wholeNumber(Object value, long fallback) {
        if (!(value instanceof Number)) return fallback;
        double numeric = ((Number) value).doubleValue();
        return Double.isFinite(numeric) && numeric == Math.rint(numeric) ? ((Number) value).longValue() : fallback;
    }

    private static String string(Object value) { return value instanceof String ? (String) value : ""; }

    private static String truncate(String value, int max) {
        if (value.length() <= max) return value;
        return value.substring(0, Character.isHighSurrogate(value.charAt(max - 1)) ? max - 1 : max);
    }

    private static void put(JSONObject object, String key, Object value) {
        try {
            object.put(key, value);
        } catch (JSONException impossible) {
            throw new AssertionError(impossible);
        }
    }
}
