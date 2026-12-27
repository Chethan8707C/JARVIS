package com.jarvis.mobile;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.content.pm.ServiceInfo;
import android.graphics.PixelFormat;
import android.media.AudioAttributes;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.SystemClock;
import android.provider.Settings;
import android.speech.RecognitionListener;
import android.speech.SpeechRecognizer;
import android.speech.tts.TextToSpeech;
import android.speech.tts.UtteranceProgressListener;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.ViewConfiguration;
import android.view.WindowManager;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.regex.Pattern;

/**
 * Foreground microphone service + optional floating Arc Reactor overlay bubble so J.A.R.V.I.S.
 * keeps listening for wake words and responds across any app or screen-off session.
 */
public class JarvisBackgroundService extends Service {

    static final String PREFS_NAME = "jarvis_prefs";
    static final String KEY_BG_SERVICE = "bg_service_enabled";
    static final String KEY_FLOATING_BUBBLE = "floating_bubble_enabled";
    static final String KEY_ECHO_GUARD = "echo_guard_enabled";

    static final String ACTION_START = "com.jarvis.mobile.action.START_BG";
    static final String ACTION_LISTEN_NOW = "com.jarvis.mobile.action.LISTEN_NOW";
    static final String ACTION_REFRESH_CONFIG = "com.jarvis.mobile.action.REFRESH_CONFIG";
    static final String ACTION_UI_FOREGROUND = "com.jarvis.mobile.action.UI_FOREGROUND";
    static final String ACTION_STOP = "com.jarvis.mobile.action.STOP_BG";
    static final String EXTRA_UI_ACTIVE = "active";

    private static final String CHANNEL_ID = "jarvis_bg_voice";
    private static final int NOTIF_ID = 7001;

    private static volatile boolean serviceRunning = false;
    private static volatile boolean uiForegroundActive = false;

    static boolean isRunning() {
        return serviceRunning;
    }

    static void startOrUpdate(Context context, String action, boolean uiActiveFlag) {
        if (context == null) return;
        Intent i = new Intent(context, JarvisBackgroundService.class);
        i.setAction(action);
        i.putExtra(EXTRA_UI_ACTIVE, uiActiveFlag);
        try {
            if (Build.VERSION.SDK_INT >= 26) {
                context.startForegroundService(i);
            } else {
                context.startService(i);
            }
        } catch (Exception ignored) {
        }
    }

    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final ExecutorService aiExecutor = Executors.newSingleThreadExecutor();
    private final ExecutorService bridgePushExecutor = Executors.newSingleThreadExecutor();
    private volatile boolean bridgeRunning = true;
    private Thread bridgePollThread;
    private final List<String> activeWakeWords = new ArrayList<>();
    private Pattern dynamicWakePattern = JarvisSpeechSupport.DEFAULT_WAKE_PATTERN;
    private JarvisWakeEngine wakeEngine;

    private JarvisBrain brain;
    private SharedPreferences prefs;
    private JarvisNeuralTts neuralTts;
    private SpeechRecognizer recognizer;
    private TextToSpeech tts;
    private boolean neuralStreamingTurn = false;
    private boolean ttsReady = false;
    private String voiceProfile = "teen_girl";
    private float baseTtsPitch = 1.15f;
    private float baseTtsRate = 1.12f;

    private boolean listeningActive = false;
    private boolean awaitingFollowup = false;
    private boolean recognizerBusy = false;
    private boolean isSpeaking = false;
    private boolean echoGuardEnabled = true;
    private long lastSpeechEndedMs = 0L;
    private String lastSpokenReply = "";
    private int errorStreak = 0;
    private String lastPartial = "";
    private int sessionSeq = 0;
    private String statusText = "Standing by in background";

