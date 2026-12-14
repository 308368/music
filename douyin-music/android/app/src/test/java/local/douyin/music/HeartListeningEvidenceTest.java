package local.douyin.music;

import org.json.JSONArray;
import org.json.JSONObject;
import org.junit.Test;

import static org.junit.Assert.assertEquals;

public class HeartListeningEvidenceTest {
    @Test public void onlyNewFeedbackFromTheLatestBatchCounts() throws Exception {
        String baseline = """
                [{"id":"neko-10","playCount":3,"completedCount":2},
                 {"id":"neko-11","playCount":1}]
                """;
        String current = """
                [{"id":"gd-netease-10","alternateIds":["neko-10"],"title":"歌曲","channel":"歌手",
                  "playCount":4,"completedCount":3,"skips":1,"listenedMs":60000},
                 {"id":"neko-11","playCount":2}]
                """;
        String queue = """
                [{"id":"neko-10","inLatestBatch":true},{"id":"neko-11","inLatestBatch":false}]
                """;

        JSONArray delta = new JSONArray(HeartListeningEvidence.since(current, baseline, queue));
        assertEquals(1, delta.length());
        JSONObject change = delta.getJSONObject(0);
        assertEquals("gd-netease-10", change.getString("id"));
        assertEquals(1, change.getInt("playCount"));
        assertEquals(1, change.getInt("completedCount"));
        assertEquals(1, change.getInt("skips"));
        assertEquals(60000, change.getInt("listenedMs"));
    }
}
