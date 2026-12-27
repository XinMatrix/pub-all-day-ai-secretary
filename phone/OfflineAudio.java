package top.xinmatrix.secretarylab;

import android.content.Context;
import android.security.keystore.*;
import android.util.AtomicFile;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import java.util.Arrays;
import java.util.concurrent.atomic.AtomicBoolean;
import javax.crypto.*;
import javax.crypto.spec.GCMParameterSpec;
import javax.net.ssl.SSLSocket;

// Only a recording session that the PC already accepted can create these files.
// Offline clips go to the encrypted archive. Never replay commands or call a model.
final class OfflineAudio {
    private static final String ALIAS="secretary.offline.v1";
    private static final AtomicBoolean uploading=new AtomicBoolean();
    private final Context context;
    private final File dir;
    private final SecretKey secret;
    private final ByteArrayOutputStream block=new ByteArrayOutputStream();
    private VoiceCodec codec;
    private int frames;
    private long start;

    private final boolean full;

    OfflineAudio(Context c,boolean full) throws Exception {
        this.full=full;
        context=c.getApplicationContext();
        dir=new File(context.getNoBackupFilesDir(),"offline");
        if (!dir.isDirectory() && !dir.mkdirs()) throw new IOException("Storage unavailable");
        KeyStore ks=KeyStore.getInstance("AndroidKeyStore");
        ks.load(null);
        if (!ks.containsAlias(ALIAS)) {
            if (files().length>0) throw new IOException("Missing key");
            KeyGenerator gen=KeyGenerator.getInstance("AES","AndroidKeyStore");
            gen.init(new KeyGenParameterSpec.Builder(ALIAS,KeyProperties.PURPOSE_ENCRYPT|KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).setKeySize(256).build());
            gen.generateKey();
        }
        secret=(SecretKey)ks.getKey(ALIAS,null);
    }

    private File[] files() {
        File[] list=dir.listFiles((d,n)->n.matches("[a-f0-9]{32}\\.clip"));
        return list==null?new File[0]:list;
    }

    synchronized void append(byte[] pcm) throws IOException {
        if (codec==null) {
            if (dir.getUsableSpace()<64L*1024*1024 || files().length>=1800)
                throw new IOException("Offline storage full");
            codec=new VoiceCodec();
            start=System.currentTimeMillis();
        }
        codec.write(new DataOutputStream(block),++frames,pcm);
        if (frames>=50) save();
    }

    private void save() throws IOException {
        if (frames==0) return;
        String id=NoteStore.newId();
        AtomicFile file=new AtomicFile(new File(dir,id+".clip"));
        FileOutputStream stream=null;
        try {
            ByteArrayOutputStream payload=new ByteArrayOutputStream();
            DataOutputStream data=new DataOutputStream(payload);
            data.writeLong(start);
            // Mark only confirmed full sessions, inside the authenticated payload.
            data.writeShort(frames | (full?0x8000:0));
            block.writeTo(data);
            Cipher cipher=Cipher.getInstance("AES/GCM/NoPadding");
            cipher.init(Cipher.ENCRYPT_MODE,secret);
            cipher.updateAAD(id.getBytes(StandardCharsets.US_ASCII));
            byte[] encrypted=cipher.doFinal(payload.toByteArray());
            stream=file.startWrite();
            stream.write(cipher.getIV());
            stream.write(encrypted);
            file.finishWrite(stream);
        } catch (Exception ex) {
            if (stream!=null) file.failWrite(stream);
            throw new IOException("Offline save failed",ex);
        } finally {
            block.reset();
            frames=0;
            codec.close();
            codec=null;
        }
    }

    synchronized void finish() {
        try { save(); }
        catch (IOException e) { Mic.storageError(); }
    }

    void upload() {
        if (!uploading.compareAndSet(false,true)) return;
        new Thread(()->{
            try {
                for (File file:files()) {
                    String id=file.getName().substring(0,32);
                    if (file.length()>66000) continue;
                    byte[] stored=new AtomicFile(file).readFully();
                    Cipher cipher=Cipher.getInstance("AES/GCM/NoPadding");
                    cipher.init(Cipher.DECRYPT_MODE,secret,new GCMParameterSpec(128,stored,0,12));
                    cipher.updateAAD(id.getBytes(StandardCharsets.US_ASCII));
                    byte[] body=cipher.doFinal(stored,12,stored.length-12);
                    try (SSLSocket s=Peer.connect(context,unused->{})) {
                        BufferedReader in=new BufferedReader(new InputStreamReader(s.getInputStream(),StandardCharsets.UTF_8));
                        DataOutputStream out=new DataOutputStream(s.getOutputStream());
                        if (!"READY offline/1".equals(Peer.authenticate(in,out,"offline/1"))) break;
                        out.writeBytes(id);
                        out.writeInt(body.length);
                        out.write(body);
                        out.flush();
                        if (!("SAVED "+id).equals(in.readLine())) break;
                        new AtomicFile(file).delete();
                    }
                }
            } catch (Exception ignored) { /* Retain for the next accepted recording session. */ }
            finally { uploading.set(false); }
        },"archive-recovery").start();
    }
}
