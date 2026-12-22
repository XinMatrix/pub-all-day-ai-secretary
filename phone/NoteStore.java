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
    private static final String ALIAS = "secretary.notes.v1";
    private final AtomicFile file;
    private final KeyStore store;

    NoteStore(Context context) throws Exception {
        file = new AtomicFile(new File(context.getNoBackupFilesDir(), "notes.v1"));
        store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
    }

    private SecretKey key(boolean create) throws Exception {
        if (store.containsAlias(ALIAS)) return (SecretKey)store.getKey(ALIAS, null);
        if (!create) throw new IOException("Key unavailable");
        KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
        generator.init(new KeyGenParameterSpec.Builder(ALIAS,
                KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).setKeySize(256).build());
        return generator.generateKey();
    }

    JSONArray load() throws Exception {
        byte[] data;
        try { data = file.readFully(); }
        catch (FileNotFoundException e) {
            if (file.getBaseFile().exists() || store.containsAlias(ALIAS)) throw e;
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
