package top.xinmatrix.secretarylab;

import android.content.Context;
import android.security.keystore.*;
import android.util.AtomicFile;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import javax.crypto.*;
import javax.crypto.spec.GCMParameterSpec;
import org.json.*;

// One bounded, device-local notebook. Never recreate a lost key over an existing file.
final class NoteStore {
    static final int LIMIT=500;
    private static final String ALIAS = "secretary.notes.v1";
    private final String alias;
    private final AtomicFile file;
    private final KeyStore store;

    NoteStore(Context context) throws Exception {this(context,false);}

    NoteStore(Context context,boolean speech) throws Exception {
        alias=speech?"secretary.speech.v1":ALIAS;
        file = new AtomicFile(new File(context.getNoBackupFilesDir(), speech?"speech.v1":"notes.v1"));
        store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
    }

    private NoteStore(Context context,String book) throws Exception {
        alias=book.startsWith("speech.v1.page.")?"secretary.speech.v1":"secretary."+book;
        file=new AtomicFile(new File(context.getNoBackupFilesDir(),book));
        store=KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
    }

    static NoteStore speakers(Context c) throws Exception {return new NoteStore(c,"speakers.v1");}
    static NoteStore journeys(Context c) throws Exception {return new NoteStore(c,"journeys.v1");}
    static NoteStore speechPage(Context c,int n) throws Exception {
        if(n<=0)throw new IllegalArgumentException();
        return new NoteStore(c,"speech.v1.page."+n);
    }

    static String status(Context context) throws Exception {
        NoteStore book = new NoteStore(context);
        boolean exists = book.file.getBaseFile().exists();
        if (exists != book.store.containsAlias(ALIAS)) throw new IOException("Unavailable");
        if (!exists) return "等待首条本机记忆";
        SecretKey secret = book.key(false);
        Cipher enc = Cipher.getInstance("AES/GCM/NoPadding");
        enc.init(Cipher.ENCRYPT_MODE, secret);
        byte[] challenge = new byte[32];
        new java.security.SecureRandom().nextBytes(challenge);
        byte[] sealed = enc.doFinal(challenge);
        Cipher dec = Cipher.getInstance("AES/GCM/NoPadding");
        dec.init(Cipher.DECRYPT_MODE, secret, new GCMParameterSpec(128, enc.getIV()));
        if (!java.util.Arrays.equals(challenge, dec.doFinal(sealed))) throw new IOException("Probe failed");
        return "本机密钥自测通过";
    }

    static final java.util.concurrent.ExecutorService IO =
        java.util.concurrent.Executors.newSingleThreadExecutor();

    JSONArray identified() throws Exception {
        JSONArray notes = load();
        boolean migrated = false;
        for (int i=0;i<notes.length();i++) {
            JSONObject item = notes.getJSONObject(i);
            if (!item.has("id")) {
                item.put("id", newId()).put("revision",1);
                migrated = true;
            }
        }
        if (migrated) save(notes);
        return notes;
    }

    static String newId() { return java.util.UUID.randomUUID().toString().replace("-",""); }

    private SecretKey key(boolean create) throws Exception {
        if (store.containsAlias(alias)) return (SecretKey)store.getKey(alias, null);
        if (!create) throw new IOException("Key unavailable");
        KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
        generator.init(new KeyGenParameterSpec.Builder(alias,
                KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).setKeySize(256).build());
        return generator.generateKey();
    }

    JSONArray load() throws Exception {
        byte[] data;
        try { data = file.readFully(); }
        catch (FileNotFoundException e) {
            if (file.getBaseFile().exists() || store.containsAlias(alias)) throw e;
            return new JSONArray();
        }
        if (data.length < 28) throw new IOException("Invalid notes");
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.DECRYPT_MODE, key(false), new GCMParameterSpec(128, data, 0, 12));
        return new JSONArray(new String(cipher.doFinal(data, 12, data.length - 12), StandardCharsets.UTF_8));
    }

    void save(JSONArray notes) throws Exception {
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.ENCRYPT_MODE, key(!file.getBaseFile().exists()));
        byte[] iv = cipher.getIV();
        if (iv.length != 12) throw new IOException("Unsupported IV");
        byte[] encrypted = cipher.doFinal(notes.toString().getBytes(StandardCharsets.UTF_8));
        FileOutputStream output = file.startWrite();
        try {
            output.write(iv);
            output.write(encrypted);
            file.finishWrite(output);
        } catch (Exception e) {
            file.failWrite(output);
            throw e;
        }
        if (!notes.toString().equals(load().toString())) throw new IOException("Verification failed");
    }
}
