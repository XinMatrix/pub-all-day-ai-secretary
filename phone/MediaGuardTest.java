package top.xinmatrix.secretarylab;

/** S14 pure-JVM tests for the media-playback false-wake guard. */
public class MediaGuardTest {
    static void check(boolean ok, String what) {
        if (!ok) throw new AssertionError(what);
    }

    public static void main(String[] args) {
        MediaGuard guard = new MediaGuard();
        // Media active: suppress keyword wakes, hold for HOLD_MS after it stops.
        check(guard.feed(true, false, false, 1000), "suppress while music active");
        check(guard.feed(false, false, false, 1000 + MediaGuard.HOLD_MS - 1), "hold covers TTS tail");
        check(!guard.feed(false, false, false, 1000 + MediaGuard.HOLD_MS), "hold expires");
        check(guard.suppressedCount() == 1, "count one episode");
        // Repeated active frames extend the window without recounting episodes.
        guard.feed(true, false, false, 5000);
        guard.feed(true, false, false, 5500);
        check(!guard.feed(false, false, false, 5500 + MediaGuard.HOLD_MS), "extended window ends");
        check(guard.suppressedCount() == 2, "still two episodes");
        // Our own TTS / an active chat is never suppressed.
        check(!guard.feed(true, true, false, 9000), "own TTS not suppressed");
        check(!guard.feed(true, false, true, 9000), "chat not suppressed");
        // Only the keyword bit is removed; button (4) and onset (1) survive.
        check(MediaGuard.apply(7, true) == 5, "button+onset kept");
        check(MediaGuard.apply(3, true) == 1, "keyword removed");
        check(MediaGuard.apply(5, true) == 5, "button unaffected");
        check(MediaGuard.apply(3, false) == 3, "no suppression means unchanged");
        guard.reset();
        check(!guard.feed(false, false, false, 9000), "reset clears hold");
        System.out.println("Media guard: suppress keyword wake during playback, button/chat preserved OK");
    }
}
