package top.xinmatrix.secretarylab;

import android.content.Context;
import java.io.*;

final class LocalVoice implements AutoCloseable {
    private static native long create(String dir);
    private static native int feed(long nativeState,byte[] input);
    private static native void destroy(long nativeState);
    private long state;

    LocalVoice(Context context) throws IOException {
        System.loadLibrary("gate80");
        File root=new File(context.getCodeCacheDir(),"voice13");
        if (!root.isDirectory() && !root.mkdirs()) throw new IOException("Model directory");
        for (String name:new String[]{"encoder.onnx","decoder.onnx","joiner.onnx","tokens.txt","keywords.txt","silero_vad.onnx"}) {
            File file=new File(root,name);
            try (InputStream in=context.getAssets().open("models/"+name);
                 FileOutputStream out=new FileOutputStream(file)) {
                byte[] b=new byte[65536];
                int n;
                while ((n=in.read(b))!=-1) out.write(b,0,n);
            }
        }
        state=create(root.getAbsolutePath());
        if (state==0) throw new IOException("Voice model unavailable");
    }

    int analyze(byte[] input) throws IOException {
        int result=feed(state,input);
        if (result<0) throw new IOException("Bad input");
        return result;
    }

    public void close() { destroy(state); state=0; }
}
