package com.jarvis.mobile;

import android.content.Context;
import android.content.SharedPreferences;
import android.os.Build;
import android.provider.Settings;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;

import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import java.security.MessageDigest;

import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/**
 * Hardware-backed Android Keystore (AES-256-GCM on API 23+) encrypted secret storage
 * for the Gemini API key and Laptop Sync pairing token.
 */
final class SecurePrefs {

    private static final String PREFS_NAME = "jarvis_prefs";
    private static final String KEY_LEGACY_API = "gemini_api_key";
    private static final String KEY_ENC_API = "gemini_api_key_enc";
    private static final String KEY_ENC_SYNC_TOKEN = "lan_sync_token_enc";
    private static final String KEY_SYNC_HOST = "lan_sync_host";
    private static final String KEY_SYNC_CERT_FP = "lan_sync_cert_fp";
    private static final String KEY_SYNC_TLS = "lan_sync_tls";
    private static final String ANDROID_KEYSTORE = "AndroidKeyStore";
    private static final String ALIAS = "JarvisVaultAesKey";

    private SecurePrefs() {}

    private static SecretKey getOrCreateAesKey() throws Exception {
        if (Build.VERSION.SDK_INT < 23) {
            return null;
        }
        KeyStore ks = KeyStore.getInstance(ANDROID_KEYSTORE);
        ks.load(null);
        if (ks.containsAlias(ALIAS)) {
            KeyStore.Entry entry = ks.getEntry(ALIAS, null);
            if (entry instanceof KeyStore.SecretKeyEntry) {
                return ((KeyStore.SecretKeyEntry) entry).getSecretKey();
            }
        }
        KeyGenerator kg = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, ANDROID_KEYSTORE);
        kg.init(new KeyGenParameterSpec.Builder(
                ALIAS,
                KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build());
        return kg.generateKey();
    }

    private static byte[] legacyDeviceMask(Context context) {
        try {
            String androidId = Settings.Secure.getString(
                    context.getContentResolver(), Settings.Secure.ANDROID_ID);
            String seed = (context.getPackageName() + ":" + (androidId == null ? "jarvis" : androidId));
            return MessageDigest.getInstance("SHA-256").digest(seed.getBytes(StandardCharsets.UTF_8));
        } catch (Exception exc) {
            return "jarvis-fallback-seed".getBytes(StandardCharsets.UTF_8);
        }
    }

    static String encryptString(Context context, String plaintext) {
        if (plaintext == null || plaintext.trim().isEmpty()) {
            return "";
        }
        byte[] raw = plaintext.trim().getBytes(StandardCharsets.UTF_8);
        if (Build.VERSION.SDK_INT >= 23) {
            try {
                SecretKey key = getOrCreateAesKey();
                if (key != null) {
                    Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
                    c.init(Cipher.ENCRYPT_MODE, key);
                    byte[] iv = c.getIV();
                    byte[] enc = c.doFinal(raw);
                    return "gcm:"
                            + Base64.encodeToString(iv, Base64.NO_WRAP)
                            + ":"
                            + Base64.encodeToString(enc, Base64.NO_WRAP);
                }
            } catch (Exception ignored) {
            }
        }
        byte[] mask = legacyDeviceMask(context);
        byte[] xored = new byte[raw.length];
        for (int i = 0; i < raw.length; i++) {
            xored[i] = (byte) (raw[i] ^ mask[i % mask.length]);
        }
        return "obf:" + Base64.encodeToString(xored, Base64.NO_WRAP);
    }

    static String decryptString(Context context, String encoded) {
        if (encoded == null || encoded.trim().isEmpty()) {
            return "";
        }
        String trimmed = encoded.trim();
        if (trimmed.startsWith("gcm:") && Build.VERSION.SDK_INT >= 23) {
            try {
                String[] parts = trimmed.split(":", 3);
                if (parts.length == 3) {
                    byte[] iv = Base64.decode(parts[1], Base64.NO_WRAP);
                    byte[] ct = Base64.decode(parts[2], Base64.NO_WRAP);
                    SecretKey key = getOrCreateAesKey();
                    if (key != null) {
                        Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
                        c.init(Cipher.DECRYPT_MODE, key, new GCMParameterSpec(128, iv));
                        return new String(c.doFinal(ct), StandardCharsets.UTF_8);
                    }
                }
            } catch (Exception ignored) {
                return "";
            }
        }
        if (trimmed.startsWith("obf:")) {
            try {
                byte[] xored = Base64.decode(trimmed.substring(4), Base64.NO_WRAP);
                byte[] mask = legacyDeviceMask(context);
                byte[] plain = new byte[xored.length];
                for (int i = 0; i < xored.length; i++) {
                    plain[i] = (byte) (xored[i] ^ mask[i % mask.length]);
                }
                return new String(plain, StandardCharsets.UTF_8);
            } catch (Exception ignored) {
                return "";
            }
        }
        return "";
    }

    static String getApiKey(Context context) {
        if (context == null) return "";
        SharedPreferences sp = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE);
        String enc = sp.getString(KEY_ENC_API, "");
        if (!enc.isEmpty()) {
            return decryptString(context, enc);
        }
        // Automatically migrate legacy plaintext key cleanly into encrypted storage.
        String legacy = sp.getString(KEY_LEGACY_API, "").trim();
        if (!legacy.isEmpty()) {
            saveApiKey(context, legacy);
            return legacy;
        }
        return "";
    }

    static void saveApiKey(Context context, String rawKey) {
        if (context == null) return;
        SharedPreferences sp = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE);
        SharedPreferences.Editor ed = sp.edit();
        ed.remove(KEY_LEGACY_API);
        String clean = rawKey == null ? "" : rawKey.trim();
        if (clean.isEmpty()) {
            ed.remove(KEY_ENC_API);
        } else {
            ed.putString(KEY_ENC_API, encryptString(context, clean));
        }
        ed.apply();
    }

    static void saveSyncConfig(Context context, String host, String token) {
        saveSyncConfig(context, host, token, getSyncCertFp(context), isSyncTlsEnabled(context));
    }

    static void saveSyncConfig(Context context, String host, String token, String certSha256, boolean useTls) {
        if (context == null) return;
        SharedPreferences.Editor ed = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE).edit();
        ed.putString(KEY_SYNC_HOST, host == null ? "" : host.trim());
        ed.putString(KEY_SYNC_CERT_FP, certSha256 == null ? "" : certSha256.trim().toLowerCase(java.util.Locale.US));
        ed.putBoolean(KEY_SYNC_TLS, useTls);
        String tok = token == null ? "" : token.trim();
        if (tok.isEmpty()) {
            ed.remove(KEY_ENC_SYNC_TOKEN);
        } else {
            ed.putString(KEY_ENC_SYNC_TOKEN, encryptString(context, tok));
        }
        ed.apply();
    }

    static String getSyncHost(Context context) {
        if (context == null) return "";
        return context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
                .getString(KEY_SYNC_HOST, "").trim();
    }

    static String getSyncToken(Context context) {
        if (context == null) return "";
        String enc = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
                .getString(KEY_ENC_SYNC_TOKEN, "");
        return decryptString(context, enc);
    }

    static String getSyncCertFp(Context context) {
        if (context == null) return "";
        return context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
                .getString(KEY_SYNC_CERT_FP, "").trim().toLowerCase(java.util.Locale.US);
    }

    static boolean isSyncTlsEnabled(Context context) {
        if (context == null) return true;
        return context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
                .getBoolean(KEY_SYNC_TLS, true);
    }
}
