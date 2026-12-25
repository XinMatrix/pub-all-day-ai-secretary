package top.xinmatrix.secretarylab;

import java.io.IOException;

final class HeadsetCodec implements AutoCloseable {
    private static native long open(boolean playback);
    private static native boolean frame(long handle,boolean playback,byte[] opus,byte[] pcm,int offset);
    private static native void release(long decoder,long encoder);
    private long decoder,encoder;
    HeadsetCodec() throws IOException {
        System.loadLibrary("voice80");
        decoder=open(false);
        encoder=open(true);
        if(decoder==0 || encoder==0){close();throw new IOException("Opus init");}
    }
    void decode(byte[] packet,byte[] pcm,int at)throws IOException{
        if(!frame(decoder,false,packet,pcm,at))throw new IOException("Opus decode");
    }
    byte[] encode(byte[] pcm)throws IOException{
        byte[] p=new byte[60];
        if(!frame(encoder,true,p,pcm,0))throw new IOException("Opus encode");
        return p;
    }
    public void close(){release(decoder,encoder);decoder=encoder=0;}
}
