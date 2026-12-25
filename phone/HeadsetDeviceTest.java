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
        sound.begin(16000,1);
        sound.add(new byte[3200]);
        sound.stop();
        check(sound.resetNeeded() && sound.take()==null);
        System.out.println("PASS 1400 full-duplex packets, sequencing, 24k stereo, 16k mono, chime and stop");
    }
}