    private WindowManager overlayWm;
    private ArcReactorView bubbleView;
    private WindowManager.LayoutParams bubbleLp;

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    @Override
    public void onCreate() {
        super.onCreate();
        prefs = getSharedPreferences(PREFS_NAME, MODE_PRIVATE);
        ensureNotificationChannel();

        wakeEngine = new JarvisWakeEngine(this);
        neuralTts = new JarvisNeuralTts(this);
        neuralTts.setPlaybackListener(new JarvisNeuralTts.PlaybackListener() {
            @Override
            public void onSpeakingStart() {
                isSpeaking = true;
                statusText = "Speaking...";
                refreshBubbleAndNotification();
            }

            @Override
            public void onSpeakingDone() {
                onBackgroundSpeechFinished();
            }

            @Override
            public void onFallbackToSystemTts(String cleanSentence, String emotion, boolean firstSentence) {
                speakSystemTtsChunk(cleanSentence, emotion, firstSentence);
            }
        });
        JarvisNotificationService.setAutoAnnounceListener(summary -> mainHandler.post(() -> {
            if (!serviceRunning || uiForegroundActive || isSpeaking || listeningActive || awaitingFollowup) {
                return;
            }
            cancelRecognition();
            lastSpokenReply = summary;
            if (JarvisNeuralTts.isEnabled(this) && neuralTts != null) {
                neuralStreamingTurn = true;
                neuralTts.speakSentence(summary, "caring", true);
                neuralTts.finishTurn();
            } else {
                speakSystemTtsChunk(summary, "caring", true);
                finishSystemTtsQueue();
            }
        }));
        brain = new JarvisBrain(this, SecurePrefs.getApiKey(this), null, null);
        reloadConfigFromPrefs();
        initTts();
        startPhoneBridgeLoop();
    }

    private void startPhoneBridgeLoop() {
        JarvisNotificationService.setBridgeSyncListener(() -> {
            if (!bridgeRunning) return;
            try {
                bridgePushExecutor.execute(() -> DeviceTools.pushPhoneStateToLaptop(getApplicationContext()));
            } catch (Exception ignored) {}
        });
        bridgePollThread = new Thread(() -> {
            long lastStatePush = 0L;
            while (bridgeRunning) {
                try {
                    String host = SecurePrefs.getSyncHost(getApplicationContext());
                    String tok = SecurePrefs.getSyncToken(getApplicationContext());
                    if (host.isEmpty() || tok.isEmpty()) {
                        Thread.sleep(2500L);
                        continue;
                    }
                    long now = System.currentTimeMillis();
                    if ((now - lastStatePush) >= 25000L) {
                        DeviceTools.pushPhoneStateToLaptop(getApplicationContext());
                        lastStatePush = now;
                    }
                    boolean ok = DeviceTools.pollAndHandlePhoneCommands(getApplicationContext(), 10);
                    if (!ok) Thread.sleep(2500L);
                } catch (InterruptedException ie) {
                    break;
                } catch (Exception ignored) {
                    try { Thread.sleep(2500L); } catch (InterruptedException ie) { break; }
                }
            }
        }, "jarvis-phone-bridge");
        bridgePollThread.setDaemon(true);
        bridgePollThread.start();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        String action = intent != null ? intent.getAction() : ACTION_START;

        if (ACTION_STOP.equals(action)) {
            prefs.edit().putBoolean(KEY_BG_SERVICE, false).apply();
            cleanupAndStop();
            return START_NOT_STICKY;
        }

        if (!hasRecordAudioPermission()) {
            cleanupAndStop();
            return START_NOT_STICKY;
        }

        promoteToForeground("Say '" + String.join("' / '", activeWakeWords) + "' anytime");
        serviceRunning = true;

        if (ACTION_UI_FOREGROUND.equals(action) && intent != null) {
            uiForegroundActive = intent.getBooleanExtra(EXTRA_UI_ACTIVE, false);
            if (uiForegroundActive) {
                cancelRecognition();
                statusText = "HUD active";
            } else if (!isSpeaking && !listeningActive) {
                statusText = "Say '" + firstWakeHint() + "' anytime";
                mainHandler.postDelayed(this::startPassiveListen, 220L);
            }
            refreshBubbleAndNotification();
            return START_STICKY;
        }

        if (ACTION_REFRESH_CONFIG.equals(action)) {
            reloadConfigFromPrefs();
            refreshBubbleAndNotification();
            if (!uiForegroundActive && !isSpeaking && !recognizerBusy) {
                mainHandler.postDelayed(this::startPassiveListen, 150L);
            }
            return START_STICKY;
        }

        if (ACTION_LISTEN_NOW.equals(action)) {
            reloadConfigFromPrefs();
            refreshBubbleAndNotification();
            triggerActiveListenFromBackground();
            return START_STICKY;
        }

        reloadConfigFromPrefs();
        refreshBubbleAndNotification();
        if (!uiForegroundActive && !isSpeaking && !listeningActive && !recognizerBusy) {
            mainHandler.postDelayed(this::startPassiveListen, 200L);
        }
        return START_STICKY;
    }

    private boolean hasRecordAudioPermission() {
        if (Build.VERSION.SDK_INT < 23) return true;
        return checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED;
    }

