package local.douyin.music;

import android.os.Handler;
import android.os.Looper;
import android.webkit.JavascriptInterface;
import android.webkit.WebView;

import org.json.JSONException;
import org.json.JSONObject;

import java.net.URI;
import java.util.ArrayDeque;
import java.util.Iterator;

/** Commands arrive on WebView's bridge thread. Only the main thread touches the player or WebView. */
public final class AudioBridge {
    private final WebView web;
    private final URI origin;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final PlaybackService.Listener listener = this::publish;
    private PlaybackService service;
    private boolean destroyed;
    private boolean ready;
    private final ArrayDeque<QueueCommand> pendingQueue = new ArrayDeque<>();
    private long publishedQueueRevision = Long.MIN_VALUE;
    private long publishedFavoritesRevision = Long.MIN_VALUE;
    private String pendingClear;
    private String pendingUrl;
    private String pendingTitle;
    private String pendingArtist;
    private String pendingAlbum;
    private long pendingDuration;
    private String pendingAlternates;
    private String pendingPreferredSource;
    private long pendingSourceVerifiedAt;
    private String pendingTicket;
    private Double pendingSeek;
    private Boolean pendingPlay;

    private static final class QueueCommand {
        final String name;
        final JSONObject data;

        QueueCommand(String name, JSONObject data) {
            this.name = name;
            this.data = data;
        }
    }

    public AudioBridge(WebView web, String origin) {
        this.web = web;
        this.origin = URI.create(origin);
    }

    public void setService(PlaybackService next) {
        if (destroyed || next == service) return;
        if (service != null) service.removeListener(listener);
        service = next;
        publishedQueueRevision = Long.MIN_VALUE;
        publishedFavoritesRevision = Long.MIN_VALUE;
        if (next == null) {
            publish("disconnect");
            return;
        }
        next.setListener(listener);
        if (pendingClear != null) next.clear(pendingClear);
        if (pendingUrl != null) next.load(pendingUrl, pendingTitle, pendingArtist, pendingAlbum, pendingDuration,
                pendingAlternates, pendingPreferredSource, pendingSourceVerifiedAt, pendingTicket);
        if (pendingSeek != null) next.seek(pendingSeek);
        if (Boolean.TRUE.equals(pendingPlay)) next.play();
        if (Boolean.FALSE.equals(pendingPlay)) next.pause();
        while (!pendingQueue.isEmpty()) {
            QueueCommand command = pendingQueue.removeFirst();
            next.queueCommand(command.name, command.data);
        }
        pendingClear = null;
        pendingUrl = null;
        pendingTitle = null;
        pendingArtist = null;
        pendingAlbum = pendingAlternates = pendingPreferredSource = null;
        pendingSourceVerifiedAt = 0;
        pendingTicket = null;
        pendingSeek = null;
        pendingPlay = null;
        publish("sync");
    }

    public void destroy() {
        if (service != null) service.removeListener(listener);
        service = null;
        destroyed = true;
        pendingQueue.clear();
        main.removeCallbacksAndMessages(null);
    }

    @JavascriptInterface public void ready() {
        main.post(() -> {
            if (destroyed) return;
            ready = true;
            if (service != null) service.setListener(listener);
            publish("sync");
        });
    }

    private void publish(String event) {
        if (!ready || destroyed) return;
        JSONObject state = service == null ? new JSONObject() : service.snapshot();
        String src = state.optString("src", "");
        if (!src.isEmpty() && mediaUrl(src) == null) return;
        JSONObject queue = state.optJSONObject("queueState");
        JSONObject favorites = state.optJSONObject("favoritesState");
        boolean sync = "sync".equals(event);
        boolean omitQueue = !sync && queue != null && queue.optLong("revision") == publishedQueueRevision;
        boolean omitFavorites = !sync && favorites != null && favorites.optLong("revision") == publishedFavoritesRevision;
        if (queue != null) publishedQueueRevision = queue.optLong("revision");
        if (favorites != null) publishedFavoritesRevision = favorites.optLong("revision");
        if (omitQueue || omitFavorites) {
            // Progress ticks do not change either collection.
            JSONObject audio = new JSONObject();
            for (Iterator<String> keys = state.keys(); keys.hasNext();) {
                String key = keys.next();
                if ((omitQueue && "queueState".equals(key)) || (omitFavorites && "favoritesState".equals(key))) continue;
                try { audio.put(key, state.opt(key)); }
                catch (JSONException impossible) { throw new IllegalStateException(impossible); }
            }
            state = audio;
        }
        web.evaluateJavascript("window.receiveNativeAudio && window.receiveNativeAudio("
                + JSONObject.quote(event) + "," + state + "," + JSONObject.quote(state.optString("ticket")) + ")", null);
    }

    private static int port(URI url) {
        return url.getPort() >= 0 ? url.getPort() : "https".equalsIgnoreCase(url.getScheme()) ? 443 : 80;
    }

