package com.jarvis.mobile;

import android.content.Intent;
import android.os.Build;
import android.speech.RecognizerIntent;
import android.speech.tts.TextToSpeech;
import android.speech.tts.Voice;

import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Shared speech-parsing, wake-word matching, and TTS voice configuration helpers
 * reused by both MainActivity and JarvisBackgroundService.
 */
final class JarvisSpeechSupport {

    static final String[] JARVIS_STT_ALIASES = {
            "jarvis", "jervis", "jarvish", "jarves", "javis",
            "jarwis", "jarviz", "jarvies", "charvis", "garvis",
            "jaavis", "jar was", "jar is"
    };

    static final Pattern DEFAULT_WAKE_PATTERN = Pattern.compile(
            "\\b(jarvis|jervis|jarvish|jarves|javis|jarwis|jarviz|jarvies|charvis|garvis|jaavis|jar was|jar is)\\b",
            Pattern.CASE_INSENSITIVE);

    private static final Pattern TOKEN_SPAN_PATTERN = Pattern.compile("[a-zA-Z0-9']+");

    private static final Pattern EMOTION_TAG_PATTERN = Pattern.compile(
            "^\\s*\\[\\s*(?:(?:mood|emotion|c)\\s*[:\\s]\\s*)?(happy|sad|caring|excited|neutral)\\s*\\]\\s*",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern STRAY_LEAD_BRACKET_PATTERN = Pattern.compile(
            "^\\s*\\[([a-zA-Z\\s:_-]{1,26})\\]\\s*");
    private static final Pattern EMOJI_PATTERN = Pattern.compile(
            "(?:[\\uD800-\\uDBFF][\\uDC00-\\uDFFF]|[\\u2600-\\u27BF\\u2300-\\u23FF\\u2B00-\\u2BFF\\uFE00-\\uFE0F\\u200D\\u20E3\\u2190-\\u21FF])+");
    private static final Pattern TEXT_EMOTICON_PATTERN = Pattern.compile(
            "(?<!\\w)(?:[:;=8][\\-^]?[)D(\\]pP/*]|<3)(?!\\w)");

    static final class ParsedSpeech {
        final String emotion;
        final String cleanText;

        ParsedSpeech(String emotion, String cleanText) {
            this.emotion = emotion;
            this.cleanText = cleanText;
        }
    }

    private JarvisSpeechSupport() {}

    static ParsedSpeech parseEmotionAndStripEmojis(String raw) {
        String text = raw == null ? "" : raw.trim();
        String emotion = "";
        Matcher m = EMOTION_TAG_PATTERN.matcher(text);
        if (m.find()) {
            emotion = m.group(1).toLowerCase(Locale.US);
            text = text.substring(m.end()).trim();
        } else {
            Matcher stray = STRAY_LEAD_BRACKET_PATTERN.matcher(text);
            if (stray.find()) {
                String inside = stray.group(1).toLowerCase(Locale.US);
                for (String known : new String[]{"happy", "sad", "caring", "excited", "neutral"}) {
                    if (inside.contains(known)) {
                        emotion = known;
                        break;
                    }
                }
                text = text.substring(stray.end()).trim();
            }
        }
        String cleaned = EMOJI_PATTERN.matcher(text).replaceAll(" ");
        cleaned = TEXT_EMOTICON_PATTERN.matcher(cleaned).replaceAll(" ");
        cleaned = cleaned.replace("```", " ").replace("`", "");
        cleaned = cleaned.replaceAll("[*_~#]+", "");
        cleaned = cleaned.replace("...", ", ").replace("\u2026", ", ");
        cleaned = cleaned.replaceAll("\\s*[\\u2014\\u2013]\\s*|\\s+--\\s+", ", ");
        cleaned = cleaned.replaceAll("\\s*\\n+\\s*", ". ");
        cleaned = cleaned.replaceAll("[ \\t]+", " ");
        cleaned = cleaned.replaceAll("\\s+([,.!?])", "$1").trim();
        return new ParsedSpeech(emotion, cleaned);
    }

    /**
     * Reject speaker-echo hallucinations when heard text strongly matches Jarvis's recent TTS output.
     */
    static boolean isSelfEcho(String candidateText, String lastSpokenReply, long elapsedSinceSpeakMs) {
        if (elapsedSinceSpeakMs < 0 || elapsedSinceSpeakMs > 5500L) {
            return false;
        }
        if (candidateText == null || lastSpokenReply == null) {
            return false;
        }
        List<String> candTokens = tokenizeWords(candidateText);
        if (candTokens.size() < 2) {
            return false;
        }
        for (String t : candTokens) {
            if ("stop".equals(t) || "cancel".equals(t) || "quiet".equals(t) || "pause".equals(t)) {
                return false;
            }
        }
        List<String> spokenTokens = tokenizeWords(lastSpokenReply);
        if (spokenTokens.isEmpty()) {
            return false;
        }
        String candStr = String.join(" ", candTokens);
        String spokenStr = String.join(" ", spokenTokens);
        if (candTokens.size() >= 3 && spokenStr.contains(candStr)) {
            return true;
        }
        Set<String> spokenSet = new LinkedHashSet<>(spokenTokens);
        int hits = 0;
        for (String tok : candTokens) {
            if (spokenSet.contains(tok)) hits++;
        }
        double overlap = hits / (double) candTokens.size();
        double seq = stringSimilarity(candStr, spokenStr);
        return overlap >= 0.65 || seq >= 0.68;
    }

    private static List<String> tokenizeWords(String input) {
        List<String> out = new ArrayList<>();
        if (input == null) return out;
        Matcher m = TOKEN_SPAN_PATTERN.matcher(input.toLowerCase(Locale.US));
        while (m.find()) {
            out.add(m.group());
        }
        return out;
    }

    static List<String> deduplicateMatches(List<String> rawMatches) {
        if (rawMatches == null || rawMatches.isEmpty()) {
            return Collections.emptyList();
        }
        List<String> clean = new ArrayList<>();
        Set<String> seen = new LinkedHashSet<>();
        for (String s : rawMatches) {
            String trimmed = s == null ? "" : s.trim();
            if (!trimmed.isEmpty() && seen.add(trimmed.toLowerCase(Locale.US))) {
                clean.add(trimmed);
            }
        }
        return clean;
    }

    static List<String> parseWakeKeywords(String raw) {
        List<String> out = new ArrayList<>();
        Set<String> seen = new LinkedHashSet<>();
        if (raw != null && !raw.trim().isEmpty()) {
            String[] parts = raw.split("[,;\\n]+");
            for (String p : parts) {
                String clean = p.replaceAll("[\"'`]+", " ").replaceAll("\\s+", " ").trim().toLowerCase(Locale.US);
                if (!clean.isEmpty() && seen.add(clean)) {
                    out.add(clean);
                }
            }
        }
        if (out.isEmpty()) {
            out.add("jarvis");
        }
        return out;
    }

    static Pattern compileWakePattern(List<String> parsed) {
        List<String> alts = new ArrayList<>();
        Set<String> seen = new LinkedHashSet<>();
        for (String w : parsed) {
            if ("jarvis".equals(w)) {
                for (String alias : JARVIS_STT_ALIASES) {
                    if (seen.add(alias)) {
                        alts.add(Pattern.quote(alias).replace(" ", "\\E\\s+\\Q"));
                    }
                }
            } else if (seen.add(w)) {
                alts.add(Pattern.quote(w).replace(" ", "\\E\\s+\\Q"));
            }
        }
        Collections.sort(alts, (a, b) -> Integer.compare(b.length(), a.length()));
        if (alts.isEmpty()) {
            return DEFAULT_WAKE_PATTERN;
        }
        StringBuilder regex = new StringBuilder("\\b(?:");
        for (int i = 0; i < alts.size(); i++) {
            if (i > 0) regex.append("|");
            regex.append(alts.get(i));
        }
        regex.append(")\\b");
        return Pattern.compile(regex.toString(), Pattern.CASE_INSENSITIVE);
    }

    private static String phoneticSkeleton(String input) {
        String clean = input == null ? "" : input.toLowerCase(Locale.US).replaceAll("[^a-z0-9]", "");
        if (clean.isEmpty()) return "";
        clean = clean.replace("ph", "f").replace("w", "v").replace("ee", "i").replace("oo", "u");
        StringBuilder sb = new StringBuilder();
        char prev = 0;
        for (int i = 0; i < clean.length(); i++) {
            char c = clean.charAt(i);
            if (sb.length() == 0 || c != prev) {
                sb.append(c);
                prev = c;
            }
        }
        return sb.toString();
    }

    private static double stringSimilarity(String a, String b) {
        if (a.equals(b)) return 1.0;
        int maxLen = Math.max(a.length(), b.length());
        if (maxLen == 0) return 1.0;
        int[][] dp = new int[a.length() + 1][b.length() + 1];
        for (int i = 0; i <= a.length(); i++) dp[i][0] = i;
        for (int j = 0; j <= b.length(); j++) dp[0][j] = j;
        for (int i = 1; i <= a.length(); i++) {
            for (int j = 1; j <= b.length(); j++) {
                int cost = a.charAt(i - 1) == b.charAt(j - 1) ? 0 : 1;
                dp[i][j] = Math.min(dp[i - 1][j] + 1,
                        Math.min(dp[i][j - 1] + 1, dp[i - 1][j - 1] + cost));
            }
        }
        return 1.0 - (dp[a.length()][b.length()] / (double) maxLen);
    }

    static String extractWakeMatch(String candidate, Pattern dynamicPattern, List<String> activeWakeWords) {
        if (candidate == null || candidate.trim().isEmpty()) {
            return null;
        }
        Pattern pat = dynamicPattern != null ? dynamicPattern : DEFAULT_WAKE_PATTERN;
        Matcher m = pat.matcher(candidate);
        if (m.find()) {
            return candidate.substring(m.end()).replaceAll("^[ ,.:;!?-]+", "").trim();
        }
        if (activeWakeWords == null || activeWakeWords.isEmpty()) {
            return null;
        }

        List<String> customWords = new ArrayList<>();
        for (String w : activeWakeWords) {
            String clean = w.replaceAll("[^a-z0-9]", "");
            if (clean.length() >= 4 && !"jarvis".equals(clean)) {
                customWords.add(clean);
            }
        }
        if (customWords.isEmpty()) {
            return null;
        }

        Matcher tokM = TOKEN_SPAN_PATTERN.matcher(candidate);
        List<String> toks = new ArrayList<>();
        List<Integer> ends = new ArrayList<>();
        while (tokM.find()) {
            toks.add(tokM.group().toLowerCase(Locale.US).replaceAll("[^a-z0-9]", ""));
            ends.add(tokM.end());
        }

        for (String kw : customWords) {
            String kwPhon = phoneticSkeleton(kw);
            if (kwPhon.isEmpty()) continue;
            for (int i = 0; i < toks.size(); i++) {
                String single = toks.get(i);
                if (single.length() >= 3) {
                    String singlePhon = phoneticSkeleton(single);
                    double score = Math.max(stringSimilarity(single, kw), stringSimilarity(singlePhon, kwPhon));
                    boolean sameHead = !singlePhon.isEmpty() && singlePhon.charAt(0) == kwPhon.charAt(0);
                    if ((sameHead && score >= 0.78) || score >= 0.86) {
                        return candidate.substring(ends.get(i)).replaceAll("^[ ,.:;!?-]+", "").trim();
                    }
                }
                if (i + 1 < toks.size()) {
                    String pair = single + toks.get(i + 1);
                    if (pair.length() >= 4) {
                        String pairPhon = phoneticSkeleton(pair);
                        double score = Math.max(stringSimilarity(pair, kw), stringSimilarity(pairPhon, kwPhon));
                        boolean sameHead = !pairPhon.isEmpty() && pairPhon.charAt(0) == kwPhon.charAt(0);
                        if ((sameHead && score >= 0.78) || score >= 0.86) {
                            return candidate.substring(ends.get(i + 1)).replaceAll("^[ ,.:;!?-]+", "").trim();
                        }
                    }
                }
            }
        }
        return null;
    }

    static String preferredRecognitionLanguageTag() {
        Locale def = Locale.getDefault();
        if (def != null && !"en".equalsIgnoreCase(def.getLanguage())) {
            if (Build.VERSION.SDK_INT >= 21) {
                return def.toLanguageTag();
            }
            return def.getLanguage();
        }
        return "en-IN";
    }

    static Intent buildSpeechIntent(String callingPackage, boolean activeMode) {
        Intent intent = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH);
        intent.putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM);
        intent.putExtra(RecognizerIntent.EXTRA_LANGUAGE, preferredRecognitionLanguageTag());
        intent.putExtra(RecognizerIntent.EXTRA_CALLING_PACKAGE, callingPackage);
        intent.putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true);
        intent.putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 5);
        intent.putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, false);
        intent.putExtra(
                RecognizerIntent.EXTRA_SPEECH_INPUT_COMPLETE_SILENCE_LENGTH_MILLIS,
                activeMode ? 480L : 420L
        );
        intent.putExtra(
                RecognizerIntent.EXTRA_SPEECH_INPUT_POSSIBLY_COMPLETE_SILENCE_LENGTH_MILLIS,
                activeMode ? 380L : 340L
        );
        intent.putExtra(
                RecognizerIntent.EXTRA_SPEECH_INPUT_MINIMUM_LENGTH_MILLIS,
                activeMode ? 300L : 260L
        );
        return intent;
    }

    static Locale preferredVoiceLocaleForProfile(String profileId) {
        if ("gentle_british".equals(profileId) || "classic_jarvis".equals(profileId)) {
            return Locale.UK;
        }
        return new Locale("en", "IN");
    }

    static float[] applyTtsVoiceProfile(TextToSpeech tts, String voiceProfile, Locale baseLocale) {
        if (tts == null) {
            return new float[]{1.15f, 1.12f};
        }
        Locale targetLocale = preferredVoiceLocaleForProfile(voiceProfile);
        if (tts.setLanguage(targetLocale) < TextToSpeech.LANG_AVAILABLE && baseLocale != null) {
            tts.setLanguage(baseLocale);
        }

        boolean wantMale = "boy".equals(voiceProfile) || "classic_jarvis".equals(voiceProfile);
        boolean wantGirl = !wantMale;
        String targetCountry = ("gentle_british".equals(voiceProfile) || "classic_jarvis".equals(voiceProfile))
                ? "GB" : "IN";
        boolean matchedGender = false;
        try {
            if (Build.VERSION.SDK_INT >= 21) {
                Set<Voice> voices = tts.getVoices();
                if (voices != null && !voices.isEmpty()) {
                    Voice bestVoice = null;
                    int bestScore = Integer.MIN_VALUE;
                    boolean bestMatchedGender = false;
                    for (Voice v : voices) {
                        Locale vLoc = v.getLocale();
                        if (vLoc == null || !"en".equalsIgnoreCase(vLoc.getLanguage())) {
                            continue;
                        }
                        Set<String> features = v.getFeatures();
                        if (features != null && features.contains(TextToSpeech.Engine.KEY_FEATURE_NOT_INSTALLED)) {
                            continue;
                        }
                        String name = v.getName().toLowerCase(Locale.US);
                        int score = 0;
                        if (targetCountry.equalsIgnoreCase(vLoc.getCountry())) {
                            score += 110;
                        } else if ("IN".equalsIgnoreCase(vLoc.getCountry())) {
                            score += 65;
                        } else if (baseLocale != null && baseLocale.equals(vLoc)) {
                            score += 40;
                        }
                        if (!v.isNetworkConnectionRequired()) {
                            score += 25;
                        }
                        boolean looksFemale = name.contains("female")
                                || name.contains("woman")
                                || name.contains("girl")
                                || name.contains("-ena-")
                                || name.contains("-ene-")
                                || name.contains("-enc-")
                                || name.endsWith("-ena")
                                || name.endsWith("-ene")
                                || name.endsWith("-enc")
                                || name.contains("gba")
                                || name.contains("gbc")
                                || name.contains("iob");
                        boolean looksMale = (!looksFemale && name.contains("male"))
                                || name.contains("boy")
                                || name.contains("-enb-")
                                || name.contains("-end-")
                                || name.endsWith("-enb")
                                || name.endsWith("-end")
                                || name.contains("gbb")
                                || name.contains("gbd")
                                || name.contains("rjs")
                                || name.contains("iod");

                        boolean hasGender = wantGirl ? looksFemale : looksMale;
                        if (wantGirl) {
                            if (looksFemale) score += 60;
                            if (looksMale) score -= 60;
                        } else {
                            if (looksMale) score += 60;
                            if (looksFemale) score -= 60;
                        }

                        if (score > bestScore) {
                            bestScore = score;
                            bestVoice = v;
                            bestMatchedGender = hasGender;
                        }
                    }
                    if (bestVoice != null) {
                        tts.setVoice(bestVoice);
                        matchedGender = bestMatchedGender;
                    }
                }
            }
        } catch (Exception ignored) {
        }

        float baseTtsPitch;
        float baseTtsRate;
        if ("soft_girl".equals(voiceProfile)) {
            baseTtsPitch = matchedGender ? 1.07f : 1.24f;
            baseTtsRate = 1.03f;
        } else if ("anime_girl".equals(voiceProfile)) {
            baseTtsPitch = matchedGender ? 1.32f : 1.46f;
            baseTtsRate = 1.16f;
        } else if ("gentle_british".equals(voiceProfile)) {
            baseTtsPitch = matchedGender ? 1.12f : 1.30f;
            baseTtsRate = 1.08f;
        } else if ("classic_jarvis".equals(voiceProfile)) {
            baseTtsPitch = matchedGender ? 0.94f : 0.82f;
            baseTtsRate = 1.06f;
        } else if ("boy".equals(voiceProfile)) {
            baseTtsPitch = matchedGender ? 0.98f : 0.85f;
            baseTtsRate = 1.10f;
        } else {
            baseTtsPitch = matchedGender ? 1.15f : 1.35f;
            baseTtsRate = 1.12f;
        }
        tts.setPitch(baseTtsPitch);
        tts.setSpeechRate(baseTtsRate);
        return new float[]{baseTtsPitch, baseTtsRate};
    }
}
