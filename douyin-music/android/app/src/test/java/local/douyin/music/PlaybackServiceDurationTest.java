package local.douyin.music;

import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

public final class PlaybackServiceDurationTest {
    @Test public void unknownDurationDoesNotRejectTheRecording() {
        assertFalse(PlaybackService.durationMismatch(180_000, -1));
        assertFalse(PlaybackService.durationMismatch(180_000, 0));
        assertFalse(PlaybackService.durationMismatch(0, 202_000));
    }

    @Test public void knownDurationStillRejectsADifferentRecording() {
        assertFalse(PlaybackService.durationMismatch(180_000, 182_000));
        assertTrue(PlaybackService.durationMismatch(180_000, 182_001));
        assertTrue(PlaybackService.durationMismatch(180_000, 177_999));
    }
}
