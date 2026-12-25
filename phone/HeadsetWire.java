package top.xinmatrix.secretarylab;

import java.io.IOException;
import java.util.Arrays;
import javax.crypto.Cipher;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;

/** Session for a single, USB-authorized firmware epoch. Never reused on reconnect. */
final class HeadsetWire {
    private final SecretKeySpec key;
    private final byte[] iv=new byte[12];
    private int expected,sequence;
    private boolean hello,ended;
    HeadsetWire(byte[] credentials) throws IOException {
        if(credentials.length!=40) throw new IOException("Invalid authorization");
        key=new SecretKeySpec(credentials,0,32,"AES");
        System.arraycopy(credentials,32,iv,0,8);
        Arrays.fill(credentials,(byte)0);
    }
    private Cipher cipher(int mode,byte[] p)throws Exception{
        System.arraycopy(p,0,iv,8,4);
        Cipher c=Cipher.getInstance("AES/GCM/NoPadding");
        c.init(mode,key,new GCMParameterSpec(128,iv));
        c.updateAAD(p,0,8);
        return c;
    }
    byte[] receive(byte[] p)throws Exception{
        if(!hello || ended || p.length!=84 || p[0]!=3 || p[1]!=1 ||
                (p[2]&255)!=(expected&255) || (p[3]&255)!=(expected>>>8))
            throw new IOException("Invalid headset frame");
        byte[] opus=cipher(Cipher.DECRYPT_MODE,p).doFinal(p,8,76);
        expected++;
        return opus;
    }
    byte[] send(int kind,byte[] body,boolean reserve)throws Exception{
        if(ended || (!hello && kind!=4) || (hello && kind!=2 && kind!=5 && kind!=6 && kind!=7)
                || body.length!=60) throw new IOException("Invalid headset control");
        if(hello)sequence+=reserve?5:1;
        if(sequence>=60000)throw new IOException("Headset session limit");
        hello=true;
        ended=kind==7;
        byte[] p=new byte[84];
        p[0]=3;p[1]=(byte)kind;p[2]=(byte)sequence;p[3]=(byte)(sequence>>>8);
        long now=System.nanoTime()/1000000;
        for(int i=0;i<4;i++)p[i+4]=(byte)(now>>>(8*i));
        cipher(Cipher.ENCRYPT_MODE,p).doFinal(body,0,60,p,8);
        return p;
    }
}
