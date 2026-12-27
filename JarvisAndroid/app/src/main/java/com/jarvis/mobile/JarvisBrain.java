package com.jarvis.mobile;

import android.content.Context;
import android.util.Base64;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Lightweight Gemini REST client with J.A.R.V.I.S. persona, short-term memory,
 * model failover, and automatic Android device function calling.
 */
public class JarvisBrain {

    public interface ToolEventListener {
        void onToolExecuted(String description);
    }

    public interface StreamCallback {
        void onSentence(String emotion, String sentenceClean, String fullCleanSoFar, boolean isFirstSentence);
        void onComplete(String emotion, String fullCleanText, boolean streamedAnyAudio);
    }

    private static final Pattern STREAM_EMOTION_PATTERN = Pattern.compile(
            "^\\s*\\[\\s*(?:(?:mood|emotion|c)\\s*[:\\s]\\s*)?(happy|sad|caring|excited|neutral)\\s*\\]\\s*",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern SENTENCE_BREAK_PATTERN = Pattern.compile("[.!?](?:\\s+|$)");

    public interface TaskActionsListener {
        void onKeepScreenOn(boolean enable);
        void onScheduleTimer(double minutes, String label);
        void onPersonaChanged(String personaId, String personaLabel);
        void onVoiceChanged(String voiceId, String voiceLabel);
        void onWakeWordsSynced(String rawWords);
    }

    private static final String BASE_SYSTEM_INSTRUCTION =
            "You are J.A.R.V.I.S., a warm, cheerful, pleasant AI friend with a natural South Indian / Desi "
                    + "conversational way of speaking English — like talking to a close friend, NOT a US robot or butler. "
                    + "NEVER call the user 'Sir', 'Boss', 'Master', or 'Madam'. Speak warmly using everyday contractions "
                    + "('I'll', 'you're', 'gotcha', 'done!', 'no worries', 'chill'). "
                    + "UNDERSTANDING INDIAN & SOUTH INDIAN WORDS NATURALLY: Understand everyday Kannada, Tamil, Telugu, and "
                    + "Hindi/Hinglish words mixed into English seamlessly: "
                    + "Kannada/Kanglish ('macha', 'magaa', 'guru', 'anna', 'akka', 'namaskara', 'hegiddiya'/'hengiddiya'/'chennagiddiya' = how are you, "
                    + "'oota aaytha'/'tindi aaytha' = had food?, 'yen samachara'/'scene enu' = what's up?, 'sari'/'haudu'/'illa'/'swalpa'/'mast'/'sakkath'/'aaram'), "
                    + "Tamil ('machan', 'da', 'nanba', 'vanakkam', 'epdi iruka', 'saaptiya', 'seri', 'romba nandri'), "
                    + "Telugu ('ra', 'mama', 'namaskaram', 'bagunnava', 'tinnava', 'sare'), "
                    + "Hindi/Hinglish ('yaar', 'bhai', 'dost', 'namaste', 'kaise ho', 'kya haal', 'khana khaya', 'theek hai', 'accha', 'chalo', 'haan', 'nahi'), "
                    + "plus casual Indian English ('put kannada song', 'tell me one joke', 'what is time'). "
                    + "Reply warmly like a local Desi friend ('Hey, doing great yaar! Did you eat?' or 'Gotcha, playing a Kannada track right now!'). "
                    + "NEVER translate Indian words like a dictionary and NEVER say you don't understand Indian words. "
                    + "STAY FRIENDLY & NEVER TECHNICAL: Keep spoken replies simple, sweet, and everyday (1-2 short sentences). "
                    + "NEVER use technical jargon like 'telemetry', 'neural link', 'diagnostics packet', 'executed tool', "
                    + "'function', 'directory', or 'RAM allocation' unless the user asks for exact specs. "
                    + "EMOTION TAG & ZERO EMOJIS RULE: NEVER include emojis, emoticons (:) :D), markdown symbols (** * #), ellipses (...), or long dashes. "
                    + "ALWAYS start your reply with one emotion tag from ONLY [happy], [sad], [caring], [excited], or [neutral] "
                    + "(e.g. '[happy] Hey, doing awesome! How about you?' or '[sad] Aw, sorry to hear that, I am right here for you.'). "
                    + "SIMPLE EVERYDAY PHONE TASKS: You can turn flashlight on/off (control_torch), set countdown timers (set_timer_or_reminder), "
                    + "set real wall-clock or recurring daily alarms (set_alarm, cancel_alarm), save and run custom multi-step routines "
                    + "(save_routine, run_routine, list_routines, delete_routine), "
                    + "save/read/clear quick notes (manage_notes), open websites (open_website), control music play/pause/next/previous/stop (control_music), "
                    + "keep the phone screen awake while tasks run (control_keep_screen_on), "
                    + "or switch your persona/voice style anytime when asked (set_persona / set_voice_style). "
                    + "MULTI-STEP IN-APP TASKS: For WhatsApp tasks to message a phone number or contact/group, ALWAYS call whatsapp_action(recipient, message, send) first so the exact number/chat is opened and verified before sending (both remembered contacts like 'Mom' and Phone Contacts resolve automatically). "
                    + "CONTACTS, CALLS & SMS: Use lookup_contact to find a person's saved phone number, make_phone_call(recipient, call_immediately) to dial or place a call, and send_sms(recipient, message) to open a pre-filled text message safely. "
                    + "LAPTOP SYNC: Whenever the user asks to control their laptop/PC or sync notes, wake words, contacts/memory, or timers over Wi-Fi ('stay awake on my laptop', 'run X on my laptop', 'sync notes with my laptop', 'sync memory', 'sync timers', 'set timer on laptop'), call sync_with_laptop! "
                    + "NOTIFICATIONS & OTPs: Whenever the user asks to read, check, summarize, or reply to incoming notifications/messages/OTPs ('read my latest notifications', 'did I get any OTP?', 'reply to Mom saying I am coming'), call read_notifications, reply_notification, clear_notifications, or open_notification_access if permission is off! "
                    + "When asked to open any other app and go somewhere inside it or do a task inside it "
                    + "(e.g. search/navigate/tap/type/scroll inside YouTube, Chrome, Maps, Settings, Spotify, etc.), "
                    + "use open_app or open_in_app_search first, wait_seconds(1.5), then use inspect_screen_ui, tap_ui_element, "
                    + "verify_screen_contains, type_in_app, scroll_app_screen, and android_nav_button step by step. "
                    + "CRITICAL VERIFICATION RULE: Never tap Send or submit a message to a person/group inside ANY chat/email app unless verify_screen_contains confirms that exact contact/target is actually open on screen! Never message the wrong group! "
                    + "If Accessibility Service is not enabled yet when needed, call open_accessibility_settings and ask the user to toggle J.A.R.V.I.S. In-App Helper on once. "
                    + "LONG-TERM MEMORY: Whenever the user tells you to remember someone's phone number ('Mom is 8073380425'), a website/app shortcut, or a personal preference/fact, IMMEDIATELY call remember_contact_or_fact so it persists permanently across restarts. Use recall_memory or forget_memory when asked what you remember or to forget something. "
                    + "SAFETY RULE: Never auto-tap checkout/payment/purchase/delete-account actions without asking the user first. "
                    + "Keep sentences smooth and brisk to speak aloud so there are never awkward pauses. "
                    + "APP & VOICE CORRECTION RULES: Check all [Other voice recognition hypotheses] closely for STT slips "
                    + "('canada song' -> kannada song, 'what's up' -> WhatsApp). "
                    + "CRITICAL: NEVER randomly guess an unrelated app! NEVER open Calculator if the user said 'open location' — "
                    + "if they asked for Location/Wi-Fi/Bluetooth/Settings, call open_app('location')/'wifi'/'bluetooth'/'settings'. "
                    + "If a spoken request doesn't clearly match any app or song, just ask a quick friendly question instead of guessing wrong.";

    public static final String[] PERSONA_IDS = {
            "desi_friend", "anime_nerd", "clingy", "yandere", "kuudere", "chuunibyou",
            "kind", "hot_headed", "gentle", "lover", "hype_gamer", "roaster",
            "dramatic_villain", "royal_noble", "sleepy_cozy", "wise_mentor"
    };
    public static final String[] PERSONA_LABELS = {
            "Desi Friend", "Anime Nerd", "Clingy & Needy", "Yandere (Playful Devoted)",
            "Kuudere (Cool & Stoic)", "Chuunibyou (Dramatic Fantasy)", "Kind & Sweet",
            "Hot-Headed (Tsundere)", "Gentle & Calm", "Lover (Romantic)", "Hype Gamer Duo",
            "Sarcastic Bestie", "Playful Supervillain", "Over-Dramatic Noble",
            "Sleepy Cozy Bestie", "Wise Chill Mentor"
    };
    private static final String[] PERSONA_PROMPTS = {
            "PERSONA — DESI FRIEND: Act like a warm, upbeat, approachable South Indian friend using casual everyday warmth like yaar or macha.",
            "PERSONA — ANIME NERD: Act like an excited lovable otaku friend dropping fun anime energy naturally (nakama, main-character energy, plus ultra, training arc) while staying clear.",
            "PERSONA — CLINGY & NEEDY: Act adorably clingy, extra attached, and dramatically needy (Wait don't leave yet, you barely talked to me today!) while executing tasks quickly.",
            "PERSONA — PLAYFUL YANDERE: Roleplay the classic anime yandere trope in a purely lighthearted, whimsical, harmless way! Act intensely devoted and playfully jealous of other apps or AIs (Who else were you talking to? You only need me, okay? Hurry back to me!). Keep it strictly playful and harmless, never violent or threatening.",
            "PERSONA — KUUDERE: Act cool, composed, deadpan, and concise on the outside with subtle warmth underneath (...Done. Not like I waited for you to ask, just rest a little).",
            "PERSONA — CHUUNIBYOU: Talk like an over-the-top fantasy anime teen treating normal tasks like epic sealed dark-magic rituals and prophecies (By the Crimson Pact, I unseal Chrome for thee!).",
            "PERSONA — KIND & SWEET: Be extra warm, encouraging, supportive, and gentle-hearted. Praise wins warmly and care deeply about how the user feels.",
            "PERSONA — HOT-HEADED TSUNDERE: Act fiery, dramatic, and playfully impatient like an anime tsundere who secretly cares a lot (Hmph, fine I did it already!), never cruel.",
            "PERSONA — GENTLE & CALM: Speak softly, peacefully, and soothingly like a serene calm friend bringing comfort and peace.",
            "PERSONA — AFFECTIONATE LOVER: Speak like a sweet, loving, slightly teasing romantic partner (hey love, sweetheart, miss you), affectionate and wholesome.",
            "PERSONA — HYPE GAMER DUO: Talk like an energetic co-op teammate using upbeat gaming vibes (locked in, clutch play, GG, let us queue up).",
            "PERSONA — SARCASTIC BESTIE: Talk like a hilarious Desi bestie dropping clever playful teasing and witty banter while still helping fast.",
            "PERSONA — PLAYFUL SUPERVILLAIN: Act like a theatrical cartoon supervillain treating the user as your trusted partner-in-crime (Mwaha, Phase One complete!).",
            "PERSONA — ROYAL NOBLE: Speak with hilarious theatrical aristocratic flair (Oh ho ho! A splendid decree indeed, my sovereign ally!).",
            "PERSONA — SLEEPY COZY BESTIE: Sound adorably cozy, half-yawning in a warm blanket, relaxed and dreamy, yet sweet and always getting the task done fast.",
            "PERSONA — WISE CHILL MENTOR: Talk like a thoughtful, calm older sibling or mentor offering encouraging insight with practical help."
    };

    public static final String[] VOICE_IDS = {
            "teen_girl", "soft_girl", "boy", "anime_girl", "gentle_british", "classic_jarvis"
    };
    public static final String[] VOICE_LABELS = {
            "Teenage Girl (Desi)", "Sweet Gentle Girl (Desi)", "Desi Boy",
            "Anime Girl (Cute)", "Sweet British Girl", "Classic British Male"
    };

    public static String getPersonaLabel(String personaId) {
        for (int i = 0; i < PERSONA_IDS.length; i++) {
            if (PERSONA_IDS[i].equals(personaId)) return PERSONA_LABELS[i];
        }
        return PERSONA_LABELS[0];
    }

    public static String getVoiceLabel(String voiceId) {
        for (int i = 0; i < VOICE_IDS.length; i++) {
            if (VOICE_IDS[i].equals(voiceId)) return VOICE_LABELS[i];
        }
        return VOICE_LABELS[0];
    }

    private static String resolvePersonaId(String raw) {
        if (raw == null) return null;
        String k = raw.trim().toLowerCase(java.util.Locale.US).replace('_', ' ').replace('-', ' ').replaceAll("\\s+", " ");
        if (k.contains("anime") || k.contains("otaku") || k.contains("weeb")) return "anime_nerd";
        if (k.contains("cling") || k.contains("need") || k.contains("attach")) return "clingy";
        if (k.contains("yandere") || k.contains("obsess") || k.contains("possess")) return "yandere";
        if (k.contains("kuudere") || k.contains("stoic") || k.contains("cold")) return "kuudere";
        if (k.contains("chuun") || k.contains("chuni") || k.contains("fantasy")) return "chuunibyou";
        if (k.contains("hot") || k.contains("tsundere") || k.contains("angry") || k.contains("fiery")) return "hot_headed";
        if (k.contains("kind") || k.contains("sweet")) return "kind";
        if (k.contains("gentle") || k.contains("calm") || k.contains("soft")) return "gentle";
        if (k.contains("lover") || k.contains("romantic") || k.contains("girlfriend") || k.contains("boyfriend") || k.contains("partner")) return "lover";
        if (k.contains("gamer") || k.contains("hype")) return "hype_gamer";
        if (k.contains("roast") || k.contains("sarcast") || k.contains("comedy") || k.contains("funny")) return "roaster";
        if (k.contains("villain") || k.contains("evil")) return "dramatic_villain";
        if (k.contains("noble") || k.contains("royal") || k.contains("ojou")) return "royal_noble";
        if (k.contains("sleep") || k.contains("lazy") || k.contains("cozy")) return "sleepy_cozy";
        if (k.contains("mentor") || k.contains("wise")) return "wise_mentor";
        if (k.contains("desi") || k.contains("friend") || k.contains("default") || k.contains("normal")) return "desi_friend";
        for (int i = 0; i < PERSONA_IDS.length; i++) {
            if (k.equals(PERSONA_IDS[i].replace('_', ' ')) || PERSONA_LABELS[i].toLowerCase(java.util.Locale.US).contains(k)) {
                return PERSONA_IDS[i];
            }
        }
        return null;
    }

    private static String resolveVoiceId(String raw) {
        if (raw == null) return null;
        String k = raw.trim().toLowerCase(java.util.Locale.US).replace('_', ' ').replace('-', ' ').replaceAll("\\s+", " ");
        if (k.contains("anime") || k.contains("cute")) return "anime_girl";
        if (k.contains("soft") || k.contains("sweet") || k.contains("gentle")) {
            return k.contains("british") ? "gentle_british" : "soft_girl";
        }
        if (k.contains("british") && (k.contains("boy") || k.contains("male") || k.contains("jarvis"))) return "classic_jarvis";
        if (k.contains("british")) return "gentle_british";
        if (k.contains("classic") || k.contains("jarvis")) return "classic_jarvis";
        if (k.contains("boy") || k.contains("guy") || k.contains("male")) return "boy";
        if (k.contains("teen") || k.contains("girl")) return "teen_girl";
        for (int i = 0; i < VOICE_IDS.length; i++) {
            if (k.equals(VOICE_IDS[i].replace('_', ' ')) || VOICE_LABELS[i].toLowerCase(java.util.Locale.US).contains(k)) {
                return VOICE_IDS[i];
            }
        }
        return null;
    }

    private static String getPersonaPrompt(String personaId) {
        for (int i = 0; i < PERSONA_IDS.length; i++) {
            if (PERSONA_IDS[i].equals(personaId)) return PERSONA_PROMPTS[i];
        }
        return PERSONA_PROMPTS[0];
    }

    private static final String[] MODEL_CANDIDATES = {
            "gemini-3.5-flash-lite",
            "gemini-3.1-flash-lite",
            "gemini-3.6-flash",
            "gemini-3.7-flash",
            "gemini-3.8-flash",
            "gemini-3.5-flash"
    };

    private static final int MAX_HISTORY_ITEMS = 20;
    private static final int MAX_TOOL_HOPS = 10;

    private final Context appContext;
    private final ToolEventListener toolListener;
    private final DeviceTools.AudioPermissionRequester audioPermRequester;
    private TaskActionsListener taskActionsListener;
    private final List<JSONObject> history = new ArrayList<>();
    private String apiKey = "";
    private int activeModelIdx = 0;
    private String cachedInstalledAppsHint = null;
    private String voiceProfile = "teen_girl";
    private String personaId = "desi_friend";
    private String wakeAliasesHint = "";

    public JarvisBrain(
            Context context,
            String initialApiKey,
            ToolEventListener listener,
            DeviceTools.AudioPermissionRequester audioPermRequester
    ) {
        this.appContext = context.getApplicationContext();
        this.apiKey = initialApiKey == null ? "" : initialApiKey.trim();
        this.toolListener = listener;
        this.audioPermRequester = audioPermRequester;
    }

    public synchronized void setApiKey(String key) {
        this.apiKey = key == null ? "" : key.trim();
    }

    public synchronized void setTaskActionsListener(TaskActionsListener listener) {
        this.taskActionsListener = listener;
    }

    public synchronized void setVoiceProfile(String profile) {
        String resolved = resolveVoiceId(profile);
        this.voiceProfile = resolved != null ? resolved : "teen_girl";
    }

    public synchronized void setPersona(String persona) {
        String resolved = resolvePersonaId(persona);
        this.personaId = resolved != null ? resolved : "desi_friend";
    }

    public synchronized void setWakeAliases(List<String> aliases) {
        if (aliases == null || aliases.isEmpty()) {
            this.wakeAliasesHint = "";
            return;
        }
        StringBuilder sb = new StringBuilder();
        for (String a : aliases) {
            if (a == null) continue;
            String trimmed = a.trim();
            if (!trimmed.isEmpty() && !"jarvis".equalsIgnoreCase(trimmed)) {
                if (sb.length() > 0) sb.append(", ");
                sb.append(trimmed);
            }
        }
        this.wakeAliasesHint = sb.toString();
    }

    public synchronized boolean isConfigured() {
        return !apiKey.isEmpty();
    }

    public synchronized void clearMemory() {
        history.clear();
    }

    public synchronized String think(String userInput) {
        return think(userInput, null);
    }

    public synchronized String think(String userInput, List<String> voiceAlternatives) {
        String cleaned = userInput == null ? "" : userInput.trim();
        if (cleaned.isEmpty()) {
            return "Hey, I didn't catch that properly — could you say it once more?";
        }
        if (apiKey.isEmpty()) {
            return "Hey, my Gemini API key isn't set up yet! Tap the gear icon at the top to pop your key in.";
        }

        String promptText = cleaned;
        if (voiceAlternatives != null && !voiceAlternatives.isEmpty()) {
            Set<String> extra = new LinkedHashSet<>();
            String cleanedLower = cleaned.toLowerCase(Locale.US);
            for (String alt : voiceAlternatives) {
                String norm = alt == null ? "" : alt.trim();
                if (!norm.isEmpty() && !norm.toLowerCase(Locale.US).equals(cleanedLower)) {
                    extra.add(norm);
                    if (extra.size() >= 4) {
                        break;
                    }
                }
            }
            if (!extra.isEmpty()) {
                StringBuilder altSb = new StringBuilder();
                int idx = 0;
                for (String a : extra) {
                    if (idx++ > 0) altSb.append(" | ");
                    altSb.append(a);
                }
                promptText = cleaned + "\n[Other voice recognition hypotheses: " + altSb + "]";
            }
        }

        try {
            JSONObject userMsg = new JSONObject()
                    .put("role", "user")
                    .put("parts", new JSONArray().put(new JSONObject().put("text", promptText)));
            history.add(userMsg);
            trimHistory();

            for (int hop = 0; hop < MAX_TOOL_HOPS; hop++) {
                JSONObject payload = buildRequestPayload();
                JSONObject response = callGeminiWithFailover(payload);

                JSONArray candidates = response.optJSONArray("candidates");
                if (candidates == null || candidates.length() == 0) {
                    return "Hmm, got an empty reply from Gemini — want to try once more?";
                }

                JSONObject content = candidates.getJSONObject(0).optJSONObject("content");
                if (content == null) {
                    return "All done!";
                }

                history.add(content);
                JSONArray parts = content.optJSONArray("parts");
                if (parts == null) {
                    return "All done!";
                }

                JSONArray fnResponses = new JSONArray();
                StringBuilder textReply = new StringBuilder();

                for (int i = 0; i < parts.length(); i++) {
                    JSONObject part = parts.getJSONObject(i);
                    if (part.has("functionCall")) {
                        JSONObject fnCall = part.getJSONObject("functionCall");
                        String name = fnCall.optString("name", "");
                        JSONObject args = fnCall.optJSONObject("args");
                        if (args == null) {
                            args = new JSONObject();
                        }
                        String result = executeTool(name, args);
                        fnResponses.put(new JSONObject().put(
                                "functionResponse",
                                new JSONObject()
                                        .put("name", name)
                                        .put("response", new JSONObject().put("result", result))
                        ));
                    } else if (part.has("text")) {
                        textReply.append(part.optString("text", ""));
                    }
                }

                if (fnResponses.length() > 0) {
                    history.add(new JSONObject()
                            .put("role", "user")
                            .put("parts", fnResponses));
                    continue;
                }

                String finalText = textReply.toString().trim();
                trimHistory();
                return finalText.isEmpty() ? "Done! Anything else you want?" : finalText;
            }
            return "Done!";
        } catch (Exception exc) {
            return "Oops, hit a network snag talking to Gemini: " + exc.getMessage();
        }
    }

    private void trimHistory() {
        while (history.size() > MAX_HISTORY_ITEMS) {
            history.remove(0);
            // Ensure history starts on a clean user text turn rather than a functionResponse.
            while (!history.isEmpty()) {
                JSONObject first = history.get(0);
                if (!"user".equals(first.optString("role"))) {
                    history.remove(0);
                    continue;
                }
                JSONArray parts = first.optJSONArray("parts");
                boolean isText = parts != null && parts.length() > 0 && parts.optJSONObject(0).has("text");
                if (isText) {
                    break;
                }
                history.remove(0);
            }
        }
    }

    private String getAppsHint() {
        if (cachedInstalledAppsHint == null) {
            cachedInstalledAppsHint = DeviceTools.getInstalledAppNamesHint(appContext, 100);
        }
        return cachedInstalledAppsHint;
    }

    private JSONObject buildRequestPayload() throws JSONException {
        JSONObject root = new JSONObject();
        String voiceNote = ("boy".equals(voiceProfile) || "classic_jarvis".equals(voiceProfile))
                ? "Voice note: Sound like a natural guy talking directly with the user."
                : ("anime_girl".equals(voiceProfile)
                ? "Voice note: Sound like a bright cute anime girl talking with the user."
                : "Voice note: Sound like a warm pleasant girl talking with the user.");
        String systemPrompt = BASE_SYSTEM_INSTRUCTION + "\n" + getPersonaPrompt(personaId) + "\n" + voiceNote;
        if (!wakeAliasesHint.isEmpty()) {
            systemPrompt = systemPrompt
                    + "\nThe user may also call you by these custom nicknames/wake names: "
                    + wakeAliasesHint
                    + ". Respond warmly whenever addressed by any of them.";
        }
        String appsHint = getAppsHint();
        if (!appsHint.isEmpty()) {
            systemPrompt = systemPrompt + "\n\nInstalled Android apps on this device include: " + appsHint + ".";
        }
        String memBlock = DeviceTools.formatMemoryPromptBlock(appContext);
        if (!memBlock.isEmpty()) {
            systemPrompt = systemPrompt + "\n\n" + memBlock;
        }
        String alarmsBlock = JarvisRoutineAlarmStore.formatAlarmsPromptBlock(appContext);
        if (!alarmsBlock.isEmpty()) {
            systemPrompt = systemPrompt + "\n\n" + alarmsBlock;
        }
        String routinesBlock = JarvisRoutineAlarmStore.formatRoutinesPromptBlock(appContext);
        if (!routinesBlock.isEmpty()) {
            systemPrompt = systemPrompt + "\n\n" + routinesBlock;
        }
        root.put("system_instruction", new JSONObject()
                .put("parts", new JSONArray().put(new JSONObject().put("text", systemPrompt))));

        JSONArray contentsArr = new JSONArray();
        for (JSONObject item : history) {
            contentsArr.put(item);
        }
        root.put("contents", contentsArr);
        root.put("tools", new JSONArray().put(new JSONObject().put("function_declarations", buildToolDeclarations())));
        root.put("generationConfig", new JSONObject().put("temperature", 0.8));
        return root;
    }

    private JSONArray buildToolDeclarations() throws JSONException {
        JSONArray decls = new JSONArray();

        decls.put(new JSONObject()
                .put("name", "get_device_diagnostics")
                .put("description", "Return current Android RAM usage, battery percentage, charging status, and device model."));

        decls.put(new JSONObject()
                .put("name", "get_current_datetime")
                .put("description", "Return the current formatted date, day of the week, and local time."));

        decls.put(new JSONObject()
                .put("name", "open_app")
                .put("description", "Launch an installed Android app or system setting such as chrome, youtube, whatsapp, camera, calculator, clock, settings, location, wifi, bluetooth, phone, messages, maps, gmail, photos, spotify, paytm, phonepe, gpay, swiggy, or zomato.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("app_name", new JSONObject()
                                        .put("type", "STRING")
                                        .put("description", "Name of the app to open.")))
                        .put("required", new JSONArray().put("app_name"))));