    private void ensureNotificationChannel() {
        if (Build.VERSION.SDK_INT >= 26) {
            NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
            if (nm != null) {
                NotificationChannel ch = new NotificationChannel(
                        CHANNEL_ID,
                        "J.A.R.V.I.S. Background Voice",
                        NotificationManager.IMPORTANCE_LOW
                );
                ch.setDescription("Keeps hands-free 'Jarvis' wake listening active across apps");
                nm.createNotificationChannel(ch);
            }
        }
    }

    private Notification buildNotification(String text) {
        int piFlags = Build.VERSION.SDK_INT >= 23
                ? (PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE)
                : PendingIntent.FLAG_UPDATE_CURRENT;

        Intent openIntent = new Intent(this, MainActivity.class);
        openIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        PendingIntent openPi = PendingIntent.getActivity(this, 10, openIntent, piFlags);

        Intent listenIntent = new Intent(this, JarvisBackgroundService.class);
        listenIntent.setAction(ACTION_LISTEN_NOW);
        PendingIntent listenPi = Build.VERSION.SDK_INT >= 26
                ? PendingIntent.getForegroundService(this, 11, listenIntent, piFlags)
                : PendingIntent.getService(this, 11, listenIntent, piFlags);

        Intent stopIntent = new Intent(this, JarvisBackgroundService.class);
        stopIntent.setAction(ACTION_STOP);
        PendingIntent stopPi = PendingIntent.getService(this, 12, stopIntent, piFlags);

        Notification.Builder b = Build.VERSION.SDK_INT >= 26
                ? new Notification.Builder(this, CHANNEL_ID)
                : new Notification.Builder(this);
        b.setSmallIcon(R.drawable.ic_jarvis_notif)
                .setContentTitle("J.A.R.V.I.S. Active")
                .setContentText(text)
                .setContentIntent(openPi)
                .setOngoing(true)
                .addAction(0, "Talk Now", listenPi)
                .addAction(0, "Stop", stopPi);
        return b.build();
    }

    private void promoteToForeground(String text) {
        Notification notif = buildNotification(text);
        if (Build.VERSION.SDK_INT >= 29) {
            startForeground(NOTIF_ID, notif, ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE);
        } else {
            startForeground(NOTIF_ID, notif);
        }
    }

    private String firstWakeHint() {
        return activeWakeWords.isEmpty() ? "Jarvis" : activeWakeWords.get(0);
    }

    private void reloadConfigFromPrefs() {
        if (prefs == null) return;
        voiceProfile = prefs.getString("voice_profile", "teen_girl");
        String personaId = prefs.getString("persona_id", "desi_friend");
        echoGuardEnabled = prefs.getBoolean(KEY_ECHO_GUARD, true);
        List<String> words = JarvisSpeechSupport.parseWakeKeywords(prefs.getString("wake_words", "jarvis"));
        activeWakeWords.clear();
        activeWakeWords.addAll(words);
        dynamicWakePattern = JarvisSpeechSupport.compileWakePattern(words);
        if (wakeEngine != null) {
            wakeEngine.setActiveWakeWords(words);
        }
        if (neuralTts != null) {
            neuralTts.setVoiceProfile(voiceProfile);
        }

        if (brain != null) {
            brain.setApiKey(SecurePrefs.getApiKey(this));
            brain.setVoiceProfile(voiceProfile);
            brain.setPersona(personaId);
            brain.setWakeAliases(words);
        }
        if (ttsReady && tts != null) {
            float[] pr = JarvisSpeechSupport.applyTtsVoiceProfile(
                    tts, voiceProfile, JarvisSpeechSupport.preferredVoiceLocaleForProfile(voiceProfile));
            baseTtsPitch = pr[0];
            baseTtsRate = pr[1];
        }
        syncFloatingBubble();
    }

    private void refreshBubbleAndNotification() {
        NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        if (nm != null) {
            try {
                nm.notify(NOTIF_ID, buildNotification(statusText));
            } catch (Exception ignored) {
            }
        }
        if (bubbleView != null) {
            if (isSpeaking) {
                bubbleView.setState(ArcReactorView.State.SPEAKING);
            } else if (listeningActive || awaitingFollowup) {
                bubbleView.setState(ArcReactorView.State.LISTENING);
            } else if (statusText.startsWith("Thinking")) {
                bubbleView.setState(ArcReactorView.State.THINKING);
            } else {
                bubbleView.setState(ArcReactorView.State.STANDBY);
            }
        }
    }

    private boolean canDrawOverlay() {
        if (Build.VERSION.SDK_INT < 23) return true;
        return Settings.canDrawOverlays(this);
    }

