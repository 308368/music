package local.douyin.music;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.graphics.Bitmap;
import android.media.AudioAttributes;
import android.media.AudioFocusRequest;
import android.media.AudioManager;
import android.media.MediaMetadata;
import android.media.MediaPlayer;
import android.media.session.MediaSession;
import android.media.session.PlaybackState;
import android.net.Uri;
import android.os.Binder;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import android.os.SystemClock;
import android.util.Log;
import android.util.LruCache;

import org.json.JSONException;
import org.json.JSONObject;

import java.util.UUID;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.FutureTask;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;

/** Owns the queue, decoder, and media controls independently of the player page. */
public final class PlaybackService extends Service {
    public interface Listener { void onEvent(String event); }
    public final class LocalBinder extends Binder {
        public PlaybackService service() { return PlaybackService.this; }
    }

    private static final String CHANNEL = "playback";
    private static final int NOTICE = 101;
    private static final String TAG = "MusicPlayback";
    private static final long SOURCE_TIMEOUT_MS = 12000;
    private static final long SAVE_PROGRESS_MS = 5000;
    private static final long HEART_RETRY_MS = 6000;
    private static final long HEART_BUFFER_PREPARE_MS = 25_000;
    private static final long HEART_BUFFER_KEEP_MS = 600_000;
    private static final int HEART_BUFFER_ATTEMPTS = 2;
    private static final String QUEUE_KEY = "queue";
    private static final String FAVORITES_KEY = "favorites";
    private static final String FAVORITE_ADD = "favorite-add";
    private static final String FAVORITE_REMOVE = "favorite-remove";
    private static final String[] QUEUE_SNAPSHOT_KEYS = { "initialized", "queue", "index", "mode", "queueCleared", "revision" };
    private final LocalBinder binder = new LocalBinder();
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ThreadPoolExecutor artworkWorker = new ThreadPoolExecutor(2, 2, 0L, TimeUnit.MILLISECONDS,
            new ArrayBlockingQueue<>(1), task -> new Thread(task, "music-artwork"),
            new ThreadPoolExecutor.DiscardOldestPolicy());
    private final ThreadPoolExecutor recommendationWorker = new ThreadPoolExecutor(2, 2, 0L, TimeUnit.MILLISECONDS,
            new LinkedBlockingQueue<>(1), task -> new Thread(task, "heart-recommendations"));
    private final ThreadPoolExecutor heartAudioWorker = new ThreadPoolExecutor(1, 1, 0L, TimeUnit.MILLISECONDS,
            new ArrayBlockingQueue<>(1), task -> new Thread(task, "heart-audio"));
    private HandlerThread thread;
    private Handler worker;
    private Listener listener;
    private JSONObject status = new JSONObject();
    private volatile String activeTicket = "";
    private volatile boolean destroyed;
    private MediaSession session;
    private PendingIntent openPlayer;
    private NotificationManager notifications;
    private AudioManager manager;
    private AudioFocusRequest focus;
    private SharedPreferences queueStore;
    private SharedPreferences favoritesStore;
    private final AudioAttributes attributes = new AudioAttributes.Builder()
        .setUsage(AudioAttributes.USAGE_MEDIA).setContentType(AudioAttributes.CONTENT_TYPE_MUSIC).build();

    // The following decoder and playback state are owned by the audio thread.
    private PlaybackQueue queue = new PlaybackQueue();
    private HeartPlayback heart;
    private HeartAudioBuffer heartAudio;
    private final PlaybackFavorites favorites = new PlaybackFavorites();
    private ListeningStats listeningStats;
    private JSONObject queueSnapshot;
    private JSONObject favoritesSnapshot;
    private long favoritesRevision;
    private boolean currentFavorite;
    private long queueRevision, lastQueueSaveAt;
    private MediaPlayer decoder;
    private boolean prepared, wantsPlay, ended, buffering, foreground, hasFocus, resumeOnGain, ducked;
    private boolean showNotification;
    private long pendingSeek = -1;
    private long decoderSeek = -1;
    private long lastPosition;
    private long lastProgressAt;
    private long recordingDurationMs;
    private static final long STARTUP_MS = 9000;
    private final ThreadPoolExecutor resolver = new ThreadPoolExecutor(2, 2, 0L, TimeUnit.MILLISECONDS,
            new ArrayBlockingQueue<>(1), task -> new Thread(task, "music-source"));
    private FutureTask<Void> resolving;
    private final StartupBudget startup = new StartupBudget(SystemClock::elapsedRealtime, STARTUP_MS);
    private boolean continuous, opening;
    private int consecutiveFailures;
    private final Runnable startupTimeout = () -> {
        if (startup.active()) failRecording();
    };
    private int sourceAttempt;
    private String alternateIds = "";
    private String preferredSourceId = "";
    private long preferredSourceVerifiedAt;
    private boolean failedWhilePaused;
    private String source = "", title = "", artist = "", album = "", ticket = "", playbackUrl = "";
    private String playbackError = "";
    private JSONObject attribution;
    private final LruCache<String, Bitmap> artworkCache = new LruCache<>(6);
    private Bitmap artwork;
    private String artworkKey = "";
    private long artworkGeneration;
    private FutureTask<Void> artworkRequest;

    private final class HeartAudioBuffer {
        final HeartPlayback session;
        final PlaybackQueue.Track track;
        FutureTask<Void> request;
        MediaPlayer player;
        String url = "";
        JSONObject metadata;
        int attempt;
        long readyAt;
        final Runnable timeout = () -> {
            if (!ownsHeartAudio(this)) return;
            if (metadata == null) heartAudioFailed(this);
            else clearHeartAudio();
        };

        HeartAudioBuffer(HeartPlayback session, PlaybackQueue.Track track) {
            this.session = session;
            this.track = track;
        }
    }