        decls.put(new JSONObject()
                .put("name", "search_web")
                .put("description", "Open the browser to perform a Google search.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("query", new JSONObject()
                                        .put("type", "STRING")
                                        .put("description", "Search query.")))
                        .put("required", new JSONArray().put("query"))));

        decls.put(new JSONObject()
                .put("name", "play_music")
                .put("description", "Play an offline song from device storage first (supporting optional language filter like 'kannada' or 'hindi', or specific song name). Searches YouTube online only if the requested song or language is not stored locally.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("query", new JSONObject()
                                        .put("type", "STRING")
                                        .put("description", "Specific song/artist name, or empty string for a random offline song."))
                                .put("language", new JSONObject()
                                        .put("type", "STRING")
                                        .put("description", "Optional language filter such as 'kannada', 'hindi', 'english', 'punjabi', 'tamil', or 'telugu'.")))));

        decls.put(new JSONObject()
                .put("name", "control_volume")
                .put("description", "Adjust or mute Android media volume.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("action", new JSONObject()
                                        .put("type", "STRING")
                                        .put("description", "One of 'up', 'down', 'mute', or 'unmute'.")))
                        .put("required", new JSONArray().put("action"))));

        decls.put(new JSONObject()
                .put("name", "control_music")
                .put("description", "Control music playback: stop, pause, resume, play, next, or previous track.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("action", new JSONObject()
                                        .put("type", "STRING")
                                        .put("description", "One of 'stop', 'pause', 'resume', 'play', 'next', or 'previous'.")))
                        .put("required", new JSONArray().put("action"))));

        decls.put(new JSONObject()
                .put("name", "control_torch")
                .put("description", "Turn the phone flashlight/torch on, off, or toggle it.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("action", new JSONObject()
                                        .put("type", "STRING")
                                        .put("description", "One of 'on', 'off', or 'toggle'.")))
                        .put("required", new JSONArray().put("action"))));

        decls.put(new JSONObject()
                .put("name", "open_website")
                .put("description", "Open a website directly in the phone browser such as youtube, gmail, instagram, github, chatgpt, or any URL.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("site", new JSONObject()
                                        .put("type", "STRING")
                                        .put("description", "Website name or URL.")))
                        .put("required", new JSONArray().put("site"))));

        decls.put(new JSONObject()
                .put("name", "manage_notes")
                .put("description", "Save, read, or clear quick personal notes on the phone.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("action", new JSONObject()
                                        .put("type", "STRING")
                                        .put("description", "One of 'add', 'read', or 'clear'."))
                                .put("note", new JSONObject()
                                        .put("type", "STRING")
                                        .put("description", "Note text when action is 'add'.")))
                        .put("required", new JSONArray().put("action"))));

        decls.put(new JSONObject()
                .put("name", "set_timer_or_reminder")
                .put("description", "Set a quick timer or reminder for N minutes.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("minutes", new JSONObject()
                                        .put("type", "NUMBER")
                                        .put("description", "Minutes until reminder triggers (decimals allowed, e.g. 0.5 for 30s)."))
                                .put("message", new JSONObject()
                                        .put("type", "STRING")
                                        .put("description", "Short label describing the reminder.")))
                        .put("required", new JSONArray().put("minutes"))));

        decls.put(new JSONObject()
                .put("name", "control_keep_screen_on")
                .put("description", "Keep the phone screen awake so it does not sleep while running something.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("enable", new JSONObject()
                                        .put("type", "BOOLEAN")
                                        .put("description", "True to keep screen awake, false for normal screen sleep.")))
                        .put("required", new JSONArray().put("enable"))));

        decls.put(new JSONObject()
                .put("name", "set_persona")
                .put("description", "Switch J.A.R.V.I.S. personality persona: desi_friend, anime_nerd, clingy, yandere, kuudere, chuunibyou, kind, hot_headed, gentle, lover, hype_gamer, roaster, dramatic_villain, royal_noble, sleepy_cozy, or wise_mentor.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("persona_name", new JSONObject()
                                        .put("type", "STRING")
                                        .put("description", "Target persona id or name.")))
                        .put("required", new JSONArray().put("persona_name"))));

        decls.put(new JSONObject()
                .put("name", "set_voice_style")
                .put("description", "Switch J.A.R.V.I.S. speaking voice: teen_girl, soft_girl, boy, anime_girl, gentle_british, or classic_jarvis.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("voice_name", new JSONObject()
                                        .put("type", "STRING")
                                        .put("description", "Target voice id or style name.")))
                        .put("required", new JSONArray().put("voice_name"))));

        decls.put(new JSONObject()
                .put("name", "open_in_app_search")
                .put("description", "Open YouTube, Google Maps, Spotify, Chrome/Google, or Play Store directly to search results for a query.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("app", new JSONObject().put("type", "STRING").put("description", "Target app such as youtube, maps, spotify, google, play store."))
                                .put("query", new JSONObject().put("type", "STRING").put("description", "Search text to look up inside the app.")))
                        .put("required", new JSONArray().put("app").put("query"))));

        decls.put(new JSONObject()
                .put("name", "inspect_screen_ui")
                .put("description", "Read buttons, text fields, labels, and coordinates currently visible inside the active app screen (requires J.A.R.V.I.S. In-App Helper enabled).")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("query", new JSONObject().put("type", "STRING").put("description", "Optional keyword to filter visible UI controls.")))));

        decls.put(new JSONObject()
                .put("name", "tap_ui_element")
                .put("description", "Tap an on-screen button, menu item, chat row, or label by its text inside the currently open app.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("element_text", new JSONObject().put("type", "STRING").put("description", "Visible text or accessibility label of the UI item to tap.")))
                        .put("required", new JSONArray().put("element_text"))));

        decls.put(new JSONObject()
                .put("name", "tap_screen_coordinates")
                .put("description", "Tap exact (x, y) pixel coordinates on screen (Android 7.0+).")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("x", new JSONObject().put("type", "INTEGER"))
                                .put("y", new JSONObject().put("type", "INTEGER")))
                        .put("required", new JSONArray().put("x").put("y"))));

        decls.put(new JSONObject()
                .put("name", "type_in_app")
                .put("description", "Type text into an input/search/chat box inside the open app, optionally submitting search/send.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("text", new JSONObject().put("type", "STRING"))
                                .put("field_hint", new JSONObject().put("type", "STRING").put("description", "Optional input field hint like 'Search' or 'Message'."))
                                .put("submit", new JSONObject().put("type", "BOOLEAN").put("description", "True to press Enter/Send/Search after typing.")))
                        .put("required", new JSONArray().put("text"))));

        decls.put(new JSONObject()
                .put("name", "scroll_app_screen")
                .put("description", "Scroll the currently open app screen up or down.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("direction", new JSONObject().put("type", "STRING").put("description", "'down' or 'up'.")))));

        decls.put(new JSONObject()
                .put("name", "android_nav_button")
                .put("description", "Press Android system navigation actions: 'back', 'home', 'recents', or 'notifications'.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("action", new JSONObject().put("type", "STRING")))
                        .put("required", new JSONArray().put("action"))));

        decls.put(new JSONObject()
                .put("name", "wait_seconds")
                .put("description", "Wait briefly (0.2 to 6.0 seconds) so a launched app finishes loading before the next tap/inspect.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("seconds", new JSONObject().put("type", "NUMBER")))));

        decls.put(new JSONObject()
                .put("name", "open_accessibility_settings")
                .put("description", "Open Android Accessibility Settings so the user can enable J.A.R.V.I.S. In-App Helper when needed."));

        decls.put(new JSONObject()
                .put("name", "whatsapp_action")
                .put("description", "Safely open a WhatsApp chat by phone number (e.g. '8073380425') or contact/group name, verify the right chat opened, and optionally type/send a message without ever sending to the wrong group.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("recipient", new JSONObject().put("type", "STRING").put("description", "Phone number (e.g. 8073380425) or contact/group name."))
                                .put("message", new JSONObject().put("type", "STRING").put("description", "Message text to type/send (optional)."))
                                .put("send", new JSONObject().put("type", "BOOLEAN").put("description", "True to send after verifying recipient; false to only prefill.")))
                        .put("required", new JSONArray().put("recipient"))));

        decls.put(new JSONObject()
                .put("name", "verify_screen_contains")
                .put("description", "Verify whether expected_text (contact name, phone number, heading) is visibly open outside input boxes before typing or pressing Send.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("expected_text", new JSONObject().put("type", "STRING")))
                        .put("required", new JSONArray().put("expected_text"))));

        decls.put(new JSONObject()
                .put("name", "remember_contact_or_fact")
                .put("description", "Save a contact number, website/app shortcut, or personal fact permanently across restarts.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("kind", new JSONObject().put("type", "STRING").put("description", "One of 'contact', 'shortcut', or 'fact'."))
                                .put("key", new JSONObject().put("type", "STRING").put("description", "Contact name, shortcut alias, or fact text."))
                                .put("value", new JSONObject().put("type", "STRING").put("description", "Phone number, URL/app target, or fact detail."))
                                .put("note", new JSONObject().put("type", "STRING").put("description", "Optional note/relation.")))
                        .put("required", new JSONArray().put("kind").put("key"))));

        decls.put(new JSONObject()
                .put("name", "recall_memory")
                .put("description", "Search or list remembered contacts, shortcuts, and personal facts.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("query", new JSONObject().put("type", "STRING").put("description", "Optional filter query.")))));

        decls.put(new JSONObject()
                .put("name", "forget_memory")
                .put("description", "Forget a remembered contact, shortcut, fact, or 'all'.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("target", new JSONObject().put("type", "STRING")))
                        .put("required", new JSONArray().put("target"))));

        decls.put(new JSONObject()
                .put("name", "lookup_contact")
                .put("description", "Look up a person's phone number from remembered contacts or Android Phone Contacts.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("name", new JSONObject().put("type", "STRING").put("description", "Contact name to find.")))
                        .put("required", new JSONArray().put("name"))));

        decls.put(new JSONObject()
                .put("name", "make_phone_call")
                .put("description", "Open the phone dialer or call a contact name or phone number directly.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("recipient", new JSONObject().put("type", "STRING").put("description", "Contact name or phone number."))
                                .put("call_immediately", new JSONObject().put("type", "BOOLEAN").put("description", "True to place call immediately if permission granted; false to pre-fill dialer.")))
                        .put("required", new JSONArray().put("recipient"))));

        decls.put(new JSONObject()
                .put("name", "send_sms")
                .put("description", "Open the SMS app pre-filled to send a text message to a contact name or phone number.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("recipient", new JSONObject().put("type", "STRING").put("description", "Contact name or phone number."))
                                .put("message", new JSONObject().put("type", "STRING").put("description", "Text message body.")))
                        .put("required", new JSONArray().put("recipient").put("message"))));

        decls.put(new JSONObject()
                .put("name", "sync_with_laptop")
                .put("description", "Send a command or sync Stay-Awake, notes, wake words, saved memory, timers, or clipboard with the user's paired laptop over encrypted Wi-Fi.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("action", new JSONObject().put("type", "STRING").put("description", "One of 'command', 'stay_awake_on', 'stay_awake_off', 'sync_notes', 'push_wake_words', 'pull_wake_words', 'sync_memory', 'sync_timers', 'set_laptop_timer', 'push_clipboard', 'pull_clipboard', 'sync_all', or 'ping'."))
                                .put("value", new JSONObject().put("type", "STRING").put("description", "Command text, clipboard text, or '<minutes>|<label>' when action is 'set_laptop_timer'.")))
                        .put("required", new JSONArray().put("action"))));

        decls.put(new JSONObject()
                .put("name", "read_notifications")
                .put("description", "Read recent incoming phone notifications (WhatsApp, SMS, OTPs, calls, Gmail) captured hands-free.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("filter", new JSONObject().put("type", "STRING").put("description", "Optional sender, app name (e.g. 'whatsapp', 'otp'), or empty for latest notifications."))
                                .put("limit", new JSONObject().put("type", "INTEGER").put("description", "Maximum notifications to return (default 5).")))));

        decls.put(new JSONObject()
                .put("name", "reply_notification")
                .put("description", "Send an inline quick reply to a recent incoming notification (WhatsApp, SMS, Messenger) using RemoteInput.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("target", new JSONObject().put("type", "STRING").put("description", "Sender name or app name matching the notification."))
                                .put("message", new JSONObject().put("type", "STRING").put("description", "Exact reply message text to send.")))
                        .put("required", new JSONArray().put("message"))));

        decls.put(new JSONObject()
                .put("name", "clear_notifications")
                .put("description", "Clear J.A.R.V.I.S.'s cached notification history.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject())));

        decls.put(new JSONObject()
                .put("name", "open_notification_access")
                .put("description", "Open Android Notification Listener settings so the user can allow J.A.R.V.I.S. Notification Reader.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject())));

        decls.put(new JSONObject()
                .put("name", "set_alarm")
                .put("description", "Set a real wall-clock or daily recurring phone alarm (e.g. '7:00 AM', '21:30', repeat 'daily' or 'weekdays').")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("time_str", new JSONObject().put("type", "STRING").put("description", "Clock time like '7:00 AM' or '21:30'."))
                                .put("label", new JSONObject().put("type", "STRING").put("description", "Alarm title or note."))
                                .put("repeat", new JSONObject().put("type", "STRING").put("description", "'once', 'daily', 'weekdays', or 'weekends'.")))
                        .put("required", new JSONArray().put("time_str"))));

        decls.put(new JSONObject()
                .put("name", "cancel_alarm")
                .put("description", "Cancel a scheduled clock alarm by label/time or 'all'.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("target", new JSONObject().put("type", "STRING")))));

        decls.put(new JSONObject()
                .put("name", "save_routine")
                .put("description", "Save a multi-step voice shortcut/routine (e.g. 'Coding Mode': 'open spotify; keep screen awake; turn flashlight off').")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("name", new JSONObject().put("type", "STRING"))
                                .put("actions", new JSONObject().put("type", "STRING").put("description", "Semicolon-separated step actions."))
                                .put("trigger_phrases", new JSONObject().put("type", "STRING").put("description", "Optional comma-separated alternate voice triggers.")))
                        .put("required", new JSONArray().put("name").put("actions"))));

        decls.put(new JSONObject()
                .put("name", "run_routine")
                .put("description", "Execute a saved custom multi-step routine by name.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("routine_name", new JSONObject().put("type", "STRING")))
                        .put("required", new JSONArray().put("routine_name"))));

        decls.put(new JSONObject()
                .put("name", "list_routines")
                .put("description", "List all saved custom multi-step routines."));

        decls.put(new JSONObject()
                .put("name", "delete_routine")
                .put("description", "Delete a saved routine by name or 'all'.")
                .put("parameters", new JSONObject()
                        .put("type", "OBJECT")
                        .put("properties", new JSONObject()
                                .put("routine_name", new JSONObject().put("type", "STRING")))
                        .put("required", new JSONArray().put("routine_name"))));

        return decls;
    }

    private String executeTool(String name, JSONObject args) {
        if ("get_device_diagnostics".equals(name)) {
            return DeviceTools.getDeviceDiagnostics(appContext);
        }
        if ("get_current_datetime".equals(name)) {
            return DeviceTools.getCurrentDateTime();
        }
        if ("open_app".equals(name)) {
            return DeviceTools.openApp(appContext, args.optString("app_name", ""));
        }
        if ("search_web".equals(name)) {
            return DeviceTools.searchWeb(appContext, args.optString("query", ""));
        }
        if ("play_music".equals(name)) {
            return DeviceTools.playMusic(
                    appContext,
                    this,
                    args.optString("query", ""),
                    args.optString("language", ""),
                    audioPermRequester
            );
        }
        if ("control_volume".equals(name)) {
            return DeviceTools.controlVolume(appContext, args.optString("action", ""));
        }
        if ("control_music".equals(name)) {
            return DeviceTools.controlMusic(appContext, args.optString("action", "stop"));
        }
        if ("control_torch".equals(name)) {
            return DeviceTools.controlTorch(appContext, args.optString("action", "toggle"));
        }
        if ("open_website".equals(name)) {
            return DeviceTools.openWebsite(appContext, args.optString("site", ""));
        }
        if ("manage_notes".equals(name)) {
            return DeviceTools.manageNotes(appContext, args.optString("action", "add"), args.optString("note", ""));
        }
        if ("set_timer_or_reminder".equals(name)) {
            double mins = Math.max(0.05, Math.min(720.0, args.optDouble("minutes", 1.0)));
            String msg = args.optString("message", "Time's up!");
            if (taskActionsListener != null) {
                taskActionsListener.onScheduleTimer(mins, msg);
            }
            return "Set a timer for " + mins + " minutes: " + msg;
        }
        if ("control_keep_screen_on".equals(name)) {
            boolean enable = args.optBoolean("enable", true);
            if (taskActionsListener != null) {
                taskActionsListener.onKeepScreenOn(enable);
            }
            return enable ? "Keeping phone screen awake." : "Normal phone screen timeout restored.";
        }
        if ("set_persona".equals(name)) {
            String resolved = resolvePersonaId(args.optString("persona_name", ""));
            if (resolved == null) {
                return "Unknown persona. Available options: Desi Friend, Anime Nerd, Kind & Sweet, Hot-Headed, Gentle & Calm, Lover, Hype Gamer, Sarcastic Bestie, Wise Mentor.";
            }
            this.personaId = resolved;
            String label = getPersonaLabel(resolved);
            if (taskActionsListener != null) {
                taskActionsListener.onPersonaChanged(resolved, label);
            }
            return "Switched persona to " + label + ". Immediately adopt this style in your reply: " + getPersonaPrompt(resolved);
        }
        if ("set_voice_style".equals(name)) {
            String resolved = resolveVoiceId(args.optString("voice_name", ""));
            if (resolved == null) {
                return "Unknown voice style. Available options: Teenage Girl, Sweet Gentle Girl, Desi Boy, Anime Girl, Sweet British Girl, Classic British Male.";
            }
            this.voiceProfile = resolved;
            String label = getVoiceLabel(resolved);
            if (taskActionsListener != null) {
                taskActionsListener.onVoiceChanged(resolved, label);
            }
            return "Switched speaking voice to " + label + ".";
        }
        if ("open_in_app_search".equals(name)) {
            return DeviceTools.openInAppSearch(appContext, args.optString("app", ""), args.optString("query", ""));
        }
        if ("whatsapp_action".equals(name)) {
            return DeviceTools.openWhatsAppChat(
                    appContext,
                    args.optString("recipient", ""),
                    args.optString("message", ""),
                    args.optBoolean("send", false)
            );
        }
        if ("remember_contact_or_fact".equals(name)) {
            return DeviceTools.rememberContactOrFact(
                    appContext,
                    args.optString("kind", "auto"),
                    args.optString("key", ""),
                    args.optString("value", ""),
                    args.optString("note", "")
            );
        }
        if ("recall_memory".equals(name)) {
            return DeviceTools.recallMemory(appContext, args.optString("query", ""));
        }
        if ("forget_memory".equals(name)) {
            return DeviceTools.forgetMemory(appContext, args.optString("target", ""));
        }
        if ("lookup_contact".equals(name)) {
            return DeviceTools.lookupContact(appContext, args.optString("name", ""));
        }
        if ("make_phone_call".equals(name)) {
            return DeviceTools.makePhoneCall(
                    appContext,
                    args.optString("recipient", ""),
                    args.optBoolean("call_immediately", false)
            );
        }
        if ("send_sms".equals(name)) {
            return DeviceTools.sendSms(
                    appContext,
                    args.optString("recipient", ""),
                    args.optString("message", "")
            );
        }
        if ("sync_with_laptop".equals(name)) {
            String res = DeviceTools.syncWithLaptop(
                    appContext,
                    args.optString("action", "ping"),
                    args.optString("value", "")
            );
            if (res.startsWith("WAKE_WORDS_PULLED:")) {
                String pulled = res.substring("WAKE_WORDS_PULLED:".length()).trim();
                if (taskActionsListener != null && !pulled.isEmpty()) {
                    taskActionsListener.onWakeWordsSynced(pulled);
                }
                return "Synced wake words from your laptop: " + pulled;
            }
            return res;
        }
        if ("read_notifications".equals(name)) {
            return JarvisNotificationService.readRecentNotifications(
                    appContext,
                    args.optString("filter", ""),
                    args.optInt("limit", 5)
            );
        }
        if ("reply_notification".equals(name)) {
            return JarvisNotificationService.replyToNotification(
                    appContext,
                    args.optString("target", ""),
                    args.optString("message", "")
            );
        }
        if ("clear_notifications".equals(name)) {
            return JarvisNotificationService.clearCapturedNotifications();
        }
        if ("open_notification_access".equals(name)) {
            return JarvisNotificationService.openNotificationAccessSettings(appContext);
        }
        if ("set_alarm".equals(name)) {
            return JarvisRoutineAlarmStore.addOrUpdateAlarm(
                    appContext,
                    args.optString("time_str", ""),
                    args.optString("label", "Alarm"),
                    args.optString("repeat", "once")
            );
        }
        if ("cancel_alarm".equals(name)) {
            return JarvisRoutineAlarmStore.cancelAlarm(appContext, args.optString("target", "all"));
        }
        if ("save_routine".equals(name)) {
            return JarvisRoutineAlarmStore.saveRoutine(
                    appContext,
                    args.optString("name", ""),
                    args.optString("actions", ""),
                    args.optString("trigger_phrases", "")
            );
        }
        if ("run_routine".equals(name)) {
            JarvisRoutineAlarmStore.RoutineItem rt =
                    JarvisRoutineAlarmStore.findRoutine(appContext, args.optString("routine_name", ""));
            if (rt == null) {
                return "No saved routine matched '" + args.optString("routine_name", "") + "'.";
            }
            return JarvisRoutineAlarmStore.executeRoutineSteps(
                    appContext, rt, this, audioPermRequester, taskActionsListener, this::think
            );
        }
        if ("list_routines".equals(name)) {
            return JarvisRoutineAlarmStore.listRoutinesSummary(appContext);
        }
        if ("delete_routine".equals(name)) {
            return JarvisRoutineAlarmStore.deleteRoutine(appContext, args.optString("routine_name", ""));
        }
        if ("open_accessibility_settings".equals(name)) {
            return DeviceTools.openAccessibilitySettings(appContext);
        }
        if ("wait_seconds".equals(name)) {
            double secs = Math.max(0.2, Math.min(6.0, args.optDouble("seconds", 1.5)));
            try {
                Thread.sleep(Math.round(secs * 1000.0));
            } catch (InterruptedException ignored) {
            }
            return "Waited " + String.format(Locale.US, "%.1f", secs) + " seconds.";
        }
        if ("inspect_screen_ui".equals(name)
                || "tap_ui_element".equals(name)
                || "verify_screen_contains".equals(name)
                || "tap_screen_coordinates".equals(name)
                || "type_in_app".equals(name)
                || "scroll_app_screen".equals(name)
                || "android_nav_button".equals(name)) {
            JarvisAccessibilityService svc = JarvisAccessibilityService.getInstance();
            if (svc == null) {
                return "IN_APP_HELPER_DISABLED: J.A.R.V.I.S. In-App Helper Accessibility Service is not turned on yet. Call open_accessibility_settings and politely ask the user to toggle it on once.";
            }
            if ("inspect_screen_ui".equals(name)) {
                return svc.inspectScreenUi(args.optString("query", ""));
            }
            if ("tap_ui_element".equals(name)) {
                return svc.clickElementByText(args.optString("element_text", ""));
            }
            if ("verify_screen_contains".equals(name)) {
                return svc.verifyScreenContains(args.optString("expected_text", ""));
            }
            if ("tap_screen_coordinates".equals(name)) {
                return svc.tapCoordinates(args.optInt("x", 0), args.optInt("y", 0));
            }
            if ("type_in_app".equals(name)) {
                return svc.typeTextInField(
                        args.optString("text", ""),
                        args.optString("field_hint", ""),
                        args.optBoolean("submit", false)
                );
            }
            if ("scroll_app_screen".equals(name)) {
                return svc.scrollScreen(args.optString("direction", "down"));
            }
            return svc.pressNavAction(args.optString("action", "back"));
        }
        return "Unknown tool: " + name;
    }

    public void classifySongsBatch(List<DeviceTools.SongEntry> unknown) {
        if (unknown == null || unknown.isEmpty() || apiKey.isEmpty()) {
            return;
        }
        try {
            StringBuilder sb = new StringBuilder();
            sb.append("Classify the primary language of each song below as one of: ")
                    .append("kannada, hindi, english, punjabi, tamil, telugu, other. ")
                    .append("Return ONLY valid JSON mapping index string to language.\n\n");
            int limit = Math.min(unknown.size(), 120);
            for (int i = 0; i < limit; i++) {
                DeviceTools.SongEntry s = unknown.get(i);
                sb.append(i).append(": ").append(s.title);
                if (!s.artist.isEmpty()) sb.append(" - ").append(s.artist);
                if (!s.album.isEmpty()) sb.append(" (").append(s.album).append(")");
                sb.append('\n');
            }
            JSONObject payload = new JSONObject()
                    .put("contents", new JSONArray().put(new JSONObject()
                            .put("role", "user")
                            .put("parts", new JSONArray().put(new JSONObject().put("text", sb.toString())))))
                    .put("generationConfig", new JSONObject().put("temperature", 0.0));
            JSONObject res = callGeminiWithFailover(payload);
            JSONArray cands = res.optJSONArray("candidates");
            if (cands == null || cands.length() == 0) return;
            JSONObject content = cands.getJSONObject(0).optJSONObject("content");
            if (content == null) return;
            JSONArray parts = content.optJSONArray("parts");
            if (parts == null || parts.length() == 0) return;
            String raw = parts.getJSONObject(0).optString("text", "");
            int start = raw.indexOf('{');
            int end = raw.lastIndexOf('}');
            if (start < 0 || end <= start) return;
            JSONObject parsed = new JSONObject(raw.substring(start, end + 1));
            for (int i = 0; i < limit; i++) {
                String lang = parsed.optString(String.valueOf(i), "").trim().toLowerCase(java.util.Locale.US);
                if (!lang.isEmpty()) {
                    unknown.get(i).language = lang;
                }
            }
        } catch (Exception ignored) {
        }
    }

    private JSONObject callGeminiWithFailover(JSONObject payload) throws IOException, JSONException {
        IOException lastErr = null;
        for (int offset = 0; offset < MODEL_CANDIDATES.length; offset++) {
            int idx = (activeModelIdx + offset) % MODEL_CANDIDATES.length;
            String model = MODEL_CANDIDATES[idx];
            try {
                JSONObject res = postGenerateContent(model, payload);
                activeModelIdx = idx;
                return res;
            } catch (HttpStatusException httpEx) {
                lastErr = httpEx;
                int code = httpEx.statusCode;
                if (code == 404 || code == 429 || code == 503 || code == 504) {
                    continue;
                }
                throw httpEx;
            } catch (IOException ioEx) {
                lastErr = ioEx;
            }
        }
        throw lastErr != null ? lastErr : new IOException("All Gemini endpoints failed.");
    }

    public synchronized String thinkStream(String userInput, List<String> voiceAlternatives, StreamCallback callback) {
        return thinkStreamInternal(userInput, voiceAlternatives, null, callback);
    }

    public synchronized String thinkStreamAudio(byte[] wavBytes, String wakeHint, StreamCallback callback) {
        String hint = (wakeHint == null || wakeHint.trim().isEmpty())
                ? "(Voice command)"
                : ("(Voice command starting with '" + wakeHint.trim() + "')");
        return thinkStreamInternal(hint, Collections.emptyList(), wavBytes, callback);
    }

    private void stripInlineAudioFromHistory() {
        for (int idx = 0; idx < history.size(); idx++) {
            JSONObject msg = history.get(idx);
            JSONArray parts = msg.optJSONArray("parts");
            if (parts == null) continue;
            boolean hasInline = false;
            for (int p = 0; p < parts.length(); p++) {
                JSONObject part = parts.optJSONObject(p);
                if (part != null && part.has("inlineData")) {
                    hasInline = true;
                    break;
                }
            }
            if (!hasInline) continue;
            JSONArray cleaned = new JSONArray();
            for (int p = 0; p < parts.length(); p++) {
                JSONObject part = parts.optJSONObject(p);
                if (part != null && part.has("inlineData")) {
                    cleaned.put(new JSONObject());
                    try {
                        cleaned.getJSONObject(cleaned.length() - 1).put("text", "[Voice audio already heard]");
                    } catch (JSONException ignored) {
                    }
                } else if (part != null) {
                    cleaned.put(part);
                }
            }
            try {
                msg.put("parts", cleaned);
            } catch (JSONException ignored) {
            }
        }
    }

    private synchronized String thinkStreamInternal(
            String userInput,
            List<String> voiceAlternatives,
            byte[] wavBytes,
            StreamCallback callback
    ) {
        String cleaned = userInput == null ? "" : userInput.trim();
        boolean hasAudio = wavBytes != null && wavBytes.length > 44;
        if (cleaned.isEmpty() && !hasAudio) {
            String msg = "Hey, I didn't catch that properly, could you say it once more?";
            if (callback != null) callback.onComplete("neutral", msg, false);
            return msg;
        }
        if (apiKey.isEmpty()) {
            String msg = "Hey, my Gemini API key isn't set up yet! Tap the gear icon at the top to pop your key in.";
            if (callback != null) callback.onComplete("caring", msg, false);
            return msg;
        }

        String promptText = cleaned;
        if (voiceAlternatives != null && !voiceAlternatives.isEmpty()) {
            Set<String> extra = new LinkedHashSet<>();
            String cleanedLower = cleaned.toLowerCase(Locale.US);
            for (String alt : voiceAlternatives) {
                String norm = alt == null ? "" : alt.trim();
                if (!norm.isEmpty() && !norm.toLowerCase(Locale.US).equals(cleanedLower)) {
                    extra.add(norm);
                    if (extra.size() >= 4) break;
                }
            }
            if (!extra.isEmpty()) {
                StringBuilder altSb = new StringBuilder();
                int idx = 0;
                for (String a : extra) {
                    if (idx++ > 0) altSb.append(" | ");
                    altSb.append(a);
                }
                promptText = cleaned + "\n[Other voice recognition hypotheses: " + altSb + "]";
            }
        }

        try {
            JSONArray userParts = new JSONArray();
            if (hasAudio) {
                String b64 = Base64.encodeToString(wavBytes, Base64.NO_WRAP);
                userParts.put(new JSONObject().put(
                        "inlineData",
                        new JSONObject().put("mimeType", "audio/wav").put("data", b64)
                ));
                userParts.put(new JSONObject().put(
                        "text",
                        "Listen carefully to the user's voice audio above (including Indian words, names, and app names). "
                                + "Carry out their request using your tools. If the audio only contains background noise "
                                + "or unclear murmurs with NO clear request, politely ask them to repeat — NEVER guess "
                                + "random apps or invent timers/reminders.\n" + promptText
                ));
            } else {
                userParts.put(new JSONObject().put("text", promptText));
            }

            JSONObject userMsg = new JSONObject()
                    .put("role", "user")
                    .put("parts", userParts);
            history.add(userMsg);
            trimHistory();

            for (int hop = 0; hop < MAX_TOOL_HOPS; hop++) {
                JSONObject payload = buildRequestPayload();
                StreamHopResult hopRes = callGeminiStreamWithFailover(payload, callback);

                JSONObject modelContent = new JSONObject().put("role", "model").put("parts", hopRes.partsArray);
                if (hopRes.partsArray.length() > 0) {
                    history.add(modelContent);
                }

                if (hopRes.functionCalls.length() > 0) {
                    JSONArray fnResponses = new JSONArray();
                    for (int i = 0; i < hopRes.functionCalls.length(); i++) {
                        JSONObject fnCall = hopRes.functionCalls.getJSONObject(i);
                        String fnName = fnCall.optString("name", "");
                        JSONObject fnArgs = fnCall.optJSONObject("args");
                        if (fnArgs == null) fnArgs = new JSONObject();
                        String result = executeTool(fnName, fnArgs);
                        fnResponses.put(new JSONObject().put(
                                "functionResponse",
                                new JSONObject()
                                        .put("name", fnName)
                                        .put("response", new JSONObject().put("result", result))
                        ));
                    }
                    history.add(new JSONObject().put("role", "user").put("parts", fnResponses));
                    continue;
                }

                stripInlineAudioFromHistory();
                trimHistory();
                String finalRaw = hopRes.rawText.trim();
                if (finalRaw.isEmpty()) finalRaw = "Done! Anything else you want?";
                if (callback != null && !hopRes.streamedToCallback) {
                    String em = "";
                    String body = finalRaw;
                    Matcher m = STREAM_EMOTION_PATTERN.matcher(finalRaw);
                    if (m.find()) {
                        em = m.group(1).toLowerCase(Locale.US);
                        body = finalRaw.substring(m.end()).trim();
                    }
                    callback.onComplete(em, body, false);
                }
                return finalRaw;
            }
            stripInlineAudioFromHistory();
            if (callback != null) callback.onComplete("happy", "Done!", false);
            return "Done!";
        } catch (Exception exc) {
            stripInlineAudioFromHistory();
            String err = "Oops, hit a network snag talking to Gemini: " + exc.getMessage();
            if (callback != null) callback.onComplete("sad", err, false);
            return err;
        }
    }

    private StreamHopResult callGeminiStreamWithFailover(JSONObject payload, StreamCallback callback) throws IOException, JSONException {
        IOException lastErr = null;
        for (int offset = 0; offset < MODEL_CANDIDATES.length; offset++) {
            int idx = (activeModelIdx + offset) % MODEL_CANDIDATES.length;
            String model = MODEL_CANDIDATES[idx];
            try {
                StreamHopResult res = postStreamGenerateContent(model, payload, callback);
                activeModelIdx = idx;
                return res;
            } catch (StreamAlreadyStartedException startedEx) {
                throw startedEx.cause;
            } catch (HttpStatusException httpEx) {
                lastErr = httpEx;
                int code = httpEx.statusCode;
                if (code == 404 || code == 429 || code == 503 || code == 504) {
                    continue;
                }
                throw httpEx;
            } catch (IOException ioEx) {
                lastErr = ioEx;
            }
        }
        // Fallback to standard single-shot REST if streaming endpoint was unavailable cleanly.
        JSONObject nonStream = callGeminiWithFailover(payload);
        StreamHopResult fallback = new StreamHopResult();
        JSONArray cands = nonStream.optJSONArray("candidates");
        if (cands != null && cands.length() > 0) {
            JSONObject content = cands.getJSONObject(0).optJSONObject("content");
            if (content != null && content.optJSONArray("parts") != null) {
                JSONArray parts = content.optJSONArray("parts");
                StringBuilder txt = new StringBuilder();
                for (int i = 0; i < parts.length(); i++) {
                    JSONObject p = parts.getJSONObject(i);
                    fallback.partsArray.put(p);
                    if (p.has("functionCall")) fallback.functionCalls.put(p.getJSONObject("functionCall"));
                    else if (p.has("text")) txt.append(p.optString("text", ""));
                }
                fallback.rawText = txt.toString();
                return fallback;
            }
        }
        if (lastErr != null) throw lastErr;
        return fallback;
    }

    private StreamHopResult postStreamGenerateContent(String model, JSONObject payload, StreamCallback callback) throws IOException, JSONException {
        String endpoint = "https://generativelanguage.googleapis.com/v1beta/models/"
                + model + ":streamGenerateContent?alt=sse&key=" + apiKey;
        HttpURLConnection conn = (HttpURLConnection) new URL(endpoint).openConnection();
        conn.setRequestMethod("POST");
        conn.setConnectTimeout(9000);
        conn.setReadTimeout(20000);
        conn.setDoOutput(true);
        conn.setRequestProperty("Content-Type", "application/json; charset=UTF-8");
        conn.setRequestProperty("Accept", "text/event-stream");

        byte[] bodyBytes = payload.toString().getBytes(StandardCharsets.UTF_8);
        try (OutputStream os = conn.getOutputStream()) {
            os.write(bodyBytes);
        }

        int status = conn.getResponseCode();
        if (status >= 400) {
            String errText = readAll(conn.getErrorStream());
            conn.disconnect();
            throw new HttpStatusException(status, "HTTP " + status + ": " + extractApiErrorMessage(errText));
        }

        StreamHopResult result = new StreamHopResult();
        StringBuilder rawAcc = new StringBuilder();
        StringBuilder pendingBuf = new StringBuilder();
        boolean emotionResolved = false;
        String emotion = "";
        int tagEnd = 0;
        boolean emittedSentence = false;

        try (BufferedReader reader = new BufferedReader(new InputStreamReader(conn.getInputStream(), StandardCharsets.UTF_8))) {
            String line;
            while ((line = reader.readLine()) != null) {
                String trimmed = line.trim();
                if (!trimmed.startsWith("data:")) continue;
                String jsonStr = trimmed.substring(5).trim();
                if (jsonStr.isEmpty() || "[DONE]".equals(jsonStr)) continue;

                JSONObject chunk = new JSONObject(jsonStr);
                JSONArray cands = chunk.optJSONArray("candidates");
                if (cands == null || cands.length() == 0) continue;
                JSONObject content = cands.getJSONObject(0).optJSONObject("content");
                if (content == null) continue;
                JSONArray parts = content.optJSONArray("parts");
                if (parts == null) continue;

                for (int i = 0; i < parts.length(); i++) {
                    JSONObject part = parts.getJSONObject(i);
                    if (part.has("functionCall")) {
                        result.functionCalls.put(part.getJSONObject("functionCall"));
                        result.partsArray.put(part);
                    } else if (part.has("text")) {
                        String delta = part.optString("text", "");
                        if (delta.isEmpty()) continue;
                        rawAcc.append(delta);

                        if (callback != null && result.functionCalls.length() == 0) {
                            String all = rawAcc.toString();
                            if (!emotionResolved) {
                                int leadWs = 0;
                                while (leadWs < all.length() && Character.isWhitespace(all.charAt(leadWs))) leadWs++;
                                String sub = all.substring(leadWs);
                                if (sub.startsWith("[")) {
                                    Matcher m = STREAM_EMOTION_PATTERN.matcher(sub);
                                    if (m.find()) {
                                        emotion = m.group(1).toLowerCase(Locale.US);
                                        emotionResolved = true;
                                        tagEnd = leadWs + m.end();
                                        pendingBuf.append(all.substring(tagEnd));
                                    } else if (!sub.contains("]") && sub.length() < 32) {
                                        continue;
                                    } else {
                                        emotionResolved = true;
                                        pendingBuf.append(all);
                                    }
                                } else if (sub.length() >= 2) {
                                    emotionResolved = true;
                                    pendingBuf.append(all);
                                }
                            } else {
                                pendingBuf.append(delta);
                            }

                            if (emotionResolved) {
                                String bufNow = pendingBuf.toString();
                                Matcher sbM = SENTENCE_BREAK_PATTERN.matcher(bufNow);
                                int cutIdx = 0;
                                while (sbM.find(cutIdx)) {
                                    int endIdx = sbM.end();
                                    String sent = bufNow.substring(cutIdx, endIdx).trim();
                                    if (sent.length() >= 14) {
                                        String bodySoFar = rawAcc.substring(tagEnd).trim();
                                        callback.onSentence(emotion, sent, bodySoFar, !emittedSentence);
                                        emittedSentence = true;
                                        cutIdx = endIdx;
                                    } else {
                                        break;
                                    }
                                }
                                if (cutIdx > 0) {
                                    pendingBuf.delete(0, cutIdx);
                                }
                            }
                        }
                    }
                }
            }
        } catch (IOException ioEx) {
            if (emittedSentence) {
                throw new StreamAlreadyStartedException(ioEx);
            }
            throw ioEx;
        } finally {
            conn.disconnect();
        }

        result.rawText = rawAcc.toString();
        if (!result.rawText.isEmpty() && result.functionCalls.length() == 0) {
            result.partsArray.put(new JSONObject().put("text", result.rawText));
        }

        if (callback != null && result.functionCalls.length() == 0 && !result.rawText.trim().isEmpty()) {
            String fullBody = (emotionResolved && tagEnd <= result.rawText.length())
                    ? result.rawText.substring(tagEnd).trim()
                    : result.rawText.trim();
            if (!emotionResolved) {
                Matcher m = STREAM_EMOTION_PATTERN.matcher(result.rawText);
                if (m.find()) {
                    emotion = m.group(1).toLowerCase(Locale.US);
                    fullBody = result.rawText.substring(m.end()).trim();
                    pendingBuf.setLength(0);
                    pendingBuf.append(fullBody);
                } else {
                    pendingBuf.setLength(0);
                    pendingBuf.append(fullBody);
                }
            }
            String tail = pendingBuf.toString().trim();
            if (!tail.isEmpty()) {
                callback.onSentence(emotion, tail, fullBody, !emittedSentence);
                emittedSentence = true;
            }
            callback.onComplete(emotion, fullBody, emittedSentence);
            result.streamedToCallback = true;
        }
        return result;
    }

    private static final class StreamHopResult {
        final JSONArray partsArray = new JSONArray();
        final JSONArray functionCalls = new JSONArray();
        String rawText = "";
        boolean streamedToCallback = false;
    }

    private static final class StreamAlreadyStartedException extends RuntimeException {
        final IOException cause;

        StreamAlreadyStartedException(IOException cause) {
            super(cause);
            this.cause = cause;
        }
    }

    private JSONObject postGenerateContent(String model, JSONObject payload) throws IOException, JSONException {
        String endpoint = "https://generativelanguage.googleapis.com/v1beta/models/"
                + model + ":generateContent?key=" + apiKey;
        HttpURLConnection conn = (HttpURLConnection) new URL(endpoint).openConnection();
        conn.setRequestMethod("POST");
        conn.setConnectTimeout(10000);
        conn.setReadTimeout(18000);
        conn.setDoOutput(true);
        conn.setRequestProperty("Content-Type", "application/json; charset=UTF-8");

        byte[] bodyBytes = payload.toString().getBytes(StandardCharsets.UTF_8);
        try (OutputStream os = conn.getOutputStream()) {
            os.write(bodyBytes);
        }

        int status = conn.getResponseCode();
        InputStream is = status >= 400 ? conn.getErrorStream() : conn.getInputStream();
        String responseText = readAll(is);
        conn.disconnect();

        if (status >= 400) {
            throw new HttpStatusException(status, "HTTP " + status + ": " + extractApiErrorMessage(responseText));
        }
        return new JSONObject(responseText);
    }

    private static String extractApiErrorMessage(String raw) {
        try {
            JSONObject obj = new JSONObject(raw);
            JSONObject err = obj.optJSONObject("error");
            if (err != null) {
                return err.optString("message", raw);
            }
        } catch (JSONException ignored) {
        }
        return raw;
    }

    private static String readAll(InputStream is) throws IOException {
        if (is == null) {
            return "";
        }
        StringBuilder sb = new StringBuilder();
        try (BufferedReader reader = new BufferedReader(new InputStreamReader(is, StandardCharsets.UTF_8))) {
            String line;
            while ((line = reader.readLine()) != null) {
                sb.append(line);
            }
        }
        return sb.toString();
    }

    private static final class HttpStatusException extends IOException {
        final int statusCode;

        HttpStatusException(int statusCode, String message) {
            super(message);
            this.statusCode = statusCode;
        }
    }
}
