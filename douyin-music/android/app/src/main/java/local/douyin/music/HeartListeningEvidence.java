package local.douyin.music;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.Collections;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;

final class HeartListeningEvidence {
    private static final String[] COUNTERS = {"playCount", "completedCount", "skips", "listenedMs"};

    static String since(String current, String baseline, String exclusions) {
        if (baseline == null || baseline.equals(current)) return "[]";
        try {
            JSONArray before = new JSONArray(baseline);
            JSONArray after = new JSONArray(current);
            JSONArray session = new JSONArray(exclusions);
            Set<String> batchIds = new HashSet<>();
            for (int i = 0; i < session.length(); i++) {
                JSONObject song = session.getJSONObject(i);
                if (song.optBoolean("inLatestBatch")) batchIds.addAll(ids(song));
            }
            if (batchIds.isEmpty()) return "[]";
            Map<String, JSONObject> oldById = new HashMap<>();
            for (int i = 0; i < before.length(); i++) {
                JSONObject song = before.getJSONObject(i);
                for (String id : ids(song)) oldById.put(id, song);
            }
            JSONArray delta = new JSONArray();
            for (int i = 0; i < after.length(); i++) {
                JSONObject song = after.getJSONObject(i);
                Set<String> songIds = ids(song);
                if (Collections.disjoint(batchIds, songIds)) continue;
                Set<JSONObject> oldRecords = new HashSet<>();
                for (String id : songIds) {
                    JSONObject old = oldById.get(id);
                    if (old != null) oldRecords.add(old);
                }
                JSONObject change = new JSONObject()
                        .put("id", song.getString("id"))
                        .put("title", song.optString("title"))
                        .put("channel", song.optString("channel"))
                        .put("lastPlayed", song.optLong("lastPlayed"));
                boolean changed = false;
                for (String counter : COUNTERS) {
                    long increase = song.optLong(counter);
                    for (JSONObject old : oldRecords) increase -= old.optLong(counter);
                    change.put(counter, Math.max(0, increase));
                    changed |= increase > 0;
                }
                if (changed) delta.put(change);
            }
            return delta.toString();
        } catch (JSONException invalid) {
            return "[]";
        }
    }

    private static Set<String> ids(JSONObject song) {
        Set<String> ids = new HashSet<>();
        ids.add(song.optString("id"));
        JSONArray alternates = song.optJSONArray("alternateIds");
        if (alternates != null) {
            for (int i = 0; i < alternates.length(); i++) ids.add(alternates.optString(i));
        }
        ids.remove("");
        return ids;
    }
}
