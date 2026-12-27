package com.jarvis.mobile;

import android.content.Context;
import android.content.SharedPreferences;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;
import android.media.audiofx.AcousticEchoCanceler;
import android.media.audiofx.NoiseSuppressor;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * Low-power local AudioRecord VAD (Goertzel speech-band + ZCR + adaptive floor),
 * hardware AEC/NS attachment, and pure-Java 3-sample MFCC-DTW offline custom wake engine.
 */
final class JarvisWakeEngine {

    static final int SAMPLE_RATE = 16000;
    private static final int FRAME_SAMPLES = 480;  // 30ms @ 16kHz
    private static final int PREROLL_SAMPLES = 16000; // 1.0s circular pre-roll
    private static final String PREF_TEMPLATES = "wake_templates_v1";

    private static final int FFT_SIZE = 512;
    private static final int WIN_LEN = 400; // 25ms
    private static final int HOP_LEN = 160; // 10ms
    private static final int NUM_MELS = 24;
    private static final int NUM_CEPS = 13;

    // Goertzel angular constants (2 * cos(2*pi*freq/16000)) for speech vs low-frequency hum
    private static final double C_HUM_90 = 2.0 * Math.cos(2.0 * Math.PI * 90.0 / SAMPLE_RATE);
    private static final double C_HUM_160 = 2.0 * Math.cos(2.0 * Math.PI * 160.0 / SAMPLE_RATE);
    private static final double C_SP_450 = 2.0 * Math.cos(2.0 * Math.PI * 450.0 / SAMPLE_RATE);
    private static final double C_SP_950 = 2.0 * Math.cos(2.0 * Math.PI * 950.0 / SAMPLE_RATE);
    private static final double C_SP_1700 = 2.0 * Math.cos(2.0 * Math.PI * 1700.0 / SAMPLE_RATE);
    private static final double C_SP_2600 = 2.0 * Math.cos(2.0 * Math.PI * 2600.0 / SAMPLE_RATE);

    private static float[][] melBank;
    private static float[][] dctMat;
    private static float[] hammingWin;

    interface MonitorCallback {
        void onAcousticWakeExact(String keyword);
        void onAcousticWakeWithAudio(String keyword, byte[] wavBytes);
        void onVadSpeechDetected();
        boolean isEchoWindow();
    }

    static final class VadResult {
        final boolean isSpeech;
        final double rms;
        final double speechRatio;

        VadResult(boolean isSpeech, double rms, double speechRatio) {
            this.isSpeech = isSpeech;
            this.rms = rms;
            this.speechRatio = speechRatio;
        }
    }

    static final class MatchResult {
        final String keyword;
        final String kind; // "exact" or "with_command"
        final double score;

        MatchResult(String keyword, String kind, double score) {
            this.keyword = keyword;
            this.kind = kind;
            this.score = score;
        }
    }

    private final Context appContext;
    private final Object lock = new Object();
    private volatile boolean monitoring = false;
    private Thread monitorThread;
    private List<String> activeWakeWords = new ArrayList<>(Collections.singletonList("jarvis"));

    JarvisWakeEngine(Context context) {
        this.appContext = context.getApplicationContext();
        ensureDspTables();
    }

    void setActiveWakeWords(List<String> words) {
        synchronized (lock) {
            activeWakeWords.clear();
            if (words != null) {
                for (String w : words) {
                    String clean = w == null ? "" : w.trim().toLowerCase(Locale.US);
                    if (!clean.isEmpty()) activeWakeWords.add(clean);
                }
            }
            if (activeWakeWords.isEmpty()) activeWakeWords.add("jarvis");
        }
    }

    boolean isMonitoring() {
        return monitoring;
    }

    void startMonitor(MonitorCallback callback) {
        synchronized (lock) {
            if (monitoring) return;
            monitoring = true;
            monitorThread = new Thread(() -> runMonitorLoop(callback), "jarvis-android-vad");
            monitorThread.setPriority(Thread.NORM_PRIORITY - 1);
            monitorThread.start();
        }
    }

    void stopMonitor() {
        Thread toJoin;
        synchronized (lock) {
            monitoring = false;
            toJoin = monitorThread;
            monitorThread = null;
        }
        if (toJoin != null && toJoin != Thread.currentThread()) {
            try {
                toJoin.join(350L);
            } catch (InterruptedException ignored) {
            }
        }
    }