    @SuppressLint("ClickableViewAccessibility")
    private void syncFloatingBubble() {
        boolean wantBubble = prefs != null && prefs.getBoolean(KEY_FLOATING_BUBBLE, false) && canDrawOverlay();
        if (!wantBubble) {
            removeFloatingBubble();
            return;
        }
        if (bubbleView != null) return;

        try {
            overlayWm = (WindowManager) getSystemService(WINDOW_SERVICE);
            if (overlayWm == null) return;
            int sizePx = Math.round(54 * getResources().getDisplayMetrics().density);
            int type = Build.VERSION.SDK_INT >= 26
                    ? WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY
                    : WindowManager.LayoutParams.TYPE_PHONE;
            bubbleLp = new WindowManager.LayoutParams(
                    sizePx,
                    sizePx,
                    type,
                    WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
                            | WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
                    PixelFormat.TRANSLUCENT
            );
            bubbleLp.gravity = Gravity.TOP | Gravity.START;
            bubbleLp.x = Math.round(14 * getResources().getDisplayMetrics().density);
            bubbleLp.y = Math.round(220 * getResources().getDisplayMetrics().density);

            bubbleView = new ArcReactorView(this);
            final int slop = ViewConfiguration.get(this).getScaledTouchSlop();
            final float[] startRaw = new float[2];
            final int[] startPos = new int[2];
            final boolean[] moved = {false};

            bubbleView.setOnTouchListener((v, ev) -> {
                if (bubbleLp == null || overlayWm == null) return false;
                switch (ev.getActionMasked()) {
                    case MotionEvent.ACTION_DOWN:
                        startRaw[0] = ev.getRawX();
                        startRaw[1] = ev.getRawY();
                        startPos[0] = bubbleLp.x;
                        startPos[1] = bubbleLp.y;
                        moved[0] = false;
                        return true;
                    case MotionEvent.ACTION_MOVE:
                        float dx = ev.getRawX() - startRaw[0];
                        float dy = ev.getRawY() - startRaw[1];
                        if (Math.hypot(dx, dy) > slop) {
                            moved[0] = true;
                        }
                        if (moved[0]) {
                            bubbleLp.x = startPos[0] + Math.round(dx);
                            bubbleLp.y = startPos[1] + Math.round(dy);
                            try {
                                overlayWm.updateViewLayout(bubbleView, bubbleLp);
                            } catch (Exception ignored) {
                            }
                        }
                        return true;
                    case MotionEvent.ACTION_UP:
                        if (!moved[0]) {
                            onBubbleTapped();
                        }
                        return true;
                    default:
                        return false;
                }
            });
            overlayWm.addView(bubbleView, bubbleLp);
        } catch (Exception ignored) {
            removeFloatingBubble();
        }
    }

    private void removeFloatingBubble() {
        if (bubbleView != null && overlayWm != null) {
            try {
                overlayWm.removeView(bubbleView);
            } catch (Exception ignored) {
            }
        }
        bubbleView = null;
        bubbleLp = null;
    }

    private void onBubbleTapped() {
        if (isSpeaking && tts != null) {
            try {
                tts.stop();
            } catch (Exception ignored) {
            }
            isSpeaking = false;
            statusText = "Say '" + firstWakeHint() + "' anytime";
            refreshBubbleAndNotification();
            return;
        }
        triggerActiveListenFromBackground();
    }

