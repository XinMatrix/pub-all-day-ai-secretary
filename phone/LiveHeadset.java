package top.xinmatrix.secretarylab;

import android.media.AudioFormat;
import android.os.Bundle;
import android.speech.tts.*;
import java.io.*;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.*;
import javax.net.ssl.SSLSocket;

/** Only audio and device control. Mic still owns the conversation, wake logic and assistant. */
final class LiveHeadset extends UtteranceProgressListener implements AutoCloseable {
    private final Mic mic;
    private final BoardGatt radio;
    private final HeadsetSound sound;
    private final BlockingQueue<byte[]> frames=new ArrayBlockingQueue<>(6);
    private volatile boolean closed;
    private BufferedReader in;
    private OutputStream out;
    private Thread io;
    private String current;
    private static final byte[] EMPTY=new byte[60],QUIET=new byte[640];
    LiveHeadset(Mic service){
        mic=service;
        radio=new BoardGatt(service,s->Mic.state=s);
        sound=new HeadsetSound(service.getSharedPreferences("headset",0).getInt("gain",-12));
    }
    void connect()throws Exception{
        SSLSocket socket=Peer.connect(mic,radio::track);
        socket.setSoTimeout(12000);
        in=new BufferedReader(new InputStreamReader(socket.getInputStream(),StandardCharsets.US_ASCII));
        out=socket.getOutputStream();
        String reply=Peer.authenticate(in,out,"headset-link/1");
        if(reply==null || !reply.matches("BOARD XM80[0-9A-F]{4}"))
            throw new IOException("Board unavailable");
        radio.connect(reply.substring(6));
    }
    void start(){
        io=new Thread(()->{
            try {
                while(!closed)epoch();
            } catch(Exception | LinkageError failure) {
                if(!closed)frames.offer(new byte[0]);
            } finally {radio.close();}
        },"headset-audio");
        io.start();
    }
    private boolean first=true;
    private void epoch()throws Exception{
        out.write(first?'A':'R');out.flush();
        String reply=in.readLine();
        if(reply==null || !reply.startsWith("LIVE "))throw new IOException("Board unavailable");
        HeadsetWire wire=new HeadsetWire(Base64.getDecoder().decode(reply.substring(5)));
        first=false;
        try(HeadsetCodec codec=new HeadsetCodec()){
            radio.start();
            radio.send(wire.send(4,EMPTY,false));
            int padding=0;
            boolean haveAudio=false;
            byte[] pcm=new byte[3200];
            for(int i=0;i<1400 && !closed;i++){
                codec.decode(wire.receive(radio.next()),pcm,(i%5)*640);
                if(i%5==4){
                    if(!frames.offer(pcm))throw new IOException("Headset overrun");
                    pcm=new byte[3200];
                }
                if(sound.resetNeeded()){
                    radio.send(wire.send(5,EMPTY,true));
                    padding=0;haveAudio=false;
                    continue;
                }
                byte[] next=sound.take();
                long ticket=sound.endOfTone();
                if(next!=null || padding>0){
                    if(next!=null)padding=14;
                    else {next=QUIET;padding--;}
                    radio.send(wire.send(2,codec.encode(next),false));
                    if(ticket!=0)sound.written(ticket);
                    haveAudio=true;
                } else if(haveAudio){
                    radio.send(wire.send(5,EMPTY,true));
                    haveAudio=false;
                } else if(i%25==0)radio.send(wire.send(6,EMPTY,false));
                if(i>=1249 && i%5==4 && !haveAudio && !sound.playing() && !Mic.inChat)break;
            }
            if(!closed)radio.send(wire.send(7,EMPTY,true));
        }
    }
    void read(byte[] frame)throws Exception{
        byte[] data=frames.poll(4,TimeUnit.SECONDS);
        if(data==null || data.length!=3200)throw new IOException("Headset disconnected");
        System.arraycopy(data,0,frame,0,3200);
    }
    boolean chime(short[] cue)throws InterruptedException{
        long ticket=sound.chime(cue);
        for(int i=0;i<100 && !sound.sent(ticket) && !closed;i++)Thread.sleep(10);
        return !closed && sound.sent(ticket);
    }
    boolean playing(){return sound.playing();}
    synchronized void cut(){
        current=null;
        sound.stop();
    }
    boolean speak(TextToSpeech tts,String text){
        return speak(tts,text,false);
    }
    boolean speak(TextToSpeech tts,String text,boolean quiet){
        cut();
        sound.quiet(quiet);
        String id=UUID.randomUUID().toString();
        synchronized(this){current=id;}
        // Android opens the file descriptor synchronously. Unlink the private name
        // immediately. Only onAudioAvailable data is sent to the earphones.
        File file=null;
        try{
            file=File.createTempFile("voice-", ".tmp", mic.getCacheDir());
            return tts.synthesizeToFile(text,new Bundle(),file,id)==TextToSpeech.SUCCESS;
        }catch(IOException | RuntimeException e){return false;}
        finally{if(file!=null)file.delete();}
    }
    @Override public void onStart(String id){}
    @Override public synchronized void onBeginSynthesis(String id,int rate,int format,int channels){
        if(!id.equals(current))return;
        try{
            if(format!=AudioFormat.ENCODING_PCM_16BIT)throw new IOException();
            sound.begin(rate,channels);
        }catch(IOException e){onError(id);}
    }
    @Override public synchronized void onAudioAvailable(String id,byte[] data){
        if(id.equals(current))try{sound.add(data);}catch(IOException e){onError(id);}
    }
    @Override public synchronized void onDone(String id){
        if(id.equals(current))try{sound.finish();current=null;}catch(IOException e){onError(id);}
    }
    @Override public synchronized void onError(String id){
        if(id.equals(current)){
            cut();
            Mic.state="耳机合成失败，请看文字";
        }
    }
    public void close(){
        closed=true;cut();
        if(io!=null)io.interrupt();
        radio.cancel();
        if(io==null)radio.close();
        frames.clear();frames.offer(new byte[0]);
    }
}