    private void runMonitorLoop(MonitorCallback callback) {
        AudioRecord record = null;
        AcousticEchoCanceler aec = null;
        NoiseSuppressor ns = null;
        try {
            int minBuf = AudioRecord.getMinBufferSize(
                    SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
            int bufBytes = Math.max(FRAME_SAMPLES * 2 * 6, Math.max(0, minBuf) * 2);
            int[] sources = {
                    MediaRecorder.AudioSource.VOICE_COMMUNICATION,
                    MediaRecorder.AudioSource.VOICE_RECOGNITION,
                    MediaRecorder.AudioSource.MIC
            };
            for (int src : sources) {
                try {
                    AudioRecord cand = new AudioRecord(
                            src, SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO,
                            AudioFormat.ENCODING_PCM_16BIT, bufBytes);
                    if (cand.getState() == AudioRecord.STATE_INITIALIZED) {
                        record = cand;
                        break;
                    }
                    cand.release();
                } catch (Exception ignored) {
                }
            }
            if (record == null) {
                monitoring = false;
                return;
            }

            try {
                int sessionId = record.getAudioSessionId();
                if (AcousticEchoCanceler.isAvailable()) {
                    aec = AcousticEchoCanceler.create(sessionId);
                    if (aec != null) aec.setEnabled(true);
                }
                if (NoiseSuppressor.isAvailable()) {
                    ns = NoiseSuppressor.create(sessionId);
                    if (ns != null) ns.setEnabled(true);
                }
            } catch (Throwable ignored) {
            }

            record.startRecording();
            short[] frame = new short[FRAME_SAMPLES];
            short[] ring = new short[PREROLL_SAMPLES];
            int ringPos = 0;
            boolean ringFull = false;

            double baselineRms = 45.0;
            int voicedStreak = 0;
            boolean capturing = false;
            List<short[]> captured = new ArrayList<>();
            int silenceFrames = 0;
            int maxFrames = 115; // ~3.45s

            while (monitoring) {
                int read = record.read(frame, 0, FRAME_SAMPLES);
                if (read <= 0) {
                    Thread.sleep(15L);
                    continue;
                }

                // Drain hardware audio silently while speaker TTS + post-tail cooldown active
                if (callback != null && callback.isEchoWindow()) {
                    voicedStreak = 0;
                    capturing = false;
                    captured.clear();
                    silenceFrames = 0;
                    ringPos = 0;
                    ringFull = false;
                    continue;
                }

                VadResult vad = analyzeSpeechFrame(frame, read, baselineRms);
                if (!capturing) {
                    for (int i = 0; i < read; i++) {
                        ring[ringPos] = frame[i];
                        ringPos = (ringPos + 1) % PREROLL_SAMPLES;
                        if (ringPos == 0) ringFull = true;
                    }

                    if (vad.isSpeech) {
                        voicedStreak++;
                        if (voicedStreak >= 4) {
                            List<String> kws;
                            synchronized (lock) {
                                kws = new ArrayList<>(activeWakeWords);
                            }
                            if (!hasTrainedTemplates(appContext, kws)) {
                                // Stop AudioRecord before handing off to OS SpeechRecognizer cleanly.
                                monitoring = false;
                                if (callback != null) callback.onVadSpeechDetected();
                                return;
                            }
                            capturing = true;
                            captured.clear();
                            int backSamples = Math.min(ringFull ? PREROLL_SAMPLES : ringPos, 9600); // ~600ms
                            short[] pre = extractPreRoll(ring, ringPos, ringFull, backSamples);
                            captured.add(pre);
                            silenceFrames = 0;
                        }
                    } else {
                        voicedStreak = 0;
                        baselineRms = 0.96 * baselineRms + 0.04 * vad.rms;
                    }
                } else {
                    captured.add(Arrays.copyOf(frame, read));
                    if (vad.isSpeech) {
                        silenceFrames = 0;
                    } else {
                        silenceFrames++;
                    }
                    if (silenceFrames >= 14 || captured.size() >= maxFrames) {
                        short[] fullPcm = concatChunks(captured);
                        captured.clear();
                        capturing = false;
                        voicedStreak = 0;

                        List<String> kws;
                        synchronized (lock) {
                            kws = new ArrayList<>(activeWakeWords);
                        }
                        MatchResult match = matchTemplates(appContext, fullPcm, kws);
                        if (match != null) {
                            monitoring = false;
                            if ("with_command".equals(match.kind)) {
                                if (callback != null) {
                                    callback.onAcousticWakeWithAudio(match.keyword, encodeWav16k(fullPcm));
                                }
                            } else {
                                if (callback != null) callback.onAcousticWakeExact(match.keyword);
                            }
                            return;
                        }
                    }
                }
            }
        } catch (Throwable ignored) {
        } finally {
            monitoring = false;
            if (aec != null) {
                try { aec.release(); } catch (Exception ignored) {}
            }
            if (ns != null) {
                try { ns.release(); } catch (Exception ignored) {}
            }
            if (record != null) {
                try { record.stop(); } catch (Exception ignored) {}
                try { record.release(); } catch (Exception ignored) {}
            }
        }
    }

    /**
     * Record a single 16 kHz spoken sample cleanly using AudioRecord for interactive 3x training.
     */
    short[] captureTrainingSample(long timeoutMs) {
        AudioRecord record = null;
        AcousticEchoCanceler aec = null;
        NoiseSuppressor ns = null;
        try {
            int minBuf = AudioRecord.getMinBufferSize(
                    SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
            int bufBytes = Math.max(FRAME_SAMPLES * 2 * 6, Math.max(0, minBuf) * 2);
            int[] sources = {
                    MediaRecorder.AudioSource.VOICE_COMMUNICATION,
                    MediaRecorder.AudioSource.VOICE_RECOGNITION,
                    MediaRecorder.AudioSource.MIC
            };
            for (int src : sources) {
                try {
                    AudioRecord cand = new AudioRecord(
                            src, SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO,
                            AudioFormat.ENCODING_PCM_16BIT, bufBytes);
                    if (cand.getState() == AudioRecord.STATE_INITIALIZED) {
                        record = cand;
                        break;
                    }
                    cand.release();
                } catch (Exception ignored) {
                }
            }
            if (record == null) return null;

            try {
                int sid = record.getAudioSessionId();
                if (AcousticEchoCanceler.isAvailable()) {
                    aec = AcousticEchoCanceler.create(sid);
                    if (aec != null) aec.setEnabled(true);
                }
                if (NoiseSuppressor.isAvailable()) {
                    ns = NoiseSuppressor.create(sid);
                    if (ns != null) ns.setEnabled(true);
                }
            } catch (Throwable ignored) {
            }

            record.startRecording();
            short[] frame = new short[FRAME_SAMPLES];
            short[] ring = new short[PREROLL_SAMPLES];
            int ringPos = 0;
            boolean ringFull = false;
            double baselineRms = 45.0;
            boolean speaking = false;
            int voicedStreak = 0;
            int silenceFrames = 0;
            List<short[]> out = new ArrayList<>();
            long deadline = System.currentTimeMillis() + Math.max(2500L, timeoutMs);

            while (System.currentTimeMillis() < deadline) {
                int read = record.read(frame, 0, FRAME_SAMPLES);
                if (read <= 0) continue;
                VadResult vad = analyzeSpeechFrame(frame, read, baselineRms);
                if (!speaking) {
                    for (int i = 0; i < read; i++) {
                        ring[ringPos] = frame[i];
                        ringPos = (ringPos + 1) % PREROLL_SAMPLES;
                        if (ringPos == 0) ringFull = true;
                    }
                    if (vad.isSpeech) {
                        voicedStreak++;
                        if (voicedStreak >= 3) {
                            speaking = true;
                            out.add(extractPreRoll(ring, ringPos, ringFull, 4800));
                            silenceFrames = 0;
                        }
                    } else {
                        voicedStreak = 0;
                        baselineRms = 0.96 * baselineRms + 0.04 * vad.rms;
                    }
                } else {
                    out.add(Arrays.copyOf(frame, read));
                    if (vad.isSpeech) silenceFrames = 0;
                    else silenceFrames++;
                    if (silenceFrames >= 12 || out.size() >= 85) {
                        return trimSilence(concatChunks(out));
                    }
                }
            }
            if (speaking && !out.isEmpty()) {
                return trimSilence(concatChunks(out));
            }
            return null;
        } catch (Throwable ignored) {
            return null;
        } finally {
            if (aec != null) { try { aec.release(); } catch (Exception ignored) {} }
            if (ns != null) { try { ns.release(); } catch (Exception ignored) {} }
            if (record != null) {
                try { record.stop(); } catch (Exception ignored) {}
                try { record.release(); } catch (Exception ignored) {}
            }
        }
    }

    static VadResult analyzeSpeechFrame(short[] frame, int len, double baselineRms) {
        if (frame == null || len < 32) {
            return new VadResult(false, 0.0, 0.0);
        }
        double sumSq = 0.0;
        int zc = 0;
        double prev = frame[0];
        for (int i = 0; i < len; i++) {
            double s = frame[i];
            sumSq += s * s;
            if (i > 0 && ((s >= 0 && prev < 0) || (s < 0 && prev >= 0))) zc++;
            prev = s;
        }
        double rms = Math.sqrt(sumSq / len);
        double gate = Math.max(90.0, baselineRms * 2.15);
        if (rms < gate) {
            return new VadResult(false, rms, 0.0);
        }
        double zcr = zc / (double) (len - 1);
        if (zcr < 0.015 || zcr > 0.42) {
            return new VadResult(false, rms, 0.05);
        }
        double humE = goertzelPower(frame, len, C_HUM_90) + goertzelPower(frame, len, C_HUM_160);
        double spE = goertzelPower(frame, len, C_SP_450)
                + goertzelPower(frame, len, C_SP_950)
                + goertzelPower(frame, len, C_SP_1700)
                + goertzelPower(frame, len, C_SP_2600);
        double ratio = spE / Math.max(1e-3, spE + humE);
        boolean ok = ratio >= 0.48 && spE > humE * 0.9;
        return new VadResult(ok, rms, ratio);
    }

    private static double goertzelPower(short[] samples, int len, double coeff) {
        double q1 = 0.0, q2 = 0.0;
        for (int i = 0; i < len; i++) {
            double q0 = coeff * q1 - q2 + (samples[i] / 32768.0);
            q2 = q1;
            q1 = q0;
        }
        return q1 * q1 + q2 * q2 - q1 * q2 * coeff;
    }

    private static short[] extractPreRoll(short[] ring, int ringPos, boolean ringFull, int maxSamples) {
        int available = ringFull ? PREROLL_SAMPLES : ringPos;
        int take = Math.min(available, maxSamples);
        short[] out = new short[take];
        int start = (ringPos - take + PREROLL_SAMPLES) % PREROLL_SAMPLES;
        for (int i = 0; i < take; i++) {
            out[i] = ring[(start + i) % PREROLL_SAMPLES];
        }
        return out;
    }

    private static short[] concatChunks(List<short[]> chunks) {
        int total = 0;
        for (short[] c : chunks) total += c.length;
        short[] merged = new short[total];
        int off = 0;
        for (short[] c : chunks) {
            System.arraycopy(c, 0, merged, off, c.length);
            off += c.length;
        }
        return merged;
    }

    static short[] trimSilence(short[] pcm) {
        if (pcm == null || pcm.length < 320) return pcm;
        int frame = 160;
        int nFrames = pcm.length / frame;
        if (nFrames < 5) return pcm;
        double[] rms = new double[nFrames];
        double peak = 0.0;
        for (int f = 0; f < nFrames; f++) {
            double s = 0.0;
            int off = f * frame;
            for (int i = 0; i < frame; i++) {
                double v = pcm[off + i];
                s += v * v;
            }
            rms[f] = Math.sqrt(s / frame);
            if (rms[f] > peak) peak = rms[f];
        }
        if (peak < 30.0) return new short[0];
        double gate = Math.max(65.0, peak * 0.14);
        int first = -1, last = -1;
        for (int f = 0; f < nFrames; f++) {
            if (rms[f] >= gate) {
                if (first < 0) first = f;
                last = f;
            }
        }
        if (first < 0) return pcm;
        int start = Math.max(0, first - 4) * frame;
        int end = Math.min(nFrames, last + 5) * frame;
        return Arrays.copyOfRange(pcm, start, end);
    }

    static byte[] encodeWav16k(short[] pcm) {
        ByteArrayOutputStream out = new ByteArrayOutputStream(44 + pcm.length * 2);
        int dataBytes = pcm.length * 2;
        int byteRate = SAMPLE_RATE * 2;
        writeAscii(out, "RIFF");
        writeIntLE(out, 36 + dataBytes);
        writeAscii(out, "WAVE");
        writeAscii(out, "fmt ");
        writeIntLE(out, 16);
        writeShortLE(out, 1);
        writeShortLE(out, 1);
        writeIntLE(out, SAMPLE_RATE);
        writeIntLE(out, byteRate);
        writeShortLE(out, 2);
        writeShortLE(out, 16);
        writeAscii(out, "data");
        writeIntLE(out, dataBytes);
        for (short s : pcm) {
            out.write(s & 0xff);
            out.write((s >> 8) & 0xff);
        }
        return out.toByteArray();
    }

    private static void writeAscii(ByteArrayOutputStream o, String s) {
        for (int i = 0; i < s.length(); i++) o.write((byte) s.charAt(i));
    }

    private static void writeIntLE(ByteArrayOutputStream o, int v) {
        o.write(v & 0xff);
        o.write((v >> 8) & 0xff);
        o.write((v >> 16) & 0xff);
        o.write((v >> 24) & 0xff);
    }

    private static void writeShortLE(ByteArrayOutputStream o, int v) {
        o.write(v & 0xff);
        o.write((v >> 8) & 0xff);
    }

    private static synchronized void ensureDspTables() {
        if (melBank != null) return;
        hammingWin = new float[WIN_LEN];
        for (int i = 0; i < WIN_LEN; i++) {
            hammingWin[i] = (float) (0.54 - 0.46 * Math.cos(2.0 * Math.PI * i / (WIN_LEN - 1)));
        }

        double minMel = 2595.0 * Math.log10(1.0 + 80.0 / 700.0);
        double maxMel = 2595.0 * Math.log10(1.0 + 7600.0 / 700.0);
        int[] bins = new int[NUM_MELS + 2];
        for (int m = 0; m < NUM_MELS + 2; m++) {
            double mel = minMel + (maxMel - minMel) * m / (NUM_MELS + 1);
            double hz = 700.0 * (Math.pow(10.0, mel / 2595.0) - 1.0);
            bins[m] = (int) Math.floor((FFT_SIZE + 1) * hz / SAMPLE_RATE);
        }
        melBank = new float[NUM_MELS][FFT_SIZE / 2 + 1];
        for (int m = 1; m <= NUM_MELS; m++) {
            int l = bins[m - 1];
            int c = Math.max(l + 1, bins[m]);
            int r = Math.max(c + 1, bins[m + 1]);
            for (int k = l; k < Math.min(c, FFT_SIZE / 2 + 1); k++) {
                melBank[m - 1][k] = (k - l) / (float) (c - l);
            }
            for (int k = c; k < Math.min(r, FFT_SIZE / 2 + 1); k++) {
                melBank[m - 1][k] = (r - k) / (float) (r - c);
            }
        }

        dctMat = new float[NUM_CEPS][NUM_MELS];
        float scale = (float) Math.sqrt(2.0 / NUM_MELS);
        for (int k = 0; k < NUM_CEPS; k++) {
            for (int n = 0; n < NUM_MELS; n++) {
                dctMat[k][n] = (float) Math.cos(Math.PI * (k + 1) * (n + 0.5) / NUM_MELS) * scale;
            }
        }
    }

    static float[][] extractRawMfcc(short[] pcm) {
        ensureDspTables();
        if (pcm == null || pcm.length < WIN_LEN + HOP_LEN * 8) return null;
        float maxAbs = 0f;
        for (short s : pcm) {
            float a = Math.abs((float) s);
            if (a > maxAbs) maxAbs = a;
        }
        if (maxAbs < 30f) return null;

        float[] emph = new float[pcm.length];
        emph[0] = pcm[0] / maxAbs;
        for (int i = 1; i < pcm.length; i++) {
            emph[i] = (pcm[i] - 0.97f * pcm[i - 1]) / maxAbs;
        }

        int nFrames = 1 + (emph.length - WIN_LEN) / HOP_LEN;
        float[][] mfcc = new float[nFrames][NUM_CEPS];
        double[] real = new double[FFT_SIZE];
        double[] imag = new double[FFT_SIZE];
        float[] power = new float[FFT_SIZE / 2 + 1];

        for (int f = 0; f < nFrames; f++) {
            Arrays.fill(real, 0.0);
            Arrays.fill(imag, 0.0);
            int off = f * HOP_LEN;
            for (int i = 0; i < WIN_LEN; i++) {
                real[i] = emph[off + i] * hammingWin[i];
            }
            fft512(real, imag);
            for (int k = 0; k <= FFT_SIZE / 2; k++) {
                power[k] = (float) ((real[k] * real[k] + imag[k] * imag[k]) / FFT_SIZE);
            }
            float[] logMel = new float[NUM_MELS];
            for (int m = 0; m < NUM_MELS; m++) {
                float e = 1e-6f;
                float[] w = melBank[m];
                for (int k = 0; k <= FFT_SIZE / 2; k++) e += power[k] * w[k];
                logMel[m] = (float) Math.log(e);
            }
            for (int c = 0; c < NUM_CEPS; c++) {
                float sum = 0f;
                float[] d = dctMat[c];
                for (int m = 0; m < NUM_MELS; m++) sum += logMel[m] * d[m];
                mfcc[f][c] = sum;
            }
        }

        float[][] out = new float[nFrames][NUM_CEPS * 2];
        for (int f = 0; f < nFrames; f++) {
            System.arraycopy(mfcc[f], 0, out[f], 0, NUM_CEPS);
            int prev = Math.max(0, f - 1);
            int next = Math.min(nFrames - 1, f + 1);
            for (int c = 0; c < NUM_CEPS; c++) {
                out[f][NUM_CEPS + c] = 0.5f * (mfcc[next][c] - mfcc[prev][c]);
            }
        }
        return out;
    }

    private static void fft512(double[] real, double[] imag) {
        int n = FFT_SIZE;
        int j = 0;
        for (int i = 1; i < n; i++) {
            int bit = n >> 1;
            while ((j & bit) != 0) {
                j ^= bit;
                bit >>= 1;
            }
            j ^= bit;
            if (i < j) {
                double tr = real[i]; real[i] = real[j]; real[j] = tr;
                double ti = imag[i]; imag[i] = imag[j]; imag[j] = ti;
            }
        }
        for (int len = 2; len <= n; len <<= 1) {
            double ang = -2.0 * Math.PI / len;
            double wlenR = Math.cos(ang);
            double wlenI = Math.sin(ang);
            for (int i = 0; i < n; i += len) {
                double wr = 1.0, wi = 0.0;
                int half = len >> 1;
                for (int k = 0; k < half; k++) {
                    int u = i + k, v = u + half;
                    double tr = wr * real[v] - wi * imag[v];
                    double ti = wr * imag[v] + wi * real[v];
                    real[v] = real[u] - tr;
                    imag[v] = imag[u] - ti;
                    real[u] += tr;
                    imag[u] += ti;
                    double nwr = wr * wlenR - wi * wlenI;
                    wi = wr * wlenI + wi * wlenR;
                    wr = nwr;
                }
            }
        }
    }

    private static float[][] cmvnSlice(float[][] raw, int start, int end) {
        int len = Math.max(1, end - start);
        int dim = raw[0].length;
        float[] mean = new float[dim];
        float[] var = new float[dim];
        for (int i = start; i < end; i++) {
            for (int d = 0; d < dim; d++) mean[d] += raw[i][d];
        }
        for (int d = 0; d < dim; d++) mean[d] /= len;
        for (int i = start; i < end; i++) {
            for (int d = 0; d < dim; d++) {
                float diff = raw[i][d] - mean[d];
                var[d] += diff * diff;
            }
        }
        float[] invStd = new float[dim];
        for (int d = 0; d < dim; d++) {
            invStd[d] = 1.0f / (float) Math.max(1e-4, Math.sqrt(var[d] / len));
        }
        float[][] normed = new float[len][dim];
        for (int i = 0; i < len; i++) {
            for (int d = 0; d < dim; d++) {
                normed[i][d] = (raw[start + i][d] - mean[d]) * invStd[d];
            }
            float l2 = 0f;
            for (int d = 0; d < dim; d++) l2 += normed[i][d] * normed[i][d];
            float invL2 = 1.0f / (float) Math.max(1e-5, Math.sqrt(l2));
            for (int d = 0; d < dim; d++) normed[i][d] *= invL2;
        }
        return normed;
    }

    private static float[] dtwWindow(float[][] tmplUnit, float[][] queryRaw, int start, int end) {
        float[][] q = cmvnSlice(queryRaw, start, end);
        int tLen = tmplUnit.length;
        int qLen = q.length;
        if (tLen < 8 || qLen < Math.max(8, (int) (tLen * 0.55))) {
            return new float[]{999f, 0f};
        }
        float[][] dist = new float[tLen][qLen];
        int dim = tmplUnit[0].length;
        for (int i = 0; i < tLen; i++) {
            float[] ti = tmplUnit[i];
            for (int j = 0; j < qLen; j++) {
                float dot = 0f;
                float[] qj = q[j];
                for (int d = 0; d < dim; d++) dot += ti[d] * qj[d];
                dot = Math.max(-1f, Math.min(1f, dot));
                dist[i][j] = (float) Math.sqrt(Math.max(0f, 2f - 2f * dot));
            }
        }
        float[][] dp = new float[tLen][qLen];
        for (int i = 0; i < tLen; i++) Arrays.fill(dp[i], 1e9f);
        dp[0][0] = dist[0][0];
        for (int s = 1; s < Math.min(qLen, 16); s++) {
            dp[0][s] = Math.min(dp[0][s - 1], dist[0][s]);
        }
        for (int i = 1; i < tLen; i++) {
            for (int j = 0; j < qLen; j++) {
                float best = dp[i - 1][j];
                if (j > 0 && dp[i - 1][j - 1] < best) best = dp[i - 1][j - 1];
                if (j > 1) {
                    float skip = dp[i - 1][j - 2] + dist[i][j - 1];
                    if (skip < best) best = skip;
                }
                dp[i][j] = dist[i][j] + best;
            }
        }
        int minEnd = Math.max(0, (int) (tLen * 0.55) - 1);
        float bestVal = 1e9f;
        int bestEnd = minEnd;
        for (int j = minEnd; j < qLen; j++) {
            if (dp[tLen - 1][j] < bestVal) {
                bestVal = dp[tLen - 1][j];
                bestEnd = j;
            }
        }
        return new float[]{bestVal / tLen, bestEnd};
    }

    static synchronized boolean addTrainingSample(Context context, String keyword, short[] pcm) {
        if (context == null || pcm == null) return false;
        String kw = keyword == null ? "" : keyword.trim().toLowerCase(Locale.US);
        if (kw.isEmpty()) return false;
        short[] trimmed = trimSilence(pcm);
        float[][] raw = extractRawMfcc(trimmed);
        if (raw == null || raw.length < 14 || raw.length > 240) return false;
        float[][] unit = cmvnSlice(raw, 0, raw.length);

        try {
            SharedPreferences prefs = context.getSharedPreferences(JarvisBackgroundService.PREFS_NAME, Context.MODE_PRIVATE);
            String jsonStr = prefs.getString(PREF_TEMPLATES, "{}");
            JSONObject root = new JSONObject(jsonStr);
            JSONArray arr = root.optJSONArray(kw);
            if (arr == null) arr = new JSONArray();

            JSONArray framesJson = new JSONArray();
            for (float[] row : unit) {
                JSONArray r = new JSONArray();
                for (float val : row) r.put(Math.round(val * 1000f) / 1000.0);
                framesJson.put(r);
            }
            arr.put(framesJson);
            while (arr.length() > 5) {
                arr.remove(0);
            }
            root.put(kw, arr);
            prefs.edit().putString(PREF_TEMPLATES, root.toString()).apply();
            return true;
        } catch (Exception ignored) {
            return false;
        }
    }

    static synchronized Map<String, Integer> getTrainedSummary(Context context) {
        Map<String, Integer> summary = new LinkedHashMap<>();
        if (context == null) return summary;
        try {
            SharedPreferences prefs = context.getSharedPreferences(JarvisBackgroundService.PREFS_NAME, Context.MODE_PRIVATE);
            JSONObject root = new JSONObject(prefs.getString(PREF_TEMPLATES, "{}"));
            JSONArray names = root.names();
            if (names != null) {
                for (int i = 0; i < names.length(); i++) {
                    String k = names.getString(i);
                    JSONArray arr = root.optJSONArray(k);
                    if (arr != null && arr.length() > 0) summary.put(k, arr.length());
                }
            }
        } catch (Exception ignored) {
        }
        return summary;
    }

    static synchronized boolean hasTrainedTemplates(Context context, List<String> activeWords) {
        Map<String, Integer> map = getTrainedSummary(context);
        if (map.isEmpty()) return false;
        if (activeWords == null || activeWords.isEmpty()) return true;
        for (String w : activeWords) {
            if (w != null && map.containsKey(w.trim().toLowerCase(Locale.US))) return true;
        }
        return false;
    }

    static synchronized void clearTrained(Context context, String keyword) {
        if (context == null) return;
        SharedPreferences prefs = context.getSharedPreferences(JarvisBackgroundService.PREFS_NAME, Context.MODE_PRIVATE);
        if (keyword == null || keyword.trim().isEmpty() || "all".equalsIgnoreCase(keyword.trim())) {
            prefs.edit().remove(PREF_TEMPLATES).apply();
            return;
        }
        try {
            JSONObject root = new JSONObject(prefs.getString(PREF_TEMPLATES, "{}"));
            root.remove(keyword.trim().toLowerCase(Locale.US));
            prefs.edit().putString(PREF_TEMPLATES, root.toString()).apply();
        } catch (Exception ignored) {
        }
    }

    static MatchResult matchTemplates(Context context, short[] pcm, List<String> activeWords) {
        if (context == null || pcm == null) return null;
        short[] trimmed = trimSilence(pcm);
        float[][] qRaw = extractRawMfcc(trimmed);
        if (qRaw == null || qRaw.length < 14) return null;

        try {
            SharedPreferences prefs = context.getSharedPreferences(JarvisBackgroundService.PREFS_NAME, Context.MODE_PRIVATE);
            JSONObject root = new JSONObject(prefs.getString(PREF_TEMPLATES, "{}"));
            JSONArray keys = root.names();
            if (keys == null || keys.length() == 0) return null;

            String bestKw = null;
            float bestAgg = 999f;
            int bestEndFrame = 0;

            for (int kIdx = 0; kIdx < keys.length(); kIdx++) {
                String kw = keys.getString(kIdx);
                if (activeWords != null && !activeWords.isEmpty() && !activeWords.contains(kw)) {
                    continue;
                }
                JSONArray samples = root.optJSONArray(kw);
                if (samples == null || samples.length() == 0) continue;

                List<float[]> scores = new ArrayList<>();
                for (int s = 0; s < samples.length(); s++) {
                    JSONArray fJson = samples.getJSONArray(s);
                    int tLen = fJson.length();
                    if (tLen < 8) continue;
                    int dim = fJson.getJSONArray(0).length();
                    float[][] tmpl = new float[tLen][dim];
                    for (int r = 0; r < tLen; r++) {
                        JSONArray row = fJson.getJSONArray(r);
                        for (int d = 0; d < dim; d++) tmpl[r][d] = (float) row.getDouble(d);
                    }

                    float bestSampleD = 999f;
                    int bestSampleEnd = tLen;
                    if (qRaw.length <= (int) (tLen * 1.45)) {
                        float[] res = dtwWindow(tmpl, qRaw, 0, qRaw.length);
                        bestSampleD = res[0];
                        bestSampleEnd = (int) res[1];
                    } else {
                        int[] starts = {0, 8, 18};
                        double[] mults = {0.95, 1.22};
                        for (int st : starts) {
                            if (st >= qRaw.length - (int) (tLen * 0.6)) break;
                            for (double mult : mults) {
                                int en = Math.min(qRaw.length, st + Math.max(10, (int) Math.round(tLen * mult)));
                                float[] res = dtwWindow(tmpl, qRaw, st, en);
                                if (res[0] < bestSampleD) {
                                    bestSampleD = res[0];
                                    bestSampleEnd = st + (int) res[1];
                                }
                            }
                        }
                    }
                    scores.add(new float[]{bestSampleD, bestSampleEnd});
                }

                if (scores.isEmpty()) continue;
                scores.sort((a, b) -> Float.compare(a[0], b[0]));
                float top = scores.get(0)[0];
                float agg = scores.size() >= 2 ? (0.65f * top + 0.35f * scores.get(1)[0]) : top;
                if (agg < bestAgg) {
                    bestAgg = agg;
                    bestKw = kw;
                    bestEndFrame = (int) scores.get(0)[1];
                }
            }

            if (bestKw == null || bestAgg > 0.72f) return null;

            int tailSampleStart = Math.min(trimmed.length, bestEndFrame * HOP_LEN + WIN_LEN);
            boolean hasTrailing = false;
            if (trimmed.length - tailSampleStart >= (int) (SAMPLE_RATE * 0.28)) {
                double tailSum = 0.0;
                int tailN = trimmed.length - tailSampleStart;
                for (int i = tailSampleStart; i < trimmed.length; i++) {
                    double v = trimmed[i];
                    tailSum += v * v;
                }
                double tailRms = Math.sqrt(tailSum / Math.max(1, tailN));
                if (tailRms >= 120.0) hasTrailing = true;
            }
            double conf = Math.max(0.0, Math.min(1.0, 1.0 - bestAgg / 1.4));
            return new MatchResult(bestKw, hasTrailing ? "with_command" : "exact", conf);
        } catch (Exception ignored) {
            return null;
        }
    }
}
