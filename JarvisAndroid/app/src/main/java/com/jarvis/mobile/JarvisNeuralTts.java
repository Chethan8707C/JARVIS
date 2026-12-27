package com.jarvis.mobile;

import android.content.Context;
import android.media.AudioAttributes;
import android.media.AudioManager;
import android.media.MediaPlayer;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.util.Base64;

import java.io.ByteArrayOutputStream;
import java.io.EOFException;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.text.SimpleDateFormat;
import java.util.Arrays;
import java.util.Comparator;
import java.util.Date;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;
import java.util.TimeZone;
import java.util.UUID;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.LinkedBlockingQueue;

import javax.net.ssl.SSLSocket;
import javax.net.ssl.SSLSocketFactory;

/**
 * Pure-Java Neural Edge-TTS streaming & caching voice engine for Android.
 * Matches Windows expressive Indian neural voices (en-IN-NeerjaExpressiveNeural, en-IN-PrabhatNeural,
 * en-US-AnaNeural, en-GB-LibbyNeural, en-GB-RyanNeural) via direct Edge ReadAloud WSS or paired
 * laptop TLS relay, falling back cleanly to system TextToSpeech whenever offline.
 */
final class JarvisNeuralTts {

    static final String KEY_NEURAL_TTS = "neural_tts_enabled";
    private static final String TRUSTED_TOKEN = "6A5AA1D4EAFF4E9FB37E23D68491D6F4";
    private static final String EDGE_HOST = "speech.platform.bing.com";
    private static final String SEC_MS_GEC_VERSION = "2-143.0.3650.75";
    private static final long WIN_EPOCH_SEC = 11644473600L;
    private static final int MAX_CACHE_FILES = 40;

    interface PlaybackListener {
        void onSpeakingStart();
        void onSpeakingDone();
        void onFallbackToSystemTts(String cleanSentence, String emotion, boolean firstSentence);
    }

    private static final class QueueItem {
        final Future<File> fileFuture;
        final String cleanText;
        final String emotion;
        final boolean isFirst;
        final boolean poison;

        QueueItem(Future<File> fileFuture, String cleanText, String emotion, boolean isFirst, boolean poison) {
            this.fileFuture = fileFuture;
            this.cleanText = cleanText;
            this.emotion = emotion;
            this.isFirst = isFirst;
            this.poison = poison;
        }
    }

    private final Context appContext;
    private final File cacheDir;
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final ExecutorService synthPool = Executors.newFixedThreadPool(2);
    private final BlockingQueue<QueueItem> playQueue = new LinkedBlockingQueue<>();
    private final Object playerLock = new Object();

    private MediaPlayer activePlayer;
    private volatile boolean stopped = false;
    private volatile boolean isPlaying = false;
    private volatile PlaybackListener listener;
    private volatile String activeVoiceProfile = "teen_girl";

    JarvisNeuralTts(Context context) {
        this.appContext = context.getApplicationContext();
        this.cacheDir = new File(appContext.getCacheDir(), "tts_cache");
        if (!cacheDir.exists()) {
            //noinspection ResultOfMethodCallIgnored
            cacheDir.mkdirs();
        }
        Thread playerThread = new Thread(this::playerLoop, "jarvis-neural-player");
        playerThread.setDaemon(true);
        playerThread.start();
    }

    static boolean isEnabled(Context context) {
        if (context == null) return true;
        return context.getSharedPreferences(JarvisBackgroundService.PREFS_NAME, Context.MODE_PRIVATE)
                .getBoolean(KEY_NEURAL_TTS, true);
    }

    static void setEnabled(Context context, boolean enable) {
        if (context == null) return;
        context.getSharedPreferences(JarvisBackgroundService.PREFS_NAME, Context.MODE_PRIVATE)
                .edit().putBoolean(KEY_NEURAL_TTS, enable).apply();
    }

    void setVoiceProfile(String profileId) {
        this.activeVoiceProfile = profileId == null ? "teen_girl" : profileId.trim().toLowerCase(Locale.US);
    }

    void setPlaybackListener(PlaybackListener listener) {
        this.listener = listener;
    }

    boolean isSpeaking() {
        return isPlaying;
    }

