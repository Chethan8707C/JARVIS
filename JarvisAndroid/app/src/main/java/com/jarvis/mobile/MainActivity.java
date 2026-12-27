package com.jarvis.mobile;

import android.Manifest;
import android.app.Activity;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.media.AudioAttributes;
import android.media.AudioManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.provider.Settings;
import android.speech.RecognitionListener;
import android.speech.RecognizerIntent;
import android.speech.SpeechRecognizer;
import android.speech.tts.TextToSpeech;
import android.speech.tts.UtteranceProgressListener;
import android.text.InputType;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.view.inputmethod.EditorInfo;
import android.widget.AdapterView;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Spinner;
import android.widget.TextView;

import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Date;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Main J.A.R.V.I.S. Android HUD Activity with reliable inline + fallback speech
 * recognition, audible TextToSpeech, real-time telemetry, and offline-first tools.
 */
public class MainActivity extends Activity {

    private static final String PREFS_NAME = "jarvis_prefs";
    private static final String KEY_API = "gemini_api_key";
    private static final String KEY_VOICE_PROFILE = "voice_profile";
    private static final String KEY_PERSONA = "persona_id";
    private static final String KEY_WAKE_WORDS = "wake_words";
    private static final String DEFAULT_WAKE_WORDS = "jarvis";
    private static final String VOICE_TEEN_GIRL = "teen_girl";
    private static final String DEFAULT_PERSONA = "desi_friend";
    private static final int REQ_RECORD_AUDIO = 101;
    private static final int REQ_MEDIA_AUDIO = 102;
    private static final int REQ_SPEECH_DIALOG = 103;
    private static final int REQ_CONTACTS_CALL = 104;
    private static final int REQ_BG_PERMS = 105;
    private static final int REQ_SCAN_QR = 201;
    private static final int REQ_PICK_DROP_FILE = 202;
    private static final int MAX_TRANSCRIPT_CARDS = 35;
    private final List<String> activeWakeWords = new ArrayList<>();
    private Pattern dynamicWakePattern = JarvisSpeechSupport.DEFAULT_WAKE_PATTERN;

    private ArcReactorView reactorView;
    private TextView statusBadge;
    private TextView statusSubtext;
    private TextView telemetryRam;
    private TextView telemetryBattery;
    private ScrollView transcriptScroll;
    private LinearLayout transcriptContainer;
    private EditText inputCommand;
    private Button btnWakeToggle;

    // Left Slide-Over Settings Drawer views
    private View drawerBackdrop;
    private ScrollView settingsDrawer;
    private Spinner spinnerVoice;
    private Spinner spinnerPersona;
    private Button btnBgService;
    private Button btnFloatingBubble;
    private Button btnInAppHelper;
    private Button btnContactsPerm;
    private Button btnNotifAccess;
    private Button btnAutoAnnounce;
    private Button btnNeuralTts;
    private EditText drawerWakeInput;
    private TextView drawerWakeTrainStatus;
    private EditText drawerApiInput;
    private Button btnToggleApiMask;
    private EditText drawerSyncHost;
    private EditText drawerSyncToken;
    private TextView drawerNotesTimersSummary;
    private EditText drawerMemKey;
    private EditText drawerMemVal;
    private LinearLayout drawerMemList;
    private EditText drawerAlarmTime;
    private Spinner spinnerAlarmRepeat;
    private EditText drawerAlarmLabel;
    private EditText drawerRoutineName;
    private EditText drawerRoutineActions;
    private LinearLayout drawerRoutinesList;
    private Button btnDrawerKeepAwake;
    private Button btnDrawerEchoGuard;

