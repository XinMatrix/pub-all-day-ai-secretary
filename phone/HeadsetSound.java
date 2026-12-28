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
    private double multiplier;
    private double applied, gate, limit=1, previous, z1,z2,b0,b1,a1,a2;
    private boolean edge=true;
    private boolean speaking,flush;
    private double speechScale=1.0;
    synchronized void quiet(boolean quiet){speechScale=quiet?0.5:1.0;}
    private long sequence,submitted;
    private boolean lastTone;
    HeadsetSound(int gain) {
        setGain(gain);
    }
    synchronized void setGain(int gain) {
        multiplier=Math.pow(10,Math.max(-12,Math.min(gain,20))/20.0);
    }
    private void put(int sample) throws IOException {
        int value=(int)Math.round(sample*speechScale);
        block[used++]=(byte)value;block[used++]=(byte)(value>>8);
        if(used==640){
            if(voice.size()>=3000)throw new IOException("Playback queue full");
            voice.add(block);block=new byte[640];used=0;
        }
    }
    synchronized void begin(int hz,int n)throws IOException{
        if(hz<8000 || hz>96000 || n<1 || n>2)throw new IOException("Unsupported TTS format");
        channels=n;rate=hz;phase=0;speaking=true;
        previous=z1=z2=0;
        // Suppress frequencies that would fold into the voice band at 16 kHz.
        if(hz>16000){
            double k=Math.tan(Math.PI*6100/hz),d=1/(1+Math.sqrt(2)*k+k*k);
            b0=k*k*d;b1=2*b0;a1=2*(k*k-1)*d;a2=(1-Math.sqrt(2)*k+k*k)*d;
        }
    }
    synchronized void add(byte[] audio)throws IOException{
        if(!speaking || audio.length%(2*channels)!=0)throw new IOException("Incomplete TTS audio");
        for(int i=0;i<audio.length;i+=channels*2){
            int sample=(audio[i]&255)+(audio[i+1]<<8);
            if(channels==2)sample=(sample+(audio[i+2]&255)+(audio[i+3]<<8))/2;
            double clean=sample;
            if(rate>16000){
                clean=b0*sample+z1;
                z1=b1*sample+z2-a1*clean;
                z2=b0*sample-a2*clean;
            }
            phase+=16000;
            while(phase>=rate){
                phase-=rate;
                double x=clean+(previous-clean)*phase/16000.0;
                put((int)Math.round(Math.max(-32768,Math.min(32767,x))));
            }
            previous=clean;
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
        edge=true;
    }
    synchronized byte[] take(){
        lastTone=tone.size()==1;
        if(!tone.isEmpty()){edge=true;return tone.remove();}
        if(voice.isEmpty()){edge=true;return null;}
        tail=System.nanoTime()+280000000L;
        byte[] data=voice.remove();
        // Use only the queued 20 ms packet. No extra delay or microphone gating.
        long energy=0;int peak=0;
        for(int i=0;i<data.length;i+=2){
            int x=(data[i]&255)+(data[i+1]<<8);
            energy+=(long)x*x;peak=Math.max(peak,Math.abs(x));
        }
        double rms=Math.sqrt(energy/320.0);
        double open=Math.max(0,Math.min(1,(rms-20)/75));
        double target=0.08+0.92*open*open*(3-2*open);
        double cap=Math.min(1,18000/Math.max(1,peak*multiplier));
        if(edge){applied=multiplier;gate=target;limit=cap;}
        double endLimit=cap<limit?cap:limit+0.1*(cap-limit);
        boolean end=voice.isEmpty();
        for(int i=0;i<data.length;i+=2){
            int j=i/2;
            gate+=(target-gate)*(target>gate?0.06:0.004);
            double volume=applied+(multiplier-applied)*Math.min(1,j/160.0);
            double scale=limit+(endLimit-limit)*Math.min(1,j/32.0);
            if(edge)scale*=Math.min(1,j/48.0);
            if(end)scale*=Math.min(1,(319-j)/48.0);
            double v=((data[i]&255)+(data[i+1]<<8))*volume*gate*scale;
            if(Math.abs(v)>14000)v=Math.copySign(14000+6000*Math.tanh((Math.abs(v)-14000)/6000),v);
            int sample=(int)Math.round(v);
            data[i]=(byte)sample;data[i+1]=(byte)(sample>>8);
        }
        applied=multiplier;limit=endLimit;edge=end;
        return data;
    }
}
