package top.xinmatrix.secretarylab;

import java.io.IOException;
import java.util.ArrayDeque;

// Speech onset can be late. Keep 800 ms in RAM and never send it twice.
final class SpeechGate {
    static final int AUDIO=1, BUTTON=4, KEYWORD=5;
    interface Output {
        void quiet(int count) throws IOException;
        void voice(byte[] pcm,int flags,int kind) throws IOException;
    }
    private final ArrayDeque<byte[]> pre=new ArrayDeque<>();
    private final Output out;
    private int pending,tail;
    private float floor=30;
    private int soft;

    static int energy(byte[] pcm,int offset){
        long total=0;
        for(int i=offset;i<offset+3200;i+=2){
            int sample=(pcm[i]&255)|(pcm[i+1]<<8);
            total+=(long)sample*sample;
        }
        return (int)Math.sqrt(total/1600.0);
    }

    static int level(byte[] pcm,int offset){
        return Math.max(0,Math.min(100,(int)(42*Math.log10(Math.max(1,energy(pcm,offset))/35.0))));
    }

    // A soft start missed by VAD can still be speech. Require a rise over
    // the local noise floor and keep the existing 800 ms pre-roll.
    boolean onset(byte[] pcm){
        int rms=energy(pcm,0);
        boolean rise=rms>=Math.max(78,floor*2.6);
        floor=.94f*floor+.06f*Math.min(rms,Math.max(160,floor*4));
        soft=rise?soft+1:0;
        return soft>=2;
    }

    SpeechGate(Output output) { out=output; }

    private void report() throws IOException {
        if (pending>0) { out.quiet(pending);pending=0; }
    }

    void feed(byte[] pcm,int flags,int detection) throws IOException {
        int kind=(detection&4)!=0 ? BUTTON : (detection&2)!=0 ? KEYWORD : AUDIO;
        // Keep the PC wake grace on the wire even when silence is batched.
        if (kind==KEYWORD || (flags&0x10000000)!=0) tail=Math.max(tail,14);
        else if (detection!=0 || (flags&0x80000000)!=0) tail=Math.max(tail,10);
        if (tail>0) {
            report();
            while (!pre.isEmpty()) out.voice(pre.removeFirst(),0,AUDIO);
            out.voice(pcm,flags,kind);
            tail--;
        } else if (flags!=0) {
            pending+=pre.size();
            pre.clear();
            report();
            out.voice(null,flags,AUDIO);
        } else {
            pre.addLast(pcm.clone());
            if (pre.size()>8) {pre.removeFirst();pending++;}
            if (pending>=20) report();
        }
    }

    void finish() throws IOException {
        pending+=pre.size();
        pre.clear();
        report();
    }
}
