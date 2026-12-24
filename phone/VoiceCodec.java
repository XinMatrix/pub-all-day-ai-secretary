package top.xinmatrix.secretarylab;

import java.io.DataOutputStream;
import java.io.IOException;

/** One Opus state for the duration of a capture. No extra audio queue. */
final class VoiceCodec implements AutoCloseable {
    private static native long create();
    private static native int encode(long handle,byte[] pcm,byte[] encoded);
    private static native void destroy(long handle);

    private final byte[] encoded=new byte[1280];
    private long handle;

    VoiceCodec() throws IOException {
        try {
            System.loadLibrary("voice80");
            handle=create();
        } catch (LinkageError e) {
            throw new IOException("Voice encoder unavailable",e);
        }
        if (handle==0) throw new IOException("Voice encoder initialization failed");
    }

    void write(DataOutputStream out,int sequence,byte[] pcm) throws IOException {
        int count=encode(handle,pcm,encoded);
        if (count<10 || count>encoded.length) throw new IOException("Voice encoding failed");
        out.writeInt(sequence);
        out.write(encoded,0,count);
        out.flush();
    }

    void reset() throws IOException {
        close();
        handle=create();
        if (handle==0) throw new IOException("Voice encoder reset failed");
    }

    @Override public void close() {
        if (handle!=0) destroy(handle);
        handle=0;
    }
}
