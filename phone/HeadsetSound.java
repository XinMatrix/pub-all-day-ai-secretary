package top.xinmatrix.secretarylab;

import java.io.IOException;
import java.util.ArrayDeque;
import java.util.Arrays;

/** 16 kHz mono queue shared by the offline speech callback, wake sound and BLE worker. */
final class HeadsetSound {
    private final ArrayDeque<byte[]> voice=new ArrayDeque<>(),tone=new ArrayDeque<>();
    private byte[] block=new byte[640];
    private int used,channels,rate,phase;
    private long tail;
    private final double multiplier;
    private boolean speaking,flush;
    private double speechScale=1.0;
    synchronized void quiet(boolean quiet){speechScale=quiet?0.5:1.0;}
    private long sequence,submitted;
    private boolean lastTone;
    HeadsetSound(int gain) {
        multiplier=Math.pow(10,Math.max(-12,Math.min(gain,20))/20.0);
    }
    private void put(int sample) throws IOException {
        double v=sample*multiplier*speechScale;
        if(Math.abs(v)>14000)v=Math.copySign(14000+6000*Math.tanh((Math.abs(v)-14000)/6000),v);
        int value=(int)Math.round(v);
        block[used++]=(byte)value;block[used++]=(byte)(value>>8);
        if(used==640){
            if(voice.size()>=3000)throw new IOException("Playback queue full");
            voice.add(block);block=new byte[640];used=0;
        }
    }
    synchronized void begin(int hz,int n)throws IOException{
        if(hz<8000 || hz>96000 || n<1 || n>2)throw new IOException("Unsupported TTS format");
        channels=n;rate=hz;phase=0;speaking=true;
    }
    synchronized void add(byte[] audio)throws IOException{
        if(!speaking || audio.length%(2*channels)!=0)throw new IOException("Incomplete TTS audio");
        for(int i=0;i<audio.length;i+=channels*2){
            int sample=(audio[i]&255)+(audio[i+1]<<8);
            if(channels==2)sample=(sample+(audio[i+2]&255)+(audio[i+3]<<8))/2;
            phase+=16000;
            while(phase>=rate){put(sample);phase-=rate;}
        }
    }
    synchronized void finish()throws IOException{
        if(used>0)while(used!=0)put(0);
        speaking=false;
    }
    synchronized long chime(short[] samples){
        sequence++;
        lastTone=false;
        tone.clear();
        for(int i=0;i<samples.length;i+=320){
            byte[] b=new byte[640];
            for(int j=0;j<320 && i+j<samples.length;j++){
                int s=(int)Math.round(samples[i+j]*Math.min(1.65,1.6*multiplier));
                b[2*j]=(byte)s;b[2*j+1]=(byte)(s>>8);
            }
            tone.add(b);
        }
        return sequence;
    }
    synchronized boolean sent(long ticket){return ticket>0 && submitted==ticket;}
    synchronized long endOfTone(){return lastTone?sequence:0;}
    synchronized void written(long ticket){
        if(ticket==sequence && tone.isEmpty())submitted=ticket;
    }
    synchronized boolean playing(){return speaking || !voice.isEmpty() || System.nanoTime()<tail;}
    synchronized boolean resetNeeded(){boolean f=flush;flush=false;return f;}
    synchronized void stop(){
        if(playing())flush=true;
        voice.clear();Arrays.fill(block,(byte)0);used=0;tail=0;speaking=false;
    }
    synchronized byte[] take(){
        lastTone=tone.size()==1;
        if(!tone.isEmpty())return tone.remove();
        if(voice.isEmpty())return null;
        tail=System.nanoTime()+280000000L;
        return voice.remove();
    }
}
