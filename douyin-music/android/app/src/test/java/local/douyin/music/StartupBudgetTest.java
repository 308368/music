package local.douyin.music;

import java.util.concurrent.atomic.AtomicLong;
import org.junit.Test;
import static org.junit.Assert.*;

public final class StartupBudgetTest {
    private final AtomicLong clock = new AtomicLong(100);
    private final StartupBudget budget = new StartupBudget(clock::get, 9000);

    @Test public void fallbackCanFinishOnlyWithinOriginalDeadline() {
        budget.begin();
        long first = budget.nextRequest();
        clock.addAndGet(4500);
        budget.begin();
        long fallback = budget.nextRequest();
        assertFalse(budget.owns(first));
        assertTrue(budget.owns(fallback));
        assertEquals(4500, budget.remaining());
        clock.addAndGet(4499);
        assertFalse(budget.expired());
        clock.incrementAndGet();
        assertTrue(budget.expired());
    }

    @Test public void pauseAndNewSelectionRejectLateResult() {
        budget.begin();
        long songA = budget.nextRequest();
        budget.cancel();
        clock.addAndGet(15000);
        assertFalse(budget.expired());
        assertFalse(budget.owns(songA));
        budget.begin();
        long songB = budget.nextRequest();
        assertFalse(budget.owns(songA));
        assertTrue(budget.owns(songB));
        assertEquals(9000, budget.remaining());
    }

    @Test public void successfulStartDisarmsDeadlineForLongPlayback() {
        budget.begin();
        budget.nextRequest();
        clock.addAndGet(400);
        budget.cancel();
        clock.addAndGet(180000);
        assertFalse(budget.active());
        assertFalse(budget.expired());
    }
}
