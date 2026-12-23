package top.xinmatrix.secretarylab;

import java.nio.*;
import java.util.Arrays;

public final class WakeToneTest {
    public static void main(String[] args) {
        short[] cue=WakeTone.samples();
        if(cue.length!=2800)throw new AssertionError();
        for(int i=1040;i<1760;i++)if(cue[i]!=0)throw new AssertionError();
        double left=0;
        for(short s:cue)left+=(double)s*s;
        if(left<1e9)throw new AssertionError();
        byte[] f=new byte[3200];
        ByteBuffer.wrap(f).order(ByteOrder.LITTLE_ENDIAN).asShortBuffer().put(cue,0,1600);
        WakeTone.reduceEcho(f);
        double remainder=0;
        ShortBuffer b=ByteBuffer.wrap(f).order(ByteOrder.LITTLE_ENDIAN).asShortBuffer();
        while(b.hasRemaining()){double n=b.get();remainder+=n*n;}
        if(remainder>left*.1)throw new AssertionError("cue leakage");
        for(int i=0;i<1600;i++)
            b.put(i,(short)(5000*Math.sin(i*.12)+2000*Math.sin(i*.23)));
        byte[] before=f.clone();
        WakeTone.reduceEcho(f);
        if(!Arrays.equals(before,f))throw new AssertionError("lost speech");
        System.out.println("WakeTone timing, leakage and adjacent audio OK");
    }
}
