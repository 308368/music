package local.douyin.music;

import android.content.Context;
import android.net.Uri;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.net.HttpURLConnection;
import java.net.URL;
import java.time.LocalDate;
import java.util.List;

final class PhoneMusic {
    private static PyObject provider;

    private static synchronized PyObject provider(Context context) {
        if (provider == null) {
            if (!Python.isStarted()) Python.start(new AndroidPlatform(context.getApplicationContext()));
            provider = Python.getInstance().getModule("phone_music");
        }
        return provider;
    }

    static String request(Context context, String path, String query) {
        String today = LocalDate.now().toString();
        return provider(context).callAttr("api", path, query == null ? "" : query,
                NetworkSettings.proxyUrl(context), today, context.getCacheDir().getAbsolutePath(),
                NetworkSettings.jamendoClientId(context), NetworkSettings.gdUpstream(context),
                context.getFilesDir().getAbsolutePath()).toString();
    }

    static String qqRecommendations(Context context, String mode) {
        return provider(context).callAttr("qq_recommendations", mode == null ? "" : mode,
                QqMusicCredential.read(context), NetworkSettings.proxyUrl(context)).toString();
    }

    static String heartRecommendations(Context context, String exclusions, String batchBaseline, String legacy) {
        String evidence = ListeningStats.evidence(context);
        return provider(context).callAttr("heart_recommendations", evidence,
                NetworkSettings.proxyUrl(context), LocalDate.now().toString(),
                context.getCacheDir().getAbsolutePath(), NetworkSettings.jamendoClientId(context),
                NetworkSettings.gdUpstream(context), context.getFilesDir().getAbsolutePath(),
                exclusions, HeartListeningEvidence.since(evidence, batchBaseline, exclusions), legacy).toString();
    }

    static List<PyObject> cover(Context context, String query) {
        return provider(context).callAttr("cover", query == null ? "" : query,
                NetworkSettings.proxyUrl(context), NetworkSettings.jamendoClientId(context),
                NetworkSettings.gdUpstream(context), context.getFilesDir().getAbsolutePath()).asList();
    }

    static HttpURLConnection openNekoCover(Context context, String url) throws IOException {
        HttpURLConnection connection = (HttpURLConnection) new URL(url).openConnection(NetworkSettings.javaProxy(context));
        connection.setInstanceFollowRedirects(false);
        connection.setConnectTimeout(7000);
        connection.setReadTimeout(12000);
        return connection;
    }

    static String playbackUrl(Context context, String source, String title, String artist, String album,
                              long durationMs, String alternates, String preferredSourceId, long verifiedAt) {
        String id = Uri.parse(source).getQueryParameter("id");
        return provider(context).callAttr("playback_url", id, NetworkSettings.proxyUrl(context), title, artist,
                NetworkSettings.jamendoClientId(context), NetworkSettings.gdUpstream(context),
                context.getFilesDir().getAbsolutePath(), album, durationMs, alternates,
                preferredSourceId, verifiedAt).toString();
    }

    static String nextPlaybackUrl(String playbackUrl) {
        String path = Uri.parse(playbackUrl).getPath();
        return Python.getInstance().getModule("audio_gateway").callAttr("next_playback_url", path).toString();
    }

    static JSONObject playbackMetadata(String playbackUrl) throws JSONException {
        String path = Uri.parse(playbackUrl).getPath();
        String json = Python.getInstance().getModule("audio_gateway").callAttr("playback_metadata", path).toString();
        return new JSONObject(json);
    }
}
