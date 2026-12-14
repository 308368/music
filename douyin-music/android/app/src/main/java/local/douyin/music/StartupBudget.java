package local.douyin.music;

import java.util.function.LongSupplier;

/** Owned by the playback looper. Candidates share one monotonic deadline. */
final class StartupBudget {
    private final LongSupplier now;
    private final long limitMs;
    private long deadline, generation;
    private boolean active;

    StartupBudget(LongSupplier now, long limitMs) {
        this.now = now;
        this.limitMs = limitMs;
    }

    void begin() {
        if (active) return;
        active = true;
        deadline = now.getAsLong() + limitMs;
    }

    long deadlineMs() { return deadline; }
    boolean active() { return active; }
    long remaining() { return active ? Math.max(0, deadline - now.getAsLong()) : 0; }
    boolean expired() { return active && remaining() == 0; }
    long nextRequest() { return ++generation; }
    long request() { return generation; }
    boolean owns(long owner) { return owner == generation; }

    void cancel() {
        generation++;
        active = false;
    }
}