    private final BroadcastReceiver alarmUiReceiver = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent intent) {
            if (intent == null) return;
            String lbl = intent.getStringExtra(JarvisAlarmReceiver.EXTRA_ALARM_LABEL);
            String clean = (lbl == null || lbl.trim().isEmpty()) ? "Alarm" : lbl.trim();
            String alert = "Hey, your alarm is going off: " + clean;
            appendMessage("JARVIS", alert, "happy");
            speakReply("[happy] " + alert);
            if (drawerOpen) {
                refreshNotesAndTimersCard();
            }
        }
    };

    private String voiceProfile = VOICE_TEEN_GIRL;
    private String personaId = DEFAULT_PERSONA;
    private float baseTtsPitch = 1.15f;
    private float baseTtsRate = 1.12f;
    private boolean drawerOpen = false;
    private boolean suppressingSpinnerEvents = false;
    private boolean apiKeyVisible = false;
    private boolean keepAwakeEnabled = false;
    private boolean echoGuardEnabled = true;
    private boolean wakeTrainingActive = false;
    private boolean bgServiceEnabled = false;
    private boolean floatingBubbleEnabled = false;
    private boolean pendingBgStartAfterPerm = false;
    private boolean pendingOverlayEnableAfterReturn = false;

    private static final class ActiveTimer {
        final String label;
        final long triggerElapsedMs;
        final Runnable callback;

        ActiveTimer(String label, long triggerElapsedMs, Runnable callback) {
            this.label = label;
            this.triggerElapsedMs = triggerElapsedMs;
            this.callback = callback;
        }
    }

    private final List<ActiveTimer> activeTimers = new ArrayList<>();

    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final ExecutorService aiExecutor = Executors.newSingleThreadExecutor();

    private SharedPreferences prefs;
    private JarvisBrain brain;
    private JarvisWakeEngine wakeEngine;
    private JarvisNeuralTts neuralTts;
    private SpeechRecognizer speechRecognizer;
    private TextToSpeech tts;
    private boolean neuralStreamingTurn = false;
    private boolean ttsReady = false;
    private boolean ttsStarted = false;

    private boolean wakeEnabled = false;
    private boolean listeningActiveCommand = false;
    private boolean awaitingFollowupCommand = false;
    private boolean wakeDetectedInPartial = false;
    private boolean recognizerBusy = false;
    private boolean readyForSpeechReceived = false;
    private boolean speechStarted = false;
    private boolean isSpeaking = false;
    private boolean preferDialogFallback = false;
    private int passiveErrorStreak = 0;
    private long lastSpeechEndedMs = 0L;
    private String lastSpokenReply = "";
    private String lastPartialSpeech = "";
    private String lastSubmittedDirective = "";
    private String pendingDirectiveAfterAudioPerm = "";
    private int listenSessionId = 0;

    private final Runnable telemetryTick = new Runnable() {
        @Override
        public void run() {
            updateTelemetry();
            if (drawerOpen) {
                refreshNotesAndTimersCard();
            }
            mainHandler.postDelayed(this, 2000L);
        }
    };

    private final Runnable speakingWaveTick = new Runnable() {
        @Override
        public void run() {
            if (!isSpeaking) {
                reactorView.setAudioLevel(0f);
                return;
            }
            double t = System.currentTimeMillis() / 1000.0;
            float env = (float) (0.48 + 0.28 * Math.sin(t * 14.0) + 0.2 * Math.cos(t * 23.0));
            reactorView.setAudioLevel(Math.max(0.1f, Math.min(1f, env)));
            mainHandler.postDelayed(this, 45L);
        }
    };

    private final Runnable readyWatchdog = new Runnable() {
        @Override
        public void run() {
            if (listeningActiveCommand && !readyForSpeechReceived) {
                preferDialogFallback = true;
                cancelVoiceCapture();
                setHudState(ArcReactorView.State.STANDBY);
                launchSystemVoicePrompt();
            }
        }
    };

    private final Runnable ttsWatchdog = new Runnable() {
        @Override
        public void run() {
            if (isSpeaking) {
                if (!ttsStarted) {
                    appendMessage("SYSTEM", "TTS audio engine did not start output — check Android Text-to-Speech settings or media volume.");
                }
                if (tts != null) {
                    try {
                        tts.stop();
                    } catch (Exception ignored) {
                    }
                }
                onSpeechFinished();
            }
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_main);
        setVolumeControlStream(AudioManager.STREAM_MUSIC);

        prefs = getSharedPreferences(PREFS_NAME, MODE_PRIVATE);
        DeviceTools.setCurrentActivity(this);
        reactorView = findViewById(R.id.arc_reactor);
        statusBadge = findViewById(R.id.status_badge);
        statusSubtext = findViewById(R.id.status_subtext);
        telemetryRam = findViewById(R.id.telemetry_ram);
        telemetryBattery = findViewById(R.id.telemetry_battery);
        transcriptScroll = findViewById(R.id.transcript_scroll);
        transcriptContainer = findViewById(R.id.transcript_container);
        inputCommand = findViewById(R.id.input_command);
        btnWakeToggle = findViewById(R.id.btn_wake_toggle);
        Button btnSend = findViewById(R.id.btn_send);
        Button btnSettings = findViewById(R.id.btn_settings);

        voiceProfile = prefs.getString(KEY_VOICE_PROFILE, VOICE_TEEN_GIRL);
        personaId = prefs.getString(KEY_PERSONA, DEFAULT_PERSONA);
        echoGuardEnabled = prefs.getBoolean(JarvisBackgroundService.KEY_ECHO_GUARD, true);
        wakeEngine = new JarvisWakeEngine(this);
        neuralTts = new JarvisNeuralTts(this);
        neuralTts.setVoiceProfile(voiceProfile);
        neuralTts.setPlaybackListener(new JarvisNeuralTts.PlaybackListener() {
            @Override
            public void onSpeakingStart() {
                mainHandler.removeCallbacks(ttsWatchdog);
                ttsStarted = true;
                isSpeaking = true;
                setHudState(ArcReactorView.State.SPEAKING);
                mainHandler.post(speakingWaveTick);
            }

            @Override
            public void onSpeakingDone() {
                onSpeechFinished();
            }

            @Override
            public void onFallbackToSystemTts(String cleanSentence, String emotion, boolean firstSentence) {
                speakSystemChunkFallback(cleanSentence, emotion, firstSentence);
            }
        });
        bgServiceEnabled = prefs.getBoolean(JarvisBackgroundService.KEY_BG_SERVICE, false);
        floatingBubbleEnabled = prefs.getBoolean(JarvisBackgroundService.KEY_FLOATING_BUBBLE, false);

        JarvisRoutineAlarmStore.rescheduleAllEnabledAlarms(this);
        IntentFilter alarmFilter = new IntentFilter(JarvisAlarmReceiver.ACTION_ALARM_ALERT_UI);
        if (Build.VERSION.SDK_INT >= 33) {
            registerReceiver(alarmUiReceiver, alarmFilter, Context.RECEIVER_NOT_EXPORTED);
        } else {
            registerReceiver(alarmUiReceiver, alarmFilter);
        }

        initSettingsDrawerViews(btnSettings);

        String savedKey = SecurePrefs.getApiKey(this);
        brain = new JarvisBrain(
                this,
                savedKey,
                msg -> runOnUiThread(() -> {
                    appendMessage("SYSTEM", msg);
                    if (drawerOpen) {
                        refreshNotesAndTimersCard();
                        refreshDrawerMemoryList();
                    }
                }),
                () -> runOnUiThread(() -> {
                    pendingDirectiveAfterAudioPerm = lastSubmittedDirective;
                    requestAudioStoragePermission();
                })
        );
        brain.setVoiceProfile(voiceProfile);
        brain.setPersona(personaId);
        setActiveWakeWords(prefs.getString(KEY_WAKE_WORDS, DEFAULT_WAKE_WORDS), false);
        brain.setTaskActionsListener(new JarvisBrain.TaskActionsListener() {
            @Override
            public void onKeepScreenOn(boolean enable) {
                runOnUiThread(() -> applyKeepScreenOn(enable));
            }

            @Override
            public void onScheduleTimer(double minutes, String label) {
                long delayMs = Math.max(1500L, Math.round(minutes * 60000.0));
                String cleanLabel = (label == null || label.trim().isEmpty()) ? "Time's up!" : label.trim();
                long triggerAt = SystemClock.elapsedRealtime() + delayMs;
                final ActiveTimer[] holder = new ActiveTimer[1];
                Runnable fireTask = () -> {
                    activeTimers.remove(holder[0]);
                    if (drawerOpen) refreshNotesAndTimersCard();
                    String alert = "Hey, your timer is up: " + cleanLabel;
                    appendMessage("JARVIS", alert, "happy");
                    speakReply("[happy] " + alert);
                };
                holder[0] = new ActiveTimer(cleanLabel, triggerAt, fireTask);
                activeTimers.add(holder[0]);
                mainHandler.postDelayed(fireTask, delayMs);
                runOnUiThread(() -> {
                    if (drawerOpen) refreshNotesAndTimersCard();
                });
            }

            @Override
            public void onPersonaChanged(String nextId, String personaLabel) {
                runOnUiThread(() -> {
                    personaId = nextId;
                    prefs.edit().putString(KEY_PERSONA, nextId).apply();
                    syncDrawerSelections();
                    notifyBgServiceConfigChanged();
                    appendMessage("SYSTEM", "Persona switched to: " + personaLabel);
                });
            }

            @Override
            public void onVoiceChanged(String nextVoiceId, String voiceLabel) {
                runOnUiThread(() -> {
                    voiceProfile = nextVoiceId;
                    prefs.edit().putString(KEY_VOICE_PROFILE, nextVoiceId).apply();
                    syncDrawerSelections();
                    applyTtsVoiceProfile(JarvisSpeechSupport.preferredVoiceLocaleForProfile(nextVoiceId));
                    notifyBgServiceConfigChanged();
                    appendMessage("SYSTEM", "Voice switched to: " + voiceLabel);
                });
            }

            @Override
            public void onWakeWordsSynced(String rawWords) {
                runOnUiThread(() -> {
                    setActiveWakeWords(rawWords, true);
                    appendMessage("SYSTEM", "Updated wake words from laptop: " + rawWords);
                });
            }
        });

        initTts();
        recreateSpeechRecognizer();

        reactorView.setOnClickListener(v -> onReactorClicked());
        btnWakeToggle.setOnClickListener(v -> onToggleWake());
        btnSend.setOnClickListener(v -> submitTextInput());
        inputCommand.setOnEditorActionListener((v, actionId, event) -> {
            if (actionId == EditorInfo.IME_ACTION_SEND
                    || (event != null && event.getKeyCode() == KeyEvent.KEYCODE_ENTER
                    && event.getAction() == KeyEvent.ACTION_DOWN)) {
                submitTextInput();
                return true;
            }
            return false;
        });

        appendMessage("JARVIS", "Hey! All set and ready — tap the Arc Reactor to talk, or open the ⋮ settings menu on the top right.");
        if (!brain.isConfigured()) {
            appendMessage("SYSTEM", "Tap the ⋮ button next to STANDBY to save your Gemini API key.");
        }
        updateTelemetry();
        mainHandler.postDelayed(telemetryTick, 2000L);
        handlePairDeepLink(getIntent());
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        handlePairDeepLink(intent);
    }

    private void initTts() {
        tts = new TextToSpeech(this, status -> {
            if (status != TextToSpeech.SUCCESS) {
                ttsReady = false;
                runOnUiThread(() -> appendMessage(
                        "SYSTEM",
                        "Text-to-Speech unavailable on this device — responses will appear as text."
                ));
                return;
            }

            if (android.os.Build.VERSION.SDK_INT >= 21) {
                try {
                    tts.setAudioAttributes(new AudioAttributes.Builder()
                            .setUsage(AudioAttributes.USAGE_MEDIA)
                            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                            .build());
                } catch (Exception ignored) {
                }
            }

            Locale indianEnglish = new Locale("en", "IN");
            Locale[] candidates = {indianEnglish, Locale.UK, Locale.US, Locale.getDefault()};
            ttsReady = false;
            Locale chosenLocale = null;
            for (Locale loc : candidates) {
                if (loc == null) {
                    continue;
                }
                int res = tts.setLanguage(loc);
                if (res >= TextToSpeech.LANG_AVAILABLE) {
                    ttsReady = true;
                    chosenLocale = loc;
                    break;
                }
            }

            if (!ttsReady) {
                runOnUiThread(() -> appendMessage(
                        "SYSTEM",
                        "No installed TTS voice language data found. Install Speech Services in Android Settings to hear voice."
                ));
                return;
            }

            applyTtsVoiceProfile(chosenLocale);
        });

        tts.setOnUtteranceProgressListener(new UtteranceProgressListener() {
            @Override
            public void onStart(String utteranceId) {
                runOnUiThread(() -> {
                    ttsStarted = true;
                    isSpeaking = true;
                    setHudState(ArcReactorView.State.SPEAKING);
                    mainHandler.post(speakingWaveTick);
                });
            }

            @Override
            public void onDone(String utteranceId) {
                if ("jarvis_reply_part".equals(utteranceId)) {
                    return;
                }
                onSpeechFinished();
            }

            @Override
            public void onError(String utteranceId) {
                onSpeechFinished();
            }
        });
    }

    private void applyTtsVoiceProfile(Locale baseLocale) {
        if (tts == null || !ttsReady) {
            return;
        }
        float[] pr = JarvisSpeechSupport.applyTtsVoiceProfile(tts, voiceProfile, baseLocale);
        baseTtsPitch = pr[0];
        baseTtsRate = pr[1];
    }

    private void setVoiceProfile(String nextProfile, boolean speakPreview) {
        String normalized = nextProfile == null ? VOICE_TEEN_GIRL : nextProfile;
        voiceProfile = normalized;
        prefs.edit().putString(KEY_VOICE_PROFILE, normalized).apply();
        brain.setVoiceProfile(normalized);
        syncDrawerSelections();
        if (neuralTts != null) {
            neuralTts.setVoiceProfile(normalized);
        }
        applyTtsVoiceProfile(JarvisSpeechSupport.preferredVoiceLocaleForProfile(normalized));
        notifyBgServiceConfigChanged();
        String label = JarvisBrain.getVoiceLabel(normalized);
        appendMessage("SYSTEM", "Voice set to: " + label);
        if (speakPreview) {
            speakReply("[happy] Hey! Switched to " + label + ", how does this sound?");
        }
    }

    private void setPersonaProfile(String nextPersona, boolean speakPreview) {
        String normalized = nextPersona == null ? DEFAULT_PERSONA : nextPersona;
        personaId = normalized;
        prefs.edit().putString(KEY_PERSONA, normalized).apply();
        brain.setPersona(normalized);
        syncDrawerSelections();
        notifyBgServiceConfigChanged();
        String label = JarvisBrain.getPersonaLabel(normalized);
        appendMessage("SYSTEM", "Persona set to: " + label);
        if (speakPreview) {
            speakReply("[happy] Switched persona to " + label + ", ready whenever you are!");
        }
    }

    private void onSpeechFinished() {
        runOnUiThread(() -> {
            mainHandler.removeCallbacks(ttsWatchdog);
            isSpeaking = false;
            ttsStarted = false;
            lastSpeechEndedMs = SystemClock.elapsedRealtime();
            reactorView.setAudioLevel(0f);
            if (reactorView.getState() == ArcReactorView.State.SPEAKING) {
                setHudState(ArcReactorView.State.STANDBY);
            }
            // Start queued offline song cleanly right after voice confirmation finishes.
            DeviceTools.startPendingSongIfAny();
            if (wakeEnabled && !listeningActiveCommand && !wakeTrainingActive) {
                long cooldown = echoGuardEnabled ? 520L : 150L;
                mainHandler.postDelayed(this::startPassiveWakeListen, cooldown);
            }
        });
    }

    private void recreateSpeechRecognizer() {
        if (speechRecognizer != null) {
            try {
                speechRecognizer.destroy();
            } catch (Exception ignored) {
            }
            speechRecognizer = null;
        }
        if (!SpeechRecognizer.isRecognitionAvailable(this)) {
            return;
        }
        speechRecognizer = SpeechRecognizer.createSpeechRecognizer(this);
        final int boundId = ++listenSessionId;
        bindRecognitionListener(boundId);
    }

    private void bindRecognitionListener(int sessionAnchor) {
        if (speechRecognizer == null) {
            return;
        }
        speechRecognizer.setRecognitionListener(new RecognitionListener() {
            @Override
            public void onReadyForSpeech(Bundle params) {
                if (listenSessionId != sessionAnchor) {
                    return;
                }
                readyForSpeechReceived = true;
                passiveErrorStreak = 0;
                mainHandler.removeCallbacks(readyWatchdog);
                if (listeningActiveCommand) {
                    statusSubtext.setText("I'M LISTENING — GO AHEAD!");
                }
            }

            @Override
            public void onBeginningOfSpeech() {
                if (listenSessionId != sessionAnchor) {
                    return;
                }
                speechStarted = true;
            }

            @Override
            public void onRmsChanged(float rmsdB) {
                if (listenSessionId == sessionAnchor && (listeningActiveCommand || wakeDetectedInPartial)) {
                    float norm = Math.max(0f, Math.min(1f, (rmsdB + 2f) / 12f));
                    reactorView.setAudioLevel(norm);
                }
            }

            @Override
            public void onBufferReceived(byte[] buffer) {}

            @Override
            public void onEndOfSpeech() {
                if (listenSessionId == sessionAnchor
                        && (listeningActiveCommand || awaitingFollowupCommand || wakeDetectedInPartial)) {
                    setHudState(ArcReactorView.State.THINKING);
                }
            }

            @Override
            public void onError(int error) {
                if (listenSessionId != sessionAnchor) {
                    return;
                }
                mainHandler.removeCallbacks(readyWatchdog);
                recognizerBusy = false;
                reactorView.setAudioLevel(0f);

                boolean wasActive = listeningActiveCommand || awaitingFollowupCommand;
                boolean hadPartialWake = wakeDetectedInPartial;
                String rescued = lastPartialSpeech.trim();
                lastPartialSpeech = "";
                listeningActiveCommand = false;
                awaitingFollowupCommand = false;
                wakeDetectedInPartial = false;

                if (wasActive) {
                    if (!rescued.isEmpty()) {
                        long elapsed = lastSpeechEndedMs > 0L ? (SystemClock.elapsedRealtime() - lastSpeechEndedMs) : 99999L;
                        if (echoGuardEnabled && JarvisSpeechSupport.isSelfEcho(rescued, lastSpokenReply, elapsed)) {
                            setHudState(ArcReactorView.State.STANDBY);
                            if (wakeEnabled && !isSpeaking) {
                                mainHandler.postDelayed(() -> startPassiveWakeListen(), 350L);
                            }
                            return;
                        }
                        processUserDirective(rescued);
                        return;
                    }
                    setHudState(ArcReactorView.State.STANDBY);

                    if (error == SpeechRecognizer.ERROR_AUDIO
                            || error == SpeechRecognizer.ERROR_CLIENT
                            || error == SpeechRecognizer.ERROR_RECOGNIZER_BUSY
                            || error == SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS
                            || error == SpeechRecognizer.ERROR_SERVER
                            || (!speechStarted && (error == SpeechRecognizer.ERROR_NO_MATCH
                            || error == SpeechRecognizer.ERROR_SPEECH_TIMEOUT))) {
                        preferDialogFallback = true;
                        recreateSpeechRecognizer();
                        appendMessage("SYSTEM", "Switching to system voice input (" + speechErrorName(error) + ")...");
                        launchSystemVoicePrompt();
                        return;
                    }

                    appendMessage("SYSTEM", "Voice capture ended (" + speechErrorName(error) + "). Tap reactor to retry.");
                    if (wakeEnabled && !isSpeaking && reactorView.getState() == ArcReactorView.State.STANDBY) {
                        mainHandler.postDelayed(() -> startPassiveWakeListen(), 180L);
                    }
                    return;
                }

                // Passive wake-word mode: rescue partial if wake word was captured before timeout/no-match.
                if (!rescued.isEmpty()) {
                    long elapsed = lastSpeechEndedMs > 0L ? (SystemClock.elapsedRealtime() - lastSpeechEndedMs) : 99999L;
                    if (!(echoGuardEnabled && JarvisSpeechSupport.isSelfEcho(rescued, lastSpokenReply, elapsed))
                            && handleWakeCandidates(Collections.singletonList(rescued))) {
                        return;
                    }
                }
                if (hadPartialWake && !isSpeaking && reactorView.getState() != ArcReactorView.State.STANDBY) {
                    setHudState(ArcReactorView.State.STANDBY);
                }

                if (error == SpeechRecognizer.ERROR_CLIENT
                        || error == SpeechRecognizer.ERROR_RECOGNIZER_BUSY
                        || error == SpeechRecognizer.ERROR_AUDIO
                        || error == SpeechRecognizer.ERROR_SERVER) {
                    passiveErrorStreak++;
                    recreateSpeechRecognizer();
                    if (passiveErrorStreak >= 4) {
                        wakeEnabled = false;
                        updateWakeButtonUi();
                        appendMessage(
                                "SYSTEM",
                                "Continuous 'Jarvis' wake listening is blocked on this phone ("
                                        + speechErrorName(error)
                                        + "). Tap the Arc Reactor directly to speak."
                        );
                        return;
                    }
                } else {
                    passiveErrorStreak = 0;
                }

                if (wakeEnabled && !isSpeaking && reactorView.getState() == ArcReactorView.State.STANDBY) {
                    long delay = (error == SpeechRecognizer.ERROR_NO_MATCH
                            || error == SpeechRecognizer.ERROR_SPEECH_TIMEOUT) ? 80L : 250L;
                    mainHandler.postDelayed(() -> startPassiveWakeListen(), delay);
                }
            }

            @Override
            public void onResults(Bundle results) {
                if (listenSessionId != sessionAnchor) {
                    return;
                }
                mainHandler.removeCallbacks(readyWatchdog);
                recognizerBusy = false;
                passiveErrorStreak = 0;
                reactorView.setAudioLevel(0f);

                ArrayList<String> rawMatches = results.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
                List<String> cleanMatches = JarvisSpeechSupport.deduplicateMatches(rawMatches);
                String heard = cleanMatches.isEmpty() ? lastPartialSpeech.trim() : cleanMatches.get(0);
                List<String> alts = cleanMatches.size() > 1
                        ? cleanMatches.subList(1, cleanMatches.size())
                        : Collections.emptyList();
                String rescuedPartial = lastPartialSpeech.trim();
                lastPartialSpeech = "";
                boolean hadPartialWake = wakeDetectedInPartial;
                wakeDetectedInPartial = false;

                if (listeningActiveCommand || awaitingFollowupCommand) {
                    listeningActiveCommand = false;
                    awaitingFollowupCommand = false;
                    if (!heard.isEmpty()) {
                        long elapsed = lastSpeechEndedMs > 0L ? (SystemClock.elapsedRealtime() - lastSpeechEndedMs) : 99999L;
                        if (echoGuardEnabled && JarvisSpeechSupport.isSelfEcho(heard, lastSpokenReply, elapsed)) {
                            setHudState(ArcReactorView.State.STANDBY);
                            if (wakeEnabled && !isSpeaking) {
                                mainHandler.postDelayed(() -> startPassiveWakeListen(), 350L);
                            }
                            return;
                        }
                        processUserDirective(heard, alts);
                    } else {
                        setHudState(ArcReactorView.State.STANDBY);
                        appendMessage("SYSTEM", "Did not catch speech clearly. Opening voice prompt...");
                        launchSystemVoicePrompt();
                    }
                    return;
                }

                if (!rescuedPartial.isEmpty() && !cleanMatches.contains(rescuedPartial)) {
                    List<String> passiveCandidates = new ArrayList<>(cleanMatches);
                    passiveCandidates.add(rescuedPartial);
                    cleanMatches = passiveCandidates;
                }

                if (!cleanMatches.isEmpty()) {
                    long elapsed = lastSpeechEndedMs > 0L ? (SystemClock.elapsedRealtime() - lastSpeechEndedMs) : 99999L;
                    if (!echoGuardEnabled || !JarvisSpeechSupport.isSelfEcho(cleanMatches.get(0), lastSpokenReply, elapsed)) {
                        if (handleWakeCandidates(cleanMatches)) {
                            return;
                        }
                    }
                }
                if (hadPartialWake && !isSpeaking && reactorView.getState() != ArcReactorView.State.STANDBY) {
                    setHudState(ArcReactorView.State.STANDBY);
                }

                if (wakeEnabled && !isSpeaking && reactorView.getState() == ArcReactorView.State.STANDBY) {
                    mainHandler.postDelayed(() -> startPassiveWakeListen(), 80L);
                }
            }

            @Override
            public void onPartialResults(Bundle partialResults) {
                if (listenSessionId != sessionAnchor) {
                    return;
                }
                ArrayList<String> partials = partialResults.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
                if (partials != null && !partials.isEmpty()) {
                    String partial = partials.get(0).trim();
                    if (!partial.isEmpty()) {
                        lastPartialSpeech = partial;
                        if (listeningActiveCommand || awaitingFollowupCommand) {
                            statusSubtext.setText("\"" + partial + "\"");
                        } else {
                            String matchedRem = JarvisSpeechSupport.extractWakeMatch(partial, dynamicWakePattern, activeWakeWords);
                            if (matchedRem != null) {
                                if (!wakeDetectedInPartial) {
                                    wakeDetectedInPartial = true;
                                    setHudState(ArcReactorView.State.LISTENING);
                                }
                                statusSubtext.setText(matchedRem.isEmpty()
                                        ? "I'M LISTENING — GO AHEAD!"
                                        : "\"" + matchedRem + "\"");
                            }
                        }
                    }
                }
            }

            @Override
            public void onEvent(int eventType, Bundle params) {}
        });
    }

    private void setActiveWakeWords(String raw, boolean persist) {
        List<String> parsed = JarvisSpeechSupport.parseWakeKeywords(raw);
        activeWakeWords.clear();
        activeWakeWords.addAll(parsed);
        dynamicWakePattern = JarvisSpeechSupport.compileWakePattern(parsed);

        if (persist && prefs != null) {
            StringBuilder joined = new StringBuilder();
            for (int i = 0; i < parsed.size(); i++) {
                if (i > 0) joined.append(", ");
                joined.append(parsed.get(i));
            }
            prefs.edit().putString(KEY_WAKE_WORDS, joined.toString()).apply();
            notifyBgServiceConfigChanged();
        }
        if (brain != null) {
            brain.setWakeAliases(parsed);
        }
        if (drawerWakeInput != null && prefs != null) {
            drawerWakeInput.setText(prefs.getString(KEY_WAKE_WORDS, DEFAULT_WAKE_WORDS));
        }
        if (reactorView != null && reactorView.getState() == ArcReactorView.State.STANDBY && statusSubtext != null) {
            statusSubtext.setText(formatStandbyWakeHint());
        }
    }

    private String formatStandbyWakeHint() {
        if (activeWakeWords.isEmpty()) {
            return "TAP REACTOR OR SAY 'JARVIS'";
        }
        StringBuilder sb = new StringBuilder("TAP REACTOR OR SAY ");
        int count = Math.min(3, activeWakeWords.size());
        for (int i = 0; i < count; i++) {
            if (i > 0) sb.append(" / ");
            sb.append("'").append(activeWakeWords.get(i).toUpperCase(Locale.US)).append("'");
        }
        return sb.toString();
    }

    private boolean handleWakeCandidates(List<String> candidates) {
        if (candidates == null || candidates.isEmpty()) {
            return false;
        }
        boolean wakeMatched = false;
        List<String> trailingCommands = new ArrayList<>();
        Set<String> seenLower = new LinkedHashSet<>();

        for (String candidate : candidates) {
            String remainder = JarvisSpeechSupport.extractWakeMatch(candidate, dynamicWakePattern, activeWakeWords);
            if (remainder == null) {
                continue;
            }
            wakeMatched = true;
            if (!remainder.isEmpty() && seenLower.add(remainder.toLowerCase(Locale.US))) {
                trailingCommands.add(remainder);
            }
        }

        if (!wakeMatched) {
            return false;
        }
        if (!trailingCommands.isEmpty()) {
            String primary = trailingCommands.get(0);
            List<String> alts = trailingCommands.size() > 1
                    ? trailingCommands.subList(1, trailingCommands.size())
                    : Collections.emptyList();
            processUserDirective(primary, alts);
            return true;
        }
        appendMessage("SYSTEM", "Wake word detected. Listening for command...");
        awaitingFollowupCommand = true;
        startActiveListening();
        return true;
    }

    private static String speechErrorName(int error) {
        switch (error) {
            case SpeechRecognizer.ERROR_NETWORK_TIMEOUT: return "network timeout";
            case SpeechRecognizer.ERROR_NETWORK: return "network error";
            case SpeechRecognizer.ERROR_AUDIO: return "audio error";
            case SpeechRecognizer.ERROR_SERVER: return "server error";
            case SpeechRecognizer.ERROR_CLIENT: return "client error";
            case SpeechRecognizer.ERROR_SPEECH_TIMEOUT: return "speech timeout";
            case SpeechRecognizer.ERROR_NO_MATCH: return "no speech matched";
            case SpeechRecognizer.ERROR_RECOGNIZER_BUSY: return "recognizer busy";
            case SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS: return "missing mic permission";
            default: return "code " + error;
        }
    }

    private boolean ensureMicPermission() {
        if (android.os.Build.VERSION.SDK_INT < 23) {
            return true;
        }
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
            return true;
        }
        requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, REQ_RECORD_AUDIO);
        return false;
    }

    private void requestAudioStoragePermission() {
        if (android.os.Build.VERSION.SDK_INT < 23) {
            return;
        }
        if (android.os.Build.VERSION.SDK_INT >= 33) {
            requestPermissions(new String[]{Manifest.permission.READ_MEDIA_AUDIO}, REQ_MEDIA_AUDIO);
        } else {
            requestPermissions(new String[]{Manifest.permission.READ_EXTERNAL_STORAGE}, REQ_MEDIA_AUDIO);
        }
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode == REQ_RECORD_AUDIO && grantResults.length > 0
                && grantResults[0] == PackageManager.PERMISSION_GRANTED) {
            appendMessage("SYSTEM", "Mic is ready! Go ahead and speak anytime.");
            startActiveListening();
        } else if (requestCode == REQ_RECORD_AUDIO) {
            wakeEnabled = false;
            updateWakeButtonUi();
            appendMessage("SYSTEM", "Microphone permission denied — text commands remain active.");
        } else if (requestCode == REQ_MEDIA_AUDIO && grantResults.length > 0
                && grantResults[0] == PackageManager.PERMISSION_GRANTED) {
            String retry = pendingDirectiveAfterAudioPerm;
            pendingDirectiveAfterAudioPerm = "";
            if (!retry.isEmpty()) {
                appendMessage("SYSTEM", "Got audio access — playing your song right now!");
                processUserDirective(retry);
            } else {
                appendMessage("SYSTEM", "Audio storage access granted!");
            }
        } else if (requestCode == REQ_MEDIA_AUDIO) {
            pendingDirectiveAfterAudioPerm = "";
            appendMessage("SYSTEM", "Audio storage permission denied — offline songs cannot be scanned.");
        } else if (requestCode == REQ_CONTACTS_CALL) {
            refreshDrawerStatusButtons();
            if (DeviceTools.hasContactsPermission(this)) {
                appendMessage("SYSTEM", "Phone Contacts access granted! You can call, SMS, or WhatsApp contacts by name now.");
            } else {
                appendMessage("SYSTEM", "Phone Contacts permission denied — saved contacts in J.A.R.V.I.S. memory still work.");
            }
        } else if (requestCode == REQ_BG_PERMS) {
            boolean hasMic = Build.VERSION.SDK_INT < 23
                    || checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED;
            if (pendingBgStartAfterPerm && hasMic) {
                pendingBgStartAfterPerm = false;
                setBackgroundServiceEnabled(true);
            } else if (!hasMic) {
                pendingBgStartAfterPerm = false;
                appendMessage("SYSTEM", "Microphone permission is required for background listening.");
            }
        }
    }

    private void onReactorClicked() {
        if (neuralTts != null) {
            neuralTts.stop();
        }
        if (isSpeaking && tts != null) {
            try {
                tts.stop();
            } catch (Exception ignored) {
            }
            mainHandler.removeCallbacks(ttsWatchdog);
            isSpeaking = false;
            ttsStarted = false;
        }
        if (listeningActiveCommand) {
            cancelVoiceCapture();
            setHudState(ArcReactorView.State.STANDBY);
            return;
        }
        if (!ensureMicPermission()) {
            return;
        }
        startActiveListening();
    }

    private void onToggleWake() {
        if (!wakeEnabled && !ensureMicPermission()) {
            return;
        }
        wakeEnabled = !wakeEnabled;
        passiveErrorStreak = 0;
        updateWakeButtonUi();
        if (wakeEnabled) {
            preferDialogFallback = false;
            if (!SpeechRecognizer.isRecognitionAvailable(this)) {
                wakeEnabled = false;
                updateWakeButtonUi();
                appendMessage("SYSTEM", "Background 'Jarvis' wake service unavailable on this ROM. Tap the Arc Reactor to speak.");
                return;
            }
            appendMessage("SYSTEM", "Hands-free 'Jarvis' wake listening enabled.");
            if (!listeningActiveCommand && !isSpeaking && reactorView.getState() == ArcReactorView.State.STANDBY) {
                startPassiveWakeListen();
            }
        } else {
            appendMessage("SYSTEM", "Hands-free wake listening paused.");
            if (!listeningActiveCommand) {
                cancelVoiceCapture();
            }
        }
    }

    private void updateWakeButtonUi() {
        if (wakeEnabled) {
            btnWakeToggle.setText("WAKE: ON");
            btnWakeToggle.setTextColor(Color.parseColor("#00F0FF"));
            btnWakeToggle.setBackgroundColor(Color.parseColor("#3300F0FF"));
        } else {
            btnWakeToggle.setText("WAKE: OFF");
            btnWakeToggle.setTextColor(Color.parseColor("#6F9AB4"));
            btnWakeToggle.setBackgroundColor(Color.parseColor("#1800F0FF"));
        }
    }

    private void launchSystemVoicePrompt() {
        try {
            Intent fallback = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH);
            fallback.putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM);
            fallback.putExtra(RecognizerIntent.EXTRA_LANGUAGE, JarvisSpeechSupport.preferredRecognitionLanguageTag());
            fallback.putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 5);
            fallback.putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, false);
            fallback.putExtra(RecognizerIntent.EXTRA_PROMPT, "Speak to J.A.R.V.I.S.");
            startActivityForResult(fallback, REQ_SPEECH_DIALOG);
        } catch (Exception exc) {
            appendMessage("SYSTEM", "No voice recognition app found on device — please type commands below.");
        }
    }

    private void startActiveListening() {
        DeviceTools.controlMusic("pause");
        if (!SpeechRecognizer.isRecognitionAvailable(this) || preferDialogFallback) {
            launchSystemVoicePrompt();
            return;
        }

        boolean wasBusy = recognizerBusy;
        if (wasBusy) {
            cancelVoiceCapture();
            recreateSpeechRecognizer();
        }

        listeningActiveCommand = true;
        wakeDetectedInPartial = false;
        readyForSpeechReceived = false;
        speechStarted = false;
        lastPartialSpeech = "";
        setHudState(ArcReactorView.State.LISTENING);

        Runnable startTask = () -> {
            if (!listeningActiveCommand) {
                return;
            }
            try {
                if (speechRecognizer == null) {
                    recreateSpeechRecognizer();
                }
                if (speechRecognizer == null) {
                    listeningActiveCommand = false;
                    setHudState(ArcReactorView.State.STANDBY);
                    launchSystemVoicePrompt();
                    return;
                }
                recognizerBusy = true;
                speechRecognizer.startListening(JarvisSpeechSupport.buildSpeechIntent(getPackageName(), true));
                mainHandler.removeCallbacks(readyWatchdog);
                mainHandler.postDelayed(readyWatchdog, 2000L);
            } catch (Exception exc) {
                recognizerBusy = false;
                listeningActiveCommand = false;
                setHudState(ArcReactorView.State.STANDBY);
                launchSystemVoicePrompt();
            }
        };

        if (wasBusy) {
            mainHandler.postDelayed(startTask, 85L);
        } else {
            startTask.run();
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQ_SCAN_QR && resultCode == RESULT_OK && data != null) {
            String qrTxt = data.getStringExtra(QrScannerActivity.EXTRA_QR_TEXT);
            if (qrTxt != null && !qrTxt.isEmpty()) {
                Intent fakeDeep = new Intent(Intent.ACTION_VIEW, Uri.parse(qrTxt));
                handlePairDeepLink(fakeDeep);
            }
            return;
        }
        if (requestCode == REQ_PICK_DROP_FILE && resultCode == RESULT_OK && data != null && data.getData() != null) {
            Uri uri = data.getData();
            appendMessage("SYSTEM", "Uploading file to laptop over TLS...");
            aiExecutor.execute(() -> {
                String res = DeviceTools.uploadFileUriToLaptop(this, uri);
                runOnUiThread(() -> appendMessage("SYSTEM", res));
            });
            return;
        }
        if (requestCode == REQ_SPEECH_DIALOG && resultCode == RESULT_OK && data != null) {
            ArrayList<String> rawMatches = data.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS);
            List<String> cleanMatches = JarvisSpeechSupport.deduplicateMatches(rawMatches);
            if (!cleanMatches.isEmpty()) {
                String heard = cleanMatches.get(0);
                List<String> alts = cleanMatches.size() > 1
                        ? cleanMatches.subList(1, cleanMatches.size())
                        : Collections.emptyList();
                processUserDirective(heard, alts);
                return;
            }
        }
        if (requestCode == REQ_SPEECH_DIALOG && wakeEnabled && !isSpeaking
                && reactorView.getState() == ArcReactorView.State.STANDBY) {
            mainHandler.postDelayed(this::startPassiveWakeListen, 150L);
        }
    }

    private void startPassiveWakeListen() {
        if (!wakeEnabled || speechRecognizer == null || listeningActiveCommand || isSpeaking || recognizerBusy || wakeTrainingActive) {
            return;
        }
        if (android.os.Build.VERSION.SDK_INT >= 23
                && checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            return;
        }
        try {
            readyForSpeechReceived = false;
            speechStarted = false;
            wakeDetectedInPartial = false;
            lastPartialSpeech = "";
            recognizerBusy = true;
            speechRecognizer.startListening(JarvisSpeechSupport.buildSpeechIntent(getPackageName(), false));
        } catch (Exception ignored) {
            recognizerBusy = false;
        }
    }

    private void cancelVoiceCapture() {
        mainHandler.removeCallbacks(readyWatchdog);
        listeningActiveCommand = false;
        awaitingFollowupCommand = false;
        wakeDetectedInPartial = false;
        if (speechRecognizer != null && recognizerBusy) {
            recreateSpeechRecognizer();
        }
        recognizerBusy = false;
    }

    private void submitTextInput() {
        String text = inputCommand.getText().toString().trim();
        if (text.isEmpty()) {
            return;
        }
        inputCommand.setText("");
        if (neuralTts != null) {
            neuralTts.stop();
        }
        if (isSpeaking && tts != null) {
            try {
                tts.stop();
            } catch (Exception ignored) {
            }
            mainHandler.removeCallbacks(ttsWatchdog);
            isSpeaking = false;
            ttsStarted = false;
        }
        cancelVoiceCapture();
        processUserDirective(text);
    }

    private void processUserDirective(String directive) {
        processUserDirective(directive, Collections.emptyList());
    }

    private void processUserDirective(String directive, List<String> voiceAlternatives) {
        lastSubmittedDirective = directive;
        appendMessage("USER", directive);
        setHudState(ArcReactorView.State.THINKING);

        final JarvisRoutineAlarmStore.RoutineItem matchedRoutine =
                JarvisRoutineAlarmStore.matchRoutineTrigger(this, directive);
        if (matchedRoutine != null) {
            aiExecutor.execute(() -> {
                String summary = JarvisRoutineAlarmStore.executeRoutineSteps(
                        this,
                        matchedRoutine,
                        brain,
                        () -> runOnUiThread(() -> {
                            pendingDirectiveAfterAudioPerm = lastSubmittedDirective;
                            requestAudioStoragePermission();
                        }),
                        new JarvisBrain.TaskActionsListener() {
                            @Override public void onKeepScreenOn(boolean enable) { runOnUiThread(() -> applyKeepScreenOn(enable)); }
                            @Override public void onScheduleTimer(double minutes, String label) {}
                            @Override public void onPersonaChanged(String pId, String pLabel) {}
                            @Override public void onVoiceChanged(String vId, String vLabel) {}
                            @Override public void onWakeWordsSynced(String rawWords) {}
                        },
                        step -> brain.think(step)
                );
                lastSpokenReply = summary;
                runOnUiThread(() -> {
                    appendMessage("JARVIS", summary, "excited");
                    speakReply("[excited] " + summary);
                });
            });
            return;
        }

        final List<String> altsCopy = voiceAlternatives == null
                ? Collections.emptyList()
                : new ArrayList<>(voiceAlternatives);
        final TextView[] streamBodyRef = {null};

        aiExecutor.execute(() -> brain.thinkStream(directive, altsCopy, new JarvisBrain.StreamCallback() {
            @Override
            public void onSentence(String emotion, String sentenceClean, String fullCleanSoFar, boolean isFirstSentence) {
                JarvisSpeechSupport.ParsedSpeech parsedSent = JarvisSpeechSupport.parseEmotionAndStripEmojis(
                        (emotion != null && !emotion.isEmpty() ? "[" + emotion + "] " : "") + sentenceClean
                );
                JarvisSpeechSupport.ParsedSpeech parsedFull = JarvisSpeechSupport.parseEmotionAndStripEmojis(
                        (emotion != null && !emotion.isEmpty() ? "[" + emotion + "] " : "") + fullCleanSoFar
                );
                runOnUiThread(() -> {
                    if (streamBodyRef[0] == null) {
                        streamBodyRef[0] = appendMessageAndGetBody("JARVIS", parsedFull.cleanText, parsedFull.emotion);
                    } else {
                        streamBodyRef[0].setText(parsedFull.cleanText);
                        transcriptScroll.post(() -> transcriptScroll.fullScroll(View.FOCUS_DOWN));
                    }
                    speakStreamingChunk(parsedSent.cleanText, parsedSent.emotion, isFirstSentence);
                });
            }

            @Override
            public void onComplete(String emotion, String fullCleanText, boolean streamedAnyAudio) {
                JarvisSpeechSupport.ParsedSpeech parsed = JarvisSpeechSupport.parseEmotionAndStripEmojis(
                        (emotion != null && !emotion.isEmpty() ? "[" + emotion + "] " : "") + fullCleanText
                );
                lastSpokenReply = parsed.cleanText;
                runOnUiThread(() -> {
                    if (streamBodyRef[0] == null) {
                        streamBodyRef[0] = appendMessageAndGetBody("JARVIS", parsed.cleanText, parsed.emotion);
                    } else {
                        streamBodyRef[0].setText(parsed.cleanText);
                    }
                    if (!streamedAnyAudio) {
                        speakReplyInternal(parsed.cleanText, parsed.emotion);
                    } else {
                        finishStreamingTts();
                    }
                });
            }
        }));
    }

    private void speakReply(String reply) {
        JarvisSpeechSupport.ParsedSpeech parsed = JarvisSpeechSupport.parseEmotionAndStripEmojis(reply);
        speakReplyInternal(parsed.cleanText, parsed.emotion);
    }

    private void configureTtsPitchAndRate(String emotion) {
        float pitch = baseTtsPitch;
        float rate = baseTtsRate;
        if ("happy".equals(emotion)) {
            pitch += 0.06f;
            rate += 0.04f;
        } else if ("excited".equals(emotion)) {
            pitch += 0.09f;
            rate += 0.06f;
        } else if ("sad".equals(emotion)) {
            pitch -= 0.06f;
            rate -= 0.06f;
        } else if ("caring".equals(emotion)) {
            pitch -= 0.04f;
            rate -= 0.04f;
        }
        try {
            tts.setPitch(Math.max(0.6f, Math.min(1.6f, pitch)));
            tts.setSpeechRate(Math.max(0.75f, Math.min(1.45f, rate)));
        } catch (Exception ignored) {
        }
    }

    private void speakStreamingChunk(String cleanSentence, String emotion, boolean isFirstSentence) {
        if (cleanSentence == null || cleanSentence.trim().isEmpty()) {
            return;
        }
        if (JarvisNeuralTts.isEnabled(this) && neuralTts != null) {
            if (isFirstSentence) {
                AudioManager am = (AudioManager) getSystemService(AUDIO_SERVICE);
                if (am != null && am.getStreamVolume(AudioManager.STREAM_MUSIC) == 0) {
                    appendMessage("SYSTEM", "Media volume is muted, turn up phone volume to hear J.A.R.V.I.S.");
                }
                neuralStreamingTurn = true;
                ttsStarted = true;
                isSpeaking = true;
                setHudState(ArcReactorView.State.SPEAKING);
                mainHandler.post(speakingWaveTick);
            }
            neuralTts.speakSentence(cleanSentence, emotion, isFirstSentence);
            return;
        }
        if (isFirstSentence) neuralStreamingTurn = false;
        speakSystemChunkFallback(cleanSentence, emotion, isFirstSentence);
    }

    private void speakSystemChunkFallback(String cleanSentence, String emotion, boolean isFirstSentence) {
        if (!ttsReady || tts == null || cleanSentence == null || cleanSentence.trim().isEmpty()) {
            return;
        }
        if (isFirstSentence) {
            AudioManager am = (AudioManager) getSystemService(AUDIO_SERVICE);
            if (am != null && am.getStreamVolume(AudioManager.STREAM_MUSIC) == 0) {
                appendMessage("SYSTEM", "Media volume is muted, turn up phone volume to hear J.A.R.V.I.S.");
            }
            configureTtsPitchAndRate(emotion);
            ttsStarted = false;
            isSpeaking = true;
            setHudState(ArcReactorView.State.SPEAKING);
            mainHandler.post(speakingWaveTick);
        }
        long maxSpeakMs = Math.max(9000L, Math.min(28000L, cleanSentence.length() * 160L + 5000L));
        mainHandler.removeCallbacks(ttsWatchdog);
        mainHandler.postDelayed(ttsWatchdog, maxSpeakMs);

        int queueMode = isFirstSentence ? TextToSpeech.QUEUE_FLUSH : TextToSpeech.QUEUE_ADD;
        try {
            if (android.os.Build.VERSION.SDK_INT >= 21) {
                Bundle params = new Bundle();
                params.putString(TextToSpeech.Engine.KEY_PARAM_UTTERANCE_ID, "jarvis_reply_part");
                tts.speak(cleanSentence, queueMode, params, "jarvis_reply_part");
            } else {
                java.util.HashMap<String, String> params = new java.util.HashMap<>();
                params.put(TextToSpeech.Engine.KEY_PARAM_UTTERANCE_ID, "jarvis_reply_part");
                tts.speak(cleanSentence, queueMode, params);
            }
        } catch (Exception ignored) {
        }
    }

    private void finishStreamingTts() {
        if (neuralStreamingTurn && neuralTts != null) {
            neuralStreamingTurn = false;
            neuralTts.finishTurn();
            return;
        }
        if (!ttsReady || tts == null || !isSpeaking) {
            onSpeechFinished();
            return;
        }
        try {
            if (android.os.Build.VERSION.SDK_INT >= 21) {
                int res = tts.playSilentUtterance(1L, TextToSpeech.QUEUE_ADD, "jarvis_reply_final");
                if (res == TextToSpeech.ERROR) {
                    onSpeechFinished();
                }
            } else {
                java.util.HashMap<String, String> params = new java.util.HashMap<>();
                params.put(TextToSpeech.Engine.KEY_PARAM_UTTERANCE_ID, "jarvis_reply_final");
                tts.playSilence(1L, TextToSpeech.QUEUE_ADD, params);
            }
        } catch (Exception exc) {
            onSpeechFinished();
        }
    }

    private void speakReplyInternal(String cleanSpeech, String emotion) {
        if (cleanSpeech != null && !cleanSpeech.isEmpty()) {
            lastSpokenReply = cleanSpeech;
        }
        if (!cleanSpeech.isEmpty() && JarvisNeuralTts.isEnabled(this) && neuralTts != null) {
            ttsStarted = true;
            isSpeaking = true;
            setHudState(ArcReactorView.State.SPEAKING);
            mainHandler.post(speakingWaveTick);
            neuralStreamingTurn = true;
            neuralTts.speakSentence(cleanSpeech, emotion, true);
            neuralTts.finishTurn();
            return;
        }
        if (!ttsReady || tts == null || cleanSpeech.isEmpty()) {
            setHudState(ArcReactorView.State.STANDBY);
            DeviceTools.startPendingSongIfAny();
            if (wakeEnabled) {
                mainHandler.postDelayed(this::startPassiveWakeListen, 120L);
            }
            return;
        }

        AudioManager am = (AudioManager) getSystemService(AUDIO_SERVICE);
        if (am != null && am.getStreamVolume(AudioManager.STREAM_MUSIC) == 0) {
            appendMessage("SYSTEM", "Media volume is muted, turn up phone volume to hear J.A.R.V.I.S.");
        }

        float pitch = baseTtsPitch;
        float rate = baseTtsRate;
        if ("happy".equals(emotion)) {
            pitch += 0.06f;
            rate += 0.04f;
        } else if ("excited".equals(emotion)) {
            pitch += 0.09f;
            rate += 0.06f;
        } else if ("sad".equals(emotion)) {
            pitch -= 0.06f;
            rate -= 0.06f;
        } else if ("caring".equals(emotion)) {
            pitch -= 0.04f;
            rate -= 0.04f;
        }
        try {
            tts.setPitch(Math.max(0.6f, Math.min(1.6f, pitch)));
            tts.setSpeechRate(Math.max(0.75f, Math.min(1.45f, rate)));
        } catch (Exception ignored) {
        }

        try {
            ttsStarted = false;
            isSpeaking = true;
            setHudState(ArcReactorView.State.SPEAKING);
            mainHandler.post(speakingWaveTick);

            long maxSpeakMs = Math.max(7000L, Math.min(25000L, cleanSpeech.length() * 140L));
            mainHandler.removeCallbacks(ttsWatchdog);
            mainHandler.postDelayed(ttsWatchdog, maxSpeakMs);

            int res;
            if (android.os.Build.VERSION.SDK_INT >= 21) {
                Bundle params = new Bundle();
                params.putString(TextToSpeech.Engine.KEY_PARAM_UTTERANCE_ID, "jarvis_reply");
                res = tts.speak(cleanSpeech, TextToSpeech.QUEUE_FLUSH, params, "jarvis_reply");
            } else {
                java.util.HashMap<String, String> params = new java.util.HashMap<>();
                params.put(TextToSpeech.Engine.KEY_PARAM_UTTERANCE_ID, "jarvis_reply");
                res = tts.speak(cleanSpeech, TextToSpeech.QUEUE_FLUSH, params);
            }
            if (res == TextToSpeech.ERROR) {
                onSpeechFinished();
            }
        } catch (Exception exc) {
            onSpeechFinished();
        }
    }

    private void setHudState(ArcReactorView.State state) {
        reactorView.setState(state);
        statusBadge.setText(state.name());

        if (state == ArcReactorView.State.THINKING) {
            statusBadge.setTextColor(Color.parseColor("#FFAE00"));
            statusBadge.setBackgroundColor(Color.parseColor("#24FFAE00"));
            statusSubtext.setText("COMPUTING RESPONSE...");
        } else if (state == ArcReactorView.State.LISTENING) {
            statusBadge.setTextColor(Color.parseColor("#80FFFF"));
            statusBadge.setBackgroundColor(Color.parseColor("#3000F0FF"));
            statusSubtext.setText("STARTING MIC...");
        } else if (state == ArcReactorView.State.SPEAKING) {
            statusBadge.setTextColor(Color.parseColor("#B7FBFF"));
            statusBadge.setBackgroundColor(Color.parseColor("#3500F0FF"));
            statusSubtext.setText("TALKING WITH YOU...");
        } else {
            statusBadge.setTextColor(Color.parseColor("#00F0FF"));
            statusBadge.setBackgroundColor(Color.parseColor("#1600F0FF"));
            statusSubtext.setText(formatStandbyWakeHint());
        }
    }

    private void updateTelemetry() {
        DeviceTools.TelemetrySnapshot snap = DeviceTools.getTelemetrySnapshot(this);
        telemetryRam.setText(String.format(
                Locale.US, "RAM: %.1f / %.1f GB (%d%%)", snap.ramUsedGb, snap.ramTotalGb, snap.ramPercent));
        if (snap.batteryPercent >= 0) {
            telemetryBattery.setText(String.format(
                    Locale.US, "%s: %d%%", snap.batteryCharging ? "CHG" : "BAT", snap.batteryPercent));
        } else {
            telemetryBattery.setText("BAT: --");
        }
    }

    private void appendMessage(String sender, String text) {
        appendMessage(sender, text, "");
    }

    private void appendMessage(String sender, String text, String emotion) {
        appendMessageAndGetBody(sender, text, emotion);
    }

    private TextView appendMessageAndGetBody(String sender, String text, String emotion) {
        String ts = new SimpleDateFormat("HH:mm:ss", Locale.US).format(new Date());
        String moodSuffix = (emotion != null && !emotion.isEmpty())
                ? "  •  " + emotion.toUpperCase(Locale.US)
                : "";
        String label = "USER".equals(sender)
                ? "YOU"
                : ("JARVIS".equals(sender) ? ("J.A.R.V.I.S." + moodSuffix) : "SYSTEM");
        int headerColor = "USER".equals(sender)
                ? Color.parseColor("#8BBCFF")
                : ("JARVIS".equals(sender) ? Color.parseColor("#00F0FF") : Color.parseColor("#FFAE00"));

        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackgroundColor(Color.parseColor("#0C182C"));
        card.setPadding(16, 12, 16, 12);

        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = 10;
        card.setLayoutParams(lp);

        TextView meta = new TextView(this);
        meta.setText(label + "  •  " + ts);
        meta.setTextColor(headerColor);
        meta.setTextSize(10f);

        TextView body = new TextView(this);
        body.setText(text);
        body.setTextColor(Color.parseColor("#D8F4FF"));
        body.setTextSize(13f);
        body.setPadding(0, 4, 0, 0);

        card.addView(meta);
        card.addView(body);
        transcriptContainer.addView(card);
        while (transcriptContainer.getChildCount() > MAX_TRANSCRIPT_CARDS) {
            transcriptContainer.removeViewAt(0);
        }
        transcriptScroll.post(() -> transcriptScroll.fullScroll(View.FOCUS_DOWN));
        return body;
    }

    private void initSettingsDrawerViews(Button btnSettings) {
        drawerBackdrop = findViewById(R.id.drawer_backdrop);
        settingsDrawer = findViewById(R.id.settings_drawer);
        Button btnCloseSettings = findViewById(R.id.btn_close_settings);
        spinnerVoice = findViewById(R.id.spinner_voice);
        spinnerPersona = findViewById(R.id.spinner_persona);
        btnBgService = findViewById(R.id.btn_bg_service);
        btnFloatingBubble = findViewById(R.id.btn_floating_bubble);
        btnInAppHelper = findViewById(R.id.btn_inapp_helper);
        btnContactsPerm = findViewById(R.id.btn_contacts_perm);
        btnNotifAccess = findViewById(R.id.btn_notif_access);
        btnAutoAnnounce = findViewById(R.id.btn_auto_announce);
        btnNeuralTts = findViewById(R.id.btn_neural_tts);
        drawerWakeInput = findViewById(R.id.drawer_wake_input);
        Button btnDrawerSaveWake = findViewById(R.id.btn_drawer_save_wake);
        Button btnDrawerTrainWake = findViewById(R.id.btn_drawer_train_wake);
        Button btnDrawerClearWakeTrain = findViewById(R.id.btn_drawer_clear_wake_train);
        drawerWakeTrainStatus = findViewById(R.id.drawer_wake_train_status);
        drawerApiInput = findViewById(R.id.drawer_api_input);
        btnToggleApiMask = findViewById(R.id.btn_toggle_api_mask);
        Button btnDrawerSaveApi = findViewById(R.id.btn_drawer_save_api);
        drawerSyncHost = findViewById(R.id.drawer_sync_host);
        drawerSyncToken = findViewById(R.id.drawer_sync_token);
        Button btnDrawerSyncNow = findViewById(R.id.btn_drawer_sync_now);
        Button btnDrawerAutoPair = findViewById(R.id.btn_drawer_auto_pair);
        Button btnDrawerScanQr = findViewById(R.id.btn_drawer_scan_qr);
        Button btnDrawerSyncClip = findViewById(R.id.btn_drawer_sync_clip);
        Button btnDrawerSendFile = findViewById(R.id.btn_drawer_send_file);
        drawerNotesTimersSummary = findViewById(R.id.drawer_notes_timers_summary);
        Button btnClearNotes = findViewById(R.id.btn_drawer_clear_notes);
        Button btnCancelTimers = findViewById(R.id.btn_drawer_cancel_timers);
        drawerMemKey = findViewById(R.id.drawer_mem_key);
        drawerMemVal = findViewById(R.id.drawer_mem_val);
        Button btnDrawerSaveMem = findViewById(R.id.btn_drawer_save_mem);
        drawerMemList = findViewById(R.id.drawer_mem_list);
        drawerAlarmTime = findViewById(R.id.drawer_alarm_time);
        spinnerAlarmRepeat = findViewById(R.id.spinner_alarm_repeat);
        drawerAlarmLabel = findViewById(R.id.drawer_alarm_label);
        Button btnDrawerAddAlarm = findViewById(R.id.btn_drawer_add_alarm);
        drawerRoutineName = findViewById(R.id.drawer_routine_name);
        drawerRoutineActions = findViewById(R.id.drawer_routine_actions);
        Button btnDrawerSaveRoutine = findViewById(R.id.btn_drawer_save_routine);
        drawerRoutinesList = findViewById(R.id.drawer_routines_list);
        btnDrawerKeepAwake = findViewById(R.id.btn_drawer_keep_awake);
        btnDrawerEchoGuard = findViewById(R.id.btn_drawer_echo_guard);
        Button btnDrawerClearChat = findViewById(R.id.btn_drawer_clear_chat);

        ArrayAdapter<String> voiceAdapter = new ArrayAdapter<String>(
                this, android.R.layout.simple_spinner_item, JarvisBrain.VOICE_LABELS) {
            @Override
            public View getView(int position, View convertView, ViewGroup parent) {
                TextView tv = (TextView) super.getView(position, convertView, parent);
                tv.setTextColor(Color.parseColor("#D8F4FF"));
                tv.setTextSize(12f);
                return tv;
            }

            @Override
            public View getDropDownView(int position, View convertView, ViewGroup parent) {
                TextView tv = (TextView) super.getDropDownView(position, convertView, parent);
                tv.setTextColor(Color.parseColor("#D8F4FF"));
                tv.setBackgroundColor(Color.parseColor("#081426"));
                tv.setPadding(24, 20, 24, 20);
                return tv;
            }
        };
        voiceAdapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
        spinnerVoice.setAdapter(voiceAdapter);
        spinnerVoice.setOnItemSelectedListener(new AdapterView.OnItemSelectedListener() {
            @Override
            public void onItemSelected(AdapterView<?> parent, View view, int pos, long id) {
                if (suppressingSpinnerEvents || pos < 0 || pos >= JarvisBrain.VOICE_IDS.length) return;
                String next = JarvisBrain.VOICE_IDS[pos];
                if (!next.equals(voiceProfile)) {
                    setVoiceProfile(next, true);
                }
            }

            @Override
            public void onNothingSelected(AdapterView<?> parent) {}
        });

        ArrayAdapter<String> personaAdapter = new ArrayAdapter<String>(
                this, android.R.layout.simple_spinner_item, JarvisBrain.PERSONA_LABELS) {
            @Override
            public View getView(int position, View convertView, ViewGroup parent) {
                TextView tv = (TextView) super.getView(position, convertView, parent);
                tv.setTextColor(Color.parseColor("#D8F4FF"));
                tv.setTextSize(12f);
                return tv;
            }

            @Override
            public View getDropDownView(int position, View convertView, ViewGroup parent) {
                TextView tv = (TextView) super.getDropDownView(position, convertView, parent);
                tv.setTextColor(Color.parseColor("#D8F4FF"));
                tv.setBackgroundColor(Color.parseColor("#081426"));
                tv.setPadding(24, 20, 24, 20);
                return tv;
            }
        };
        personaAdapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
        spinnerPersona.setAdapter(personaAdapter);
        spinnerPersona.setOnItemSelectedListener(new AdapterView.OnItemSelectedListener() {
            @Override
            public void onItemSelected(AdapterView<?> parent, View view, int pos, long id) {
                if (suppressingSpinnerEvents || pos < 0 || pos >= JarvisBrain.PERSONA_IDS.length) return;
                String next = JarvisBrain.PERSONA_IDS[pos];
                if (!next.equals(personaId)) {
                    setPersonaProfile(next, true);
                }
            }

            @Override
            public void onNothingSelected(AdapterView<?> parent) {}
        });

        if (drawerApiInput != null) {
            drawerApiInput.setText(SecurePrefs.getApiKey(this));
            drawerApiInput.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        }
        if (drawerSyncHost != null) {
            drawerSyncHost.setText(SecurePrefs.getSyncHost(this));
        }
        if (drawerSyncToken != null) {
            drawerSyncToken.setText(SecurePrefs.getSyncToken(this));
        }
        if (drawerWakeInput != null) {
            drawerWakeInput.setText(prefs.getString(KEY_WAKE_WORDS, DEFAULT_WAKE_WORDS));
        }

        btnSettings.setOnClickListener(v -> {
            if (drawerOpen) closeSettingsDrawer();
            else openSettingsDrawer();
        });
        btnCloseSettings.setOnClickListener(v -> closeSettingsDrawer());
        drawerBackdrop.setOnClickListener(v -> closeSettingsDrawer());

        btnBgService.setOnClickListener(v -> setBackgroundServiceEnabled(!bgServiceEnabled));
        btnFloatingBubble.setOnClickListener(v -> setFloatingBubbleEnabled(!floatingBubbleEnabled));
        btnInAppHelper.setOnClickListener(v -> {
            closeSettingsDrawer();
            appendMessage("SYSTEM", DeviceTools.openAccessibilitySettings(this));
        });
        btnContactsPerm.setOnClickListener(v -> requestContactsAndCallPermissions());
        btnNotifAccess.setOnClickListener(v -> {
            closeSettingsDrawer();
            appendMessage("SYSTEM", JarvisNotificationService.openNotificationAccessSettings(this));
        });
        btnAutoAnnounce.setOnClickListener(v -> {
            boolean next = !prefs.getBoolean(JarvisNotificationService.KEY_AUTO_ANNOUNCE_NOTIFS, false);
            if (next && !JarvisNotificationService.isNotificationAccessEnabled(this)) {
                appendMessage("SYSTEM", JarvisNotificationService.openNotificationAccessSettings(this));
                return;
            }
            prefs.edit().putBoolean(JarvisNotificationService.KEY_AUTO_ANNOUNCE_NOTIFS, next).apply();
            refreshDrawerStatusButtons();
            appendMessage("SYSTEM", "Notification auto-announce " + (next ? "enabled." : "disabled."));
        });
        btnNeuralTts.setOnClickListener(v -> {
            boolean next = !JarvisNeuralTts.isEnabled(this);
            JarvisNeuralTts.setEnabled(this, next);
            refreshDrawerStatusButtons();
            notifyBgServiceConfigChanged();
            appendMessage("SYSTEM", "Neural Voice (Edge-TTS) " + (next ? "enabled." : "switched to system voice."));
        });

        btnDrawerSaveWake.setOnClickListener(v -> {
            String rawWake = drawerWakeInput.getText().toString();
            setActiveWakeWords(rawWake, true);
            appendMessage("SYSTEM", "Saved wake keywords (" + prefs.getString(KEY_WAKE_WORDS, DEFAULT_WAKE_WORDS) + ").");
        });

        btnDrawerTrainWake.setOnClickListener(v -> startAndroidWakeTraining());
        btnDrawerClearWakeTrain.setOnClickListener(v -> {
            JarvisWakeEngine.clearTrained(this, "all");
            refreshWakeTrainStatus();
            notifyBgServiceConfigChanged();
            appendMessage("SYSTEM", "Cleared trained offline acoustic wake samples.");
        });

        btnToggleApiMask.setOnClickListener(v -> {
            apiKeyVisible = !apiKeyVisible;
            int sel = drawerApiInput.getSelectionEnd();
            drawerApiInput.setInputType(apiKeyVisible
                    ? (InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD)
                    : (InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD));
            if (sel >= 0 && sel <= drawerApiInput.getText().length()) {
                drawerApiInput.setSelection(sel);
            }
            btnToggleApiMask.setText(apiKeyVisible ? "HIDE" : "SHOW");
        });

        btnDrawerSaveApi.setOnClickListener(v -> {
            String newKey = drawerApiInput.getText().toString().trim();
            SecurePrefs.saveApiKey(this, newKey);
            brain.setApiKey(newKey);
            notifyBgServiceConfigChanged();
            appendMessage("SYSTEM", newKey.isEmpty()
                    ? "Cleared encrypted Gemini API key."
                    : "Saved Gemini API key with Android Keystore encryption!");
        });

        btnDrawerSyncNow.setOnClickListener(v -> {
            String h = drawerSyncHost != null ? drawerSyncHost.getText().toString().trim() : "";
            String tok = drawerSyncToken != null ? drawerSyncToken.getText().toString().trim() : "";
            SecurePrefs.saveSyncConfig(this, h, tok);
            if (h.isEmpty() || tok.isEmpty()) {
                appendMessage("SYSTEM", "Tap AUTO-PAIR WI-FI or enter Laptop IP and Pairing Code to sync.");
                return;
            }
            appendMessage("SYSTEM", "Syncing over TLS + HMAC with " + h + "...");
            aiExecutor.execute(() -> {
                String resMsg = DeviceTools.syncWithLaptop(this, "sync_all", "");
                String wakePull = DeviceTools.syncWithLaptop(this, "pull_wake_words", "");
                runOnUiThread(() -> {
                    if (wakePull.startsWith("WAKE_WORDS_PULLED:")) {
                        setActiveWakeWords(wakePull.substring("WAKE_WORDS_PULLED:".length()).trim(), true);
                    }
                    appendMessage("SYSTEM", resMsg);
                    if (drawerOpen) {
                        refreshNotesAndTimersCard();
                        refreshDrawerMemoryList();
                    }
                });
            });
        });

        btnDrawerAutoPair.setOnClickListener(v -> startAutoDiscoverAndPair());

        if (btnDrawerScanQr != null) {
            btnDrawerScanQr.setOnClickListener(v -> {
                closeSettingsDrawer();
                startActivityForResult(new Intent(this, QrScannerActivity.class), REQ_SCAN_QR);
            });
        }

        if (btnDrawerSyncClip != null) {
            btnDrawerSyncClip.setOnClickListener(v -> aiExecutor.execute(() -> {
                String clip = DeviceTools.getPhoneClipboard(this);
                String msg = !clip.isEmpty()
                        ? DeviceTools.syncWithLaptop(this, "push_clipboard", clip)
                        : DeviceTools.syncWithLaptop(this, "pull_clipboard", "");
                runOnUiThread(() -> appendMessage("SYSTEM", msg));
            }));
        }

        if (btnDrawerSendFile != null) {
            btnDrawerSendFile.setOnClickListener(v -> {
                Intent pick = new Intent(Intent.ACTION_OPEN_DOCUMENT);
                pick.addCategory(Intent.CATEGORY_OPENABLE);
                pick.setType("*/*");
                startActivityForResult(pick, REQ_PICK_DROP_FILE);
            });
        }

        btnClearNotes.setOnClickListener(v -> {
            appendMessage("SYSTEM", DeviceTools.manageNotes(this, "clear", ""));
            refreshNotesAndTimersCard();
        });
        btnCancelTimers.setOnClickListener(v -> {
            for (ActiveTimer t : activeTimers) {
                mainHandler.removeCallbacks(t.callback);
            }
            int cleared = activeTimers.size();
            activeTimers.clear();
            String alarmCancelMsg = JarvisRoutineAlarmStore.cancelAlarm(this, "all");
            refreshNotesAndTimersCard();
            appendMessage("SYSTEM", (cleared > 0 ? "Stopped " + cleared + " timer(s). " : "") + alarmCancelMsg);
        });

        if (spinnerAlarmRepeat != null) {
            final String[] repOptions = {"once", "daily", "weekdays", "weekends"};
            ArrayAdapter<String> repAdapter = new ArrayAdapter<String>(
                    this, android.R.layout.simple_spinner_item, repOptions) {
                @Override
                public View getView(int position, View convertView, ViewGroup parent) {
                    TextView tv = (TextView) super.getView(position, convertView, parent);
                    tv.setTextColor(Color.parseColor("#D8F4FF"));
                    tv.setTextSize(11f);
                    return tv;
                }

                @Override
                public View getDropDownView(int position, View convertView, ViewGroup parent) {
                    TextView tv = (TextView) super.getDropDownView(position, convertView, parent);
                    tv.setTextColor(Color.parseColor("#D8F4FF"));
                    tv.setBackgroundColor(Color.parseColor("#081426"));
                    tv.setPadding(20, 16, 20, 16);
                    return tv;
                }
            };
            repAdapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
            spinnerAlarmRepeat.setAdapter(repAdapter);
        }

        if (btnDrawerAddAlarm != null) {
            btnDrawerAddAlarm.setOnClickListener(v -> {
                String tStr = drawerAlarmTime != null ? drawerAlarmTime.getText().toString().trim() : "";
                String lbl = drawerAlarmLabel != null ? drawerAlarmLabel.getText().toString().trim() : "Alarm";
                String rep = spinnerAlarmRepeat != null && spinnerAlarmRepeat.getSelectedItem() != null
                        ? spinnerAlarmRepeat.getSelectedItem().toString()
                        : "once";
                String res = JarvisRoutineAlarmStore.addOrUpdateAlarm(this, tStr, lbl, rep);
                if (!res.startsWith("Couldn't")) {
                    if (drawerAlarmTime != null) drawerAlarmTime.setText("");
                    if (drawerAlarmLabel != null) drawerAlarmLabel.setText("");
                }
                appendMessage("SYSTEM", res);
                refreshNotesAndTimersCard();
            });
        }

        if (btnDrawerSaveRoutine != null) {
            btnDrawerSaveRoutine.setOnClickListener(v -> {
                String rName = drawerRoutineName != null ? drawerRoutineName.getText().toString().trim() : "";
                String rActs = drawerRoutineActions != null ? drawerRoutineActions.getText().toString().trim() : "";
                String res = JarvisRoutineAlarmStore.saveRoutine(this, rName, rActs, rName);
                if (res.startsWith("Saved") || res.startsWith("Updated")) {
                    if (drawerRoutineName != null) drawerRoutineName.setText("");
                    if (drawerRoutineActions != null) drawerRoutineActions.setText("");
                }
                appendMessage("SYSTEM", res);
                refreshDrawerRoutinesList();
            });
        }

        btnDrawerSaveMem.setOnClickListener(v -> {
            String k = drawerMemKey.getText().toString().trim();
            String val = drawerMemVal.getText().toString().trim();
            if (k.isEmpty() && val.isEmpty()) return;
            String res = DeviceTools.rememberContactOrFact(this, "auto", k, val, "");
            drawerMemKey.setText("");
            drawerMemVal.setText("");
            appendMessage("SYSTEM", res);
            refreshDrawerMemoryList();
        });

        btnDrawerKeepAwake.setOnClickListener(v -> applyKeepScreenOn(!keepAwakeEnabled));
        btnDrawerEchoGuard.setOnClickListener(v -> {
            echoGuardEnabled = !echoGuardEnabled;
            prefs.edit().putBoolean(JarvisBackgroundService.KEY_ECHO_GUARD, echoGuardEnabled).apply();
            refreshDrawerStatusButtons();
            notifyBgServiceConfigChanged();
            appendMessage("SYSTEM", "Speaker-Echo Suppression " + (echoGuardEnabled ? "enabled." : "disabled."));
        });
        btnDrawerClearChat.setOnClickListener(v -> {
            brain.clearMemory();
            appendMessage("SYSTEM", "Chat memory cleared, fresh start!");
            closeSettingsDrawer();
        });

        syncDrawerSelections();
        refreshDrawerStatusButtons();
        refreshNotesAndTimersCard();
        refreshDrawerMemoryList();
        refreshDrawerRoutinesList();
    }

    private void openSettingsDrawer() {
        if (settingsDrawer == null || drawerBackdrop == null) return;
        syncDrawerSelections();
        refreshDrawerStatusButtons();
        refreshNotesAndTimersCard();
        refreshDrawerMemoryList();
        refreshDrawerRoutinesList();

        drawerOpen = true;
        drawerBackdrop.setVisibility(View.VISIBLE);
        drawerBackdrop.setAlpha(0f);
        drawerBackdrop.animate().alpha(1f).setDuration(200L).start();

        settingsDrawer.setVisibility(View.VISIBLE);
        settingsDrawer.post(() -> {
            float w = settingsDrawer.getWidth() > 0 ? settingsDrawer.getWidth() : 304f * getResources().getDisplayMetrics().density;
            settingsDrawer.setTranslationX(-w);
            settingsDrawer.animate().translationX(0f).setDuration(220L).start();
        });
    }

    private void closeSettingsDrawer() {
        if (!drawerOpen || settingsDrawer == null || drawerBackdrop == null) return;
        drawerOpen = false;
        drawerBackdrop.animate().alpha(0f).setDuration(180L)
                .withEndAction(() -> {
                    if (!drawerOpen) drawerBackdrop.setVisibility(View.GONE);
                }).start();
        float w = settingsDrawer.getWidth() > 0 ? settingsDrawer.getWidth() : 304f * getResources().getDisplayMetrics().density;
        settingsDrawer.animate().translationX(-w).setDuration(200L)
                .withEndAction(() -> {
                    if (!drawerOpen) settingsDrawer.setVisibility(View.GONE);
                }).start();
    }

    private void syncDrawerSelections() {
        suppressingSpinnerEvents = true;
        try {
            if (spinnerVoice != null) {
                for (int i = 0; i < JarvisBrain.VOICE_IDS.length; i++) {
                    if (JarvisBrain.VOICE_IDS[i].equals(voiceProfile)) {
                        spinnerVoice.setSelection(i, false);
                        break;
                    }
                }
            }
            if (spinnerPersona != null) {
                for (int i = 0; i < JarvisBrain.PERSONA_IDS.length; i++) {
                    if (JarvisBrain.PERSONA_IDS[i].equals(personaId)) {
                        spinnerPersona.setSelection(i, false);
                        break;
                    }
                }
            }
        } finally {
            suppressingSpinnerEvents = false;
        }
    }

    private void refreshDrawerStatusButtons() {
        boolean svcLive = bgServiceEnabled || JarvisBackgroundService.isRunning();
        if (btnBgService != null) {
            btnBgService.setText("BACKGROUND MIC SERVICE: " + (svcLive ? "ON" : "OFF"));
            btnBgService.setTextColor(Color.parseColor(svcLive ? "#00F0FF" : "#D8F4FF"));
        }
        boolean canOverlay = Build.VERSION.SDK_INT < 23 || Settings.canDrawOverlays(this);
        boolean bubbleActive = floatingBubbleEnabled && canOverlay;
        if (btnFloatingBubble != null) {
            btnFloatingBubble.setText("FLOATING BUBBLE: " + (bubbleActive ? "ON" : "OFF"));
            btnFloatingBubble.setTextColor(Color.parseColor(bubbleActive ? "#00F0FF" : "#D8F4FF"));
        }
        if (btnInAppHelper != null) {
            boolean accOn = DeviceTools.isAccessibilityEnabled();
            btnInAppHelper.setText("IN-APP TASK CONTROL: " + (accOn ? "ON" : "TAP TO ENABLE"));
            btnInAppHelper.setTextColor(Color.parseColor(accOn ? "#00F0FF" : "#FFAE00"));
        }
        if (btnContactsPerm != null) {
            boolean cPerm = DeviceTools.hasContactsPermission(this);
            btnContactsPerm.setText("PHONE CONTACTS ACCESS: " + (cPerm ? "ALLOWED" : "TAP TO ALLOW"));
            btnContactsPerm.setTextColor(Color.parseColor(cPerm ? "#00F0FF" : "#D8F4FF"));
        }
        if (btnNotifAccess != null) {
            boolean nOn = JarvisNotificationService.isNotificationAccessEnabled(this);
            btnNotifAccess.setText("NOTIFICATION READER: " + (nOn ? "ON" : "TAP TO ALLOW"));
            btnNotifAccess.setTextColor(Color.parseColor(nOn ? "#00F0FF" : "#FFAE00"));
        }
        if (btnAutoAnnounce != null) {
            boolean ann = prefs != null && prefs.getBoolean(JarvisNotificationService.KEY_AUTO_ANNOUNCE_NOTIFS, false);
            btnAutoAnnounce.setText("AUTO-ANNOUNCE NOTIFS: " + (ann ? "ON" : "OFF"));
            btnAutoAnnounce.setTextColor(Color.parseColor(ann ? "#00F0FF" : "#D8F4FF"));
        }
        if (btnNeuralTts != null) {
            boolean neu = JarvisNeuralTts.isEnabled(this);
            btnNeuralTts.setText("NEURAL VOICE (EDGE-TTS): " + (neu ? "ON" : "OFF"));
            btnNeuralTts.setTextColor(Color.parseColor(neu ? "#00F0FF" : "#D8F4FF"));
        }
        if (btnDrawerKeepAwake != null) {
            btnDrawerKeepAwake.setText("STAY SCREEN AWAKE: " + (keepAwakeEnabled ? "ON" : "OFF"));
            btnDrawerKeepAwake.setTextColor(Color.parseColor(keepAwakeEnabled ? "#FFAE00" : "#D8F4FF"));
        }
        if (btnDrawerEchoGuard != null) {
            btnDrawerEchoGuard.setText("SPEAKER ECHO GUARD: " + (echoGuardEnabled ? "ON" : "OFF"));
            btnDrawerEchoGuard.setTextColor(Color.parseColor(echoGuardEnabled ? "#00F0FF" : "#FFAE00"));
        }
        refreshWakeTrainStatus();
    }

    private void handlePairDeepLink(Intent intent) {
        if (intent == null || intent.getData() == null) return;
        DeviceTools.DiscoveredLaptop parsed = DeviceTools.parsePairingUri(intent.getData());
        if (parsed == null) return;
        SecurePrefs.saveSyncConfig(this, parsed.ip, parsed.token, parsed.certSha256, parsed.tls);
        if (drawerSyncHost != null) drawerSyncHost.setText(parsed.ip);
        if (drawerSyncToken != null) drawerSyncToken.setText(parsed.token);
        appendMessage("SYSTEM", "Scanned QR for laptop '" + parsed.host + "' (" + parsed.ip + ")! Syncing now...");
        aiExecutor.execute(() -> {
            String syncRes = DeviceTools.syncWithLaptop(this, "sync_all", "");
            runOnUiThread(() -> {
                appendMessage("SYSTEM", syncRes);
                if (drawerOpen) {
                    refreshNotesAndTimersCard();
                    refreshDrawerMemoryList();
                }
            });
        });
    }

    private void startAutoDiscoverAndPair() {
        appendMessage("SYSTEM", "Scanning local Wi-Fi for J.A.R.V.I.S. laptop (UDP & mDNS)...");
        aiExecutor.execute(() -> {
            List<DeviceTools.DiscoveredLaptop> found = DeviceTools.discoverLaptopsOnLan(this, 1800L);
            if (found.isEmpty()) {
                runOnUiThread(() -> appendMessage("SYSTEM",
                        "No laptop discovered on this Wi-Fi. Make sure LAN SYNC is ON in laptop Settings."));
                return;
            }
            DeviceTools.DiscoveredLaptop target = found.get(0);
            String hostAddr = target.ip + ":" + target.port;
            runOnUiThread(() -> {
                if (drawerSyncHost != null) drawerSyncHost.setText(hostAddr);
                appendMessage("SYSTEM", "Found laptop '" + target.host + "' at " + hostAddr
                        + ". Requesting encrypted TLS pairing...");
            });
            try {
                DeviceTools.PairRequestInfo req = DeviceTools.requestLaptopPairing(target);
                runOnUiThread(() -> appendMessage("SYSTEM",
                        "Click APPROVE on your laptop HUD (Pairing Code: " + req.verifyCode + ")..."));
                long deadline = SystemClock.elapsedRealtime() + 45000L;
                while (SystemClock.elapsedRealtime() < deadline && !isFinishing()) {
                    try { Thread.sleep(1200L); } catch (InterruptedException ignored) { break; }
                    org.json.JSONObject st = DeviceTools.pollLaptopPairStatus(req);
                    if (st.optBoolean("approved", false)) {
                        String tok = st.optString("token", "");
                        String ip = st.optString("ip", target.ip);
                        int port = st.optInt("port", target.port);
                        boolean tls = st.optBoolean("tls", true);
                        String fp = st.optString("cert_sha256", target.certSha256);
                        String finalHost = ip + ":" + port;
                        SecurePrefs.saveSyncConfig(this, finalHost, tok, fp, tls);
                        String syncRes = DeviceTools.syncWithLaptop(this, "sync_all", "");
                        runOnUiThread(() -> {
                            if (drawerSyncHost != null) drawerSyncHost.setText(finalHost);
                            if (drawerSyncToken != null) drawerSyncToken.setText(tok);
                            appendMessage("SYSTEM", "Paired securely with '" + target.host + "'! " + syncRes);
                            if (drawerOpen) {
                                refreshNotesAndTimersCard();
                                refreshDrawerMemoryList();
                            }
                        });
                        return;
                    }
                }
                runOnUiThread(() -> appendMessage("SYSTEM", "Laptop pairing approval timed out — tap AUTO-PAIR to retry."));
            } catch (Exception exc) {
                runOnUiThread(() -> appendMessage("SYSTEM", "Auto-pair failed: " + exc.getMessage()));
            }
        });
    }

    private void refreshWakeTrainStatus() {
        if (drawerWakeTrainStatus == null) return;
        Map<String, Integer> map = JarvisWakeEngine.getTrainedSummary(this);
        if (map.isEmpty()) {
            drawerWakeTrainStatus.setText("Offline wake: not trained");
            return;
        }
        StringBuilder sb = new StringBuilder("Trained: ");
        int idx = 0;
        for (Map.Entry<String, Integer> e : map.entrySet()) {
            if (idx++ > 0) sb.append(", ");
            sb.append(e.getKey()).append(" (").append(e.getValue()).append("/3+)");
        }
        drawerWakeTrainStatus.setText(sb.toString());
    }

    private void startAndroidWakeTraining() {
        if (wakeTrainingActive) {
            appendMessage("SYSTEM", "Wake-word training is already in progress.");
            return;
        }
        if (!ensureMicPermission()) {
            return;
        }
        String rawWake = drawerWakeInput != null ? drawerWakeInput.getText().toString().trim() : "";
        List<String> parsed = JarvisSpeechSupport.parseWakeKeywords(rawWake.isEmpty()
                ? prefs.getString(KEY_WAKE_WORDS, DEFAULT_WAKE_WORDS)
                : rawWake);
        final String targetKw = parsed.isEmpty() ? DEFAULT_WAKE_WORDS : parsed.get(parsed.size() - 1);

        // Ensure target keyword is saved in active wake words
        if (!activeWakeWords.contains(targetKw)) {
            List<String> next = new ArrayList<>(activeWakeWords);
            next.add(targetKw);
            setActiveWakeWords(android.text.TextUtils.join(", ", next), true);
        }

        wakeTrainingActive = true;
        cancelVoiceCapture();
        if (isSpeaking && tts != null) {
            try { tts.stop(); } catch (Exception ignored) {}
            isSpeaking = false;
        }
        if (drawerWakeTrainStatus != null) {
            drawerWakeTrainStatus.setText("Say '" + targetKw + "' now (1/3)...");
        }
        appendMessage("SYSTEM", "Training '" + targetKw + "': please say '" + targetKw + "' clearly 3 times.");

        aiExecutor.execute(() -> {
            int recorded = 0;
            int attempts = 0;
            try {
                while (recorded < 3 && attempts < 5 && !isFinishing()) {
                    attempts++;
                    final int stepNum = recorded + 1;
                    runOnUiThread(() -> {
                        setHudState(ArcReactorView.State.LISTENING);
                        String prompt = "Say '" + targetKw + "' clearly (" + stepNum + "/3)...";
                        if (drawerWakeTrainStatus != null) drawerWakeTrainStatus.setText(prompt);
                        statusSubtext.setText(prompt);
                    });
                    short[] pcm = wakeEngine.captureTrainingSample(5500L);
                    if (pcm != null && JarvisWakeEngine.addTrainingSample(this, targetKw, pcm)) {
                        recorded++;
                        final int cur = recorded;
                        runOnUiThread(() -> {
                            refreshWakeTrainStatus();
                            appendMessage("SYSTEM", "Recorded sample " + cur + "/3 for '" + targetKw + "'.");
                        });
                    } else {
                        runOnUiThread(() -> appendMessage("SYSTEM", "Sample didn't register clearly — retrying..."));
                    }
                    try { Thread.sleep(260L); } catch (InterruptedException ignored) {}
                }
            } finally {
                final int finalCount = recorded;
                runOnUiThread(() -> {
                    wakeTrainingActive = false;
                    setHudState(ArcReactorView.State.STANDBY);
                    refreshWakeTrainStatus();
                    notifyBgServiceConfigChanged();
                    appendMessage("SYSTEM", finalCount >= 3
                            ? ("Trained '" + targetKw + "' (" + finalCount + "/3)! Offline background wake ready.")
                            : ("Recorded " + finalCount + "/3 samples for '" + targetKw + "'."));
                    if (wakeEnabled && !isSpeaking) {
                        mainHandler.postDelayed(this::startPassiveWakeListen, 220L);
                    }
                });
            }
        });
    }

    private void refreshNotesAndTimersCard() {
        if (drawerNotesTimersSummary == null) return;
        StringBuilder sb = new StringBuilder();
        if (!activeTimers.isEmpty()) {
            long now = SystemClock.elapsedRealtime();
            sb.append("ACTIVE TIMERS:\n");
            for (ActiveTimer t : activeTimers) {
                long remSec = Math.max(0L, (t.triggerElapsedMs - now) / 1000L);
                long mins = remSec / 60L;
                long secs = remSec % 60L;
                sb.append("• ").append(t.label).append(" (")
                        .append(String.format(Locale.US, "%dm %02ds", mins, secs)).append(")\n");
            }
        }
        List<JarvisRoutineAlarmStore.AlarmItem> alarms = JarvisRoutineAlarmStore.listAlarms(this);
        if (!alarms.isEmpty()) {
            if (sb.length() > 0) sb.append('\n');
            sb.append("SCHEDULED ALARMS:\n");
            for (JarvisRoutineAlarmStore.AlarmItem a : alarms) {
                sb.append("• ").append(a.label).append(" at ").append(a.formattedTime())
                        .append(" (").append(a.repeat).append(")\n");
            }
        }
        List<String> notes = DeviceTools.getRecentNotesLines(this, 4);
        if (!notes.isEmpty()) {
            if (sb.length() > 0) sb.append('\n');
            sb.append("RECENT NOTES:\n");
            for (String n : notes) {
                sb.append("• ").append(n).append('\n');
            }
        }
        if (sb.length() == 0) {
            drawerNotesTimersSummary.setText("No active timers or saved notes.");
        } else {
            drawerNotesTimersSummary.setText(sb.toString().trim());
        }
    }

    private void refreshDrawerMemoryList() {
        if (drawerMemList == null) return;
        drawerMemList.removeAllViews();
        List<String[]> items = DeviceTools.listMemorySummaryItems(this);
        if (items.isEmpty()) {
            TextView empty = new TextView(this);
            empty.setText("No saved contacts, shortcuts, or facts yet.");
            empty.setTextColor(Color.parseColor("#6F9AB4"));
            empty.setTextSize(11f);
            drawerMemList.addView(empty);
            return;
        }
        for (String[] entry : items) {
            final String id = entry[0];
            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.HORIZONTAL);
            row.setBackgroundColor(Color.parseColor("#0A1628"));
            row.setPadding(10, 8, 8, 8);
            LinearLayout.LayoutParams rlp = new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
            rlp.bottomMargin = 6;
            row.setLayoutParams(rlp);

            TextView tv = new TextView(this);
            tv.setText(entry[1]);
            tv.setTextColor(Color.parseColor("#D8F4FF"));
            tv.setTextSize(11f);
            LinearLayout.LayoutParams tlp = new LinearLayout.LayoutParams(
                    0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f);
            tv.setLayoutParams(tlp);

            Button del = new Button(this);
            del.setText("×");
            del.setTextColor(Color.parseColor("#FF9E9E"));
            del.setBackgroundColor(Color.parseColor("#18FF5555"));
            del.setTextSize(12f);
            LinearLayout.LayoutParams blp = new LinearLayout.LayoutParams(82, 72);
            del.setLayoutParams(blp);
            del.setOnClickListener(v -> {
                appendMessage("SYSTEM", DeviceTools.forgetMemory(this, id));
                refreshDrawerMemoryList();
            });

            row.addView(tv);
            row.addView(del);
            drawerMemList.addView(row);
        }
    }

    private void refreshDrawerRoutinesList() {
        if (drawerRoutinesList == null) return;
        drawerRoutinesList.removeAllViews();
        List<JarvisRoutineAlarmStore.RoutineItem> items = JarvisRoutineAlarmStore.listRoutines(this);
        if (items.isEmpty()) {
            TextView empty = new TextView(this);
            empty.setText("No custom routines saved yet.");
            empty.setTextColor(Color.parseColor("#6F9AB4"));
            empty.setTextSize(11f);
            drawerRoutinesList.addView(empty);
            return;
        }
        for (final JarvisRoutineAlarmStore.RoutineItem rt : items) {
            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.HORIZONTAL);
            row.setBackgroundColor(Color.parseColor("#0A1628"));
            row.setPadding(10, 8, 8, 8);
            LinearLayout.LayoutParams rlp = new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
            rlp.bottomMargin = 6;
            row.setLayoutParams(rlp);

            TextView tv = new TextView(this);
            tv.setText(rt.name + " -> " + android.text.TextUtils.join(" -> ", rt.steps));
            tv.setTextColor(Color.parseColor("#D8F4FF"));
            tv.setTextSize(10f);
            LinearLayout.LayoutParams tlp = new LinearLayout.LayoutParams(
                    0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f);
            tv.setLayoutParams(tlp);

            Button runBtn = new Button(this);
            runBtn.setText("RUN");
            runBtn.setTextColor(Color.parseColor("#00F0FF"));
            runBtn.setBackgroundColor(Color.parseColor("#2400F0FF"));
            runBtn.setTextSize(9f);
            LinearLayout.LayoutParams runLp = new LinearLayout.LayoutParams(98, 72);
            runLp.rightMargin = 6;
            runBtn.setLayoutParams(runLp);
            runBtn.setOnClickListener(v -> {
                closeSettingsDrawer();
                processUserDirective(rt.name);
            });

            Button del = new Button(this);
            del.setText("×");
            del.setTextColor(Color.parseColor("#FF9E9E"));
            del.setBackgroundColor(Color.parseColor("#18FF5555"));
            del.setTextSize(12f);
            LinearLayout.LayoutParams blp = new LinearLayout.LayoutParams(82, 72);
            del.setLayoutParams(blp);
            del.setOnClickListener(v -> {
                appendMessage("SYSTEM", JarvisRoutineAlarmStore.deleteRoutine(this, rt.id));
                refreshDrawerRoutinesList();
            });

            row.addView(tv);
            row.addView(runBtn);
            row.addView(del);
            drawerRoutinesList.addView(row);
        }
    }

    private void applyKeepScreenOn(boolean enable) {
        keepAwakeEnabled = enable;
        if (enable) {
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        } else {
            getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        }
        refreshDrawerStatusButtons();
    }

    private void requestContactsAndCallPermissions() {
        if (Build.VERSION.SDK_INT < 23) {
            refreshDrawerStatusButtons();
            return;
        }
        requestPermissions(
                new String[]{Manifest.permission.READ_CONTACTS, Manifest.permission.CALL_PHONE},
                REQ_CONTACTS_CALL
        );
    }

    private void setBackgroundServiceEnabled(boolean enable) {
        if (enable && Build.VERSION.SDK_INT >= 23) {
            boolean needMic = checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED;
            boolean needNotif = Build.VERSION.SDK_INT >= 33
                    && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED;
            if (needMic || needNotif) {
                pendingBgStartAfterPerm = true;
                List<String> reqs = new ArrayList<>();
                if (needMic) reqs.add(Manifest.permission.RECORD_AUDIO);
                if (needNotif) reqs.add(Manifest.permission.POST_NOTIFICATIONS);
                requestPermissions(reqs.toArray(new String[0]), REQ_BG_PERMS);
                return;
            }
        }
        bgServiceEnabled = enable;
        prefs.edit().putBoolean(JarvisBackgroundService.KEY_BG_SERVICE, enable).apply();
        if (enable) {
            JarvisBackgroundService.startOrUpdate(this, JarvisBackgroundService.ACTION_UI_FOREGROUND, true);
            appendMessage("SYSTEM", "Background 'Jarvis' service enabled! Listening will continue in notification & Quick Tile when you switch apps.");
        } else {
            Intent stopIntent = new Intent(this, JarvisBackgroundService.class);
            stopIntent.setAction(JarvisBackgroundService.ACTION_STOP);
            startService(stopIntent);
            appendMessage("SYSTEM", "Background voice service turned off.");
        }
        refreshDrawerStatusButtons();
    }

    private void setFloatingBubbleEnabled(boolean enable) {
        if (enable && Build.VERSION.SDK_INT >= 23 && !Settings.canDrawOverlays(this)) {
            pendingOverlayEnableAfterReturn = true;
            Intent intent = new Intent(
                    Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                    Uri.parse("package:" + getPackageName())
            );
            startActivity(intent);
            appendMessage("SYSTEM", "Enable 'Display over other apps' once for the floating Arc Reactor bubble.");
            return;
        }
        floatingBubbleEnabled = enable;
        prefs.edit().putBoolean(JarvisBackgroundService.KEY_FLOATING_BUBBLE, enable).apply();
        if (enable && !bgServiceEnabled) {
            setBackgroundServiceEnabled(true);
        } else {
            notifyBgServiceConfigChanged();
        }
        appendMessage("SYSTEM", enable ? "Floating Arc Reactor bubble enabled!" : "Floating bubble disabled.");
        refreshDrawerStatusButtons();
    }

    private void notifyBgServiceConfigChanged() {
        if (bgServiceEnabled || JarvisBackgroundService.isRunning()) {
            JarvisBackgroundService.startOrUpdate(this, JarvisBackgroundService.ACTION_REFRESH_CONFIG, true);
        }
    }

    @Override
    public void onBackPressed() {
        if (drawerOpen) {
            closeSettingsDrawer();
            return;
        }
        super.onBackPressed();
    }

    @Override
    protected void onResume() {
        super.onResume();
        DeviceTools.setCurrentActivity(this);
        if (reactorView != null) {
            reactorView.setAnimationsPaused(false);
        }
        if (pendingOverlayEnableAfterReturn) {
            pendingOverlayEnableAfterReturn = false;
            if (Build.VERSION.SDK_INT < 23 || Settings.canDrawOverlays(this)) {
                setFloatingBubbleEnabled(true);
            }
        }
        if (bgServiceEnabled || JarvisBackgroundService.isRunning()) {
            JarvisBackgroundService.startOrUpdate(this, JarvisBackgroundService.ACTION_UI_FOREGROUND, true);
        }
        refreshDrawerStatusButtons();
        if (drawerOpen) {
            refreshNotesAndTimersCard();
            refreshDrawerMemoryList();
        }
    }

    @Override
    protected void onPause() {
        super.onPause();
        if (reactorView != null) {
            reactorView.setAnimationsPaused(true);
        }
        if (wakeEnabled && !listeningActiveCommand) {
            cancelVoiceCapture();
        }
        if (bgServiceEnabled) {
            JarvisBackgroundService.startOrUpdate(this, JarvisBackgroundService.ACTION_UI_FOREGROUND, false);
        }
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        try {
            unregisterReceiver(alarmUiReceiver);
        } catch (Exception ignored) {
        }
        mainHandler.removeCallbacksAndMessages(null);
        DeviceTools.stopInAppPlayer();
        cancelVoiceCapture();
        if (neuralTts != null) {
            neuralTts.shutdown();
        }
        if (speechRecognizer != null) {
            speechRecognizer.destroy();
        }
        if (tts != null) {
            tts.stop();
            tts.shutdown();
        }
        aiExecutor.shutdownNow();
    }
}
