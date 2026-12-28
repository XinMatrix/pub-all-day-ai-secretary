package top.xinmatrix.secretarylab;

import java.util.Arrays;

public final class HeadsetInputTest {
    private static byte[] tone(int v){
        byte[] data=new byte[3200];
        for(int i=0;i<data.length;i+=2){
            data[i]=(byte)v;data[i+1]=(byte)(v>>8);
        }
        return data;
    }
    private static int sample(byte[] data){return (data[800]&255)+(data[801]<<8);}
    public static void main(String[] args){
        HeadsetInput input=new HeadsetInput(HeadsetInput.DEFAULT_DB);
        for(int v:new int[]{0,8,31,250,-250,32767,-32768,3000,0}){
            byte[] data=tone(v);
            input.apply(data,false);
            if(Math.abs(v)==250){
                if(Math.abs(sample(data)-v*2.818)<1)continue;
                throw new AssertionError("quiet voice");
            }
            if(!Arrays.equals(data,tone(v)))throw new AssertionError("headroom or silence");
        }
        byte[] data=tone(250);
        input.apply(data,true);
        new HeadsetInput(0).apply(data,false);
        if(!Arrays.equals(data,tone(250)))throw new AssertionError("bypass");
        new HeadsetInput(90).apply(data,false);
        if(sample(data)!=1800)throw new AssertionError("target");
        System.out.println("Headset input OK");
    }
}
