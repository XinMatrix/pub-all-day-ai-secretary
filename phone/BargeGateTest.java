package top.xinmatrix.secretarylab;

import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.util.ArrayList;
import java.util.Arrays;

public final class BargeGateTest {
    static byte[] frame(int amplitude) {
        ByteBuffer buf = ByteBuffer.allocate(3200).order(ByteOrder.LITTLE_ENDIAN);
        for (int i=0; i<1600; i++) buf.putShort((short)(i%2==0 ? amplitude : -amplitude));
        return buf.array();
    }

    public static void main(String[] args) throws Exception {
        BargeGate gate = new BargeGate();
        ArrayList<Integer> levels = new ArrayList<>(), marks = new ArrayList<>();
        BargeGate.Sink out = (pcm,cut) -> {
            if (cut) marks.add(levels.size());
            levels.add((int)ByteBuffer.wrap(pcm).order(ByteOrder.LITTLE_ENDIAN).getShort());
        };
        gate.feed(frame(2100),false,false,out);
        gate.feed(frame(80),true,false,out);
        gate.feed(frame(4000),true,false,out);
        gate.feed(frame(80),true,false,out);
        gate.feed(frame(120),true,false,out);
        gate.feed(frame(1300),true,false,out);
        if(!gate.feed(frame(1500),true,false,out)) throw new AssertionError("No cut");
        gate.feed(frame(1100),false,false,out);
        gate.feed(frame(60),true,false,out);
        if(!gate.feed(frame(55),true,true,out)) throw new AssertionError("Manual cut");
        gate.feed(frame(1200),true,false,out);
        gate.feed(frame(0),false,false,out);
        if(!levels.equals(Arrays.asList(2100,0,0,0,120,1300,1500,1100,0,55,0,0)) ||
           !marks.equals(Arrays.asList(4,9))) throw new AssertionError(levels+" "+marks);
        levels.clear();
        marks.clear();
        for (int n : new int[]{100,100,80,380,100})
            if(gate.feed(frame(n),true,false,out)) throw new AssertionError("Early cut");
        if(!gate.feed(frame(410),true,false,out)) throw new AssertionError("Missed soft speech");
        if(!levels.equals(Arrays.asList(0,0,80,380,100,410)) || !marks.equals(Arrays.asList(2)))
            throw new AssertionError("Missing lead or gap "+levels+" "+marks);
        for(int i=0; i<50; i++)
            if(gate.feed(frame(450),true,false,out)) throw new AssertionError("Steady background");
        gate.feed(frame(0),false,false,out);
        if(levels.size()!=57 || gate.rejectedCount()!=2) throw new AssertionError("Frame accounting");
        System.out.println("PASS: soft speech, gap, background, impulse, pre-roll, voice, manual, end, frame count");
    }
}