    void speakSentence(String cleanText, String emotion, boolean isFirst) {
        if (cleanText == null || cleanText.trim().isEmpty()) return;
        if (isFirst) {
            stop();
            stopped = false;
        }
        final String prof = activeVoiceProfile;
        Future<File> fut = synthPool.submit(() -> synthesizeToCacheFile(cleanText, prof, emotion));
        playQueue.offer(new QueueItem(fut, cleanText, emotion, isFirst, false));
    }

    void finishTurn() {
        playQueue.offer(new QueueItem(null, "", "", false, true));
    }

    void stop() {
        stopped = true;
        playQueue.clear();
        synchronized (playerLock) {
            if (activePlayer != null) {
                try {
                    if (activePlayer.isPlaying()) activePlayer.stop();
                } catch (Exception ignored) {
                }
                try {
                    activePlayer.release();
                } catch (Exception ignored) {
                }
                activePlayer = null;
            }
        }
        isPlaying = false;
    }

    void shutdown() {
        stop();
        synthPool.shutdownNow();
    }

    private void playerLoop() {
        boolean notifiedStart = false;
        while (true) {
            try {
                QueueItem item = playQueue.take();
                if (item.poison) {
                    if (notifiedStart) {
                        notifiedStart = false;
                        isPlaying = false;
                        PlaybackListener l = listener;
                        if (l != null) mainHandler.post(l::onSpeakingDone);
                    }
                    continue;
                }
                if (stopped) {
                    notifiedStart = false;
                    continue;
                }
                File mp3 = null;
                try {
                    mp3 = item.fileFuture.get();
                } catch (Exception ignored) {
                }
                if (stopped) {
                    notifiedStart = false;
                    continue;
                }
                if (mp3 != null && mp3.isFile() && mp3.length() > 128) {
                    if (!notifiedStart) {
                        notifiedStart = true;
                        isPlaying = true;
                        PlaybackListener l = listener;
                        if (l != null) mainHandler.post(l::onSpeakingStart);
                    }
                    playMp3Sync(mp3);
                } else {
                    PlaybackListener l = listener;
                    if (l != null) {
                        final String t = item.cleanText;
                        final String em = item.emotion;
                        final boolean f = item.isFirst;
                        mainHandler.post(() -> l.onFallbackToSystemTts(t, em, f));
                    }
                }
            } catch (InterruptedException e) {
                break;
            } catch (Throwable ignored) {
            }
        }
    }

