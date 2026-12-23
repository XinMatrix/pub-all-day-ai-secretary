package top.xinmatrix.secretarylab;

/** Two rising notes using the original timing. No recorded audio or sound files. */
final class WakeTone {
    static final int RATE = 16000;
    static final int NOTE = 1040, GAP = 720; // 65, 45, 65 ms
    static short[] samples() {
        short[] pcm = new short[NOTE*2+GAP];
        for (int n=0;n<2;n++) {
            int hz = n==0 ? 880 : 1320;
            for(int i=0;i<NOTE;i++) {
                double fade = Math.min(1.0, Math.min(i,NOTE-1-i)/96.0);
                pcm[n*(NOTE+GAP)+i]=(short)(8191*fade*Math.sin(2*Math.PI*hz*i/RATE));
            }
        }
        return pcm;
    }

    // Only suppress 10 ms slices dominated by our own narrow tones. Keep the
    // mic running throughout the chime so a quick question retains its onset.
    static void reduceEcho(byte[] pcm) {
        final int n=160;
        for(int off=0;off+2*n<=pcm.length;off+=2*n) {
            for(int hz=880;hz<=1320;hz+=440) {
                double coeff=2*Math.cos(2*Math.PI*hz/RATE), a=0, b=0, power=0;
                for(int i=off;i<off+2*n;i+=2) {
                    double x=(pcm[i]&255)|(pcm[i+1]<<8);
                    power+=x*x;
                    double next=x+coeff*a-b;
                    b=a;
                    a=next;
                }
                if(power>0 && 2*(a*a+b*b-coeff*a*b)>.80*n*power) {
                    java.util.Arrays.fill(pcm,off,off+2*n,(byte)0);
                    break;
                }
            }
        }
    }
}
