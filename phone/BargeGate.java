package top.xinmatrix.secretarylab;

// During playback keep one lead frame and at most two frames of candidate speech.
// Every input frame is emitted once, including muted playback frames.
final class BargeGate {
    interface Sink {
        void write(byte[] pcm, boolean interrupted) throws java.io.IOException;
    }
    private final byte[] silence = new byte[3200];
    private final byte[] first = new byte[3200];
    private final byte[] lead = new byte[3200];
    private final byte[] gap = new byte[3200];
    private boolean hasLead, candidate, hasGap;
    private int playbackFrames;
    private int rejected;
    int rejectedCount() { return rejected; }
    private double noise = 120;

    private double rms(byte[] audio) {
        long power = 0;
        for (int i = 0; i < audio.length; i += 2) {
            int sample = (audio[i] & 255) | (audio[i+1] << 8);
            power += sample * sample;
        }
        return Math.sqrt(power / (audio.length / 2));
    }

    private double threshold() {
        if (playbackFrames<=2) return Math.max(680,noise*3.0);
        // Only lower the minimum after observing a quiet playback floor.
        if (playbackFrames>=5 && noise<95) return Math.max(220,noise*2.7);
        return Math.max(320,noise*2.2);
    }

    void flush(Sink out) throws java.io.IOException {
        if (hasLead) out.write(silence, false);
        if (candidate) out.write(silence, false);
        if (hasGap) out.write(silence, false);
        if (candidate) rejected++;
        hasLead = candidate = hasGap = false;
    }

    boolean feed(byte[] audio, boolean playing, boolean manual, Sink out) throws java.io.IOException {
        // An onset straddling the end of the echo tail still belongs
        // to the user when the following frame corroborates it.
        boolean crossing=!playing && candidate && rms(audio)>=threshold();
        if (manual || (!playing && !crossing)) {
            flush(out);
            out.write(audio, manual);
            playbackFrames = 0;
            noise = 120;
            return manual;
        }
        double level = rms(audio);
        // Start conservatively as the speaker starts, then follow residual echo.
        // Do not let a likely syllable raise its own threshold.
        playbackFrames++;
        if (crossing || level >= threshold()) {
            if (candidate) {
                if (hasLead) out.write(lead, true);
                out.write(first, !hasLead);
                if (hasGap) out.write(gap, false);
                out.write(audio, false);
                hasLead = candidate = hasGap = false;
                playbackFrames = 0;
                noise = 120;
                return true;
            }
            System.arraycopy(audio, 0, first, 0, audio.length);
            candidate = true;
        } else if (candidate && !hasGap) {
            // Allow one soft 100 ms frame between two voiced frames.
            System.arraycopy(audio, 0, gap, 0, audio.length);
            hasGap = true;
        } else {
            noise = 0.85 * noise + 0.15 * level;
            if (playbackFrames <= 2) noise = Math.max(noise, 0.7 * level);
            flush(out);
            System.arraycopy(audio, 0, lead, 0, audio.length);
            hasLead = true;
        }
        return false;
    }
}
