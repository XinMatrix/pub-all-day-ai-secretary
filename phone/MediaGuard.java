package top.xinmatrix.secretarylab;

/**
 * S14: avoid false voice wake while the phone is playing media (music/video/TV).
 *
 * The guard only suppresses the *local keyword* detection bit (detection & 2)
 * — the headset button bit (detection & 4) and audio onset/segment detection
 * still work, and an active conversation is never suppressed.  After the
 * system reports media stopped we keep suppressing for a short tail so the
 * last frames of our own TTS/media do not trigger a wake.
 *
 * It is driven by AudioManager.isMusicActive() polled in Mic; the decision
 * logic is pure and unit-tested in MediaGuardTest.
 */
final class MediaGuard {
    static final long HOLD_MS = 1500;
    private long holdUntil;
    private long suppressed;
    private boolean held;

    /**
     * @param musicActive  AudioManager.isMusicActive() (includes our own TTS)
     * @param ownPlayback  we are speaking/playing (TTS or answer playback)
     * @param inChat       a conversation window is already active
     * @param now          milliseconds (elapsedRealtime)
     * @return true when local keyword wake should be suppressed this frame
     */
    boolean feed(boolean musicActive, boolean ownPlayback, boolean inChat, long now) {
        if (ownPlayback || inChat) {
            held = false;
            return false;
        }
        if (musicActive) {
            holdUntil = now + HOLD_MS;
            if (!held) suppressed++;
            held = true;
            return true;
        }
        boolean tail = now < holdUntil;
        held = tail;
        return tail;
    }

    /** True once after entering/leaving suppression, for one log line. */
    boolean holdActive() { return held; }

    long suppressedCount() { return suppressed; }

    void reset() { holdUntil = 0; held = false; }

    /** Remove the keyword bit (2) from a native detection value when held. */
    static int apply(int detection, boolean suppressKeyword) {
        return suppressKeyword ? (detection & ~2) : detection;
    }
}
