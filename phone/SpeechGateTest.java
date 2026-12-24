package top.xinmatrix.secretarylab;

import java.util.*;

public class SpeechGateTest {
    public static void main(String[] args) throws Exception {
        List<Integer> output=new ArrayList<>();
        SpeechGate gate=new SpeechGate(new SpeechGate.Output() {
            public void quiet(int count) {
                if (count<=0 || count>28) throw new AssertionError();
                for(int i=0;i<count;i++) output.add(-1);
            }
            public void voice(byte[] frame,int flags,boolean wake) {
                output.add(frame==null ? -2 : frame[0]&255);
                if (wake && frame[0]!=61) throw new AssertionError();
            }
        });
        byte[] shared=new byte[3200];
        for(int i=0;i<120;i++){
            shared[0]=(byte)i;
            gate.feed(shared,i==101?0x20000000:0,i==61?3:0);
        }
        gate.finish();
        if(output.size()!=120) throw new AssertionError();
        for(int i=0;i<120;i++)
            if (output.get(i)!=(i>=53 && i<=70 ? i : i==101 ? -2 : -1)) throw new AssertionError(i);
        System.out.println("Speech gate timeline, pre-roll, tail and control OK");
    }
}