    private String mediaUrl(String value) {
        if (value == null || value.length() > 2048) return null;
        try {
            URI url = origin.resolve(value);
            String query = url.getRawQuery();
            if (url.getHost() == null || origin.getHost() == null
                    || !("http".equalsIgnoreCase(url.getScheme()) || "https".equalsIgnoreCase(url.getScheme()))
                    || !origin.getScheme().equalsIgnoreCase(url.getScheme())
                    || !origin.getHost().equalsIgnoreCase(url.getHost()) || port(origin) != port(url)
                    || url.getRawUserInfo() != null || url.getRawFragment() != null
                    || !"/api/proxy".equals(url.getRawPath()) || query == null || !query.startsWith("id=")
                    || !PlaybackQueue.isValidTrackId(query.substring(3))) return null;
            return url.toASCIIString();
        } catch (IllegalArgumentException invalidUri) {
            return null;
        }
    }

    private static String label(String value) {
        return value == null ? "" : value.substring(0, Math.min(value.length(), 256));
    }

    @JavascriptInterface public boolean supportsFavorites() { return true; }

    @JavascriptInterface public boolean queueCommand(String command, String payload) {
        if (command == null || payload == null || payload.length() > 512 * 1024) return false;
        switch (command) {
            case "restore": case "playQueue": case "playIndex": case "playSong": case "seedQueue":
            case "appendNext": case "clearQueue": case "removeQueueItem": case "moveQueueItem":
            case "next": case "prev": case "toggle": case "retry": case "cycleMode":
            case "restoreFavorites": case "toggleFavorite":
            case "startHeart": case "stopHeart": case "retryHeart":
                break;
            default: return false;
        }
        final JSONObject data;
        try { data = new JSONObject(payload); }
        catch (JSONException invalid) { return false; }
        return main.post(() -> {
            if (destroyed) return;
            if (service != null) service.queueCommand(command, data);
            else if (pendingQueue.size() < 64) pendingQueue.addLast(new QueueCommand(command, data));
            else if ("appendNext".equals(command)) publish("nextunavailable");
            else if ("toggleFavorite".equals(command)) publish("favoriteunavailable");
        });
    }

    @JavascriptInterface public boolean load(String source, String title, String artist, String ticket) {
        return loadWithAlbum(source, title, artist, ticket, "");
    }

    @JavascriptInterface public boolean loadWithAlbum(String source, String title, String artist, String ticket, String album) {
        return loadWithRecording(source, title, artist, ticket, album, 0);
    }

    @JavascriptInterface public boolean loadWithRecording(String source, String title, String artist, String ticket,
                                                           String album, long duration) {
        return loadWithAlternates(source, title, artist, ticket, album, duration, "");
    }

    @JavascriptInterface public boolean loadWithAlternates(String source, String title, String artist, String ticket,
                                                            String album, long duration, String alternateIds) {
        return loadWithPreferredSource(source, title, artist, ticket, album, duration, alternateIds, "", 0);
    }

    @JavascriptInterface public boolean loadWithPreferredSource(String source, String title, String artist, String ticket,
                                                                String album, long duration, String alternateIds,
                                                                String preferredSourceId, long verifiedAt) {
        String url = mediaUrl(source);
        String alternates = alternateIds != null && alternateIds.length() <= 1024 ? alternateIds : "";
        String preferred = preferredSourceId != null && preferredSourceId.length() <= 100 ? preferredSourceId : "";
        if (url == null || !validTicket(ticket)) return false;
        long length = Math.max(0, Math.min(duration, 86_400_000L));
        main.post(() -> {
            if (destroyed) return;
            if (service != null) {
                service.load(url, label(title), label(artist), label(album), length, alternates, preferred, verifiedAt, ticket);
            } else {
                pendingUrl = url;
                pendingTitle = label(title);
                pendingArtist = label(artist);
                pendingAlbum = label(album);
                pendingDuration = length;
                pendingAlternates = alternates;
                pendingPreferredSource = preferred;
                pendingSourceVerifiedAt = verifiedAt;
                pendingTicket = ticket;
                pendingSeek = null;
                pendingPlay = null;
            }
        });
        return true;
    }

    private static boolean validTicket(String ticket) {
        return ticket != null && ticket.matches("[a-z0-9-]{1,64}");
    }

    @JavascriptInterface public void clear(String ticket) {
        if (!validTicket(ticket)) return;
        main.post(() -> {
            if (destroyed) return;
            pendingUrl = null;
            pendingTitle = null;
            pendingArtist = null;
            pendingAlbum = pendingAlternates = pendingPreferredSource = null;
            pendingSourceVerifiedAt = 0;
            pendingTicket = null;
            pendingSeek = null;
            pendingPlay = null;
            if (service == null) pendingClear = ticket;
            else service.clear(ticket);
        });
    }

    @JavascriptInterface public void setPlaying(boolean play) {
        main.post(() -> {
            if (destroyed) return;
            if (service == null) pendingPlay = play;
            else if (play) service.play();
            else service.pause();
        });
    }

    @JavascriptInterface public void seek(double seconds) {
        if (!Double.isFinite(seconds) || seconds < 0 || seconds > Integer.MAX_VALUE / 1000.0) return;
        main.post(() -> {
            if (destroyed) return;
            if (service == null) pendingSeek = seconds;
            else service.seek(seconds);
        });
    }
}
