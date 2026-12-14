package local.douyin.music;

import android.content.ActivityNotFoundException;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Toast;

import com.chaquo.python.PyObject;

import java.io.ByteArrayInputStream;
import java.io.FilterInputStream;
import java.io.IOException;
import java.net.HttpURLConnection;
import java.nio.charset.StandardCharsets;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.function.Consumer;

final class PlayerPage extends WebViewClient {
    static final String HOME = "https://appassets.androidplatform.net/";
    private final Context context;
    private final Runnable openSettings;
    private final Runnable openMusicSource;
    private final Consumer<WebView> onRendererGone;
    PlayerPage(Context context, Runnable openSettings, Runnable openMusicSource, Consumer<WebView> onRendererGone) {
        this.context = context;
        this.openSettings = openSettings;
        this.openMusicSource = openMusicSource;
        this.onRendererGone = onRendererGone;
    }

    @Override public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
        onRendererGone.accept(view);
        return true;
    }

    @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
        if (request.isForMainFrame() && request.getUrl().toString().equals(HOME + "network-settings")) {
            openSettings.run();
        }
        if (request.isForMainFrame() && request.hasGesture() && request.getUrl().toString().equals(HOME + "music-source")) {
            openMusicSource.run();
        }
        if (request.isForMainFrame() && request.hasGesture() && isAttribution(request.getUrl())) {
            try {
                view.getContext().startActivity(new Intent(Intent.ACTION_VIEW, request.getUrl()).addCategory(Intent.CATEGORY_BROWSABLE));
            } catch (ActivityNotFoundException ignored) {
                Toast.makeText(view.getContext(), "未找到可用的浏览器", Toast.LENGTH_SHORT).show();
            }
        }
        return true;
    }

    private static boolean isAttribution(Uri uri) {
        if (!"https".equals(uri.getScheme()) || uri.getEncodedFragment() != null) return false;
        String path = uri.getEncodedPath();
        if (path == null) return false;
        String host = uri.getEncodedAuthority();
        String query = uri.getEncodedQuery();
        if ("music.163.com".equals(host)) {
            return "/song".equals(path) && query != null && query.matches("id=[1-9][0-9]{0,19}");
        }
        if (query != null) return false;
        if ("y.qq.com".equals(host)) return "/n/ryqq_v2/qqmusic_skills".equals(path);
        if ("music.gdstudio.xyz".equals(host)) return "/".equals(path);
        if ("www.musictrove.cn".equals(host)) return path.matches("/[1-9]\\d{0,7}\\.htm");
        if ("www.bilibili.com".equals(host)) return path.matches("/video/BV[A-Za-z0-9]{10}/");
        if ("www.jamendo.com".equals(host)) return path.matches("/track/[1-9][0-9]{0,14}");
        return "creativecommons.org".equals(host)
                && (path.matches("/licenses/by(?:-nc)?(?:-sa|-nd)?/(?:[1-4]\\.0|2\\.5)/")
                    || path.equals("/publicdomain/zero/1.0/"));
    }

    @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
        Uri uri = request.getUrl();
        if (!uri.toString().startsWith(HOME)) {
            if (!request.isForMainFrame() && "GET".equals(request.getMethod())
                    && "https".equals(uri.getScheme()) && "music.nekocore.cn".equals(uri.getEncodedAuthority())
                    && uri.getEncodedPath() != null && uri.getEncodedPath().matches("/api/music/cover/[1-9][0-9]{0,14}")) {
                return cover(uri);
            }
            return failure(403);
        }
        if (!"GET".equals(request.getMethod())) return failure(405);
        String path = uri.getEncodedPath();
        switch (path) {
            case "/":
            case "/index.html": return asset("index.html", "text/html");
            case "/css/app.css": return asset("css/app.css", "text/css");
            case "/mini-player.css": return asset("mini-player.css", "text/css");
            case "/phone-ui.css": return asset("phone-ui.css", "text/css");
            case "/phone-search.css": return asset("phone-search.css", "text/css");
            case "/phone-turntable.css": return asset("phone-turntable.css", "text/css");
            case "/js/api.js":
            case "/js/player.js":
            case "/js/app.js":
            case "/mini-player.js":
            case "/phone-home.js":
            case "/phone-recommendations.js":
            case "/phone-search.js":
            case "/phone-player.js":
            case "/native-audio.js": return asset(path.substring(1), "application/javascript");
            case "/api/cover":
                if (request.isForMainFrame()) return failure(403);
                return providerCover(uri.getEncodedQuery());
            case "/api/qq-recommendations":
                if (request.isForMainFrame()) return failure(403);
                try {
                    return json(200, PhoneMusic.qqRecommendations(context, uri.getQueryParameter("mode")));
                } catch (RuntimeException error) {
                    android.util.Log.w("PhoneMusic", "QQ Music recommendations unavailable");
                    return failure(503);
                }
            case "/api/playlist":
            case "/api/playlist-detail":
            case "/api/search":
            case "/api/lyrics":
            case "/api/source-status":
            case "/health":
                if (request.isForMainFrame()) return failure(403);
                try {
                    String result = PhoneMusic.request(context, path, uri.getEncodedQuery());
                    return json(200, result);
                } catch (RuntimeException error) {
                    android.util.Log.w("PhoneMusic", "Catalogue request failed: " + path, error);
                    return failure(503);
                }
            default: return failure(404);
        }
    }

    private WebResourceResponse providerCover(String query) {
        try {
            List<PyObject> result = PhoneMusic.cover(context, query);
            String mime = result.get(0).toString();
            byte[] data = result.get(1).toJava(byte[].class);
            Map<String, String> headers = new HashMap<>();
            headers.put("Cache-Control", "private, max-age=300");
            headers.put("X-Content-Type-Options", "nosniff");
            return new WebResourceResponse(mime, null, 200, "OK", headers, new ByteArrayInputStream(data));
        } catch (RuntimeException error) {
            return failure(404);
        }
    }

    private WebResourceResponse cover(Uri uri) {
        HttpURLConnection conn = null;
        try {
            conn = PhoneMusic.openNekoCover(context, uri.toString());
            int status = conn.getResponseCode();
            String type = conn.getContentType();
            if (status != 200 || type == null || !type.startsWith("image/")) {
                conn.disconnect();
                return failure(404);
            }
            HttpURLConnection active = conn;
            return new WebResourceResponse(type.split(";")[0], null, 200, "OK",
                    Collections.singletonMap("Cache-Control", "private, max-age=86400"),
                    new FilterInputStream(conn.getInputStream()) {
                        @Override public void close() throws IOException {
                            try { super.close(); } finally { active.disconnect(); }
                        }
                    });
        } catch (IOException e) {
            if (conn != null) conn.disconnect();
            return failure(503);
        }
    }

    private WebResourceResponse asset(String path, String type) {
        try {
            Map<String, String> headers = new HashMap<>();
            headers.put("X-Content-Type-Options", "nosniff");
            headers.put("Content-Security-Policy", "default-src 'none'; script-src 'self'; "
                    + "style-src 'self' 'unsafe-inline'; img-src 'self' https://music.nekocore.cn data:; connect-src 'self'; "
                    + "object-src 'none'; frame-src 'none'; base-uri 'none'; form-action 'none'");
            return new WebResourceResponse(type, "UTF-8", 200, "OK", headers, context.getAssets().open(path));
        } catch (IOException e) { return failure(404); }
    }

    private static WebResourceResponse json(int code, String result) {
        return new WebResourceResponse("application/json", "UTF-8", code, code == 200 ? "OK" : "Unavailable",
                Collections.singletonMap("Cache-Control", "no-store"),
                new ByteArrayInputStream(result.getBytes(StandardCharsets.UTF_8)));
    }

    private static WebResourceResponse failure(int code) {
        return json(code, "{\"error\":\"无法获取音乐数据，请检查手机网络后重试\"}");
    }
}