    @Override public void onCreate() {
        super.onCreate();
        thread = new HandlerThread("music-playback");
        thread.start();
        worker = new Handler(thread.getLooper());
        notifications = getSystemService(NotificationManager.class);
        notifications.createNotificationChannel(
            new NotificationChannel(CHANNEL, getString(R.string.app_name), NotificationManager.IMPORTANCE_LOW));
        manager = getSystemService(AudioManager.class);
        focus = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN)
            .setAudioAttributes(attributes).setOnAudioFocusChangeListener(this::focusChanged, worker).build();
        session = new MediaSession(this, "Music");
        Intent player = new Intent(this, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP);
        openPlayer = PendingIntent.getActivity(this, 0, player, PendingIntent.FLAG_IMMUTABLE);
        session.setSessionActivity(openPlayer);
        session.setPlaybackToLocal(attributes);
        session.setCallback(new MediaSession.Callback() {
            @Override public void onPlay() { playOnWorker(); }
            @Override public void onPause() { pauseOnWorker(false); }
            @Override public void onSeekTo(long millis) { if (prepared && duration() > 0) seekOnWorker(millis); }
            @Override public void onSkipToNext() { skipOnWorker(false, false); }
            @Override public void onSkipToPrevious() { skipOnWorker(true, false); }
            @Override public void onStop() { pauseOnWorker(false); }
            @Override public void onCustomAction(String action, Bundle extras) {
                if (mediaFavoriteAction(FAVORITE_ADD).equals(action)) setCurrentFavorite(true);
                else if (mediaFavoriteAction(FAVORITE_REMOVE).equals(action)) setCurrentFavorite(false);
            }
        }, worker);
        registerReceiver(noisy, new IntentFilter(AudioManager.ACTION_AUDIO_BECOMING_NOISY));
        queueStore = getSharedPreferences("native_playback", MODE_PRIVATE);
        favoritesStore = getSharedPreferences("native_favorites", MODE_PRIVATE);
        listeningStats = new ListeningStats(this);
        worker.post(this::restoreQueueOnWorker);
    }

    private final BroadcastReceiver noisy = new BroadcastReceiver() {
        @Override public void onReceive(Context context, Intent intent) { pause(); }
    };
    @Override public IBinder onBind(Intent intent) { return binder; }
    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        String action = intent == null ? null : intent.getAction();
        Uri commandTarget = intent == null ? null : intent.getData();
        if (action != null) worker.post(() -> {
            if (destroyed) return;
            if ((source.isEmpty() && heart == null) || commandTarget == null
                    || !ticket.equals(commandTarget.getSchemeSpecificPart())) {
                if (!foreground && !showNotification) stopSelfResult(startId);
                return;
            }
            switch (action) {
                case "play": playOnWorker(); break;
                case "pause": pauseOnWorker(false); break;
                case "next": skipOnWorker(false, false); break;
                case "previous": skipOnWorker(true, false); break;
                case FAVORITE_ADD: setCurrentFavorite(true); break;
                case FAVORITE_REMOVE: setCurrentFavorite(false); break;
            }
        });
        return START_NOT_STICKY;
    }

    public void setListener(Listener next) { listener = next; }
    public void removeListener(Listener current) {
        if (listener == current) listener = null;
    }
    public JSONObject snapshot() { return status; }

    public void queueCommand(String command, JSONObject data) {
        worker.post(() -> {
            if (!destroyed) queueCommandOnWorker(command, data);
        });
    }

    private void restoreQueueOnWorker() {
        if (destroyed) return;
        String savedFavorites = favoritesStore.getString(FAVORITES_KEY, null);
        if (savedFavorites != null) {
            try {
                JSONObject saved = new JSONObject(savedFavorites);
                favorites.restore(saved.optJSONArray("songs"), saved.optBoolean("initialized"));
            } catch (JSONException invalid) { Log.w(TAG, "Invalid favorites", invalid); }
        }
        cacheFavoritesSnapshot();
        String saved = queueStore.getString(QUEUE_KEY, null);
        if (saved != null) {
            try { queue.restore(new JSONObject(saved)); }
            catch (JSONException invalid) { Log.w(TAG, "Invalid playback queue", invalid); }
        }
        cacheQueueSnapshot();
        if (queue.hasCurrent()) selectQueueTrack(false);
        else emit("queue");
    }

    private void queueCommandOnWorker(String command, JSONObject data) {
        if (data == null) data = new JSONObject();
        if (heart != null) {
            switch (command) {
                case "restore":
                    if (heart.normalQueue.initialize(data)) persistNormalQueue(heart.normalQueue);
                    return;
                case "seedQueue":
                    if (heart.normalQueue.seedQueue(data.optJSONArray("queue"))) persistNormalQueue(heart.normalQueue);
                    return;
                case "playQueue": case "playIndex": case "playSong": case "appendNext":
                case "clearQueue": case "removeQueueItem": case "moveQueueItem": case "cycleMode":
                    return;
            }
        }
        if ("playQueue".equals(command) || "playIndex".equals(command) || "playSong".equals(command)
                || "next".equals(command) || "prev".equals(command) || "retry".equals(command)) {
            continuous = false;
            consecutiveFailures = 0;
        }
        switch (command) {
            case "startHeart":
                if (heart == null) startHeart(data);
                break;
            case "stopHeart":
                if (heart != null) stopHeart();
                break;
            case "retryHeart":
                if (heart != null) retryHeart();
                break;
            case "restore":
                if (queue.initialize(data)) {
                    commitQueueChange();
                    if (queue.hasCurrent()) selectQueueTrack(false);
                    else emit("queue");
                }
                break;
            case "playQueue":
                if (queue.playQueue(data.optJSONArray("queue"), data.optInt("index", 0))) {
                    commitQueueChange();
                    selectQueueTrack(data.optBoolean("autoplay", true));
                }
                break;
            case "playIndex":
                if (queue.playIndex(data.optInt("index", -1))) {
                    commitQueueChange();
                    selectQueueTrack(data.optBoolean("autoplay", true));
                }
                break;
            case "playSong":
                applyQueueAction(queue.playSong(data.optJSONObject("song")), true, false);
                break;
            case "seedQueue":
                if (queue.seedQueue(data.optJSONArray("queue"))) recordQueueEdit();
                break;
            case "appendNext":
                PlaybackQueue.Action append = queue.appendNext(data.optJSONObject("song"));
                if (append == PlaybackQueue.Action.CURRENT) {
                    emit("nextcurrent");
                } else if (append == PlaybackQueue.Action.NONE) {
                    emit("nextunavailable");
                } else if (applyQueueAction(append, false, false)) {
                    emit("nextadded");
                }
                break;
            case "clearQueue":
                if (queue.clearQueue()) clearSelectedQueue();
                break;
            case "removeQueueItem":
                applyQueueAction(queue.removeQueueItem(data.optInt("index", -1)), wantsPlay, false);
                break;
            case "moveQueueItem":
                if (queue.moveQueueItem(data.optInt("from", -1), data.optInt("to", -1))) recordQueueEdit();
                break;
            case "next":
                skipOnWorker(false, false);
                break;
            case "prev":
                skipOnWorker(true, false, data.optBoolean("skipRestart"));
                break;
            case "toggle":
                if (wantsPlay) pauseOnWorker(false);
                else playOnWorker();
                break;
            case "retry":
                if (!playbackError.isEmpty() && ticket.equals(data.optString("ticket"))) {
                    if (heart != null) heart.unplayable = 0;
                    playOnWorker();
                }
                break;
            case "cycleMode":
                queue.cycleMode();
                recordQueueEdit();
                break;
            case "restoreFavorites":
                if (favorites.initialize(data.optJSONArray("songs"))) favoriteChanged("favorites");
                else emit("favorites");
                break;
            case "toggleFavorite":
                Boolean added = favorites.toggle(data.optJSONObject("song"));
                if (added == null) emit("favoriteunavailable");
                else favoriteChanged(added ? "favoriteadded" : "favoriteremoved");
                break;
        }
    }

    private void startHeart(JSONObject data) {
        if (queue.hasCurrent()) queue.setPositionMs(position());
        if (queue.isInitialized()) {
            // The normal queue is the only queue stored on disk, including during heart playback.
            queueStore.edit().putString(QUEUE_KEY, queue.snapshot().toString()).commit();
        }
        boolean resumeNormal = wantsPlay || resumeOnGain;
        resetCurrent();
        heart = new HeartPlayback(queue, resumeNormal, ListeningStats.evidence(this), data.optJSONArray("legacy"));
        queue = heart.queue;
        ticket = activeTicket = UUID.randomUUID().toString();
        wantsPlay = true;
        commitQueueChange();
        requestHeartBatch();
        updateSession();
    }

    private void stopHeart() {
        HeartPlayback stopped = heart;
        clearHeartAudio();
        if (stopped.request != null) {
            stopped.request.cancel(true);
            recommendationWorker.purge();
        }
        worker.removeCallbacks(heartRetry);
        resetCurrent();
        heart = null;
        queue = stopped.normalQueue;
        if (!queue.isInitialized()) queue.initialize(queue.snapshot());
        commitQueueChange();
        if (queue.hasCurrent()) selectQueueTrack(stopped.resumeNormal);
        else {
            ticket = activeTicket = UUID.randomUUID().toString();
            clearOnWorker("queue");
        }
    }

    private void requestHeartBatch() {
        HeartPlayback run = heart;
        if (run == null || run.request != null || SystemClock.elapsedRealtime() < run.retryAfter) return;
        listeningStats.flush();
        String currentEvidence = ListeningStats.evidence(this);
        String baseline = run.batchBaseline;
        String exclusions = run.exclusions();
        run.request = new FutureTask<>(() -> {
            JSONObject result = null;
            try {
                result = new JSONObject(PhoneMusic.heartRecommendations(this, exclusions, baseline, run.legacy));
            } catch (RuntimeException | JSONException failure) {
                Log.w(TAG, "Heart recommendations unavailable");
            }
            JSONObject response = result;
            worker.post(() -> receiveHeartBatch(run, currentEvidence, response));
            return null;
        });
        try {
            recommendationWorker.execute(run.request);
            if (run.awaitingTrack) emit("waiting");
        } catch (RejectedExecutionException unavailable) {
            receiveHeartBatch(run, currentEvidence, null);
        }
    }

    private void receiveHeartBatch(HeartPlayback run, String baseline, JSONObject response) {
        if (destroyed || heart != run) return;
        run.request = null;
        boolean hadCurrent = queue.hasCurrent();
        if (response != null && "ok".equals(response.optString("status"))
                && run.append(response.optJSONArray("results"), baseline)) {
            run.failures = 0;
            run.retryAfter = 0;
            run.error = "";
            if (run.awaitingTrack && (!hadCurrent || wantsPlay)) {
                if (hadCurrent) queue.next(false);
                run.awaitingTrack = false;
                commitQueueChange();
                selectQueueTrack(wantsPlay);
            } else {
                recordQueueEdit();
                prebufferHeartAudio(run);
            }
            return;
        }
        run.failures++;
        run.retryAfter = SystemClock.elapsedRealtime() + HEART_RETRY_MS;
        run.error = hadCurrent ? "暂时没有更多心动推荐" : "暂时无法获取心动推荐";
        if (run.awaitingTrack && wantsPlay) waitForHeartRetry();
        else if (run.awaitingTrack) emit("queue");
    }

    private void prebufferHeartAudio(HeartPlayback run) {
        PlaybackQueue.Track track = run.upcomingBatchStart();
        if (track == null || (heartAudio != null && heartAudio.track == track)) return;
        clearHeartAudio();
        heartAudio = new HeartAudioBuffer(run, track);
        resolveHeartAudio(heartAudio, "");
    }

    private boolean ownsHeartAudio(HeartAudioBuffer buffer) {
        return !destroyed && heartAudio == buffer && heart == buffer.session;
    }

    private void resolveHeartAudio(HeartAudioBuffer buffer, String failedUrl) {
        PlaybackQueue.Track track = buffer.track;
        buffer.attempt++;
        buffer.request = new FutureTask<>(() -> {
            String url;
            try {
                if (failedUrl.isEmpty()) {
                    String sourceUrl = PlayerPage.HOME + "api/proxy?id=" + track.id;
                    url = PhoneMusic.playbackUrl(this, sourceUrl, track.title, track.artist, track.album,
                            track.durationMs, track.alternateIds, track.preferredSourceId, track.preferredSourceVerifiedAt);
                } else url = PhoneMusic.nextPlaybackUrl(failedUrl);
            } catch (RuntimeException failure) {
                url = "";
            }
            String resolved = url;
            if (!Thread.currentThread().isInterrupted()) worker.post(() -> openHeartAudio(buffer, resolved));
            return null;
        });
        try {
            heartAudioWorker.execute(buffer.request);
            worker.postDelayed(buffer.timeout, HEART_BUFFER_PREPARE_MS);
        } catch (RejectedExecutionException ignored) {
            clearHeartAudio();
        }
    }

    private void openHeartAudio(HeartAudioBuffer buffer, String url) {
        if (!ownsHeartAudio(buffer)) return;
        buffer.request = null;
        if (url.isEmpty()) {
            clearHeartAudio();
            return;
        }
        buffer.url = url;
        MediaPlayer standby = new MediaPlayer();
        openDecoder(standby, url, heartAudioWorker, () -> ownsHeartAudio(buffer) && url.equals(buffer.url), () -> {
            buffer.player = standby;
            standby.setOnPreparedListener(player -> {
                if (!ownsHeartAudio(buffer) || buffer.player != player) return;
                buffer.request = new FutureTask<>(() -> {
                    JSONObject metadata = null;
                    try { metadata = PhoneMusic.playbackMetadata(url); }
                    catch (JSONException | RuntimeException unavailable) { /* handled below */ }
                    JSONObject result = metadata;
                    worker.post(() -> {
                        if (!ownsHeartAudio(buffer) || buffer.player != player) return;
                        buffer.request = null;
                        if (result == null || durationMismatch(result.optLong("expectedDurationMs"), player.getDuration())) {
                            heartAudioFailed(buffer);
                            return;
                        }
                        buffer.metadata = result;
                        buffer.readyAt = SystemClock.elapsedRealtime();
                        worker.removeCallbacks(buffer.timeout);
                        worker.postDelayed(buffer.timeout, HEART_BUFFER_KEEP_MS);
                    });
                    return null;
                });
                try { heartAudioWorker.execute(buffer.request); }
                catch (RejectedExecutionException busy) { clearHeartAudio(); }
            });
            standby.setOnErrorListener((player, what, extra) -> {
                if (ownsHeartAudio(buffer) && buffer.player == player) heartAudioFailed(buffer);
                return true;
            });
            standby.prepareAsync();
        }, () -> heartAudioFailed(buffer));
    }

    private void heartAudioFailed(HeartAudioBuffer buffer) {
        if (buffer.url.isEmpty() || buffer.attempt >= HEART_BUFFER_ATTEMPTS) {
            clearHeartAudio();
            return;
        }
        worker.removeCallbacks(buffer.timeout);
        MediaPlayer failed = buffer.player;
        buffer.player = null;
        buffer.metadata = null;
        String failedUrl = buffer.url;
        buffer.url = "";
        if (failed != null) failed.release();
        resolveHeartAudio(buffer, failedUrl);
    }

    private HeartAudioBuffer takeHeartAudio(PlaybackQueue.Track track, boolean autoplay) {
        HeartAudioBuffer buffer = heartAudio;
        if (buffer == null) return null;
        if (heart != buffer.session || track == null) {
            clearHeartAudio();
            return null;
        }
        if (track != buffer.track) {
            if (!queue.isUpcoming(buffer.track)) clearHeartAudio();
            return null;
        }
        if (!autoplay || buffer.metadata == null || buffer.player == null
                || (buffer.metadata != null && SystemClock.elapsedRealtime() - buffer.readyAt >= HEART_BUFFER_KEEP_MS)) {
            clearHeartAudio();
            return null;
        }
        heartAudio = null;
        worker.removeCallbacks(buffer.timeout);
        return buffer;
    }

    private void clearHeartAudio() {
        HeartAudioBuffer buffer = heartAudio;
        if (buffer == null) return;
        heartAudio = null;
        worker.removeCallbacks(buffer.timeout);
        if (buffer.request != null) {
            buffer.request.cancel(true);
            heartAudioWorker.purge();
        }
        if (buffer.player != null) buffer.player.release();
    }

    private final Runnable heartRetry = this::requestHeartBatch;

    private void waitForHeartRetry() {
        if (heart.failures < 2) {
            worker.removeCallbacks(heartRetry);
            worker.postDelayed(heartRetry, Math.max(0, heart.retryAfter - SystemClock.elapsedRealtime()));
            emit("waiting");
        } else {
            wantsPlay = buffering = false;
            emit("queue");
            updateSession();
            idle.run();
        }
    }

    private void retryHeart() {
        heart.failures = heart.unplayable = 0;
        heart.retryAfter = 0;
        heart.error = "";
        worker.removeCallbacks(heartRetry);
        playOnWorker();
    }

    private boolean waitForHeartTrack() {
        if (heart == null) return false;
        lastPosition = position();
        cancelStartup();
        releaseDecoder();
        heart.awaitingTrack = true;
        ended = !source.isEmpty();
        buffering = true;
        wantsPlay = true;
        if (heart.request != null) emit("waiting");
        else if (heart.failures >= 2 || SystemClock.elapsedRealtime() < heart.retryAfter) waitForHeartRetry();
        else requestHeartBatch();
        updateSession();
        return true;
    }

    private void cacheFavoritesSnapshot() {
        try {
            favoritesSnapshot = new JSONObject().put("revision", favoritesRevision)
                    .put("initialized", favorites.isInitialized()).put("songs", favorites.snapshot());
        } catch (JSONException impossible) { throw new AssertionError(impossible); }
    }

    private void syncCurrentFavorite() {
        PlaybackQueue.Track track = queue.current();
        currentFavorite = track != null && favorites.contains(track.displayCopy());
    }

    private void favoriteChanged(String event) {
        favoritesRevision++;
        cacheFavoritesSnapshot();
        favoritesStore.edit().putString(FAVORITES_KEY, favoritesSnapshot.toString()).apply();
        syncCurrentFavorite();
        updateSession();
        emit(event);
    }

    private void setCurrentFavorite(boolean selected) {
        if (destroyed || !canFavoriteCurrent() || currentFavorite == selected) return;
        if (favorites.toggle(queue.current().displayCopy()) != null) favoriteChanged("favorites");
    }

    private boolean skipOnWorker(boolean previous, boolean completion) {
        return skipOnWorker(previous, completion, false);
    }

    private boolean skipOnWorker(boolean previous, boolean completion, boolean skipRestart) {
        if (destroyed) return false;
        if (!queue.isInitialized()) {
            if (heart != null) return !previous && waitForHeartTrack();
            if (!completion) emit(previous ? "previoustrack" : "nexttrack");
            return false;
        }
        PlaybackQueue.Action action = previous ? queue.previous(skipRestart ? 0 : position()) : queue.next(completion);
        if (heart != null) {
            if (action == PlaybackQueue.Action.NONE && !previous) return waitForHeartTrack();
            if (heart.awaitingTrack && action == PlaybackQueue.Action.RESTART) {
                heart.awaitingTrack = false;
                commitQueueChange();
                selectQueueTrack(true);
                return true;
            }
            if (action != PlaybackQueue.Action.NONE) heart.awaitingTrack = false;
        }
        continuous = completion || (continuous && consecutiveFailures > 0);
        return applyQueueAction(action, true, completion);
    }

    private boolean applyQueueAction(PlaybackQueue.Action action, boolean autoplay, boolean completion) {
        switch (action) {
            case UPDATE:
                recordQueueEdit();
                return true;
            case LOAD:
                commitQueueChange();
                selectQueueTrack(autoplay);
                return true;
            case PLAY:
                if (!wantsPlay) playOnWorker();
                return true;
            case RESTART:
                if (!completion) {
                    sampleListening(false);
                    listeningStats.select(queue.current(), false);
                }
                seekOnWorker(0);
                if (completion && wantsPlay) playOnWorker();
                return true;
            case CLEAR:
                clearSelectedQueue();
                return true;
            case FULL:
                emit("queuefull");
                return false;
            default:
                return false;
        }
    }

    private void recordQueueEdit() {
        if (queue.hasCurrent()) queue.setPositionMs(position());
        commitQueueChange();
        emit("queue");
    }

    private void clearSelectedQueue() {
        commitQueueChange();
        ticket = activeTicket = UUID.randomUUID().toString();
        clearOnWorker("clear");
    }

    private void commitQueueChange() {
        queueRevision++;
        cacheQueueSnapshot();
        persistQueue();
    }

    private void cacheQueueSnapshot() {
        queueSnapshot = heart == null ? queue.snapshot() : queue.currentOnlySnapshot();
        try {
            queueSnapshot.put("revision", queueRevision);
            queueSnapshot.remove("shuffleHistory");
        } catch (JSONException impossible) { throw new AssertionError(impossible); }
    }

    private void persistQueue() {
        if (heart != null || !queue.isInitialized()) return;
        persistNormalQueue(queue);
        lastQueueSaveAt = SystemClock.elapsedRealtime();
    }

    private void persistNormalQueue(PlaybackQueue normalQueue) {
        queueStore.edit().putString(QUEUE_KEY, normalQueue.snapshot().toString()).apply();
    }

    private void saveProgress(boolean force) {
        if (!queue.hasCurrent()) return;
        long oldPosition = queue.positionMs();
        queue.setPositionMs(position());
        if (force || (queue.positionMs() != oldPosition
                && SystemClock.elapsedRealtime() - lastQueueSaveAt >= SAVE_PROGRESS_MS)) persistQueue();
    }

    private void selectQueueTrack(boolean autoplay) {
        selectQueueTrack(autoplay, UUID.randomUUID().toString());
    }

    private void selectQueueTrack(boolean autoplay, String selectionTicket) {
        PlaybackQueue.Track track = queue.current();
        if (track == null) return;
        String url = PlayerPage.HOME + "api/proxy?id=" + track.id;
        selectTrack(url, track.title, track.artist, track.album, track.thumbnail, track.durationMs, track.alternateIds,
                track.preferredSourceId, track.preferredSourceVerifiedAt, selectionTicket, queue.positionMs(), autoplay, track);
        if (autoplay) playOnWorker();
        else idle.run();
    }

    public void load(String url, String name, String performer, String albumName, long durationMs, String alternates,
                     String preferred, long verifiedAt, String request) {
        worker.post(() -> {
            if (destroyed || queue.isInitialized()) return;
            selectTrack(url, name, performer, albumName, "", durationMs, alternates, preferred, verifiedAt,
                    request, 0, false, null);
            loadOnWorker();
        });
    }

    private void selectTrack(String url, String name, String performer, String albumName, String thumbnail,
                             long durationMs, String alternates, String preferred, long verifiedAt, String request,
                             long positionMs, boolean autoplay, PlaybackQueue.Track queueTrack) {
        cancelStartup();
        if (autoplay) beginStartup();
        HeartAudioBuffer buffered = takeHeartAudio(queueTrack, autoplay && positionMs == 0);
        releaseDecoder();
        if (!ticket.equals(request)) listeningStats.select(queueTrack, autoplay);
        ticket = activeTicket = request;
        source = url;
        alternateIds = alternates;
        preferredSourceId = preferred;
        preferredSourceVerifiedAt = verifiedAt;
        title = name;
        artist = performer;
        album = albumName;
        recordingDurationMs = durationMs;
        playbackUrl = playbackError = "";
        sourceAttempt = 1;
        failedWhilePaused = ended = buffering = resumeOnGain = false;
        wantsPlay = autoplay;
        pendingSeek = positionMs > 0 ? positionMs : -1;
        lastPosition = positionMs;
        syncCurrentFavorite();
        loadArtwork(Uri.parse(url).getQueryParameter("id"), thumbnail);
        if (buffered != null) {
            decoder = buffered.player;
            playbackUrl = buffered.url;
            sourceAttempt = buffered.attempt;
            prepared = buffered.metadata != null;
            attachDecoderListeners(decoder);
            if (prepared) {
                attribution = buffered.metadata.optJSONObject("attribution");
                emitDecoderReady();
            } else emit("waiting");
        } else emit(autoplay ? "waiting" : "load");
        if (!destroyed) updateSession();
    }

    public void play() { worker.post(this::playOnWorker); }
    public void pause() { worker.post(() -> pauseOnWorker(false)); }
    public void clear(String request) {
        worker.post(() -> {
            if (destroyed || queue.isInitialized()) return;
            ticket = activeTicket = request;
            clearOnWorker("clear");
        });
    }
    public void networkChanged(Runnable done) {
        worker.post(() -> {
            if (destroyed) return;
            clearHeartAudio();
            clearArtwork();
            artworkCache.evictAll();
            if (queue.hasCurrent()) {
                saveProgress(true);
                selectQueueTrack(false, ticket);
            } else clearOnWorker("disconnect");
            main.post(done);
        });
    }
    public void seek(double seconds) {
        if (Double.isFinite(seconds)) worker.post(() -> seekOnWorker(Math.max(0, (long)(seconds * 1000))));
    }

    private void clearOnWorker(String event) {
        clearHeartAudio();
        resetCurrent();
        releaseFocus();
        if (foreground) {
            stopForeground(STOP_FOREGROUND_REMOVE);
            foreground = false;
        }
        showNotification = false;
        notifications.cancel(NOTICE);
        stopSelf();
        updateSession();
        emit(event);
    }

    private void resetCurrent() {
        cancelStartup();
        releaseDecoder();
        listeningStats.select(null, false);
        clearArtwork();
        wantsPlay = ended = buffering = resumeOnGain = false;
        pendingSeek = -1;
        source = title = artist = album = playbackUrl = alternateIds = preferredSourceId = "";
        playbackError = "";
        currentFavorite = false;
        preferredSourceVerifiedAt = 0;
        recordingDurationMs = 0;
        failedWhilePaused = false;
        lastPosition = 0;
    }

    private void loadOnWorker() {
        releaseDecoder();
        sourceAttempt = 1;
        failedWhilePaused = false;
        beginStartup();
        if (wantsPlay) emit("waiting");
        String selected = source, name = title, performer = artist, record = album;
        String alternatives = alternateIds, preferred = preferredSourceId;
        long length = recordingDurationMs, verified = preferredSourceVerifiedAt, endMs = startup.deadlineMs();
        resolve(() -> PhoneMusic.playbackUrl(this, selected, name, performer, record, length,
                alternatives, preferred, verified, endMs), this::prepareSource);
    }

    private void beginStartup() {
        if (startup.active()) return;
        startup.begin();
        worker.postDelayed(startupTimeout, startup.remaining());
    }

    private void cancelStartup() {
        startup.cancel();
        opening = false;
        worker.removeCallbacks(startupTimeout);
        worker.removeCallbacks(sourceTimedOut);
        if (resolving != null) {
            resolving.cancel(true);
            resolver.remove(resolving);
            resolving = null;
        }
    }

    private boolean expired() {
        if (!startup.expired()) return false;
        failRecording();
        return true;
    }

    private <T> void resolve(java.util.concurrent.Callable<T> query, java.util.function.Consumer<T> accept) {
        long owner = startup.nextRequest();
        resolving = new FutureTask<>(() -> {
            T value = null;
            try { value = query.call(); } catch (Exception unavailable) { /* handled on playback thread */ }
            T result = value;
            worker.post(() -> {
                if (destroyed || !startup.owns(owner)) return;
                resolving = null;
                if (!expired()) accept.accept(result);
            });
            return null;
        });
        try { resolver.execute(resolving); }
        catch (RejectedExecutionException busy) { resolving = null; failRecording(); }
    }

    static boolean durationMismatch(long expected, long actual) {
        return expected > 0 && actual > 0 && Math.abs(actual - expected) > 2000;
    }

    private void prepareSource(String nextUrl) {
        if (nextUrl == null || nextUrl.isEmpty()) { failRecording(); return; }
        playbackUrl = nextUrl;
        MediaPlayer created = new MediaPlayer();
        long owner = startup.request();
        opening = true;
        watchSource();
        emit(wantsPlay ? "waiting" : "load");
        openDecoder(created, nextUrl, resolver, () -> startup.owns(owner) && !expired(), () -> {
            opening = false;
            decoder = created;
            attachDecoderListeners(created);
            created.prepareAsync();
            updateSession();
        }, this::sourceFailed);
    }

    // Construct on the playback looper for listener affinity. The opener owns
    // the instance until setDataSource returns, including after cancellation.
    private void openDecoder(MediaPlayer player, String url, ThreadPoolExecutor pool,
                             java.util.function.BooleanSupplier current, Runnable ready, Runnable failed) {
        try {
            pool.execute(() -> {
                boolean opened = false;
                try {
                    if (!destroyed) {
                        player.setAudioAttributes(attributes);
                        player.setWakeMode(this, PowerManager.PARTIAL_WAKE_LOCK);
                        player.setDataSource(url);
                        opened = true;
                    }
                } catch (Exception unavailable) { /* report on the playback looper */ }
                boolean success = opened;
                if (destroyed || !worker.post(() -> {
                    if (destroyed || !current.getAsBoolean()) { player.release(); return; }
                    if (!success) { player.release(); failed.run(); return; }
                    try { ready.run(); } catch (RuntimeException failure) { failed.run(); }
                })) player.release();
            });
        } catch (RejectedExecutionException busy) {
            player.release();
            failed.run();
        }
    }

    private void emitDecoderReady() {
        emit("loadedmetadata");
        emit("durationchange");
        emit("canplay");
    }

    private void attachDecoderListeners(MediaPlayer created) {
        created.setOnPreparedListener(p -> {
            if (!ownsDecoder(p)) return;
            final String currentUrl = playbackUrl;
            resolve(() -> PhoneMusic.playbackMetadata(currentUrl), metadata -> {
                if (!ownsDecoder(p)) return;
                if (metadata == null || durationMismatch(metadata.optLong("expectedDurationMs"), p.getDuration())) {
                    sourceFailed();
                    return;
                }
                attribution = metadata.optJSONObject("attribution");
                worker.removeCallbacks(sourceTimedOut);
                prepared = true;
                if (pendingSeek >= 0) {
                    if (duration() > 0) seekOnWorker(pendingSeek);
                    else {
                        pendingSeek = -1;
                        lastPosition = position();
                        saveProgress(true);
                    }
                }
                if (!ownsDecoder(p)) return;
                emitDecoderReady();
                if (wantsPlay) playOnWorker();
                else { cancelStartup(); updateSession(); }
            });
        });
        created.setOnSeekCompleteListener(p -> {
            if (!ownsDecoder(p) || decoderSeek < 0) return;
            long finishedSeek = decoderSeek;
            decoderSeek = -1;
            if (pendingSeek >= 0 && pendingSeek != finishedSeek) {
                seekDecoder();
                return;
            }
            pendingSeek = -1;
            lastPosition = position();
            saveProgress(true);
            emit("seeked");
            updateSession();
        });
        created.setOnInfoListener((p, what, extra) -> {
            if (ownsDecoder(p) && (what == MediaPlayer.MEDIA_INFO_BUFFERING_START
                    || what == MediaPlayer.MEDIA_INFO_BUFFERING_END)) {
                sampleListening(false);
                listeningStats.discontinuity();
                buffering = what == MediaPlayer.MEDIA_INFO_BUFFERING_START;
                worker.removeCallbacks(sourceTimedOut);
                if (buffering && wantsPlay) watchSource();
                emit(buffering ? "waiting" : "canplay");
                updateSession();
            }
            return false;
        });
        created.setOnCompletionListener(p -> {
            if (!ownsDecoder(p)) return;
            sampleListening(true);
            listeningStats.complete();
            if (heart != null) heart.unplayable = 0;
            ended = true;
            worker.removeCallbacks(tick);
            worker.removeCallbacks(sourceTimedOut);
            if (heart != null && !wantsPlay) {
                heart.awaitingTrack = true;
                emit("ended");
                updateSession();
                return;
            }
            if (skipOnWorker(false, true)) return;
            wantsPlay = false;
            pendingSeek = lastPosition = 0;
            saveProgress(true);
            emit("ended");
            updateSession();
            if (queue.isInitialized()) idle.run();
            else worker.postDelayed(idle, 2000);
        });
        created.setOnErrorListener((p, what, extra) -> {
            if (ownsDecoder(p)) sourceFailed();
            return true;
        });
    }

    private boolean ownsDecoder(MediaPlayer player) {
        return !destroyed && player == decoder && ticket.equals(activeTicket);
    }

    private final Runnable sourceTimedOut = this::sourceFailed;

    private void watchSource() {
        worker.removeCallbacks(sourceTimedOut);
        if (!startup.active()) worker.postDelayed(sourceTimedOut, SOURCE_TIMEOUT_MS);
        else if (sourceAttempt == 1 && !playbackUrl.isEmpty()) {
            worker.postDelayed(sourceTimedOut, Math.max(1, startup.remaining() / 2));
        }
    }

    private void sourceFailed() {
        if (destroyed || !ticket.equals(activeTicket)) return;
        if (pendingSeek < 0) pendingSeek = Math.max(lastPosition, position());
        releaseDecoder();
        buffering = false;
        if (!wantsPlay) {
            failedWhilePaused = true;
            emit("pause");
            updateSession();
            return;
        }
        if (expired()) return;
        beginStartup();
        opening = false;
        String previous = playbackUrl;
        sourceAttempt++;
        emit("waiting");
        long endMs = startup.deadlineMs();
        resolve(() -> PhoneMusic.nextPlaybackUrl(previous, endMs), this::prepareSource);
    }

    private void failRecording() {
        cancelStartup();
        boolean skipHeart = heart != null && wantsPlay && ++heart.unplayable < 5;
        if (skipHeart && skipOnWorker(false, false)) { emit("skippedfailed"); return; }
        if (heart == null && continuous && wantsPlay && ++consecutiveFailures < 3
                && queue.remaining() > 0 && skipOnWorker(false, false)) { emit("skippedfailed"); return; }
        fail("暂时无法播放这首歌");
    }

    private void playOnWorker() {
        if (destroyed || !ticket.equals(activeTicket)) return;
        if (heart != null && heart.awaitingTrack) {
            if (queue.hasCurrent() && queue.remaining() > 0) {
                heart.awaitingTrack = false;
                applyQueueAction(queue.next(false), true, false);
            } else {
                if (heart.failures >= 2) {
                    heart.failures = 0;
                    heart.retryAfter = 0;
                }
                waitForHeartTrack();
            }
            return;
        }
        if (source.isEmpty()) return;
        try {
            worker.removeCallbacks(idle);
            wantsPlay = true;
            if (!playbackError.isEmpty()) { continuous = false; consecutiveFailures = 0; }
            if (ended) {
                seekOnWorker(0);
                if (!wantsPlay) return;
            }
            playbackError = "";
            updateSession();
            if (!foreground) {
                startForeground(NOTICE, notification());
                foreground = showNotification = true;
                startService(new Intent(this, PlaybackService.class));
                NotificationChannel channel = notifications.getNotificationChannel(CHANNEL);
                if (channel != null && channel.getImportance() == NotificationManager.IMPORTANCE_NONE) {
                    Log.w(TAG, "The music playback notification channel is blocked");
                }
            }
            if (!hasFocus) {
                hasFocus = manager.requestAudioFocus(focus) == AudioManager.AUDIOFOCUS_REQUEST_GRANTED;
            }
            if (!hasFocus) { pauseOnWorker(false); return; }
            if (failedWhilePaused) {
                failedWhilePaused = false;
                sourceFailed();
                return;
            }
            if (expired()) return;
            if (decoder == null) {
                if (resolving == null && !opening) loadOnWorker();
                return;
            }
            if (prepared) {
                try {
                    float volume = ducked ? .2f : 1f;
                    decoder.setVolume(volume, volume);
                    decoder.start();
                    cancelStartup();
                    consecutiveFailures = 0;
                } catch (IllegalStateException mediaFailure) {
                    sourceFailed();
                    return;
                }
                lastProgressAt = SystemClock.elapsedRealtime();
                worker.removeCallbacks(tick);
                worker.post(tick);
                emit("play");
            } else {
                watchSource();
                emit("waiting");
            }
            updateSession();
        } catch (RuntimeException failure) {
            Log.w(TAG, "Failed to enter or continue foreground playback", failure);
            fail();
        }
    }

    private void pauseOnWorker(boolean transientLoss) {
        if (destroyed || (source.isEmpty() && heart == null)) return;
        sampleListening(false);
        listeningStats.discontinuity();
        listeningStats.flush();
        resumeOnGain = transientLoss && wantsPlay;
        wantsPlay = false;
        if (startup.active()) {
            cancelStartup();
            if (!prepared) releaseDecoder();
        }
        buffering = false;
        if (decoderPlaying()) decoder.pause();
        worker.removeCallbacks(tick);
        worker.removeCallbacks(sourceTimedOut);
        worker.removeCallbacks(heartRetry);
        saveProgress(true);
        emit("pause");
        updateSession();
        if (!resumeOnGain) idle.run();
    }

    private void seekOnWorker(long millis) {
        if (destroyed || source.isEmpty()) return;
        long durationMs = duration();
        if (prepared && durationMs <= 0 && millis > 0) return;
        sampleListening(false);
        listeningStats.discontinuity();
        ended = false;
        lastProgressAt = SystemClock.elapsedRealtime();
        pendingSeek = Math.max(0, Math.min(millis, durationMs > 0 ? durationMs : 86_400_000L));
        saveProgress(true);
        if (!prepared) {
            emit("seeked");
            updateSession();
        } else if (durationMs > 0) {
            seekDecoder();
        } else {
            // Restart an unknown-length stream by reopening it at the beginning.
            loadOnWorker();
        }
    }

    private void seekDecoder() {
        if (decoderSeek >= 0) return;
        decoderSeek = pendingSeek;
        try { decoder.seekTo(decoderSeek, MediaPlayer.SEEK_CLOSEST); }
        catch (IllegalStateException failure) { sourceFailed(); }
    }

    private void focusChanged(int change) {
        if (change == AudioManager.AUDIOFOCUS_GAIN) {
            if (!hasFocus) return;
            ducked = false;
            if (prepared) decoder.setVolume(1f, 1f);
            if (resumeOnGain) { resumeOnGain = false; playOnWorker(); }
        } else if (change == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK) {
            ducked = true;
            if (prepared) decoder.setVolume(.2f, .2f);
        } else if (change == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT) {
            if (wantsPlay) pauseOnWorker(true);
        } else if (change == AudioManager.AUDIOFOCUS_LOSS) pauseOnWorker(false);
    }

    private final Runnable tick = new Runnable() {
        @Override public void run() {
            if (!wantsPlay || !prepared || destroyed) return;
            sampleListening(false);
            long now = SystemClock.elapsedRealtime();
            long current = position();
            if (current != lastPosition) lastProgressAt = now;
            else if (now - lastProgressAt >= SOURCE_TIMEOUT_MS) {
                sourceFailed();
                return;
            }
            lastPosition = current;
            if (heart != null && heart.failures < 2 && heart.nearingBatchEnd()) requestHeartBatch();
            saveProgress(false);
            emit("timeupdate");
            worker.postDelayed(this, 500);
        }
    };
    private final Runnable idle = () -> {
        if (wantsPlay || resumeOnGain) return;
        releaseFocus();
        if (foreground) {
            stopForeground(STOP_FOREGROUND_DETACH);
            foreground = false;
            if (!queue.isInitialized()) stopSelf();
        }
    };

    private void releaseFocus() {
        ducked = false;
        if (!hasFocus) return;
        hasFocus = false;
        manager.abandonAudioFocusRequest(focus);
    }

    private long position() {
        if (pendingSeek >= 0) return pendingSeek;
        if (prepared) {
            try { return Math.max(0, decoder.getCurrentPosition()); }
            catch (IllegalStateException ignored) { }
        }
        return lastPosition;
    }

    private long duration() {
        if (prepared) {
            try { return Math.max(0, decoder.getDuration()); }
            catch (IllegalStateException ignored) { }
        }
        return recordingDurationMs;
    }

    private boolean decoderPlaying() {
        if (!prepared) return false;
        try { return decoder.isPlaying(); }
        catch (IllegalStateException ignored) { return false; }
    }

    private void sampleListening(boolean completing) {
        boolean audible = prepared && wantsPlay && !buffering && pendingSeek < 0 && decoderSeek < 0
                && (completing || decoderPlaying());
        listeningStats.sample(SystemClock.elapsedRealtime(), audible ? position() : 0,
                audible ? duration() : 0, audible);
    }

    private void emit(String event) {
        final String eventTicket = ticket;
        JSONObject state = new JSONObject();
        try {
            double seconds = position() / 1000.0;
            state.put("ticket", eventTicket).put("src", source).put("currentTime", seconds)
                .put("duration", duration() / 1000.0)
                .put("paused", !wantsPlay).put("readyState", prepared ? (buffering ? 2 : 4) : 0)
                .put("canNext", heart != null || queue.hasNextTrack())
                .put("phase", !playbackError.isEmpty() ? "failed" : !wantsPlay ? "paused"
                        : startup.active() ? (sourceAttempt > 1 ? "switching" : "connecting")
                        : buffering ? "buffering" : "playing")
                .put("ended", ended).put("message", playbackError).put("sourceAttempt", sourceAttempt)
                .put("attribution", attribution);
            boolean heartLoading = heart != null && heart.awaitingTrack
                    && (heart.request != null || (wantsPlay && heart.failures < 2));
            state.put("heartMode", heart != null).put("heartLoading", heartLoading)
                    .put("heartError", heart != null && heart.awaitingTrack && !heartLoading ? heart.error : "");
            if (queueSnapshot != null) {
                JSONObject snapshot = new JSONObject(queueSnapshot, QUEUE_SNAPSHOT_KEYS);
                snapshot.put("position", queue.hasCurrent() ? seconds : 0);
                state.put("queueState", snapshot);
            }
            if (favoritesSnapshot != null) state.put("favoritesState", favoritesSnapshot);
        } catch (JSONException impossible) { throw new AssertionError(impossible); }
        main.post(() -> {
            if (destroyed || !eventTicket.equals(activeTicket)) return;
            status = state;
            if (listener != null) listener.onEvent(event);
        });
    }

    private void clearArtwork() {
        artworkGeneration++;
        if (artworkRequest != null) {
            artworkRequest.cancel(true);
            artworkWorker.remove(artworkRequest);
            artworkRequest = null;
        }
        artwork = null;
        artworkKey = "";
    }

    private void loadArtwork(String trackId, String thumbnail) {
        String key = trackId + "\n" + thumbnail;
        if (key.equals(artworkKey)) return;
        clearArtwork();
        if (trackId == null || destroyed) return;
        artworkKey = key;
        artwork = artworkCache.get(key);
        if (artwork != null) return;

        long generation = artworkGeneration;
        Context context = getApplicationContext();
        artworkRequest = new FutureTask<>(() -> {
            Bitmap image = PlaybackArtwork.load(context, trackId, thumbnail);
            if (destroyed || Thread.currentThread().isInterrupted()) return;
            worker.post(() -> {
                // A cancelled network read can finish after the queue has changed.
                if (destroyed || generation != artworkGeneration) return;
                artworkRequest = null;
                if (image != null) {
                    artwork = image;
                    artworkCache.put(key, image);
                    updateSession();
                }
            });
        }, null);
        artworkWorker.execute(artworkRequest);
    }

    private void updateSession() {
        if (destroyed) return;
        if (source.isEmpty()) {
            session.setActive(false);
            session.setMetadata(null);
            session.setPlaybackState(null);
            if (showNotification && heart != null) notifications.notify(NOTICE, notification());
            return;
        }
        MediaMetadata.Builder metadata = new MediaMetadata.Builder()
            .putString(MediaMetadata.METADATA_KEY_MEDIA_ID, Uri.parse(source).getQueryParameter("id"))
            .putString(MediaMetadata.METADATA_KEY_TITLE, title)
            .putString(MediaMetadata.METADATA_KEY_ARTIST, artist)
            .putString(MediaMetadata.METADATA_KEY_DISPLAY_TITLE, title)
            .putString(MediaMetadata.METADATA_KEY_DISPLAY_SUBTITLE, artist);
        if (!album.isEmpty()) {
            metadata.putString(MediaMetadata.METADATA_KEY_ALBUM, album);
            metadata.putString(MediaMetadata.METADATA_KEY_DISPLAY_DESCRIPTION, album);
        }
        if (artwork != null) metadata.putBitmap(MediaMetadata.METADATA_KEY_ALBUM_ART, artwork);
        long durationMs = duration();
        if (durationMs > 0) metadata.putLong(MediaMetadata.METADATA_KEY_DURATION, durationMs);
        session.setMetadata(metadata.build());
        int state = wantsPlay ? (!buffering && decoderPlaying()
            ? PlaybackState.STATE_PLAYING : PlaybackState.STATE_BUFFERING)
            : PlaybackState.STATE_PAUSED;
        long actions = PlaybackState.ACTION_PLAY | PlaybackState.ACTION_PAUSE | PlaybackState.ACTION_PLAY_PAUSE
            | PlaybackState.ACTION_SKIP_TO_NEXT | PlaybackState.ACTION_SKIP_TO_PREVIOUS;
        if (prepared && durationMs > 0) actions |= PlaybackState.ACTION_SEEK_TO;
        PlaybackState.Builder playback = new PlaybackState.Builder().setActions(actions)
                .setState(state, position(), state == PlaybackState.STATE_PLAYING ? 1f : 0f);
        if (canFavoriteCurrent()) {
            playback.addCustomAction(mediaFavoriteAction(favoriteAction()), favoriteLabel(), favoriteIcon());
        }
        session.setPlaybackState(playback.build());
        session.setActive(queue.hasCurrent() || decoder != null);
        if (showNotification) notifications.notify(NOTICE, notification());
    }

    private PendingIntent command(String action) {
        Intent intent = new Intent(this, PlaybackService.class).setAction(action)
            .setData(Uri.fromParts("music-playback", ticket, null));
        return PendingIntent.getService(this, 0, intent, PendingIntent.FLAG_IMMUTABLE);
    }

    private boolean canFavoriteCurrent() { return favorites.isInitialized() && queue.hasCurrent(); }

    private String favoriteAction() { return currentFavorite ? FAVORITE_REMOVE : FAVORITE_ADD; }

    private String mediaFavoriteAction(String action) { return action + ":" + ticket; }

    private String favoriteLabel() { return currentFavorite ? "取消收藏" : "收藏"; }

    private int favoriteIcon() { return currentFavorite ? R.drawable.ic_favorite_filled : R.drawable.ic_favorite_outline; }
    private Notification notification() {
        Notification.Builder builder = new Notification.Builder(this, CHANNEL)
            .setSmallIcon(android.R.drawable.ic_media_play)
            .setContentTitle(source.isEmpty() && heart != null ? "心动模式" : title).setContentText(artist)
            .setContentIntent(openPlayer)
            .setVisibility(Notification.VISIBILITY_PUBLIC).setOnlyAlertOnce(true).setOngoing(wantsPlay)
            .setStyle(new Notification.MediaStyle().setMediaSession(session.getSessionToken())
                .setShowActionsInCompactView(0, 1, 2))
            .addAction(android.R.drawable.ic_media_previous, "上一首", command("previous"))
            .addAction(wantsPlay ? android.R.drawable.ic_media_pause : android.R.drawable.ic_media_play,
                wantsPlay ? "暂停" : "播放", command(wantsPlay ? "pause" : "play"))
            .addAction(android.R.drawable.ic_media_next, "下一首", command("next"));
        if (canFavoriteCurrent()) builder.addAction(favoriteIcon(), favoriteLabel(), command(favoriteAction()));
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            builder.setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE);
        }
        if (!album.isEmpty()) builder.setSubText(album);
        if (artwork != null) builder.setLargeIcon(artwork);
        return builder.build();
    }

    private void fail() {
        fail("");
    }

    private void fail(String message) {
        cancelStartup();
        releaseDecoder();
        listeningStats.failure();
        playbackError = message.isEmpty() ? "播放失败，请重试" : message;
        wantsPlay = ended = buffering = resumeOnGain = false;
        if (pendingSeek < 0) pendingSeek = lastPosition;
        saveProgress(true);
        emit("error");
        updateSession();
        idle.run();
    }
    private void releaseDecoder() {
        sampleListening(false);
        listeningStats.discontinuity();
        listeningStats.flush();
        worker.removeCallbacks(tick);
        worker.removeCallbacks(idle);
        worker.removeCallbacks(sourceTimedOut);
        prepared = false;
        decoderSeek = -1;
        attribution = null;
        if (decoder != null) { decoder.release(); decoder = null; }
    }
    @Override public void onDestroy() {
        destroyed = true;
        listener = null;
        unregisterReceiver(noisy);
        resolver.shutdown();
        artworkWorker.shutdownNow();
        recommendationWorker.shutdownNow();
        heartAudioWorker.shutdown();
        worker.removeCallbacks(heartRetry);
        worker.removeCallbacks(startupTimeout);
        worker.post(() -> {
            clearHeartAudio();
            saveProgress(true);
            clearArtwork();
            artworkCache.evictAll();
            releaseDecoder();
            releaseFocus();
            session.release();
            thread.quitSafely();
        });
        stopForeground(STOP_FOREGROUND_REMOVE);
        notifications.cancel(NOTICE);
        super.onDestroy();
    }
}