    private void playMp3Sync(File mp3File) {
        final Object doneLock = new Object();
        final boolean[] done = {false};
        MediaPlayer mp = new MediaPlayer();
        synchronized (playerLock) {
            if (stopped) {
                mp.release();
                return;
            }
            activePlayer = mp;
        }
        try {
            if (Build.VERSION.SDK_INT >= 21) {
                mp.setAudioAttributes(new AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_MEDIA)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                        .build());
            } else {
                mp.setAudioStreamType(AudioManager.STREAM_MUSIC);
            }
            mp.setDataSource(mp3File.getAbsolutePath());
            mp.setOnCompletionListener(p -> {
                synchronized (doneLock) {
                    done[0] = true;
                    doneLock.notifyAll();
                }
            });
            mp.setOnErrorListener((p, what, extra) -> {
                synchronized (doneLock) {
                    done[0] = true;
                    doneLock.notifyAll();
                }
                return true;
            });
            mp.prepare();
            if (!stopped) {
                mp.start();
                synchronized (doneLock) {
                    long deadline = System.currentTimeMillis() + 30000L;
                    while (!done[0] && !stopped && System.currentTimeMillis() < deadline) {
                        doneLock.wait(250L);
                    }
                }
            }
        } catch (Exception ignored) {
        } finally {
            synchronized (playerLock) {
                if (activePlayer == mp) activePlayer = null;
            }
            try {
                if (mp.isPlaying()) mp.stop();
            } catch (Exception ignored) {
            }
            try {
                mp.release();
            } catch (Exception ignored) {
            }
        }
    }

    private File synthesizeToCacheFile(String text, String profileId, String emotion) {
        try {
            String keyHex = sha256Hex(profileId + "|" + (emotion == null ? "" : emotion) + "|" + text);
            File cached = new File(cacheDir, keyHex.substring(0, 24) + ".mp3");
            if (cached.isFile() && cached.length() > 128) {
                //noinspection ResultOfMethodCallIgnored
                cached.setLastModified(System.currentTimeMillis());
                return cached;
            }

            byte[] mp3 = synthesizeViaEdgeWss(text, profileId, emotion);
            if (mp3 == null || mp3.length < 128) {
                mp3 = DeviceTools.synthesizeViaLaptop(appContext, text, profileId, emotion);
            }
            if (mp3 == null || mp3.length < 128) {
                return null;
            }
            try (FileOutputStream fos = new FileOutputStream(cached)) {
                fos.write(mp3);
            }
            pruneCache();
            return cached;
        } catch (Exception ignored) {
            return null;
        }
    }

    private void pruneCache() {
        File[] files = cacheDir.listFiles();
        if (files == null || files.length <= MAX_CACHE_FILES) return;
        Arrays.sort(files, Comparator.comparingLong(File::lastModified));
        for (int i = 0; i < files.length - MAX_CACHE_FILES; i++) {
            //noinspection ResultOfMethodCallIgnored
            files[i].delete();
        }
    }

    private static String[] voiceSpecForProfile(String profileId, String emotion) {
        String voice;
        int pitchHz;
        int ratePct;
        switch (profileId == null ? "teen_girl" : profileId) {
            case "soft_girl":
                voice = "en-IN-NeerjaExpressiveNeural"; pitchHz = 2; ratePct = 2; break;
            case "boy":
                voice = "en-IN-PrabhatNeural"; pitchHz = 6; ratePct = 10; break;
            case "anime_girl":
                voice = "en-US-AnaNeural"; pitchHz = 12; ratePct = 12; break;
            case "warm_lover":
                voice = "en-US-AvaMultilingualNeural"; pitchHz = 4; ratePct = 8; break;
            case "gentle_british":
                voice = "en-GB-LibbyNeural"; pitchHz = 6; ratePct = 10; break;
            case "cool_guy":
                voice = "en-US-AndrewMultilingualNeural"; pitchHz = 2; ratePct = 8; break;
            case "classic_jarvis":
                voice = "en-GB-RyanNeural"; pitchHz = 0; ratePct = 8; break;
            default:
                voice = "en-IN-NeerjaExpressiveNeural"; pitchHz = 10; ratePct = 12; break;
        }
        String em = emotion == null ? "" : emotion.trim().toLowerCase(Locale.US);
        if ("happy".equals(em)) { pitchHz += 3; ratePct += 4; }
        else if ("excited".equals(em)) { pitchHz += 5; ratePct += 6; }
        else if ("sad".equals(em)) { pitchHz -= 4; ratePct -= 6; }
        else if ("caring".equals(em)) { pitchHz -= 2; ratePct -= 4; }
        String pStr = (pitchHz >= 0 ? "+" : "") + pitchHz + "Hz";
        String rStr = (ratePct >= 0 ? "+" : "") + ratePct + "%";
        return new String[]{voice, pStr, rStr};
    }

    static byte[] synthesizeViaEdgeWss(String text, String profileId, String emotion) {
        String[] spec = voiceSpecForProfile(profileId, emotion);
        String voice = spec[0];
        String pitch = spec[1];
        String rate = spec[2];
        String connId = UUID.randomUUID().toString().replace("-", "");
        String reqId = UUID.randomUUID().toString().replace("-", "");
        String secMsGec = generateSecMsGecV2(System.currentTimeMillis() / 1000.0);
        String muid = UUID.randomUUID().toString().replace("-", "").toUpperCase(Locale.US);

        SSLSocket sock = null;
        try {
            SSLSocketFactory factory = (SSLSocketFactory) SSLSocketFactory.getDefault();
            sock = (SSLSocket) factory.createSocket();
            sock.connect(new InetSocketAddress(EDGE_HOST, 443), 5000);
            sock.setSoTimeout(8000);
            sock.startHandshake();

            byte[] keyBytes = new byte[16];
            new SecureRandom().nextBytes(keyBytes);
            String wsKey = Base64.encodeToString(keyBytes, Base64.NO_WRAP);

            String path = "/consumer/speech/synthesize/readaloud/edge/v1?TrustedClientToken="
                    + TRUSTED_TOKEN
                    + "&ConnectionId=" + connId
                    + "&Sec-MS-GEC=" + secMsGec
                    + "&Sec-MS-GEC-Version=" + SEC_MS_GEC_VERSION;

            String req = "GET " + path + " HTTP/1.1\r\n"
                    + "Host: " + EDGE_HOST + "\r\n"
                    + "Upgrade: websocket\r\n"
                    + "Connection: Upgrade\r\n"
                    + "Sec-WebSocket-Key: " + wsKey + "\r\n"
                    + "Sec-WebSocket-Version: 13\r\n"
                    + "Origin: chrome-extension://jdiccldimpdaibmpdkjnbmckianbfold\r\n"
                    + "Pragma: no-cache\r\n"
                    + "Cache-Control: no-cache\r\n"
                    + "Cookie: muid=" + muid + ";\r\n"
                    + "User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36 Edg/143.0.0.0\r\n\r\n";

            OutputStream out = sock.getOutputStream();
            InputStream in = sock.getInputStream();
            out.write(req.getBytes(StandardCharsets.UTF_8));
            out.flush();

            String statusLine = readHttpLine(in);
            if (statusLine == null || !statusLine.contains("101")) {
                return null;
            }
            while (true) {
                String hdr = readHttpLine(in);
                if (hdr == null || hdr.isEmpty()) break;
            }

            SimpleDateFormat jsDateFmt = new SimpleDateFormat("EEE MMM dd yyyy HH:mm:ss 'GMT+0000 (Coordinated Universal Time)'", Locale.US);
            jsDateFmt.setTimeZone(TimeZone.getTimeZone("UTC"));
            String ts = jsDateFmt.format(new Date());

            String cfgMsg = "X-Timestamp:" + ts + "\r\n"
                    + "Content-Type:application/json; charset=utf-8\r\n"
                    + "Path:speech.config\r\n\r\n"
                    + "{\"context\":{\"synthesis\":{\"audio\":{\"metadataoptions\":{"
                    + "\"sentenceBoundaryEnabled\":\"true\",\"wordBoundaryEnabled\":\"false\"},"
                    + "\"outputFormat\":\"audio-24khz-48kbitrate-mono-mp3\"}}}}\r\n";
            sendWsTextFrame(out, cfgMsg);

            String escaped = escapeXml(text);
            String ssml = "<speak version='1.0' xmlns='http://www.w3.org/2001/10/synthesis' xml:lang='en-US'>"
                    + "<voice name='" + voice + "'>"
                    + "<prosody pitch='" + pitch + "' rate='" + rate + "' volume='+0%'>"
                    + escaped
                    + "</prosody></voice></speak>";
            String ssmlMsg = "X-RequestId:" + reqId + "\r\n"
                    + "Content-Type:application/ssml+xml\r\n"
                    + "X-Timestamp:" + ts + "Z\r\n"
                    + "Path:ssml\r\n\r\n" + ssml;
            sendWsTextFrame(out, ssmlMsg);

            ByteArrayOutputStream audioOut = new ByteArrayOutputStream();
            ByteArrayOutputStream msgBuf = new ByteArrayOutputStream();
            int currentOpcode = -1;
            SecureRandom maskRnd = new SecureRandom();
            byte[] closeFrame = new byte[]{(byte) 0x88, (byte) 0x80, 0, 0, 0, 0};
            maskRnd.nextBytes(Arrays.copyOfRange(closeFrame, 2, 6));

            while (true) {
                int b0 = in.read();
                if (b0 < 0) break;
                int b1 = in.read();
                if (b1 < 0) break;
                boolean fin = (b0 & 0x80) != 0;
                int opcode = b0 & 0x0F;
                boolean masked = (b1 & 0x80) != 0;
                long len = b1 & 0x7F;
                if (len == 126) {
                    int h = in.read();
                    int l = in.read();
                    if (h < 0 || l < 0) break;
                    len = ((h & 0xFF) << 8) | (l & 0xFF);
                } else if (len == 127) {
                    long acc = 0;
                    for (int k = 0; k < 8; k++) {
                        int v = in.read();
                        if (v < 0) return audioOut.toByteArray();
                        acc = (acc << 8) | (v & 0xFF);
                    }
                    len = acc;
                }
                byte[] maskKey = new byte[4];
                if (masked) readFully(in, maskKey);
                if (len < 0 || len > 4 * 1024 * 1024) break;
                byte[] payload = new byte[(int) len];
                if (len > 0) readFully(in, payload);
                if (masked) {
                    for (int i = 0; i < payload.length; i++) payload[i] ^= maskKey[i % 4];
                }

                if (opcode == 0x8) break; // close
                if (opcode == 0x9) { // ping -> masked pong
                    if (payload.length <= 125) {
                        byte[] pm = new byte[4];
                        new SecureRandom().nextBytes(pm);
                        byte[] pong = new byte[6 + payload.length];
                        pong[0] = (byte) 0x8A;
                        pong[1] = (byte) (0x80 | payload.length);
                        System.arraycopy(pm, 0, pong, 2, 4);
                        for (int pi = 0; pi < payload.length; pi++) {
                            pong[6 + pi] = (byte) (payload[pi] ^ pm[pi % 4]);
                        }
                        out.write(pong);
                        out.flush();
                    }
                    continue;
                }
                if (opcode != 0x0) {
                    currentOpcode = opcode;
                    msgBuf.reset();
                }
                msgBuf.write(payload);
                if (!fin) continue;

                byte[] full = msgBuf.toByteArray();
                msgBuf.reset();
                if (currentOpcode == 0x1) {
                    String txt = new String(full, StandardCharsets.UTF_8);
                    if (txt.contains("Path:turn.end")) {
                        break;
                    }
                } else if (currentOpcode == 0x2 && full.length >= 2) {
                    int hdrLen = ((full[0] & 0xFF) << 8) | (full[1] & 0xFF);
                    if (2 + hdrLen <= full.length) {
                        String hdrStr = new String(full, 2, hdrLen, StandardCharsets.US_ASCII);
                        if (hdrStr.contains("Path:audio") && hdrStr.contains("audio/mpeg")) {
                            audioOut.write(full, 2 + hdrLen, full.length - 2 - hdrLen);
                        }
                    }
                }
            }
            return audioOut.toByteArray();
        } catch (Exception ignored) {
            return null;
        } finally {
            if (sock != null) {
                try { sock.close(); } catch (Exception ignored) {}
            }
        }
    }

    private static void sendWsTextFrame(OutputStream out, String text) throws IOException {
        byte[] data = text.getBytes(StandardCharsets.UTF_8);
        int len = data.length;
        ByteArrayOutputStream frame = new ByteArrayOutputStream(len + 10);
        frame.write(0x81); // FIN + text
        if (len <= 125) {
            frame.write(0x80 | len);
        } else if (len <= 65535) {
            frame.write(0x80 | 126);
            frame.write((len >> 8) & 0xFF);
            frame.write(len & 0xFF);
        } else {
            frame.write(0x80 | 127);
            for (int shift = 56; shift >= 0; shift -= 8) {
                frame.write((int) ((len >>> shift) & 0xFF));
            }
        }
        byte[] mask = new byte[4];
        new SecureRandom().nextBytes(mask);
        frame.write(mask);
        byte[] maskedData = new byte[len];
        for (int i = 0; i < len; i++) {
            maskedData[i] = (byte) (data[i] ^ mask[i % 4]);
        }
        frame.write(maskedData);
        out.write(frame.toByteArray());
        out.flush();
    }

    private static String readHttpLine(InputStream in) throws IOException {
        ByteArrayOutputStream line = new ByteArrayOutputStream();
        while (true) {
            int c = in.read();
            if (c < 0) return line.size() == 0 ? null : line.toString("US-ASCII");
            if (c == '\n') break;
            if (c != '\r') line.write(c);
        }
        return line.toString("US-ASCII");
    }

    private static void readFully(InputStream in, byte[] dst) throws IOException {
        int off = 0;
        while (off < dst.length) {
            int n = in.read(dst, off, dst.length - off);
            if (n < 0) throw new EOFException();
            off += n;
        }
    }

    private static String escapeXml(String text) {
        return text.replace("&", "&amp;")
                .replace("<", "&lt;")
                .replace(">", "&gt;")
                .replace("\"", "&quot;")
                .replace("'", "&apos;");
    }

    private static String sha256Hex(String input) throws Exception {
        byte[] d = MessageDigest.getInstance("SHA-256").digest(input.getBytes(StandardCharsets.UTF_8));
        StringBuilder sb = new StringBuilder();
        for (byte b : d) sb.append(String.format(Locale.US, "%02x", b & 0xFF));
        return sb.toString();
    }

    // ---- Edge-TTS v2 Sec-MS-GEC token generator matching edge-tts 7.3.x ----

    private static final int[] SHA256_K = {
            0x428A2F98, 0x71374491, 0xB5C0FBCF, 0xE9B5DBA5, 0x3956C25B, 0x59F111F1, 0x923F82A4, 0xAB1C5ED5,
            0xD807AA98, 0x12835B01, 0x243185BE, 0x550C7DC3, 0x72BE5D74, 0x80DEB1FE, 0x9BDC06A7, 0xC19BF174,
            0xE49B69C1, 0xEFBE4786, 0x0FC19DC6, 0x240CA1CC, 0x2DE92C6F, 0x4A7484AA, 0x5CB0A9DC, 0x76F988DA,
            0x983E5152, 0xA831C66D, 0xB00327C8, 0xBF597FC7, 0xC6E00BF3, 0xD5A79147, 0x06CA6351, 0x14292967,
            0x27B70A85, 0x2E1B2138, 0x4D2C6DFC, 0x53380D13, 0x650A7354, 0x766A0ABB, 0x81C2C92E, 0x92722C85,
            0xA2BFE8A1, 0xA81A664B, 0xC24B8B70, 0xC76C51A3, 0xD192E819, 0xD6990624, 0xF40E3585, 0x106AA070,
            0x19A4C116, 0x1E376C08, 0x2748774C, 0x34B0BCB5, 0x391C0CB3, 0x4ED8AA4A, 0x5B9CCA4F, 0x682E6FF3,
            0x748F82EE, 0x78A5636F, 0x84C87814, 0x8CC70208, 0x90BEFFFA, 0xA4506CEB, 0xBEF9A3F7, 0xC67178F2
    };
    private static final int[] SHA256_H0 = {
            0x6A09E667, 0xBB67AE85, 0x3C6EF372, 0xA54FF53A,
            0x510E527F, 0x9B05688C, 0x1F83D9AB, 0x5BE0CD19
    };
    private static final int[] SHA256_ST = {
            0xFD9FBEA2, 0x91243CE7, 0xBE499094, 0xCD2E1E0A,
            0x6C006F49, 0x04BD35AB, 0xFEB0A7E4, 0x03EFFBD2
    };
    private static final int[] SHA256_SCHED = {
            0xEB24BF9E, 0x1558691F, 0xA0C09EE2, 0x0CFA32BA, 0xA622EE8C, 0xD1DD9491, 0xC0DD25A0,
            0xF9E70AB6, 0xF0C31573, 0x7058CE4E, 0x7188E606, 0x00E5AB33, 0xD258B060, 0x72766564
    };
    private static final int[] CS64_COEFF = {
            0xE82E91B1, 0xB32700D0, 0x44DE24C6, 0x88DFF51D, 0x3BEB65BC, 0x29514038, 0xC89C5933, 0xB328CBDF,
            0x8D1EC211, 0xD405B4D5, 0x314EF5D5, 0x26E55F3C, 0xE92491B1, 0x607801C6, 0xF0A5B9D5, 0x82B2C1FB,
            0x06064CF3, 0xFA51A3DA, 0xDA79FA60, 0x207CC464, 0xBED20560, 0x3C3C74F3, 0x89F9C9F8, 0xD2D14B61,
            0x35FA38C6, 0xBB04A2C1, 0xCB49E3C6, 0xC5626167
    };

    static String generateSecMsGecV2(double unixTs) {
        double ticks = unixTs + WIN_EPOCH_SEC;
        ticks -= (ticks % 300.0);
        ticks *= 1e7;
        String inputStr = String.format(Locale.US, "%.0f%s", ticks, TRUSTED_TOKEN);
        byte[] data = inputStr.getBytes(StandardCharsets.US_ASCII);
        byte[] sha = customSha256(data);
        int[] cs = cs64Digest(data, sha);
        StringBuilder out = new StringBuilder(81);
        appendLeIntHex(out, cs[0]);
        appendLeIntHex(out, cs[1]);
        out.append('-');
        for (byte b : sha) {
            out.append(String.format(Locale.US, "%02X", b & 0xFF));
        }
        return out.toString();
    }

    private static void appendLeIntHex(StringBuilder sb, int v) {
        sb.append(String.format(Locale.US, "%02X%02X%02X%02X",
                v & 0xFF, (v >>> 8) & 0xFF, (v >>> 16) & 0xFF, (v >>> 24) & 0xFF));
    }

    private static int sigma0(int v) {
        return Integer.rotateRight(v, 7) ^ Integer.rotateRight(v, 18) ^ (v >>> 3);
    }

    private static int sigma1(int v) {
        return Integer.rotateRight(v, 17) ^ Integer.rotateRight(v, 19) ^ (v >>> 10);
    }

    private static void expandWords(int[] w, int startIdx) {
        for (int i = startIdx; i < 64; i++) {
            w[i] = sigma1(w[i - 2]) + w[i - 7] + sigma0(w[i - 15]) + w[i - 16];
        }
    }

    private static int[] shaRounds(int[] state, int[] w, int firstRound) {
        int a = state[0], b = state[1], c = state[2], d = state[3];
        int e = state[4], f = state[5], g = state[6], h = state[7];
        for (int i = firstRound; i < 64; i++) {
            int k = (firstRound == 14 && i == 14) ? 0xC9DC06A7 : SHA256_K[i];
            int S1 = Integer.rotateRight(e, 6) ^ Integer.rotateRight(e, 11) ^ Integer.rotateRight(e, 25);
            int ch = (e & f) ^ ((~e) & g);
            int t1 = h + S1 + ch + k + w[i];
            int S0 = Integer.rotateRight(a, 2) ^ Integer.rotateRight(a, 13) ^ Integer.rotateRight(a, 22);
            int maj = (a & b) ^ (a & c) ^ (b & c);
            int t2 = S0 + maj;
            h = g; g = f; f = e; e = d + t1;
            d = c; c = b; b = a; a = t1 + t2;
        }
        return new int[]{a, b, c, d, e, f, g, h};
    }

    private static byte[] customSha256(byte[] data) {
        int[] initW = new int[64];
        initW[14] = ((data[0] & 0xFF) << 16) | ((data[1] & 0xFF) << 8) | (data[2] & 0xFF);
        initW[15] = ((data[3] & 0xFF) << 24) | ((data[4] & 0xFF) << 16)
                | ((data[5] & 0xFF) << 8) | (data[6] & 0xFF);
        for (int i = 16; i < 30; i++) {
            int v = SHA256_SCHED[i - 16];
            if (i - 2 >= 14) v += (i == 16 ? (sigma1(initW[14]) ^ 0x000B92C0) : sigma1(initW[i - 2]));
            if (i - 7 >= 14) v += initW[i - 7];
            if (i - 15 >= 14) v += (i == 29 ? (sigma0(initW[14]) ^ 0x059C0B80) : sigma0(initW[i - 15]));
            initW[i] = v;
        }
        initW[30] = sigma1(initW[28]) + initW[23] + sigma0(initW[15]) + initW[14]
                + 0xC9DC06A7 - SHA256_K[14];
        expandWords(initW, 31);
        int[] wk0 = shaRounds(SHA256_ST, initW, 14);
        int[] st = new int[8];
        for (int i = 0; i < 8; i++) st[i] = SHA256_H0[i] + wk0[i];

        int remLen = data.length - 7;
        int totalBitLen = (57 + data.length) * 8;
        int zeroPad = (55 - (57 + data.length)) & 63;
        int paddedLen = remLen + 1 + zeroPad + 8;
        byte[] padded = new byte[paddedLen];
        System.arraycopy(data, 7, padded, 0, remLen);
        padded[remLen] = (byte) 0x80;
        long totalBitsL = totalBitLen & 0xFFFFFFFFL;
        for (int i = 0; i < 8; i++) {
            padded[paddedLen - 1 - i] = (byte) ((totalBitsL >>> (i * 8)) & 0xFF);
        }
        int[] blk = new int[64];
        for (int off = 0; off < padded.length; off += 64) {
            for (int i = 0; i < 16; i++) {
                int p = off + i * 4;
                blk[i] = ((padded[p] & 0xFF) << 24) | ((padded[p + 1] & 0xFF) << 16)
                        | ((padded[p + 2] & 0xFF) << 8) | (padded[p + 3] & 0xFF);
            }
            expandWords(blk, 16);
            int[] wk = shaRounds(st, blk, 0);
            for (int i = 0; i < 8; i++) st[i] += wk[i];
        }
        byte[] out = new byte[32];
        for (int i = 0; i < 8; i++) {
            out[i * 4] = (byte) ((st[i] >>> 24) & 0xFF);
            out[i * 4 + 1] = (byte) ((st[i] >>> 16) & 0xFF);
            out[i * 4 + 2] = (byte) ((st[i] >>> 8) & 0xFF);
            out[i * 4 + 3] = (byte) (st[i] & 0xFF);
        }
        return out;
    }

    private static int[] cs64Digest(byte[] data, byte[] sha) {
        int keyA = ((sha[0] & 0xFF) | ((sha[1] & 0xFF) << 8) | ((sha[2] & 0xFF) << 16) | ((sha[3] & 0xFF) << 24)) | 1;
        int keyB = ((sha[4] & 0xFF) | ((sha[5] & 0xFF) << 8) | ((sha[6] & 0xFF) << 16) | ((sha[7] & 0xFF) << 24)) | 1;
        int facA = keyA * 0x82893933;
        int facB = keyB * 0x82893933;

        byte[] p0 = new byte[1 + data.length];
        System.arraycopy(data, 0, p0, 1, data.length);
        int rem = p0.length % 4;
        int pad = rem == 0 ? 0 : (4 - rem);
        int wordCount = (p0.length + pad) / 4;
        if ((wordCount & 1) == 1) wordCount++;
        int[] words = new int[wordCount];
        for (int i = 0; i < p0.length; i++) {
            words[i / 4] |= (p0[i] & 0xFF) << ((i % 4) * 8);
        }

        int totalElems = 14 + wordCount;
        int[] terms = new int[totalElems];
        int[] offsets = new int[totalElems];
        for (int i = 0; i < 14; i++) {
            int c0 = CS64_COEFF[i * 2];
            int c1 = CS64_COEFF[i * 2 + 1];
            terms[i] = c0 * ((i & 1) == 0 ? facA : facB);
            offsets[i] = c1;
        }
        for (int i = 0; i < wordCount; i++) {
            int w = words[i];
            int t = w * ((i & 1) == 0 ? keyA : keyB);
            int o = Integer.rotateLeft(w, 16) * ((i & 1) == 0 ? 0xEF0569FB : 0xC31713DB);
            if (i == 0) {
                t += 0xF2F90B1A * facA;
                o += 0x0B1A0000;
            }
            terms[14 + i] = t;
            offsets[14 + i] = o;
        }

        int swapAcc = 0, swapLast = 0, state = 0, acc = 0;
        for (int i = 0; i + 1 < totalElems; i += 2) {
            int x = terms[i];
            int y = terms[i + 1];
            int t = Integer.rotateLeft(offsets[i] + x, 16);
            int q = t * 0x76F50F34;
            swapAcc += Integer.rotateLeft(q, 16) * 0xC3EFEA97 + q;
            t = Integer.rotateLeft(offsets[i + 1] + y, 16);
            q = t * 0x1881CE3C;
            swapLast = Integer.rotateLeft(q, 16) * 0x35BD1EC9 + q;
            swapAcc += swapLast;

            state = state * keyA + x;
            state = Integer.rotateLeft(state, 16) * 0xCF98B111;
            state = Integer.rotateLeft(state, 16) * 0x87085B9F;
            state = Integer.rotateLeft(state, 16) * 0x12CEB96D;
            state = Integer.rotateLeft(state, 16) * 0x257E1D83;
            acc += state;

            int u = state * keyB + y;
            u = Integer.rotateLeft(u, 16) * 0xA27416F5;
            u = Integer.rotateLeft(u, 16) * 0xD38396FF;
            state = Integer.rotateLeft(Integer.rotateLeft(u, 16) * 0x7C932B89, 16) * 0xBFA49F69;
            acc += state;
        }
        return new int[]{swapLast ^ state, swapAcc ^ acc};
    }
}
