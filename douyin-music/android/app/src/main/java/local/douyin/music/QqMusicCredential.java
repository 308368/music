package local.douyin.music;

import android.content.Context;
import android.content.SharedPreferences;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;

import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.KeyStore;

import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

final class QqMusicCredential {
    private static final String KEYSTORE = "AndroidKeyStore";
    private static final String ALIAS = "qq_music_api_key";
    private static final String FIELD = "api_key";
    private static final String TRANSFORMATION = "AES/GCM/NoPadding";

    private static SharedPreferences preferences(Context context) {
        return context.getSharedPreferences("phone_qq_music", Context.MODE_PRIVATE);
    }

    private static synchronized SecretKey encryptionKey(boolean create)
            throws GeneralSecurityException, IOException {
        KeyStore store = KeyStore.getInstance(KEYSTORE);
        store.load(null);
        SecretKey key = (SecretKey) store.getKey(ALIAS, null);
        if (key != null || !create) return key;

        KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, KEYSTORE);
        generator.init(new KeyGenParameterSpec.Builder(ALIAS,
                KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .build());
        return generator.generateKey();
    }

    static boolean hasSavedKey(Context context) {
        return preferences(context).contains(FIELD);
    }

    static String read(Context context) {
        String saved = preferences(context).getString(FIELD, "");
        if (saved.isEmpty()) return "";
        try {
            ByteBuffer data = ByteBuffer.wrap(Base64.decode(saved, Base64.NO_WRAP));
            if (!data.hasRemaining()) return "";
            int ivLength = Byte.toUnsignedInt(data.get());
            if (ivLength == 0 || data.remaining() <= ivLength) return "";
            byte[] iv = new byte[ivLength];
            data.get(iv);
            byte[] encrypted = new byte[data.remaining()];
            data.get(encrypted);

            SecretKey key = encryptionKey(false);
            if (key == null) return "";
            Cipher cipher = Cipher.getInstance(TRANSFORMATION);
            cipher.init(Cipher.DECRYPT_MODE, key, new GCMParameterSpec(128, iv));
            return new String(cipher.doFinal(encrypted), StandardCharsets.UTF_8);
        } catch (GeneralSecurityException | IOException | IllegalArgumentException e) {
            return "";
        }
    }

    static void save(Context context, String value) throws GeneralSecurityException, IOException {
        SharedPreferences.Editor editor = preferences(context).edit();
        if (value.isEmpty()) {
            editor.remove(FIELD).apply();
            return;
        }

        Cipher cipher = Cipher.getInstance(TRANSFORMATION);
        cipher.init(Cipher.ENCRYPT_MODE, encryptionKey(true));
        byte[] iv = cipher.getIV();
        byte[] encrypted = cipher.doFinal(value.getBytes(StandardCharsets.UTF_8));
        byte[] combined = ByteBuffer.allocate(1 + iv.length + encrypted.length)
                .put((byte) iv.length).put(iv).put(encrypted).array();
        editor.putString(FIELD, Base64.encodeToString(combined, Base64.NO_WRAP)).apply();
    }
}
