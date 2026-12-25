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

    SpeechGate(Output output) { out=output; }

    private void report() throws IOException {
        if (pending>0) { out.quiet(pending);pending=0; }
    }

    void feed(byte[] pcm,int flags,int detection) throws IOException {
        int kind=(detection&4)!=0 ? BUTTON : (detection&2)!=0 ? KEYWORD : AUDIO;
        if (detection!=0 || (flags&0x80000000)!=0) tail=10;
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