    private void initTts() {
        tts = new TextToSpeech(this, status -> {
            if (status != TextToSpeech.SUCCESS) {
                ttsReady = false;
                return;
            }
            if (Build.VERSION.SDK_INT >= 21) {
                tts.setAudioAttributes(new AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_ASSISTANCE_NAVIGATION_GUIDANCE)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                        .build());
            }
            ttsReady = true;
            float[] pr = JarvisSpeechSupport.applyTtsVoiceProfile(
                    tts, voiceProfile, JarvisSpeechSupport.preferredVoiceLocaleForProfile(voiceProfile));
            baseTtsPitch = pr[0];
            baseTtsRate = pr[1];
        });
        tts.setOnUtteranceProgressListener(new UtteranceProgressListener() {
            @Override
            public void onStart(String utteranceId) {
                mainHandler.post(() -> {
                    isSpeaking = true;
                    statusText = "Speaking...";
                    refreshBubbleAndNotification();
                });
            }

            @Override
            public void onDone(String utteranceId) {
                if ("jarvis_bg_part".equals(utteranceId)) return;
                onBackgroundSpeechFinished();
            }

            @Override
            public void onError(String utteranceId) {
                onBackgroundSpeechFinished();
            }
        });
    }

    private boolean isInEchoWindow() {
        if (isSpeaking) return true;
        if (!echoGuardEnabled || lastSpeechEndedMs <= 0L) return false;
        return (SystemClock.elapsedRealtime() - lastSpeechEndedMs) < 500L;
    }

    private void onBackgroundSpeechFinished() {
        mainHandler.post(() -> {
            isSpeaking = false;
            lastSpeechEndedMs = SystemClock.elapsedRealtime();
            statusText = "Say '" + firstWakeHint() + "' anytime";
            refreshBubbleAndNotification();
            DeviceTools.startPendingSongIfAny();
            if (serviceRunning && !uiForegroundActive && !listeningActive) {
                long cooldown = echoGuardEnabled ? 520L : 180L;
                mainHandler.postDelayed(this::startPassiveListen, cooldown);
            }
        });
    }

    private void recreateRecognizer() {
        if (recognizer != null) {
            try {
                recognizer.destroy();
            } catch (Exception ignored) {
            }
            recognizer = null;
        }
        if (!SpeechRecognizer.isRecognitionAvailable(this)) return;
        recognizer = SpeechRecognizer.createSpeechRecognizer(this);
        final int anchor = ++sessionSeq;
        recognizer.setRecognitionListener(new RecognitionListener() {
            @Override
            public void onReadyForSpeech(Bundle params) {
                if (sessionSeq != anchor) return;
                errorStreak = 0;
            }

            @Override
            public void onBeginningOfSpeech() {}

            @Override
            public void onRmsChanged(float rmsdB) {
                if (bubbleView != null && (listeningActive || awaitingFollowup)) {
                    bubbleView.setAudioLevel(Math.max(0f, Math.min(1f, (rmsdB + 2f) / 12f)));
                }
            }

            @Override
            public void onBufferReceived(byte[] buffer) {}

            @Override
            public void onEndOfSpeech() {}

            @Override
            public void onError(int error) {
                if (sessionSeq != anchor) return;
                recognizerBusy = false;
                boolean wasActive = listeningActive || awaitingFollowup;
                String rescued = lastPartial.trim();
                lastPartial = "";
                listeningActive = false;
                awaitingFollowup = false;

                if (wasActive && !rescued.isEmpty()) {
                    long elapsed = lastSpeechEndedMs > 0L ? (SystemClock.elapsedRealtime() - lastSpeechEndedMs) : 99999L;
                    if (!echoGuardEnabled || !JarvisSpeechSupport.isSelfEcho(rescued, lastSpokenReply, elapsed)) {
                        handleDirective(rescued, Collections.emptyList());
                        return;
                    }
                }
                if (!wasActive && !rescued.isEmpty()) {
                    long elapsed = lastSpeechEndedMs > 0L ? (SystemClock.elapsedRealtime() - lastSpeechEndedMs) : 99999L;
                    if (!echoGuardEnabled || !JarvisSpeechSupport.isSelfEcho(rescued, lastSpokenReply, elapsed)) {
                        String wakeCmd = JarvisSpeechSupport.extractWakeMatch(rescued, dynamicWakePattern, activeWakeWords);
                        if (wakeCmd != null && !wakeCmd.isEmpty()) {
                            handleDirective(wakeCmd, Collections.emptyList());
                            return;
                        }
                    }
                }
                if (error == SpeechRecognizer.ERROR_CLIENT
                        || error == SpeechRecognizer.ERROR_RECOGNIZER_BUSY
                        || error == SpeechRecognizer.ERROR_AUDIO
                        || error == SpeechRecognizer.ERROR_SERVER) {
                    errorStreak++;
                    recreateRecognizer();
                    if (errorStreak >= 5) {
                        statusText = "Mic paused — tap bubble or notification";
                        refreshBubbleAndNotification();
                        return;
                    }
                } else {
                    errorStreak = 0;
                }

                statusText = "Say '" + firstWakeHint() + "' anytime";
                refreshBubbleAndNotification();
                if (serviceRunning && !uiForegroundActive && !isSpeaking) {
                    long delay = (error == SpeechRecognizer.ERROR_NO_MATCH
                            || error == SpeechRecognizer.ERROR_SPEECH_TIMEOUT) ? 140L : 450L;
                    mainHandler.postDelayed(() -> startPassiveListen(), delay);
                }
            }

            @Override
            public void onResults(Bundle results) {
                if (sessionSeq != anchor) return;
                recognizerBusy = false;
                errorStreak = 0;
                ArrayList<String> raw = results.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
                List<String> clean = JarvisSpeechSupport.deduplicateMatches(raw);
                String heard = clean.isEmpty() ? lastPartial.trim() : clean.get(0);
                List<String> alts = clean.size() > 1 ? clean.subList(1, clean.size()) : Collections.emptyList();
                lastPartial = "";

                if (listeningActive || awaitingFollowup) {
                    listeningActive = false;
                    awaitingFollowup = false;
                    if (!heard.isEmpty()) {
                        long elapsed = lastSpeechEndedMs > 0L ? (SystemClock.elapsedRealtime() - lastSpeechEndedMs) : 99999L;
                        if (!echoGuardEnabled || !JarvisSpeechSupport.isSelfEcho(heard, lastSpokenReply, elapsed)) {
                            handleDirective(heard, alts);
                            return;
                        }
                    }
                } else {
                    for (String cand : clean) {
                        long elapsed = lastSpeechEndedMs > 0L ? (SystemClock.elapsedRealtime() - lastSpeechEndedMs) : 99999L;
                        if (echoGuardEnabled && JarvisSpeechSupport.isSelfEcho(cand, lastSpokenReply, elapsed)) {
                            continue;
                        }
                        String rem = JarvisSpeechSupport.extractWakeMatch(cand, dynamicWakePattern, activeWakeWords);
                        if (rem != null) {
                            if (rem.isEmpty()) {
                                awaitingFollowup = true;
                                triggerActiveListenFromBackground();
                            } else {
                                handleDirective(rem, Collections.emptyList());
                            }
                            return;
                        }
                    }
                }

                statusText = "Say '" + firstWakeHint() + "' anytime";
                refreshBubbleAndNotification();
                if (serviceRunning && !uiForegroundActive && !isSpeaking) {
                    mainHandler.postDelayed(() -> startPassiveListen(), 140L);
                }
            }

            @Override
            public void onPartialResults(Bundle partialResults) {
                if (sessionSeq != anchor) return;
                ArrayList<String> p = partialResults.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
                if (p != null && !p.isEmpty()) {
                    lastPartial = p.get(0).trim();
                }
            }

            @Override
            public void onEvent(int eventType, Bundle params) {}
        });
    }

    private void cancelRecognition() {
        listeningActive = false;
        awaitingFollowup = false;
        if (wakeEngine != null) {
            wakeEngine.stopMonitor();
        }
        if (recognizer != null && recognizerBusy) {
            recreateRecognizer();
        }
        recognizerBusy = false;
    }

    private void startPassiveListen() {
        if (!serviceRunning || uiForegroundActive || listeningActive || isSpeaking || recognizerBusy) return;
        if (!hasRecordAudioPermission()) return;
        if (isInEchoWindow()) {
            mainHandler.postDelayed(this::startPassiveListen, 200L);
            return;
        }
        if (wakeEngine != null) {
            statusText = JarvisWakeEngine.hasTrainedTemplates(this, activeWakeWords)
                    ? "Low-power offline wake: '" + firstWakeHint() + "'"
                    : "Low-power VAD standby: '" + firstWakeHint() + "'";
            refreshBubbleAndNotification();
            wakeEngine.startMonitor(new JarvisWakeEngine.MonitorCallback() {
                @Override
                public void onAcousticWakeExact(String keyword) {
                    mainHandler.post(() -> {
                        if (!serviceRunning || uiForegroundActive) return;
                        triggerActiveListenFromBackground();
                    });
                }

                @Override
                public void onAcousticWakeWithAudio(String keyword, byte[] wavBytes) {
                    mainHandler.post(() -> {
                        if (!serviceRunning || uiForegroundActive) return;
                        handleAudioDirective(wavBytes, keyword);
                    });
                }

                @Override
                public void onVadSpeechDetected() {
                    mainHandler.post(() -> startOneShotPassiveStt());
                }

                @Override
                public boolean isEchoWindow() {
                    return isInEchoWindow();
                }
            });
            if (wakeEngine.isMonitoring()) {
                return;
            }
        }
        startOneShotPassiveStt();
    }

    private void startOneShotPassiveStt() {
        if (!serviceRunning || uiForegroundActive || listeningActive || isSpeaking || recognizerBusy) return;
        if (!hasRecordAudioPermission() || !SpeechRecognizer.isRecognitionAvailable(this)) return;
        try {
            if (recognizer == null) recreateRecognizer();
            if (recognizer == null) return;
            lastPartial = "";
            recognizerBusy = true;
            recognizer.startListening(JarvisSpeechSupport.buildSpeechIntent(getPackageName(), false));
        } catch (Exception ignored) {
            recognizerBusy = false;
        }
    }

    private void triggerActiveListenFromBackground() {
        if (!hasRecordAudioPermission() || !SpeechRecognizer.isRecognitionAvailable(this)) {
            Intent openMain = new Intent(this, MainActivity.class);
            openMain.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
            try {
                startActivity(openMain);
            } catch (Exception ignored) {
            }
            return;
        }
        cancelRecognition();
        recreateRecognizer();
        listeningActive = true;
        statusText = "Listening...";
        refreshBubbleAndNotification();
        mainHandler.postDelayed(() -> {
            if (!listeningActive || recognizer == null) return;
            try {
                recognizerBusy = true;
                recognizer.startListening(JarvisSpeechSupport.buildSpeechIntent(getPackageName(), true));
            } catch (Exception ignored) {
                recognizerBusy = false;
                listeningActive = false;
            }
        }, 70L);
    }

    private void handleDirective(String directive, List<String> alts) {
        if (wakeEngine != null) wakeEngine.stopMonitor();
        final JarvisRoutineAlarmStore.RoutineItem matched =
                JarvisRoutineAlarmStore.matchRoutineTrigger(this, directive);
        if (matched != null) {
            statusText = "Running: " + matched.name;
            refreshBubbleAndNotification();
            aiExecutor.execute(() -> {
                String summary = JarvisRoutineAlarmStore.executeRoutineSteps(
                        this, matched, brain, null, null, step -> brain.think(step)
                );
                lastSpokenReply = summary;
                speakChunk(summary, "excited", true);
                mainHandler.post(() -> finishSpeakQueue());
            });
            return;
        }
        statusText = "Thinking: " + directive;
        refreshBubbleAndNotification();
        aiExecutor.execute(() -> brain.thinkStream(directive, alts, new JarvisBrain.StreamCallback() {
            @Override
            public void onSentence(String emotion, String sentenceClean, String fullCleanSoFar, boolean isFirstSentence) {
                JarvisSpeechSupport.ParsedSpeech ps = JarvisSpeechSupport.parseEmotionAndStripEmojis(
                        (emotion != null && !emotion.isEmpty() ? "[" + emotion + "] " : "") + sentenceClean);
                speakChunk(ps.cleanText, ps.emotion, isFirstSentence);
            }

            @Override
            public void onComplete(String emotion, String fullCleanText, boolean streamedAnyAudio) {
                JarvisSpeechSupport.ParsedSpeech ps = JarvisSpeechSupport.parseEmotionAndStripEmojis(
                        (emotion != null && !emotion.isEmpty() ? "[" + emotion + "] " : "") + fullCleanText);
                lastSpokenReply = ps.cleanText;
                if (!streamedAnyAudio) {
                    speakChunk(ps.cleanText, ps.emotion, true);
                }
                mainHandler.post(() -> finishSpeakQueue());
            }
        }));
    }

    private void handleAudioDirective(byte[] wavBytes, String wakeHint) {
        if (wakeEngine != null) wakeEngine.stopMonitor();
        statusText = "Thinking (" + wakeHint + ")...";
        refreshBubbleAndNotification();
        aiExecutor.execute(() -> brain.thinkStreamAudio(wavBytes, wakeHint, new JarvisBrain.StreamCallback() {
            @Override
            public void onSentence(String emotion, String sentenceClean, String fullCleanSoFar, boolean isFirstSentence) {
                JarvisSpeechSupport.ParsedSpeech ps = JarvisSpeechSupport.parseEmotionAndStripEmojis(
                        (emotion != null && !emotion.isEmpty() ? "[" + emotion + "] " : "") + sentenceClean);
                speakChunk(ps.cleanText, ps.emotion, isFirstSentence);
            }

            @Override
            public void onComplete(String emotion, String fullCleanText, boolean streamedAnyAudio) {
                JarvisSpeechSupport.ParsedSpeech ps = JarvisSpeechSupport.parseEmotionAndStripEmojis(
                        (emotion != null && !emotion.isEmpty() ? "[" + emotion + "] " : "") + fullCleanText);
                lastSpokenReply = ps.cleanText;
                if (!streamedAnyAudio) {
                    speakChunk(ps.cleanText, ps.emotion, true);
                }
                mainHandler.post(() -> finishSpeakQueue());
            }
        }));
    }

    private void speakChunk(String text, String emotion, boolean first) {
        if (text == null || text.trim().isEmpty()) return;
        if (JarvisNeuralTts.isEnabled(this) && neuralTts != null) {
            if (first) {
                neuralStreamingTurn = true;
                mainHandler.post(() -> {
                    isSpeaking = true;
                    statusText = "Speaking...";
                    refreshBubbleAndNotification();
                });
            }
            neuralTts.speakSentence(text, emotion, first);
            return;
        }
        if (first) neuralStreamingTurn = false;
        speakSystemTtsChunk(text, emotion, first);
    }

    private void speakSystemTtsChunk(String text, String emotion, boolean first) {
        mainHandler.post(() -> {
            if (!ttsReady || tts == null || text == null || text.trim().isEmpty()) return;
            if (first) {
                float p = baseTtsPitch;
                float r = baseTtsRate;
                if ("happy".equals(emotion)) { p += 0.06f; r += 0.04f; }
                else if ("excited".equals(emotion)) { p += 0.09f; r += 0.06f; }
                else if ("sad".equals(emotion)) { p -= 0.06f; r -= 0.06f; }
                try {
                    tts.setPitch(p);
                    tts.setSpeechRate(r);
                } catch (Exception ignored) {
                }
                isSpeaking = true;
                statusText = "Speaking...";
                refreshBubbleAndNotification();
            }
            int mode = first ? TextToSpeech.QUEUE_FLUSH : TextToSpeech.QUEUE_ADD;
            if (Build.VERSION.SDK_INT >= 21) {
                Bundle b = new Bundle();
                b.putString(TextToSpeech.Engine.KEY_PARAM_UTTERANCE_ID, "jarvis_bg_part");
                tts.speak(text, mode, b, "jarvis_bg_part");
            } else {
                java.util.HashMap<String, String> m = new java.util.HashMap<>();
                m.put(TextToSpeech.Engine.KEY_PARAM_UTTERANCE_ID, "jarvis_bg_part");
                tts.speak(text, mode, m);
            }
        });
    }

    private void finishSpeakQueue() {
        if (neuralStreamingTurn && neuralTts != null) {
            neuralStreamingTurn = false;
            neuralTts.finishTurn();
            return;
        }
        finishSystemTtsQueue();
    }

    private void finishSystemTtsQueue() {
        if (!ttsReady || tts == null || !isSpeaking) {
            onBackgroundSpeechFinished();
            return;
        }
        try {
            if (Build.VERSION.SDK_INT >= 21) {
                if (tts.playSilentUtterance(1L, TextToSpeech.QUEUE_ADD, "jarvis_bg_done") == TextToSpeech.ERROR) {
                    onBackgroundSpeechFinished();
                }
            } else {
                java.util.HashMap<String, String> m = new java.util.HashMap<>();
                m.put(TextToSpeech.Engine.KEY_PARAM_UTTERANCE_ID, "jarvis_bg_done");
                tts.playSilence(1L, TextToSpeech.QUEUE_ADD, m);
            }
        } catch (Exception exc) {
            onBackgroundSpeechFinished();
        }
    }

    private void cleanupAndStop() {
        serviceRunning = false;
        bridgeRunning = false;
        JarvisNotificationService.setBridgeSyncListener(null);
        if (bridgePollThread != null) bridgePollThread.interrupt();
        JarvisNotificationService.setAutoAnnounceListener(null);
        mainHandler.removeCallbacksAndMessages(null);
        removeFloatingBubble();
        cancelRecognition();
        if (neuralTts != null) {
            neuralTts.shutdown();
            neuralTts = null;
        }
        if (recognizer != null) {
            try {
                recognizer.destroy();
            } catch (Exception ignored) {
            }
            recognizer = null;
        }
        if (tts != null) {
            try {
                tts.stop();
                tts.shutdown();
            } catch (Exception ignored) {
            }
            tts = null;
        }
        bridgePushExecutor.shutdownNow();
        aiExecutor.shutdownNow();
        stopForeground(true);
        stopSelf();
    }

    @Override
    public void onDestroy() {
        serviceRunning = false;
        bridgeRunning = false;
        JarvisNotificationService.setBridgeSyncListener(null);
        if (bridgePollThread != null) bridgePollThread.interrupt();
        JarvisNotificationService.setAutoAnnounceListener(null);
        mainHandler.removeCallbacksAndMessages(null);
        removeFloatingBubble();
        if (neuralTts != null) {
            neuralTts.shutdown();
        }
        if (recognizer != null) {
            try {
                recognizer.destroy();
            } catch (Exception ignored) {
            }
        }
        if (tts != null) {
            try {
                tts.stop();
                tts.shutdown();
            } catch (Exception ignored) {
            }
        }
        bridgePushExecutor.shutdownNow();
        aiExecutor.shutdownNow();
        super.onDestroy();
    }
}
