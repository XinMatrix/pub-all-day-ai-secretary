package top.xinmatrix.secretarylab;

import java.util.*;
import javax.crypto.Cipher;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;

/** No Android, serial, microphone, network or user input. */
public final class HeadsetDeviceTest {
    private static void check(boolean ok){if(!ok)throw new AssertionError();}
    private static byte[] transform(byte[] credentials,byte[] p,byte[] body,int mode)throws Exception{
        byte[] nonce=Arrays.copyOfRange(credentials,32,44);
        System.arraycopy(p,0,nonce,8,4);
        Cipher cipher=Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(mode,new SecretKeySpec(credentials,0,32,"AES"),new GCMParameterSpec(128,nonce));
        cipher.updateAAD(p,0,8);
        return cipher.doFinal(body);
    }
    public static void main(String[] args)throws Exception{
        byte[] secret=new byte[40];new java.security.SecureRandom().nextBytes(secret);
        byte[] temp=secret.clone();
        HeadsetWire wire=new HeadsetWire(temp);
        check(Arrays.equals(temp,new byte[40]));
        byte[] body=new byte[60],p=new byte[84];
        check(wire.send(4,body,false)[1]==4);
        p[0]=3;p[1]=1;
        for(int seq=0;seq<1400;seq++){
            p[2]=(byte)seq;p[3]=(byte)(seq>>>8);
            body[0]=(byte)seq;
            System.arraycopy(transform(secret,p,body,Cipher.ENCRYPT_MODE),0,p,8,76);
            check(Arrays.equals(wire.receive(p),body));
            byte[] down=wire.send(2,body,false);
            check(Arrays.equals(body,transform(secret,down,Arrays.copyOfRange(down,8,84),Cipher.DECRYPT_MODE)));
        }
        try{wire.receive(p);throw new AssertionError();}catch(java.io.IOException expected){}
        check(wire.send(7,body,true)[1]==7);
        try{wire.send(4,body,false);throw new AssertionError();}catch(java.io.IOException expected){}
        HeadsetSound sound=new HeadsetSound(0);
        sound.begin(24000,2);
        sound.add(new byte[24000*4]);
        sound.finish();
        int count=0;
        while(sound.take()!=null)count++;
        check(count==50);
        long ticket=sound.chime(WakeTone.samples());
        int notes=0;
        while(sound.take()!=null){
            notes++;
            check(!sound.sent(ticket));
            if(sound.endOfTone()!=0)sound.written(sound.endOfTone());
        }
        check(sound.sent(ticket));
        check(notes==9);
        byte[] buffered=new byte[640*3];
        for(int i=0;i<buffered.length;i+=2)buffered[i+1]=4;
        sound.begin(16000,1);
        sound.add(buffered);
        sound.finish();
        sound.setGain(-12);
        byte[] soft=sound.take();
        check(sample(soft,0)==0 && sample(soft,200)==257);
        sound.setGain(0);
        byte[] normal=sound.take();
        check(sample(normal,0)==257 && sample(normal,200)==1024);
        sound.setGain(6);
        byte[] loud=sound.take();
        check(sample(loud,0)==1024 && sample(loud,200)==2043 && sample(loud,319)==0);
        noise();
        sound.begin(16000,1);
        sound.add(new byte[3200]);
        sound.stop();
        check(sound.resetNeeded() && sound.take()==null);
        System.out.println("PASS 1400 full-duplex packets, sequencing, 24k stereo, 16k mono, chime and stop");
    }
    private static int sample(byte[] p,int j){return (p[j*2]&255)+(p[j*2+1]<<8);}
    private static void noise()throws Exception{
        HeadsetSound s=new HeadsetSound(20);
        byte[] in=new byte[640*12];
        Random r=new Random(73);
        for(int i=0;i<in.length/2;i++){
            int v=i<1600?r.nextInt(65)-32:(int)(24000*Math.sin(i*0.225));
            in[2*i]=(byte)v;in[2*i+1]=(byte)(v>>8);
        }
        s.begin(16000,1);s.add(in);s.finish();
        int noise=0,peak=0;
        for(int j=0;j<12;j++){
            byte[] out=s.take();
            for(int i=0;i<320;i++){
                int v=Math.abs(sample(out,i));
                if(j<5)noise=Math.max(noise,v);
                else peak=Math.max(peak,v);
            }
        }
        check(noise<=30 && peak>14000 && peak<=20000);
        System.out.println("Synthetic +20 dB: noise peak 320 -> "+noise+", loud peak "+peak);
    }
}
