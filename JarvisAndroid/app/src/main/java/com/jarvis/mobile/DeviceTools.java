package com.jarvis.mobile;

import android.Manifest;
import android.app.Activity;
import android.app.ActivityManager;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.ContentResolver;
import android.content.ContentUris;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.database.Cursor;
import android.hardware.camera2.CameraManager;
import android.media.AudioAttributes;
import android.media.AudioManager;
import android.media.MediaPlayer;
import android.media.RingtoneManager;
import android.net.Uri;
import android.net.nsd.NsdManager;
import android.net.nsd.NsdServiceInfo;
import android.net.wifi.WifiManager;
import android.os.BatteryManager;
import android.os.Build;
import android.os.Environment;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.provider.ContactsContract;
import android.provider.MediaStore;
import android.provider.OpenableColumns;
import android.provider.Settings;
import android.util.Base64;
import android.view.KeyEvent;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.lang.ref.WeakReference;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.HttpURLConnection;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.InterfaceAddress;
import java.net.NetworkInterface;
import java.net.SocketTimeoutException;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.security.cert.CertificateException;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.security.cert.X509Certificate;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.Enumeration;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Random;
import java.util.Set;
import java.util.UUID;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLContext;
import javax.net.ssl.TrustManager;
import javax.net.ssl.X509TrustManager;

/**
 * Android device automation, diagnostics, and offline-first local music tools.
 */
public final class DeviceTools {

    private static final long MIN_SONG_BYTES = 150_000L;
    private static final Object MEMORY_LOCK = new Object();
    private static final String MEMORY_PREFS = "jarvis_memory";
    private static final String KEY_MEMORY_JSON = "memory_store_json";
    private static final int MAX_MEMORY_FACTS = 45;
    private static boolean torchOn = false;
    private static final String[] SUPPORTED_LANGS = {
            "kannada", "hindi", "english", "punjabi", "tamil", "telugu"
    };
    private static final List<String> RECENT_SONG_KEYS = new ArrayList<>();
    private static final Random RNG = new Random();
    private static MediaPlayer fallbackPlayer;
    private static SongEntry pendingPlaybackSong;
    private static Context pendingPlaybackContext;
    private static WeakReference<Activity> activeActivityRef = new WeakReference<>(null);

    public static void setCurrentActivity(Activity activity) {
        activeActivityRef = new WeakReference<>(activity);
    }

    private DeviceTools() {}

    public interface AudioPermissionRequester {
        void requestAudioPermission();
    }

    public static final class SongEntry {
        public final long id;
        public final String filePath;
        public final String title;
        public final String artist;
        public final String album;
        public final String filename;
        public final String cleanStem;
        public String language;

        public SongEntry(
                long id,
                String filePath,
                String title,
                String artist,
                String album,
                String filename,
                String cleanStem,
                String language
        ) {
            this.id = id;
            this.filePath = filePath;
            this.title = title;
            this.artist = artist;
            this.album = album;
            this.filename = filename;
            this.cleanStem = cleanStem;
            this.language = language;
        }

        public String recentKey() {
            return id > 0 ? String.valueOf(id) : filePath;
        }
    }

    public static final class TelemetrySnapshot {
        public final double ramUsedGb;
        public final double ramTotalGb;
        public final int ramPercent;
        public final int batteryPercent;
        public final boolean batteryCharging;

        public TelemetrySnapshot(
                double ramUsedGb,
                double ramTotalGb,
                int ramPercent,
                int batteryPercent,
                boolean batteryCharging
        ) {
            this.ramUsedGb = ramUsedGb;
            this.ramTotalGb = ramTotalGb;
            this.ramPercent = ramPercent;
            this.batteryPercent = batteryPercent;
            this.batteryCharging = batteryCharging;
        }
    }

    public static TelemetrySnapshot getTelemetrySnapshot(Context context) {
        ActivityManager am = (ActivityManager) context.getSystemService(Context.ACTIVITY_SERVICE);
        ActivityManager.MemoryInfo memInfo = new ActivityManager.MemoryInfo();
        double usedGb = 0.0;
        double totalGb = 0.0;
        int ramPct = 0;

        if (am != null) {
            am.getMemoryInfo(memInfo);
            totalGb = memInfo.totalMem / (1024.0 * 1024.0 * 1024.0);
            long usedBytes = Math.max(0L, memInfo.totalMem - memInfo.availMem);
            usedGb = usedBytes / (1024.0 * 1024.0 * 1024.0);
            if (memInfo.totalMem > 0) {
                ramPct = (int) Math.round((usedBytes * 100.0) / memInfo.totalMem);
            }
        }

        BatteryManager bm = (BatteryManager) context.getSystemService(Context.BATTERY_SERVICE);
        int batteryPct = -1;
        boolean charging = false;
        if (bm != null) {
            batteryPct = bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY);
            if (Build.VERSION.SDK_INT >= 23) {
                charging = bm.isCharging();
            } else {
                Intent batIntent = context.registerReceiver(null, new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
                if (batIntent != null) {
                    int status = batIntent.getIntExtra(BatteryManager.EXTRA_STATUS, -1);
                    charging = (status == BatteryManager.BATTERY_STATUS_CHARGING
                            || status == BatteryManager.BATTERY_STATUS_FULL);
                }
            }
        }

        return new TelemetrySnapshot(usedGb, totalGb, ramPct, batteryPct, charging);
    }

    public static String getDeviceDiagnostics(Context context) {
        TelemetrySnapshot snap = getTelemetrySnapshot(context);
        String batteryText = snap.batteryPercent >= 0
                ? String.format(Locale.US, "%d%% (%s)", snap.batteryPercent,
                snap.batteryCharging ? "charging" : "on battery")
                : "unavailable";

        return String.format(
                Locale.US,
                "Device: %s %s (Android %s). RAM usage: %.2f GB of %.2f GB (%d%%). Battery: %s.",
                Build.MANUFACTURER,
                Build.MODEL,
                Build.VERSION.RELEASE,
                snap.ramUsedGb,
                snap.ramTotalGb,
                snap.ramPercent,
                batteryText
        );
    }

    public static String getCurrentDateTime() {
        SimpleDateFormat fmt = new SimpleDateFormat("EEEE, MMMM d, yyyy 'at' h:mm:ss a", Locale.US);
        return fmt.format(new Date());
    }

    public static String searchWeb(Context context, String query) {
        String cleaned = query == null ? "" : query.trim();
        if (cleaned.isEmpty()) {
            return "No search query was provided.";
        }
        try {
            Uri uri = Uri.parse("https://www.google.com/search?q=" + Uri.encode(cleaned));
            Intent intent = new Intent(Intent.ACTION_VIEW, uri);
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            context.startActivity(intent);
            return "Opened Google search for '" + cleaned + "'.";
        } catch (Exception exc) {
            return "Unable to open browser for search: " + exc.getMessage();
        }
    }

    public static boolean hasAudioStoragePermission(Context context) {
        if (Build.VERSION.SDK_INT < 23) {
            return true;
        }
        if (Build.VERSION.SDK_INT >= 33) {
            return context.checkSelfPermission(Manifest.permission.READ_MEDIA_AUDIO)
                    == PackageManager.PERMISSION_GRANTED;
        }
        return context.checkSelfPermission(Manifest.permission.READ_EXTERNAL_STORAGE)
                == PackageManager.PERMISSION_GRANTED;
    }

    public static String playMusic(
            Context context,
            JarvisBrain brain,
            String query,
            String language,
            AudioPermissionRequester permRequester
    ) {
        if (!hasAudioStoragePermission(context)) {
            if (permRequester != null) {
                permRequester.requestAudioPermission();
            }
            return "Please grant audio storage permission on your phone so I can find and play your offline songs!";
        }

        String[] parsed = extractLanguageAndSongQuery(query, language);
        String langFilter = parsed[0];
        String songQuery = parsed[1];

        List<SongEntry> songs = scanLocalSongs(context, brain);

        // 1. Specific song requested
        if (!songQuery.isEmpty()) {
            List<SongEntry> pool = filterByLanguage(songs, langFilter);
            SongEntry match = matchSpecificSong(songQuery, pool);
            if (match != null) {
                return launchLocalSong(context, match, "Playing offline song");
            }
            String term = (songQuery + " " + langFilter).trim();
            openYouTubeSearch(context, term);
            return "'" + songQuery + "' was not found in your local storage, so I opened YouTube online for '" + term + "'.";
        }

        // 2. Language-specific offline song (e.g. Kannada or Hindi)
        if (!langFilter.isEmpty()) {
            classifyUntaggedIfNeeded(songs, brain);
            List<SongEntry> langPool = filterByLanguage(songs, langFilter);
            if (!langPool.isEmpty()) {
                SongEntry chosen = pickNonRepeating(langPool);
                return launchLocalSong(
                        context,
                        chosen,
                        "Playing offline " + capitalize(langFilter) + " song"
                );
            }
            openYouTubeSearch(context, langFilter + " song");
            return "No offline " + capitalize(langFilter) + " songs were found on this device, so I searched YouTube online.";
        }

        // 3. Generic request -> strictly offline while local songs exist
        if (!songs.isEmpty()) {
            SongEntry chosen = pickNonRepeating(songs);
            return launchLocalSong(context, chosen, "Playing offline song");
        }

        openYouTubeSearch(context, "top hits music");
        return "No offline songs were found on this device, so I opened YouTube online.";
    }

    private static void classifyUntaggedIfNeeded(List<SongEntry> songs, JarvisBrain brain) {
        if (brain == null || !brain.isConfigured()) {
            return;
        }
        List<SongEntry> untagged = new ArrayList<>();
        for (SongEntry entry : songs) {
            if (entry.language == null || entry.language.isEmpty()) {
                untagged.add(entry);
            }
        }
        if (!untagged.isEmpty()) {
            brain.classifySongsBatch(untagged);
        }
    }

    public static synchronized void stopInAppPlayer() {
        pendingPlaybackSong = null;
        pendingPlaybackContext = null;
        if (fallbackPlayer != null) {
            try {
                fallbackPlayer.stop();
            } catch (Exception ignored) {
            }
            try {
                fallbackPlayer.release();
            } catch (Exception ignored) {
            }
            fallbackPlayer = null;
        }
    }

    private static void openYouTubeSearch(Context context, String term) {
        try {
            Uri uri = Uri.parse("https://www.youtube.com/results?search_query=" + Uri.encode(term));
            Intent intent = new Intent(Intent.ACTION_VIEW, uri);
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            context.startActivity(intent);
        } catch (Exception ignored) {
        }
    }

    public static synchronized String controlMusic(String action) {
        return controlMusic(null, action);
    }

    public static synchronized String controlMusic(Context context, String action) {
        String norm = action == null ? "stop" : action.trim().toLowerCase(Locale.US);
        if ("pause".equals(norm)) {
            if (fallbackPlayer != null && fallbackPlayer.isPlaying()) {
                fallbackPlayer.pause();
                return "Paused music playback.";
            }
            if (dispatchMediaKey(context, KeyEvent.KEYCODE_MEDIA_PAUSE)) {
                return "Paused active media player.";
            }
            return "Paused music playback.";
        }
        if ("resume".equals(norm) || "play".equals(norm)) {
            if (fallbackPlayer != null && !fallbackPlayer.isPlaying()) {
                fallbackPlayer.start();
                return "Resumed music playback.";
            }
            if (dispatchMediaKey(context, KeyEvent.KEYCODE_MEDIA_PLAY)) {
                return "Resumed media playback.";
            }
            return "No paused track to resume.";
        }
        if ("next".equals(norm) || "skip".equals(norm)) {
            if (dispatchMediaKey(context, KeyEvent.KEYCODE_MEDIA_NEXT)) {
                return "Skipped to the next track.";
            }
            return "Couldn't skip track right now.";
        }
        if ("previous".equals(norm) || "prev".equals(norm) || "back".equals(norm)) {
            if (dispatchMediaKey(context, KeyEvent.KEYCODE_MEDIA_PREVIOUS)) {
                return "Went back to the previous track.";
            }
            return "Couldn't go to the previous track.";
        }
        stopInAppPlayer();
        dispatchMediaKey(context, KeyEvent.KEYCODE_MEDIA_STOP);
        return "Stopped music playback.";
    }

    private static boolean dispatchMediaKey(Context context, int keyCode) {
        if (context == null || Build.VERSION.SDK_INT < 19) {
            return false;
        }
        try {
            AudioManager am = (AudioManager) context.getSystemService(Context.AUDIO_SERVICE);
            if (am == null) {
                return false;
            }
            long now = SystemClock.uptimeMillis();
            am.dispatchMediaKeyEvent(new KeyEvent(now, now, KeyEvent.ACTION_DOWN, keyCode, 0));
            am.dispatchMediaKeyEvent(new KeyEvent(now, now, KeyEvent.ACTION_UP, keyCode, 0));
            return true;
        } catch (Exception ignored) {
            return false;
        }
    }

    public static String controlTorch(Context context, String action) {
        if (context == null || Build.VERSION.SDK_INT < 23) {
            return "Flashlight control requires Android 6.0 or newer.";
        }
        String norm = action == null ? "toggle" : action.trim().toLowerCase(Locale.US);
        boolean nextState;
        if ("on".equals(norm) || "enable".equals(norm) || "start".equals(norm)) {
            nextState = true;
        } else if ("off".equals(norm) || "disable".equals(norm) || "stop".equals(norm)) {
            nextState = false;
        } else {
            nextState = !torchOn;
        }
        try {
            CameraManager cm = (CameraManager) context.getSystemService(Context.CAMERA_SERVICE);
            if (cm == null) {
                return "Flashlight service isn't available on this phone.";
            }
            String[] ids = cm.getCameraIdList();
            if (ids == null || ids.length == 0) {
                return "No camera flash found on this device.";
            }
            cm.setTorchMode(ids[0], nextState);
            torchOn = nextState;
            return nextState ? "Turned on your phone flashlight." : "Turned off your phone flashlight.";
        } catch (Exception exc) {
            return "Couldn't toggle flashlight: " + exc.getMessage();
        }
    }

    public static String openWebsite(Context context, String siteOrUrl) {
        if (context == null || siteOrUrl == null || siteOrUrl.trim().isEmpty()) {
            return "Which website should I open?";
        }
        String raw = siteOrUrl.trim();
        String[] memShortcut = resolveRememberedShortcut(context, raw);
        if (memShortcut != null && (memShortcut[1].startsWith("http://") || memShortcut[1].startsWith("https://"))) {
            try {
                Intent intent = new Intent(Intent.ACTION_VIEW, Uri.parse(memShortcut[1]));
                intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                context.startActivity(intent);
                return "Opened remembered shortcut '" + memShortcut[0] + "' (" + memShortcut[1] + ").";
            } catch (Exception exc) {
                return "Couldn't open browser for " + memShortcut[0] + ": " + exc.getMessage();
            }
        }
        String key = raw.toLowerCase(Locale.US);
        Map<String, String> shortcuts = new HashMap<>();
        shortcuts.put("youtube", "https://www.youtube.com");
        shortcuts.put("yt", "https://www.youtube.com");
        shortcuts.put("gmail", "https://mail.google.com");
        shortcuts.put("google", "https://www.google.com");
        shortcuts.put("chatgpt", "https://chatgpt.com");
        shortcuts.put("github", "https://github.com");
        shortcuts.put("instagram", "https://www.instagram.com");
        shortcuts.put("maps", "https://maps.google.com");
        shortcuts.put("google maps", "https://maps.google.com");
        shortcuts.put("drive", "https://drive.google.com");

        String url;
        if (shortcuts.containsKey(key)) {
            url = shortcuts.get(key);
        } else if (key.startsWith("http://") || key.startsWith("https://")) {
            url = raw;
        } else if (key.contains(".") && !key.contains(" ")) {
            url = "https://" + raw;
        } else {
            url = "https://www.google.com/search?q=" + Uri.encode(raw);
        }
        try {
            Intent intent = new Intent(Intent.ACTION_VIEW, Uri.parse(url));
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            context.startActivity(intent);
            return "Opened " + raw + " in your browser.";
        } catch (Exception exc) {
            return "Couldn't open browser for " + raw + ": " + exc.getMessage();
        }
    }

    public static String manageNotes(Context context, String action, String note) {
        if (context == null) {
            return "Notes unavailable right now.";
        }
        SharedPreferences notePrefs = context.getSharedPreferences("jarvis_notes", Context.MODE_PRIVATE);
        String existing = notePrefs.getString("notes_blob", "");
        String norm = action == null ? "add" : action.trim().toLowerCase(Locale.US);
        if ("add".equals(norm) || "save".equals(norm) || "write".equals(norm)) {
            String cleaned = note == null ? "" : note.trim();
            if (cleaned.isEmpty()) {
                return "What would you like me to note down?";
            }
            String stamp = new SimpleDateFormat("dd MMM h:mm a", Locale.US).format(new Date());
            String entry = "[" + stamp + "] " + cleaned;
            String updated = existing.isEmpty() ? entry : (existing + "\n" + entry);
            notePrefs.edit().putString("notes_blob", updated).apply();
            return "Noted that down: " + cleaned;
        }
        if ("read".equals(norm) || "list".equals(norm) || "show".equals(norm) || "get".equals(norm)) {
            if (existing.trim().isEmpty()) {
                return "You don't have any saved notes yet.";
            }
            String[] lines = existing.trim().split("\\n");
            int start = Math.max(0, lines.length - 6);
            StringBuilder sb = new StringBuilder("Here are your recent notes: ");
            for (int i = start; i < lines.length; i++) {
                if (i > start) sb.append("; ");
                sb.append(lines[i]);
            }
            return sb.toString();
        }
        if ("clear".equals(norm) || "delete".equals(norm) || "empty".equals(norm)) {
            notePrefs.edit().remove("notes_blob").apply();
            return "Cleared all your saved notes.";
        }
        return "Use add, read, or clear for notes.";
    }

    public static List<String> getRecentNotesLines(Context context, int limit) {
        List<String> out = new ArrayList<>();
        if (context == null) return out;
        String existing = context.getSharedPreferences("jarvis_notes", Context.MODE_PRIVATE)
                .getString("notes_blob", "");
        if (existing == null || existing.trim().isEmpty()) return out;
        String[] lines = existing.trim().split("\\n");
        int start = Math.max(0, lines.length - Math.max(1, limit));
        for (int i = start; i < lines.length; i++) {
            String t = lines[i].trim();
            if (!t.isEmpty()) out.add(t);
        }
        return out;
    }

    public static synchronized void startPendingSongIfAny() {
        if (pendingPlaybackSong == null || pendingPlaybackContext == null) {
            return;
        }
        SongEntry song = pendingPlaybackSong;
        Context ctx = pendingPlaybackContext;
        pendingPlaybackSong = null;
        pendingPlaybackContext = null;
        playSongNow(ctx, song);
    }

    private static synchronized String launchLocalSong(Context context, SongEntry song, String prefix) {
        stopInAppPlayer();
        // Queue song to begin immediately after J.A.R.V.I.S. finishes speaking confirmation.
        pendingPlaybackSong = song;
        pendingPlaybackContext = context.getApplicationContext();
        return prefix + ": '" + song.cleanStem + "'.";
    }

    private static synchronized void playSongNow(Context context, SongEntry song) {
        if (fallbackPlayer != null) {
            try {
                fallbackPlayer.stop();
            } catch (Exception ignored) {
            }
            try {
                fallbackPlayer.release();
            } catch (Exception ignored) {
            }
            fallbackPlayer = null;
        }

        Uri contentUri = song.id > 0
                ? ContentUris.withAppendedId(MediaStore.Audio.Media.EXTERNAL_CONTENT_URI, song.id)
                : null;

        // Play directly inside J.A.R.V.I.S. via MediaPlayer so it works reliably on every ROM.
        try {
            fallbackPlayer = new MediaPlayer();
            if (Build.VERSION.SDK_INT >= 21) {
                fallbackPlayer.setAudioAttributes(new AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_MEDIA)
                        .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC)
                        .build());
            } else {
                fallbackPlayer.setAudioStreamType(AudioManager.STREAM_MUSIC);
            }
            if (contentUri != null) {
                fallbackPlayer.setDataSource(context, contentUri);
            } else {
                fallbackPlayer.setDataSource(song.filePath);
            }
            fallbackPlayer.setOnCompletionListener(mp -> stopInAppPlayer());
            fallbackPlayer.prepare();
            fallbackPlayer.start();
            return;
        } catch (Exception ignored) {
            stopInAppPlayer();
        }

        // Secondary fallback: hand off to an external audio player if MediaPlayer couldn't decode it.
        if (contentUri != null) {
            try {
                Intent intent = new Intent(Intent.ACTION_VIEW);
                intent.setDataAndType(contentUri, "audio/*");
                intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_GRANT_READ_URI_PERMISSION);
                context.startActivity(intent);
            } catch (Exception ignored) {
            }
        }
    }

    private static List<SongEntry> scanLocalSongs(Context context, JarvisBrain brain) {
        List<SongEntry> results = new ArrayList<>();
        Set<String> seenKeys = new HashSet<>();

        String pathCol = Build.VERSION.SDK_INT >= 29
                ? MediaStore.Audio.Media.RELATIVE_PATH
                : MediaStore.MediaColumns.DATA;

        ContentResolver resolver = context.getContentResolver();
        String[] projection = {
                MediaStore.Audio.Media._ID,
                MediaStore.Audio.Media.TITLE,
                MediaStore.Audio.Media.ARTIST,
                MediaStore.Audio.Media.ALBUM,
                MediaStore.Audio.Media.DISPLAY_NAME,
                MediaStore.Audio.Media.SIZE,
                pathCol
        };

        String selection = MediaStore.Audio.Media.SIZE + " >= ?";
        String[] selectionArgs = {String.valueOf(MIN_SONG_BYTES)};

        try (Cursor cursor = resolver.query(
                MediaStore.Audio.Media.EXTERNAL_CONTENT_URI,
                projection,
                selection,
                selectionArgs,
                MediaStore.Audio.Media.DISPLAY_NAME + " ASC"
        )) {
            if (cursor != null) {
                int colId = cursor.getColumnIndexOrThrow(MediaStore.Audio.Media._ID);
                int colTitle = cursor.getColumnIndex(MediaStore.Audio.Media.TITLE);
                int colArtist = cursor.getColumnIndex(MediaStore.Audio.Media.ARTIST);
                int colAlbum = cursor.getColumnIndex(MediaStore.Audio.Media.ALBUM);
                int colName = cursor.getColumnIndex(MediaStore.Audio.Media.DISPLAY_NAME);
                int colPath = cursor.getColumnIndex(pathCol);

                while (cursor.moveToNext()) {
                    long id = cursor.getLong(colId);
                    String fname = colName >= 0 ? safeStr(cursor.getString(colName)) : "";
                    String relPath = colPath >= 0 ? safeStr(cursor.getString(colPath)) : "";
                    String lowerPath = relPath.toLowerCase(Locale.US);
                    if (fname.startsWith("AUD-") || fname.startsWith("PTT-")
                            || lowerPath.contains("whatsapp audio")
                            || lowerPath.contains("whatsapp voice")
                            || lowerPath.contains("ringtones")
                            || lowerPath.contains("notifications")
                            || lowerPath.contains("alarms")) {
                        continue;
                    }

                    String stem = fname.contains(".") ? fname.substring(0, fname.lastIndexOf('.')) : fname;
                    String cleanStem = cleanSongTitle(stem);
                    String dedupeKey = cleanStem.toLowerCase(Locale.US).replaceAll("[^a-z0-9\\u0900-\\u0cff]+", "");
                    if (!dedupeKey.isEmpty() && !seenKeys.add(dedupeKey)) {
                        continue;
                    }

                    String title = colTitle >= 0 ? safeStr(cursor.getString(colTitle)) : cleanStem;
                    if (title.isEmpty() || "<unknown>".equalsIgnoreCase(title)) {
                        title = cleanStem;
                    }
                    String artist = colArtist >= 0 ? safeStr(cursor.getString(colArtist)) : "";
                    if ("<unknown>".equalsIgnoreCase(artist)) {
                        artist = "";
                    }
                    String album = colAlbum >= 0 ? safeStr(cursor.getString(colAlbum)) : "";
                    if ("<unknown>".equalsIgnoreCase(album)) {
                        album = "";
                    }

                    String lang = heuristicSongLanguage(fname + " " + relPath + " " + title + " " + artist + " " + album);
                    results.add(new SongEntry(id, "", title, artist, album, fname, cleanStem, lang));
                }
            }
        } catch (Exception ignored) {
        }

        // Also scan Music, Download, and Quick Share folders live for newly added files.
        File[] directDirs = {
                Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_MUSIC),
                Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS),
                new File(Environment.getExternalStorageDirectory(), "Quick Share")
        };
        for (File dir : directDirs) {
            scanDirectoryLive(dir, results, seenKeys);
        }

        return results;
    }

    private static void scanDirectoryLive(File dir, List<SongEntry> out, Set<String> seenKeys) {
        if (dir == null || !dir.isDirectory()) {
            return;
        }
        File[] children = dir.listFiles();
        if (children == null) {
            return;
        }
        for (File f : children) {
            if (f.isDirectory()) {
                String dname = f.getName().toLowerCase(Locale.US);
                if (!dname.startsWith(".") && !dname.contains("whatsapp") && !dname.equals("android")) {
                    scanDirectoryLive(f, out, seenKeys);
                }
                continue;
            }
            String fname = f.getName();
            String lower = fname.toLowerCase(Locale.US);
            if (!(lower.endsWith(".mp3") || lower.endsWith(".m4a") || lower.endsWith(".wav")
                    || lower.endsWith(".flac") || lower.endsWith(".aac") || lower.endsWith(".ogg")
                    || lower.endsWith(".opus"))) {
                continue;
            }
            if (fname.startsWith("AUD-") || fname.startsWith("PTT-") || f.length() < MIN_SONG_BYTES) {
                continue;
            }
            String stem = fname.contains(".") ? fname.substring(0, fname.lastIndexOf('.')) : fname;
            String cleanStem = cleanSongTitle(stem);
            String dedupeKey = cleanStem.toLowerCase(Locale.US).replaceAll("[^a-z0-9\\u0900-\\u0cff]+", "");
            if (!dedupeKey.isEmpty() && !seenKeys.add(dedupeKey)) {
                continue;
            }
            String lang = heuristicSongLanguage(fname + " " + f.getParent());
            out.add(new SongEntry(-1L, f.getAbsolutePath(), cleanStem, "", "", fname, cleanStem, lang));
        }
    }

    private static List<SongEntry> filterByLanguage(List<SongEntry> songs, String langFilter) {
        if (langFilter == null || langFilter.isEmpty()) {
            return songs;
        }
        List<SongEntry> filtered = new ArrayList<>();
        for (SongEntry s : songs) {
            if (langFilter.equals(s.language)
                    || s.filename.toLowerCase(Locale.US).contains(langFilter)) {
                filtered.add(s);
            }
        }
        return filtered;
    }

    private static SongEntry pickNonRepeating(List<SongEntry> candidates) {
        List<SongEntry> fresh = new ArrayList<>();
        for (SongEntry s : candidates) {
            if (!RECENT_SONG_KEYS.contains(s.recentKey())) {
                fresh.add(s);
            }
        }
        List<SongEntry> pool = fresh.isEmpty() ? candidates : fresh;
        SongEntry chosen = pool.get(RNG.nextInt(pool.size()));
        RECENT_SONG_KEYS.add(chosen.recentKey());
        if (RECENT_SONG_KEYS.size() > 12) {
            RECENT_SONG_KEYS.remove(0);
        }
        return chosen;
    }

    private static SongEntry matchSpecificSong(String songQuery, List<SongEntry> pool) {
        if (pool.isEmpty()) {
            return null;
        }
        String needle = songQuery.toLowerCase(Locale.US)
                .replaceAll("[^a-z0-9\\u0900-\\u0cff\\s]", " ")
                .replaceAll("\\s+", " ")
                .trim();
        if (needle.isEmpty()) {
            return null;
        }
        String[] needleTokens = needle.split(" ");

        double bestScore = 0.0;
        SongEntry best = null;
        for (SongEntry s : pool) {
            String cleanTitle = s.cleanStem.toLowerCase(Locale.US)
                    .replaceAll("[^a-z0-9\\u0900-\\u0cff\\s]", " ")
                    .replaceAll("\\s+", " ")
                    .trim();
            String hay = (s.cleanStem + " " + s.title + " " + s.artist + " " + s.album)
                    .toLowerCase(Locale.US)
                    .replaceAll("[^a-z0-9\\u0900-\\u0cff\\s]", " ")
                    .replaceAll("\\s+", " ")
                    .trim();

            double score;
            if (needle.equals(cleanTitle)) {
                score = 1.0;
            } else if (hay.contains(needle)) {
                score = 0.92;
            } else {
                int hits = 0;
                for (String tok : needleTokens) {
                    if (hay.contains(tok)) {
                        hits++;
                    }
                }
                score = (hits / (double) Math.max(1, needleTokens.length)) * 0.85;
            }
            if (score > bestScore) {
                bestScore = score;
                best = s;
            }
        }
        return bestScore >= 0.62 ? best : null;
    }

    private static String normalizeLanguageAlias(String token) {
        if (token == null) {
            return "";
        }
        String norm = token.trim().toLowerCase(Locale.US);
        if ("canada".equals(norm) || "kannad".equals(norm) || "kannadda".equals(norm) || "kanada".equals(norm)) {
            return "kannada";
        }
        if ("hindhi".equals(norm) || "indi".equals(norm)) {
            return "hindi";
        }
        return norm;
    }

    private static String[] extractLanguageAndSongQuery(String query, String language) {
        String langNorm = normalizeLanguageAlias(language);
        String lower = query == null ? "" : query.trim().toLowerCase(Locale.US);
        String matchedAlias = "";

        if (langNorm.isEmpty()) {
            String[] langAliases = {"canada", "kannad", "kannadda", "kanada", "hindhi", "indi"};
            for (String alias : langAliases) {
                if (Pattern.compile("\\b" + alias + "\\b").matcher(lower).find()) {
                    langNorm = normalizeLanguageAlias(alias);
                    matchedAlias = alias;
                    break;
                }
            }
        }

        if (langNorm.isEmpty()) {
            for (String lang : SUPPORTED_LANGS) {
                Matcher m = Pattern.compile("\\b" + lang + "\\b").matcher(lower);
                if (m.find()) {
                    langNorm = lang;
                    break;
                }
            }
        }

        String cleaned = lower.replaceAll(
                "\\b(play|run|put|start|listen|some|any|random|a|an|the|offline|local|stored|music|song|songs|track|tracks|from|my|folder|folders|please)\\b",
                " ");
        if (!langNorm.isEmpty()) {
            cleaned = cleaned.replaceAll("\\b" + Pattern.quote(langNorm) + "\\b", " ");
        }
        if (!matchedAlias.isEmpty()) {
            cleaned = cleaned.replaceAll("\\b" + Pattern.quote(matchedAlias) + "\\b", " ");
        }
        cleaned = cleaned.replaceAll("\\s+", " ").trim();
        return new String[]{langNorm, cleaned};
    }

    private static String cleanSongTitle(String stem) {
        String s = stem.replaceAll("(?i)\\([^)]*(?:kbps|pagal|koshal|pendujatt|mr-jat|songspk|sambalpuristar|skysound|raag)[^)]*\\)", "");
        s = s.replaceAll("(?i)\\[[^\\]]*kbps[^\\]]*\\]", "");
        s = s.replaceAll("(?i)\\b(?:320|256|192|128)\\s*kbps\\b", "");
        s = s.replace('_', ' ').replace('-', ' ');
        return s.replaceAll("\\s+", " ").trim();
    }

    private static String heuristicSongLanguage(String text) {
        if (Pattern.compile("[\\u0c80-\\u0cff]").matcher(text).find()) return "kannada";
        if (Pattern.compile("[\\u0900-\\u097f]").matcher(text).find()) return "hindi";
        if (Pattern.compile("[\\u0b80-\\u0bff]").matcher(text).find()) return "tamil";
        if (Pattern.compile("[\\u0c00-\\u0c7f]").matcher(text).find()) return "telugu";
        if (Pattern.compile("[\\u0a00-\\u0a7f]").matcher(text).find()) return "punjabi";

        String lower = text.toLowerCase(Locale.US);
        String[] kannadaCues = {"kannada", "sandalwood", "chandan shetty", "kantara", "dwapara", "mungaru", "kaagadada", "bisilu", "graamaayana", "jaskaran singh"};
        for (String c : kannadaCues) if (lower.contains(c)) return "kannada";
        String[] hindiCues = {"hindi", "bollywood", "arijit singh", "jubin nautiyal", "neha kakkar", "pritam", "vishal mishra", "kesariya", "pachtaoge", "nfak", "nusrat fateh"};
        for (String c : hindiCues) if (lower.contains(c)) return "hindi";
        if (lower.contains("punjabi")) return "punjabi";
        if (lower.contains("tamil")) return "tamil";
        if (lower.contains("telugu")) return "telugu";
        if (lower.contains("english")) return "english";
        return "";
    }

    private static String safeStr(String s) {
        return s == null ? "" : s.trim();
    }

    private static String capitalize(String s) {
        if (s == null || s.isEmpty()) return "";
        return Character.toUpperCase(s.charAt(0)) + s.substring(1);
    }

    public static String controlVolume(Context context, String action) {
        if (action == null || action.trim().isEmpty()) {
            return "No volume action specified. Use 'up', 'down', or 'mute'.";
        }
        AudioManager audio = (AudioManager) context.getSystemService(Context.AUDIO_SERVICE);
        if (audio == null) {
            return "Audio service unavailable on this device.";
        }

        String norm = action.trim().toLowerCase(Locale.US);
        try {
            if ("up".equals(norm) || "increase".equals(norm) || "louder".equals(norm)) {
                audio.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_RAISE, AudioManager.FLAG_SHOW_UI);
                audio.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_RAISE, 0);
                return "Increased media volume.";
            }
            if ("down".equals(norm) || "decrease".equals(norm) || "lower".equals(norm)) {
                audio.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_LOWER, AudioManager.FLAG_SHOW_UI);
                audio.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_LOWER, 0);
                return "Decreased media volume.";
            }
            if ("mute".equals(norm)) {
                audio.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_MUTE, AudioManager.FLAG_SHOW_UI);
                return "Muted media audio.";
            }
            if ("unmute".equals(norm)) {
                audio.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_UNMUTE, AudioManager.FLAG_SHOW_UI);
                return "Unmuted media audio.";
            }
            return "Unsupported volume action '" + action + "'. Use 'up', 'down', 'mute', or 'unmute'.";
        } catch (Exception exc) {
            return "Could not adjust volume: " + exc.getMessage();
        }
    }

    public static String getInstalledAppNamesHint(Context context, int limit) {
        if (context == null || limit <= 0) {
            return "";
        }
        try {
            PackageManager pm = context.getPackageManager();
            Intent mainIntent = new Intent(Intent.ACTION_MAIN, null);
            mainIntent.addCategory(Intent.CATEGORY_LAUNCHER);
            List<ResolveInfo> apps = pm.queryIntentActivities(mainIntent, 0);
            Set<String> seen = new HashSet<>();
            List<String> names = new ArrayList<>();
            String[] priority = {
                    "whatsapp", "youtube", "chrome", "spotify", "instagram", "maps",
                    "camera", "calculator", "clock", "phone", "messages", "gmail",
                    "settings", "paytm", "phonepe", "gpay", "swiggy", "zomato"
            };
            for (int pass = 0; pass < 2; pass++) {
                for (ResolveInfo info : apps) {
                    CharSequence seq = info.loadLabel(pm);
                    String label = seq == null ? "" : seq.toString().trim();
                    if (label.isEmpty()) {
                        continue;
                    }
                    String lower = label.toLowerCase(Locale.US);
                    if (seen.contains(lower)) {
                        continue;
                    }
                    if (pass == 0) {
                        boolean hit = false;
                        for (String p : priority) {
                            if (lower.contains(p)) {
                                hit = true;
                                break;
                            }
                        }
                        if (!hit) {
                            continue;
                        }
                    }
                    seen.add(lower);
                    names.add(label);
                    if (names.size() >= limit) {
                        break;
                    }
                }
                if (names.size() >= limit) {
                    break;
                }
            }
            if (names.isEmpty()) {
                return "";
            }
            StringBuilder sb = new StringBuilder();
            for (int i = 0; i < names.size(); i++) {
                if (i > 0) sb.append(", ");
                sb.append(names.get(i));
            }
            return sb.toString();
        } catch (Exception ignored) {
            return "";
        }
    }

    private static double computeSimilarity(String a, String b) {
        if (a.isEmpty() && b.isEmpty()) return 1.0;
        if (a.isEmpty() || b.isEmpty()) return 0.0;
        int n = a.length();
        int m = b.length();
        int[] prev = new int[m + 1];
        int[] curr = new int[m + 1];
        for (int j = 0; j <= m; j++) {
            prev[j] = j;
        }
        for (int i = 1; i <= n; i++) {
            curr[0] = i;
            char ca = a.charAt(i - 1);
            for (int j = 1; j <= m; j++) {
                int cost = ca == b.charAt(j - 1) ? 0 : 1;
                curr[j] = Math.min(Math.min(curr[j - 1] + 1, prev[j] + 1), prev[j - 1] + cost);
            }
            int[] tmp = prev;
            prev = curr;
            curr = tmp;
        }
        int dist = prev[m];
        return 1.0 - (dist / (double) Math.max(n, m));
    }

    public static String openApp(Context context, String appName) {
        String raw = appName == null ? "" : appName.trim();
        if (raw.isEmpty()) {
            return "No application name was provided.";
        }

        String key = raw.toLowerCase(Locale.US).replaceAll("\\s+", " ").trim();
        Map<String, String> sttAliases = new HashMap<>();
        sttAliases.put("what's up", "whatsapp");
        sttAliases.put("whats up", "whatsapp");
        sttAliases.put("was app", "whatsapp");
        sttAliases.put("what app", "whatsapp");
        sttAliases.put("spot if i", "spotify");
        sttAliases.put("spotty", "spotify");
        sttAliases.put("spotify music", "spotify");
        sttAliases.put("you tube", "youtube");
        sttAliases.put("crome", "chrome");
        sttAliases.put("krome", "chrome");
        sttAliases.put("chrome browser", "chrome");
        sttAliases.put("calci", "calculator");
        sttAliases.put("calculate", "calculator");
        sttAliases.put("camara", "camera");
        sttAliases.put("insta", "instagram");
        sttAliases.put("instagraam", "instagram");
        sttAliases.put("tele gram", "telegram");
        sttAliases.put("snap chat", "snapchat");
        sttAliases.put("g mail", "gmail");
        sttAliases.put("jee mail", "gmail");
        if (sttAliases.containsKey(key)) {
            key = sttAliases.get(key);
        }

        String[] memShortcut = resolveRememberedShortcut(context, raw);
        if (memShortcut != null && !memShortcut[1].isEmpty()) {
            String targetVal = memShortcut[1].trim();
            if (targetVal.startsWith("http://") || targetVal.startsWith("https://")) {
                return openWebsite(context, targetVal);
            }
            if (!targetVal.equalsIgnoreCase(raw)) {
                raw = targetVal;
                key = targetVal.toLowerCase(Locale.US);
            }
        }

        PackageManager pm = context.getPackageManager();

        if ("settings".equals(key)) {
            return startIntent(context, new Intent(Settings.ACTION_SETTINGS), "Settings");
        }
        if ("location".equals(key) || "location settings".equals(key) || "gps".equals(key)) {
            return startIntent(context, new Intent(Settings.ACTION_LOCATION_SOURCE_SETTINGS), "Location Settings");
        }
        if ("wifi".equals(key) || "wi-fi".equals(key) || "wi fi".equals(key)) {
            return startIntent(context, new Intent(Settings.ACTION_WIFI_SETTINGS), "Wi-Fi Settings");
        }
        if ("bluetooth".equals(key)) {
            return startIntent(context, new Intent(Settings.ACTION_BLUETOOTH_SETTINGS), "Bluetooth Settings");
        }
        if ("sound".equals(key) || "sound settings".equals(key)) {
            return startIntent(context, new Intent(Settings.ACTION_SOUND_SETTINGS), "Sound Settings");
        }
        if ("display".equals(key) || "brightness".equals(key)) {
            return startIntent(context, new Intent(Settings.ACTION_DISPLAY_SETTINGS), "Display Settings");
        }
        if ("camera".equals(key)) {
            return startIntent(context, new Intent(android.provider.MediaStore.INTENT_ACTION_STILL_IMAGE_CAMERA), "Camera");
        }
        if ("phone".equals(key) || "dialer".equals(key)) {
            return startIntent(context, new Intent(Intent.ACTION_DIAL), "Phone");
        }

        Map<String, String[]> knownPackages = new HashMap<>();
        knownPackages.put("chrome", new String[]{"com.android.chrome"});
        knownPackages.put("google chrome", new String[]{"com.android.chrome"});
        knownPackages.put("youtube", new String[]{"com.google.android.youtube"});
        knownPackages.put("youtube music", new String[]{"com.google.android.apps.youtube.music"});
        knownPackages.put("yt music", new String[]{"com.google.android.apps.youtube.music"});
        knownPackages.put("whatsapp", new String[]{"com.whatsapp", "com.whatsapp.w4b"});
        knownPackages.put("gmail", new String[]{"com.google.android.gm"});
        knownPackages.put("maps", new String[]{"com.google.android.apps.maps"});
        knownPackages.put("google maps", new String[]{"com.google.android.apps.maps"});
        knownPackages.put("calculator", new String[]{
                "com.google.android.calculator", "com.sec.android.app.popupcalculator",
                "com.oneplus.calculator", "com.coloros.calculator", "com.miui.calculator", "com.android.calculator2"
        });
        knownPackages.put("calc", knownPackages.get("calculator"));
        knownPackages.put("clock", new String[]{
                "com.google.android.deskclock", "com.sec.android.app.clockpackage",
                "com.oneplus.deskclock", "com.coloros.alarmclock", "com.android.deskclock"
        });
        knownPackages.put("messages", new String[]{
                "com.google.android.apps.messaging", "com.samsung.android.messaging", "com.android.mms"
        });
        knownPackages.put("spotify", new String[]{"com.spotify.music"});
        knownPackages.put("instagram", new String[]{"com.instagram.android"});
        knownPackages.put("telegram", new String[]{"org.telegram.messenger"});
        knownPackages.put("photos", new String[]{
                "com.google.android.apps.photos", "com.sec.android.gallery3d",
                "com.oneplus.gallery", "com.coloros.gallery3d", "com.miui.gallery"
        });
        knownPackages.put("gallery", knownPackages.get("photos"));
        knownPackages.put("contacts", new String[]{"com.google.android.contacts", "com.samsung.android.app.contacts", "com.android.contacts"});
        knownPackages.put("calendar", new String[]{"com.google.android.calendar", "com.samsung.android.calendar"});
        knownPackages.put("files", new String[]{
                "com.google.android.apps.nbu.files", "com.sec.android.app.myfiles",
                "com.mi.android.globalFileexplorer", "com.google.android.documentsui"
        });
        knownPackages.put("file manager", knownPackages.get("files"));
        knownPackages.put("play store", new String[]{"com.android.vending"});
        knownPackages.put("store", knownPackages.get("play store"));
        knownPackages.put("notes", new String[]{"com.google.android.keep", "com.samsung.android.app.notes", "com.miui.notes"});
        knownPackages.put("snapchat", new String[]{"com.snapchat.android"});
        knownPackages.put("netflix", new String[]{"com.netflix.mediaclient"});
        knownPackages.put("hotstar", new String[]{"in.startv.hotstar"});
        knownPackages.put("jiohotstar", knownPackages.get("hotstar"));
        knownPackages.put("prime video", new String[]{"com.amazon.avod.thirdpartyclient"});
        knownPackages.put("discord", new String[]{"com.discord"});
        knownPackages.put("reddit", new String[]{"com.reddit.frontpage"});
        knownPackages.put("twitter", new String[]{"com.twitter.android"});
        knownPackages.put("x", knownPackages.get("twitter"));
        knownPackages.put("linkedin", new String[]{"com.linkedin.android"});
        knownPackages.put("paytm", new String[]{"net.one97.paytm"});
        knownPackages.put("phonepe", new String[]{"com.phonepe.app"});
        knownPackages.put("gpay", new String[]{"com.google.android.apps.nbu.paisa.user"});
        knownPackages.put("google pay", new String[]{"com.google.android.apps.nbu.paisa.user"});
        knownPackages.put("swiggy", new String[]{"in.swiggy.android"});
        knownPackages.put("zomato", new String[]{"com.application.zomato"});
        knownPackages.put("flipkart", new String[]{"com.flipkart.android"});
        knownPackages.put("amazon", new String[]{"in.amazon.mShop.android.shopping"});
        knownPackages.put("uber", new String[]{"com.ubercab"});
        knownPackages.put("ola", new String[]{"com.olacabs.customer"});

        String[] candidates = knownPackages.get(key);
        if (candidates != null) {
            for (String pkg : candidates) {
                Intent launch = pm.getLaunchIntentForPackage(pkg);
                if (launch != null) {
                    return startIntent(context, launch, raw);
                }
            }
        }

        Intent mainIntent = new Intent(Intent.ACTION_MAIN, null);
        mainIntent.addCategory(Intent.CATEGORY_LAUNCHER);
        List<ResolveInfo> apps = pm.queryIntentActivities(mainIntent, 0);

        ResolveInfo partial = null;
        ResolveInfo bestFuzzy = null;
        double bestFuzzyScore = 0.0;
        for (ResolveInfo info : apps) {
            String label = info.loadLabel(pm).toString();
            String lowerLabel = label.toLowerCase(Locale.US);
            if (lowerLabel.equals(key)) {
                Intent launch = pm.getLaunchIntentForPackage(info.activityInfo.packageName);
                if (launch != null) {
                    return startIntent(context, launch, label);
                }
            }
            if (partial == null && (lowerLabel.startsWith(key) || (lowerLabel.contains(key) && computeSimilarity(key, lowerLabel) >= 0.55))) {
                partial = info;
            }
            double sim = computeSimilarity(key, lowerLabel);
            if (sim > bestFuzzyScore) {
                bestFuzzyScore = sim;
                bestFuzzy = info;
            }
        }

        if (partial != null) {
            String label = partial.loadLabel(pm).toString();
            Intent launch = pm.getLaunchIntentForPackage(partial.activityInfo.packageName);
            if (launch != null) {
                return startIntent(context, launch, label);
            }
        }

        if (bestFuzzy != null && bestFuzzyScore >= 0.78) {
            String label = bestFuzzy.loadLabel(pm).toString();
            Intent launch = pm.getLaunchIntentForPackage(bestFuzzy.activityInfo.packageName);
            if (launch != null) {
                return startIntent(context, launch, label);
            }
        }

        return "I could not find an installed app matching '" + raw + "' on this device.";
    }

    public static boolean isAccessibilityEnabled() {
        return JarvisAccessibilityService.isConnected();
    }

    public static String openAccessibilitySettings(Context context) {
        try {
            Intent intent = new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS);
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            context.startActivity(intent);
            return "Opened Accessibility Settings. Enable 'J.A.R.V.I.S. In-App Helper' so I can tap, type, and scroll inside any app.";
        } catch (Exception exc) {
            return "Could not open Accessibility Settings: " + exc.getMessage();
        }
    }

    public static String openInAppSearch(Context context, String appOrSite, String query) {
        String key = appOrSite == null ? "" : appOrSite.trim().toLowerCase(Locale.US);
        String q = query == null ? "" : query.trim();
        if (q.isEmpty()) {
            return openApp(context, appOrSite);
        }
        String encoded = Uri.encode(q);
        if (key.contains("youtube") || "yt".equals(key)) {
            Intent i = new Intent(Intent.ACTION_VIEW, Uri.parse("https://www.youtube.com/results?search_query=" + encoded));
            return startIntent(context, i, "YouTube search for " + q);
        }
        if (key.contains("map")) {
            Intent i = new Intent(Intent.ACTION_VIEW, Uri.parse("geo:0,0?q=" + encoded));
            return startIntent(context, i, "Maps search for " + q);
        }
        if (key.contains("spotify")) {
            Intent i = new Intent(Intent.ACTION_VIEW, Uri.parse("https://open.spotify.com/search/" + encoded));
            return startIntent(context, i, "Spotify search for " + q);
        }
        if (key.contains("play store") || key.contains("store")) {
            Intent i = new Intent(Intent.ACTION_VIEW, Uri.parse("https://play.google.com/store/search?q=" + encoded));
            return startIntent(context, i, "Play Store search for " + q);
        }
        if (key.contains("google") || key.contains("chrome") || key.contains("browser")) {
            return searchWeb(context, q);
        }
        return openApp(context, appOrSite);
    }

    private static String normalizePhoneDigits(String raw) {
        if (raw == null) return null;
        String t = raw.trim();
        if (t.isEmpty() || t.matches(".*[a-zA-Z].*")) return null;
        String d = t.replaceAll("\\D", "");
        if (d.length() < 7 || d.length() > 15) return null;
        if (t.startsWith("+") || d.length() > 11) return d;
        if (d.length() == 11 && d.startsWith("0")) return "91" + d.substring(1);
        if (d.length() == 10) return "91" + d;
        return d;
    }

    public static String openWhatsAppChat(Context context, String recipient, String message, boolean send) {
        String who = recipient == null ? "" : recipient.trim();
        String msg = message == null ? "" : message.trim();
        if (who.isEmpty()) {
            return "Tell me which phone number or contact name to open in WhatsApp.";
        }

        String phoneDigits = normalizePhoneDigits(who);
        String resolvedAliasName = "";
        if (phoneDigits == null) {
            String[] remembered = resolveRememberedContactPhone(context, who);
            if (remembered != null) {
                String savedDigits = normalizePhoneDigits(remembered[1]);
                if (savedDigits != null) {
                    phoneDigits = savedDigits;
                    resolvedAliasName = remembered[0];
                }
            }
        }
        if (phoneDigits == null && hasContactsPermission(context)) {
            String[] phoneHit = resolvePhoneContact(context, who);
            if (phoneHit != null) {
                if ("AMBIGUOUS".equals(phoneHit[0])) {
                    return "Multiple saved phone contacts matched '" + who + "': " + phoneHit[1]
                            + ". Ask which exact person to message before opening WhatsApp.";
                }
                String savedDigits = normalizePhoneDigits(phoneHit[1]);
                if (savedDigits != null) {
                    phoneDigits = savedDigits;
                    resolvedAliasName = phoneHit[0];
                }
            }
        }
        String displayTarget = !resolvedAliasName.isEmpty() ? resolvedAliasName : who;
        PackageManager pm = context.getPackageManager();
        String waPkg = null;
        for (String pkg : new String[]{"com.whatsapp", "com.whatsapp.w4b"}) {
            if (pm.getLaunchIntentForPackage(pkg) != null) {
                waPkg = pkg;
                break;
            }
        }

        if (phoneDigits != null) {
            String url = "https://api.whatsapp.com/send?phone=" + phoneDigits;
            if (!msg.isEmpty()) {
                url = url + "&text=" + Uri.encode(msg);
            }
            Intent intent = new Intent(Intent.ACTION_VIEW, Uri.parse(url));
            if (waPkg != null) {
                intent.setPackage(waPkg);
            }
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            try {
                context.startActivity(intent);
            } catch (Exception exc) {
                if (waPkg != null) {
                    intent.setPackage(null);
                    try {
                        context.startActivity(intent);
                    } catch (Exception inner) {
                        return "Could not open WhatsApp chat for " + displayTarget + ": " + inner.getMessage();
                    }
                } else {
                    return "Could not open WhatsApp chat for " + displayTarget + ": " + exc.getMessage();
                }
            }

            if (send && !msg.isEmpty()) {
                JarvisAccessibilityService svc = JarvisAccessibilityService.getInstance();
                if (svc != null) {
                    for (int attempt = 0; attempt < 5; attempt++) {
                        try {
                            Thread.sleep(700L);
                        } catch (InterruptedException ignored) {
                        }
                        if (svc.hasScreenErrorPhrase()) {
                            return "WhatsApp reported that '" + displayTarget + "' isn't valid or on WhatsApp — stopped without sending.";
                        }
                        if ("SENT".equals(svc.clickHeaderOrSendButton("send"))) {
                            return "Opened WhatsApp for " + displayTarget + " and sent: " + msg;
                        }
                    }
                    return "Opened WhatsApp for " + displayTarget + " with '" + msg + "' ready — please tap Send cleanly.";
                }
                return "Opened WhatsApp chat directly for " + displayTarget + " with your message ready. Tap Send or enable J.A.R.V.I.S. In-App Helper to auto-tap Send.";
            }
            return "Opened WhatsApp chat directly for " + displayTarget + (msg.isEmpty() ? "." : " with your message pre-filled.");
        }

        // Contact / Group name path (requires verified Accessibility navigation so wrong groups are never messaged).
        JarvisAccessibilityService svc = JarvisAccessibilityService.getInstance();
        if (svc == null) {
            openApp(context, "whatsapp");
            return "Opened WhatsApp. Enable J.A.R.V.I.S. In-App Helper in Settings -> Accessibility so I can safely search, verify, and message '" + who + "'.";
        }
        openApp(context, "whatsapp");
        try {
            Thread.sleep(1300L);
        } catch (InterruptedException ignored) {
        }

        if (!svc.readTopHeaderSummary().toLowerCase(Locale.US).contains(who.toLowerCase(Locale.US))) {
            svc.clickElementByText("Search");
            try {
                Thread.sleep(350L);
            } catch (InterruptedException ignored) {
            }
            svc.typeTextInField(who, "Search", false);
            try {
                Thread.sleep(1000L);
            } catch (InterruptedException ignored) {
            }
            String tapRes = svc.clickElementByText(who);
            if (tapRes.startsWith("Could not find") || tapRes.startsWith("WARNING:")) {
                return "Could not find a WhatsApp chat matching '" + who + "' — stopped safely without touching any other group.";
            }
            try {
                Thread.sleep(750L);
            } catch (InterruptedException ignored) {
            }
        }

        String headerCheck = svc.verifyScreenContains(who);
        if (!headerCheck.startsWith("VERIFIED:")) {
            return "Opened screen did not verify as '" + who + "' — stopped safely without typing or sending to another chat.";
        }
        if (!msg.isEmpty()) {
            svc.typeTextInField(msg, "Message", send);
            if (send) {
                svc.clickHeaderOrSendButton("send");
                return "Verified WhatsApp chat '" + who + "' and sent: " + msg;
            }
            return "Opened WhatsApp chat '" + who + "' and typed your message.";
        }
        return "Opened and verified WhatsApp chat '" + who + "'.";
    }

    private static String startIntent(Context context, Intent intent, String label) {
        try {
            PackageManager pm = context.getPackageManager();
            ResolveInfo resolved = pm.resolveActivity(intent, PackageManager.MATCH_DEFAULT_ONLY);
            if (resolved == null) {
                return "Cannot open " + label + " because no matching app or handler is installed on this phone.";
            }
            String expectedPkg = intent.getPackage();
            if ((expectedPkg == null || expectedPkg.isEmpty()) && resolved.activityInfo != null) {
                expectedPkg = resolved.activityInfo.packageName;
            }

            Activity hostActivity = activeActivityRef.get();
            boolean useActivity = hostActivity != null && !hostActivity.isFinishing() && !hostActivity.isDestroyed();
            JarvisAccessibilityService svc = JarvisAccessibilityService.getInstance();
            String beforePkg = svc != null ? svc.getActivePackageName() : "";

            if (useActivity) {
                intent.addFlags(Intent.FLAG_ACTIVITY_RESET_TASK_IF_NEEDED);
                hostActivity.startActivity(intent);
            } else {
                intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_RESET_TASK_IF_NEEDED);
                context.startActivity(intent);
            }

            if (svc != null && expectedPkg != null && !expectedPkg.isEmpty() && !expectedPkg.equals(context.getPackageName())) {
                for (int i = 0; i < 6; i++) {
                    try {
                        Thread.sleep(220L);
                    } catch (InterruptedException ignored) {
                    }
                    String nowPkg = svc.getActivePackageName();
                    if (nowPkg.equals(expectedPkg) || (!nowPkg.isEmpty() && !nowPkg.equals(beforePkg) && !nowPkg.equals(context.getPackageName()))) {
                        return "Opened " + label + ".";
                    }
                }
                if (!useActivity) {
                    return "Tried to open " + label + ", but Android kept it in the background because J.A.R.V.I.S. wasn't on screen. Bring J.A.R.V.I.S. forward or tap the app once.";
                }
            }
            return "Opened " + label + ".";
        } catch (Exception exc) {
            return "Failed to launch " + label + ": " + exc.getMessage();
        }
    }

    private static String normalizeMemoryKey(String raw) {
        if (raw == null) return "";
        String cleaned = raw.trim().replaceAll("(?i)['\\u2019]s\\b", "");
        cleaned = cleaned.replaceAll("(?i)^(?:my|the)\\s+", "");
        return cleaned.replaceAll("\\s+", " ").trim().toLowerCase(Locale.US);
    }

    private static JSONObject loadMemoryJsonLocked(Context context) {
        JSONObject root = new JSONObject();
        try {
            if (context != null) {
                SharedPreferences sp = context.getSharedPreferences(MEMORY_PREFS, Context.MODE_PRIVATE);
                String raw = sp.getString(KEY_MEMORY_JSON, "");
                if (raw != null && !raw.trim().isEmpty()) {
                    root = new JSONObject(raw);
                }
            }
        } catch (JSONException ignored) {
            root = new JSONObject();
        }
        try {
            if (root.optJSONObject("contacts") == null) root.put("contacts", new JSONObject());
            if (root.optJSONObject("shortcuts") == null) root.put("shortcuts", new JSONObject());
            if (root.optJSONArray("facts") == null) root.put("facts", new JSONArray());
        } catch (JSONException ignored) {
        }
        return root;
    }

    private static void saveMemoryJsonLocked(Context context, JSONObject root) {
        if (context == null || root == null) return;
        context.getSharedPreferences(MEMORY_PREFS, Context.MODE_PRIVATE)
                .edit()
                .putString(KEY_MEMORY_JSON, root.toString())
                .apply();
    }

    public static String rememberContactOrFact(
            Context context, String kind, String key, String value, String note
    ) {
        if (context == null) return "Memory unavailable.";
        String rawKind = kind == null ? "auto" : kind.trim().toLowerCase(Locale.US);
        String cleanKey = key == null ? "" : key.trim().replaceAll("\\s+", " ");
        String cleanVal = value == null ? "" : value.trim();
        String cleanNote = note == null ? "" : note.trim();
        if (cleanKey.isEmpty() && cleanVal.isEmpty()) {
            return "Tell me what contact, shortcut, or fact you want me to remember.";
        }

        String phoneCand = normalizePhoneDigits(cleanVal);
        boolean isContact = "contact".equals(rawKind) || "person".equals(rawKind)
                || "phone".equals(rawKind) || "number".equals(rawKind)
                || (("auto".equals(rawKind) || "memory".equals(rawKind) || rawKind.isEmpty())
                && phoneCand != null && !cleanKey.isEmpty());

        synchronized (MEMORY_LOCK) {
            JSONObject root = loadMemoryJsonLocked(context);
            try {
                if (isContact) {
                    if (cleanKey.isEmpty() || phoneCand == null) {
                        return "To save a contact, give both a name and a phone number.";
                    }
                    String norm = normalizeMemoryKey(cleanKey);
                    root.getJSONObject("contacts").put(norm, new JSONObject()
                            .put("name", cleanKey)
                            .put("phone", cleanVal.startsWith("+") ? cleanVal : phoneCand)
                            .put("note", cleanNote));
                    saveMemoryJsonLocked(context, root);
                    return "Remembered contact " + cleanKey + ": " + cleanVal;
                }

                boolean looksLikeUrlOrShortcut = !cleanVal.isEmpty()
                        && (cleanVal.startsWith("http://") || cleanVal.startsWith("https://")
                        || (!cleanVal.contains(" ") && cleanVal.contains(".")));
                boolean isShortcut = "shortcut".equals(rawKind) || "url".equals(rawKind)
                        || "link".equals(rawKind) || "alias".equals(rawKind) || "app".equals(rawKind)
                        || (("auto".equals(rawKind) || "memory".equals(rawKind) || rawKind.isEmpty())
                        && looksLikeUrlOrShortcut && !cleanKey.isEmpty());

                if (isShortcut) {
                    if (cleanKey.isEmpty() || cleanVal.isEmpty()) {
                        return "To save a shortcut, give both a shortcut name and a URL or app name.";
                    }
                    String norm = normalizeMemoryKey(cleanKey);
                    root.getJSONObject("shortcuts").put(norm, new JSONObject()
                            .put("name", cleanKey)
                            .put("value", cleanVal));
                    saveMemoryJsonLocked(context, root);
                    return "Remembered shortcut '" + cleanKey + "' -> " + cleanVal;
                }

                String factText = (!cleanKey.isEmpty() && !cleanVal.isEmpty())
                        ? (cleanKey + ": " + cleanVal)
                        : (!cleanKey.isEmpty() ? cleanKey : cleanVal);
                String lowFact = factText.replaceAll("\\s+", " ").trim().toLowerCase(Locale.US);
                JSONArray oldFacts = root.getJSONArray("facts");
                JSONArray nextFacts = new JSONArray();
                for (int i = 0; i < oldFacts.length(); i++) {
                    JSONObject obj = oldFacts.optJSONObject(i);
                    String txt = obj != null ? obj.optString("text", "") : oldFacts.optString(i, "");
                    if (!txt.trim().toLowerCase(Locale.US).equals(lowFact)) {
                        nextFacts.put(obj != null ? obj : new JSONObject().put("id", "f_" + i).put("text", txt));
                    }
                }
                nextFacts.put(new JSONObject()
                        .put("id", "f_" + System.currentTimeMillis())
                        .put("text", factText));
                while (nextFacts.length() > MAX_MEMORY_FACTS) {
                    nextFacts.remove(0);
                }
                root.put("facts", nextFacts);
                saveMemoryJsonLocked(context, root);
                return "Got it, I will remember that: " + factText;
            } catch (JSONException exc) {
                return "Could not save memory: " + exc.getMessage();
            }
        }
    }

    public static String recallMemory(Context context, String query) {
        if (context == null) return "Memory unavailable.";
        String q = query == null ? "" : query.trim().toLowerCase(Locale.US);
        StringBuilder sb = new StringBuilder();
        synchronized (MEMORY_LOCK) {
            JSONObject root = loadMemoryJsonLocked(context);
            JSONObject contacts = root.optJSONObject("contacts");
            if (contacts != null) {
                Iterator<String> keys = contacts.keys();
                while (keys.hasNext()) {
                    String k = keys.next();
                    JSONObject c = contacts.optJSONObject(k);
                    if (c == null) continue;
                    String line = "Contact: " + c.optString("name", k) + " = " + c.optString("phone", "");
                    if (q.isEmpty() || line.toLowerCase(Locale.US).contains(q)) {
                        if (sb.length() > 0) sb.append('\n');
                        sb.append(line);
                    }
                }
            }
            JSONObject shortcuts = root.optJSONObject("shortcuts");
            if (shortcuts != null) {
                Iterator<String> keys = shortcuts.keys();
                while (keys.hasNext()) {
                    String k = keys.next();
                    JSONObject s = shortcuts.optJSONObject(k);
                    if (s == null) continue;
                    String line = "Shortcut: " + s.optString("name", k) + " = " + s.optString("value", "");
                    if (q.isEmpty() || line.toLowerCase(Locale.US).contains(q)) {
                        if (sb.length() > 0) sb.append('\n');
                        sb.append(line);
                    }
                }
            }
            JSONArray facts = root.optJSONArray("facts");
            if (facts != null) {
                for (int i = 0; i < facts.length(); i++) {
                    JSONObject f = facts.optJSONObject(i);
                    String txt = f != null ? f.optString("text", "") : facts.optString(i, "");
                    if (!txt.isEmpty() && (q.isEmpty() || txt.toLowerCase(Locale.US).contains(q))) {
                        if (sb.length() > 0) sb.append('\n');
                        sb.append("Fact: ").append(txt);
                    }
                }
            }
        }
        if (sb.length() == 0) {
            return q.isEmpty()
                    ? "I don't have any saved contacts, shortcuts, or facts yet."
                    : "No saved memory matched '" + query + "'.";
        }
        return sb.toString();
    }

    public static String forgetMemory(Context context, String target) {
        if (context == null || target == null || target.trim().isEmpty()) {
            return "Tell me which saved contact, shortcut, or fact to forget.";
        }
        String raw = target.trim();
        String low = raw.toLowerCase(Locale.US);
        String norm = normalizeMemoryKey(raw);
        synchronized (MEMORY_LOCK) {
            JSONObject root = loadMemoryJsonLocked(context);
            try {
                if ("all".equals(low) || "everything".equals(low)) {
                    JSONObject empty = new JSONObject()
                            .put("contacts", new JSONObject())
                            .put("shortcuts", new JSONObject())
                            .put("facts", new JSONArray());
                    saveMemoryJsonLocked(context, empty);
                    return "Forgot all saved contacts, shortcuts, and facts.";
                }
                if (low.startsWith("contact:")) {
                    String k = low.substring("contact:".length()).trim();
                    if (root.getJSONObject("contacts").remove(k) != null) {
                        saveMemoryJsonLocked(context, root);
                        return "Forgot saved contact.";
                    }
                    return "Contact not found.";
                }
                if (low.startsWith("shortcut:")) {
                    String k = low.substring("shortcut:".length()).trim();
                    if (root.getJSONObject("shortcuts").remove(k) != null) {
                        saveMemoryJsonLocked(context, root);
                        return "Forgot saved shortcut.";
                    }
                    return "Shortcut not found.";
                }
                if (low.startsWith("fact:")) {
                    String fid = raw.substring("fact:".length()).trim();
                    JSONArray facts = root.getJSONArray("facts");
                    JSONArray kept = new JSONArray();
                    boolean removed = false;
                    for (int i = 0; i < facts.length(); i++) {
                        JSONObject f = facts.optJSONObject(i);
                        if (f != null && fid.equals(f.optString("id", ""))) {
                            removed = true;
                        } else {
                            kept.put(facts.get(i));
                        }
                    }
                    if (removed) {
                        root.put("facts", kept);
                        saveMemoryJsonLocked(context, root);
                        return "Forgot saved fact.";
                    }
                    return "Fact not found.";
                }

                boolean removedAny = false;
                JSONObject contacts = root.getJSONObject("contacts");
                if (contacts.has(norm)) {
                    contacts.remove(norm);
                    removedAny = true;
                }
                JSONObject shortcuts = root.getJSONObject("shortcuts");
                if (shortcuts.has(norm)) {
                    shortcuts.remove(norm);
                    removedAny = true;
                }
                JSONArray facts = root.getJSONArray("facts");
                JSONArray kept = new JSONArray();
                for (int i = 0; i < facts.length(); i++) {
                    JSONObject f = facts.optJSONObject(i);
                    String txt = f != null ? f.optString("text", "") : facts.optString(i, "");
                    if (txt.toLowerCase(Locale.US).contains(low) || (!norm.isEmpty() && txt.toLowerCase(Locale.US).contains(norm))) {
                        removedAny = true;
                    } else {
                        kept.put(facts.get(i));
                    }
                }
                root.put("facts", kept);
                if (removedAny) {
                    saveMemoryJsonLocked(context, root);
                    return "Forgot '" + raw + "'.";
                }
                return "Could not find saved memory matching '" + raw + "'.";
            } catch (JSONException exc) {
                return "Failed to update saved memory: " + exc.getMessage();
            }
        }
    }

    public static String[] resolveRememberedContactPhone(Context context, String recipient) {
        String norm = normalizeMemoryKey(recipient);
        if (context == null || norm.isEmpty()) return null;
        synchronized (MEMORY_LOCK) {
            JSONObject contacts = loadMemoryJsonLocked(context).optJSONObject("contacts");
            if (contacts == null || contacts.length() == 0) return null;
            if (contacts.has(norm)) {
                JSONObject exact = contacts.optJSONObject(norm);
                if (exact != null) {
                    return new String[]{exact.optString("name", recipient), exact.optString("phone", "")};
                }
            }
            double bestScore = 0.0;
            String[] best = null;
            Iterator<String> keys = contacts.keys();
            while (keys.hasNext()) {
                String k = keys.next();
                JSONObject c = contacts.optJSONObject(k);
                if (c == null) continue;
                String disp = c.optString("name", k);
                String cand = normalizeMemoryKey(disp);
                double score = Math.max(computeSimilarity(norm, k), computeSimilarity(norm, cand));
                if ((norm.length() >= 3 && cand.startsWith(norm)) || (cand.length() >= 3 && norm.startsWith(cand))) {
                    score = Math.max(score, 0.85);
                }
                if (score > bestScore) {
                    bestScore = score;
                    best = new String[]{disp, c.optString("phone", "")};
                }
            }
            return bestScore >= 0.82 ? best : null;
        }
    }

    public static String[] resolveRememberedShortcut(Context context, String alias) {
        String norm = normalizeMemoryKey(alias);
        if (context == null || norm.isEmpty()) return null;
        synchronized (MEMORY_LOCK) {
            JSONObject shortcuts = loadMemoryJsonLocked(context).optJSONObject("shortcuts");
            if (shortcuts == null || shortcuts.length() == 0) return null;
            if (shortcuts.has(norm)) {
                JSONObject exact = shortcuts.optJSONObject(norm);
                if (exact != null) {
                    return new String[]{exact.optString("name", alias), exact.optString("value", "")};
                }
            }
            double bestScore = 0.0;
            String[] best = null;
            Iterator<String> keys = shortcuts.keys();
            while (keys.hasNext()) {
                String k = keys.next();
                JSONObject s = shortcuts.optJSONObject(k);
                if (s == null) continue;
                String disp = s.optString("name", k);
                String cand = normalizeMemoryKey(disp);
                double score = Math.max(computeSimilarity(norm, k), computeSimilarity(norm, cand));
                if (score > bestScore) {
                    bestScore = score;
                    best = new String[]{disp, s.optString("value", "")};
                }
            }
            return bestScore >= 0.84 ? best : null;
        }
    }

    public static List<String[]> listMemorySummaryItems(Context context) {
        List<String[]> out = new ArrayList<>();
        if (context == null) return out;
        synchronized (MEMORY_LOCK) {
            JSONObject root = loadMemoryJsonLocked(context);
            JSONObject contacts = root.optJSONObject("contacts");
            if (contacts != null) {
                Iterator<String> keys = contacts.keys();
                while (keys.hasNext()) {
                    String k = keys.next();
                    JSONObject c = contacts.optJSONObject(k);
                    if (c == null) continue;
                    out.add(new String[]{"contact:" + k, "[Contact] " + c.optString("name", k) + " -> " + c.optString("phone", "")});
                }
            }
            JSONObject shortcuts = root.optJSONObject("shortcuts");
            if (shortcuts != null) {
                Iterator<String> keys = shortcuts.keys();
                while (keys.hasNext()) {
                    String k = keys.next();
                    JSONObject s = shortcuts.optJSONObject(k);
                    if (s == null) continue;
                    out.add(new String[]{"shortcut:" + k, "[Shortcut] " + s.optString("name", k) + " -> " + s.optString("value", "")});
                }
            }
            JSONArray facts = root.optJSONArray("facts");
            if (facts != null) {
                for (int i = 0; i < facts.length(); i++) {
                    JSONObject f = facts.optJSONObject(i);
                    String fid = f != null ? f.optString("id", "f_" + i) : "f_" + i;
                    String txt = f != null ? f.optString("text", "") : facts.optString(i, "");
                    if (!txt.isEmpty()) {
                        out.add(new String[]{"fact:" + fid, "[Fact] " + txt});
                    }
                }
            }
        }
        return out;
    }

    public static String formatMemoryPromptBlock(Context context) {
        if (context == null) return "";
        StringBuilder sb = new StringBuilder();
        int count = 0;
        synchronized (MEMORY_LOCK) {
            JSONObject root = loadMemoryJsonLocked(context);
            JSONObject contacts = root.optJSONObject("contacts");
            if (contacts != null) {
                Iterator<String> keys = contacts.keys();
                while (keys.hasNext() && count < 35) {
                    String k = keys.next();
                    JSONObject c = contacts.optJSONObject(k);
                    if (c == null) continue;
                    sb.append("\n- Contact '").append(c.optString("name", k)).append("': ").append(c.optString("phone", ""));
                    count++;
                }
            }
            JSONObject shortcuts = root.optJSONObject("shortcuts");
            if (shortcuts != null) {
                Iterator<String> keys = shortcuts.keys();
                while (keys.hasNext() && count < 35) {
                    String k = keys.next();
                    JSONObject s = shortcuts.optJSONObject(k);
                    if (s == null) continue;
                    sb.append("\n- Shortcut '").append(s.optString("name", k)).append("': ").append(s.optString("value", ""));
                    count++;
                }
            }
            JSONArray facts = root.optJSONArray("facts");
            if (facts != null) {
                for (int i = 0; i < facts.length() && count < 35; i++) {
                    JSONObject f = facts.optJSONObject(i);
                    String txt = f != null ? f.optString("text", "") : facts.optString(i, "");
                    if (!txt.isEmpty()) {
                        sb.append("\n- Fact: ").append(txt);
                        count++;
                    }
                }
            }
        }
        if (sb.length() == 0) return "";
        return "REMEMBERED LONG-TERM CONTACTS, SHORTCUTS & FACTS (persists across restarts):" + sb.toString();
    }

    public static boolean hasContactsPermission(Context context) {
        if (context == null) return false;
        if (Build.VERSION.SDK_INT < 23) return true;
        return context.checkSelfPermission(Manifest.permission.READ_CONTACTS)
                == PackageManager.PERMISSION_GRANTED;
    }

    public static boolean hasCallPermission(Context context) {
        if (context == null) return false;
        if (Build.VERSION.SDK_INT < 23) return true;
        return context.checkSelfPermission(Manifest.permission.CALL_PHONE)
                == PackageManager.PERMISSION_GRANTED;
    }

    public static String[] resolvePhoneContact(Context context, String queryName) {
        if (context == null || !hasContactsPermission(context)) return null;
        String q = normalizeMemoryKey(queryName);
        if (q.isEmpty()) return null;

        Map<String, String> uniqueByName = new LinkedHashMap<>();
        try (Cursor c = context.getContentResolver().query(
                ContactsContract.CommonDataKinds.Phone.CONTENT_URI,
                new String[]{
                        ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME,
                        ContactsContract.CommonDataKinds.Phone.NUMBER
                },
                null,
                null,
                ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME + " ASC"
        )) {
            if (c != null) {
                int idxName = c.getColumnIndex(ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME);
                int idxNum = c.getColumnIndex(ContactsContract.CommonDataKinds.Phone.NUMBER);
                while (c.moveToNext()) {
                    String name = idxName >= 0 ? safeStr(c.getString(idxName)) : "";
                    String num = idxNum >= 0 ? safeStr(c.getString(idxNum)) : "";
                    if (!name.isEmpty() && !num.isEmpty()) {
                        String key = name.toLowerCase(Locale.US);
                        if (!uniqueByName.containsKey(key)) {
                            uniqueByName.put(key, name + "\t" + num);
                        }
                    }
                }
            }
        } catch (Exception ignored) {
            return null;
        }

        if (uniqueByName.isEmpty()) return null;

        double bestScore = 0.0;
        String bestName = "";
        String bestNum = "";
        double secondScore = 0.0;
        String secondName = "";
        String secondNum = "";

        for (String packed : uniqueByName.values()) {
            int sep = packed.indexOf('\t');
            String disp = packed.substring(0, sep);
            String num = packed.substring(sep + 1);
            String cand = normalizeMemoryKey(disp);
            if (cand.isEmpty()) continue;

            double score;
            if (cand.equals(q)) {
                score = 1.0;
            } else if (cand.startsWith(q + " ") || cand.endsWith(" " + q)) {
                score = 0.93;
            } else if (cand.contains(q)) {
                score = 0.86;
            } else {
                score = computeSimilarity(q, cand);
            }

            if (score > bestScore) {
                secondScore = bestScore;
                secondName = bestName;
                secondNum = bestNum;
                bestScore = score;
                bestName = disp;
                bestNum = num;
            } else if (score > secondScore) {
                secondScore = score;
                secondName = disp;
                secondNum = num;
            }
        }

        if (bestScore < 0.78) return null;
        if (secondScore >= 0.78 && (bestScore - secondScore) < 0.06 && !bestName.equalsIgnoreCase(secondName)) {
            return new String[]{"AMBIGUOUS", bestName + " (" + bestNum + "), " + secondName + " (" + secondNum + ")"};
        }
        return new String[]{bestName, bestNum};
    }

    private static String[] resolveAnyContactNumber(Context context, String recipient) {
        String raw = safeStr(recipient);
        if (raw.isEmpty()) return null;
        String directDigits = normalizePhoneDigits(raw);
        if (directDigits != null) {
            return new String[]{raw, raw.startsWith("+") ? raw : directDigits};
        }
        String[] mem = resolveRememberedContactPhone(context, raw);
        if (mem != null && !mem[1].isEmpty()) {
            return mem;
        }
        return resolvePhoneContact(context, raw);
    }

    public static String lookupContact(Context context, String query) {
        String raw = safeStr(query);
        if (raw.isEmpty()) {
            return hasContactsPermission(context)
                    ? "Tell me the contact name to search for."
                    : "Phone Contacts permission is not granted yet. Ask the user to enable Phone Contacts Access in the Settings drawer.";
        }
        String[] mem = resolveRememberedContactPhone(context, raw);
        if (mem != null) {
            return "Remembered contact: " + mem[0] + " -> " + mem[1];
        }
        if (!hasContactsPermission(context)) {
            return "Phone Contacts access isn't enabled yet. Ask the user to tap 'PHONE CONTACTS ACCESS' in the left Settings drawer.";
        }
        String[] phone = resolvePhoneContact(context, raw);
        if (phone == null) {
            return "No saved contact matched '" + raw + "' in your Phone Contacts.";
        }
        if ("AMBIGUOUS".equals(phone[0])) {
            return "Multiple contacts matched '" + raw + "': " + phone[1];
        }
        return "Found phone contact: " + phone[0] + " -> " + phone[1];
    }

    public static String makePhoneCall(Context context, String recipient, boolean callImmediately) {
        if (context == null) return "Calling unavailable.";
        String[] resolved = resolveAnyContactNumber(context, recipient);
        if (resolved == null) {
            if (!hasContactsPermission(context)) {
                return "Could not find '" + recipient + "' — turn on Phone Contacts Access in the left Settings drawer or tell me the number directly.";
            }
            return "Could not find any contact or phone number matching '" + recipient + "'.";
        }
        if ("AMBIGUOUS".equals(resolved[0])) {
            return "Multiple contacts matched '" + recipient + "': " + resolved[1] + ". Ask which person to call before dialing.";
        }
        String disp = resolved[0];
        String num = resolved[1];
        Uri telUri = Uri.parse("tel:" + Uri.encode(num));
        if (callImmediately && hasCallPermission(context)) {
            Intent callIntent = new Intent(Intent.ACTION_CALL, telUri);
            return startIntent(context, callIntent, "Call to " + disp);
        }
        Intent dialIntent = new Intent(Intent.ACTION_DIAL, telUri);
        return startIntent(context, dialIntent, "Dialer for " + disp + " (" + num + ")");
    }

    public static String sendSms(Context context, String recipient, String message) {
        if (context == null) return "SMS unavailable.";
        String[] resolved = resolveAnyContactNumber(context, recipient);
        if (resolved == null) {
            if (!hasContactsPermission(context)) {
                return "Could not find '" + recipient + "' — turn on Phone Contacts Access in the Settings drawer or provide the number.";
            }
            return "Could not find any contact or phone number matching '" + recipient + "'.";
        }
        if ("AMBIGUOUS".equals(resolved[0])) {
            return "Multiple contacts matched '" + recipient + "': " + resolved[1] + ". Ask which person to message first.";
        }
        String disp = resolved[0];
        String num = resolved[1];
        String body = safeStr(message);
        Intent smsIntent = new Intent(Intent.ACTION_SENDTO, Uri.parse("smsto:" + Uri.encode(num)));
        if (!body.isEmpty()) {
            smsIntent.putExtra("sms_body", body);
        }
        return startIntent(context, smsIntent, "SMS to " + disp + (body.isEmpty() ? "" : ": " + body));
    }

    static final class DiscoveredLaptop {
        final String host;
        final String ip;
        final int port;
        final boolean tls;
        final String certSha256;
        final String token;

        DiscoveredLaptop(String host, String ip, int port, boolean tls, String certSha256) {
            this(host, ip, port, tls, certSha256, "");
        }

        DiscoveredLaptop(String host, String ip, int port, boolean tls, String certSha256, String token) {
            this.host = host;
            this.ip = ip;
            this.port = port;
            this.tls = tls;
            this.certSha256 = certSha256 == null ? "" : certSha256.toLowerCase(Locale.US);
            this.token = token == null ? "" : token.trim();
        }
    }

    static final class PairRequestInfo {
        final String requestId;
        final String verifyCode;
        final String nonce;
        final String host;
        final int port;
        final boolean tls;
        final String certSha256;

        PairRequestInfo(String requestId, String verifyCode, String nonce, String host, int port, boolean tls, String certSha256) {
            this.requestId = requestId;
            this.verifyCode = verifyCode;
            this.nonce = nonce;
            this.host = host;
            this.port = port;
            this.tls = tls;
            this.certSha256 = certSha256;
        }
    }

    private static JSONArray exportMemoryEntriesJson(Context context) {
        JSONArray out = new JSONArray();
        if (context == null) return out;
        synchronized (MEMORY_LOCK) {
            JSONObject root = loadMemoryJsonLocked(context);
            JSONObject contacts = root.optJSONObject("contacts");
            if (contacts != null) {
                Iterator<String> keys = contacts.keys();
                while (keys.hasNext()) {
                    String k = keys.next();
                    JSONObject c = contacts.optJSONObject(k);
                    if (c == null) continue;
                    try {
                        out.put(new JSONObject()
                                .put("kind", "contact")
                                .put("label", c.optString("name", k))
                                .put("value", c.optString("phone", ""))
                                .put("note", c.optString("note", "")));
                    } catch (JSONException ignored) {}
                }
            }
            JSONObject shortcuts = root.optJSONObject("shortcuts");
            if (shortcuts != null) {
                Iterator<String> keys = shortcuts.keys();
                while (keys.hasNext()) {
                    String k = keys.next();
                    JSONObject s = shortcuts.optJSONObject(k);
                    if (s == null) continue;
                    try {
                        out.put(new JSONObject()
                                .put("kind", "shortcut")
                                .put("label", s.optString("name", k))
                                .put("value", s.optString("value", "")));
                    } catch (JSONException ignored) {}
                }
            }
            JSONArray facts = root.optJSONArray("facts");
            if (facts != null) {
                for (int i = 0; i < facts.length(); i++) {
                    JSONObject f = facts.optJSONObject(i);
                    String txt = f != null ? f.optString("text", "") : facts.optString(i, "");
                    if (!txt.trim().isEmpty()) {
                        try {
                            out.put(new JSONObject().put("kind", "fact").put("label", txt).put("value", ""));
                        } catch (JSONException ignored) {}
                    }
                }
            }
        }
        return out;
    }

    private static int mergeMemoryEntriesJson(Context context, JSONArray entries) {
        if (context == null || entries == null) return 0;
        int added = 0;
        synchronized (MEMORY_LOCK) {
            JSONObject root = loadMemoryJsonLocked(context);
            try {
                JSONObject contacts = root.getJSONObject("contacts");
                JSONObject shortcuts = root.getJSONObject("shortcuts");
                JSONArray facts = root.getJSONArray("facts");
                Set<String> existingFacts = new HashSet<>();
                for (int i = 0; i < facts.length(); i++) {
                    JSONObject f = facts.optJSONObject(i);
                    String txt = f != null ? f.optString("text", "") : facts.optString(i, "");
                    if (!txt.trim().isEmpty()) existingFacts.add(txt.replaceAll("\\s+", " ").trim().toLowerCase(Locale.US));
                }

                for (int i = 0; i < entries.length(); i++) {
                    JSONObject item = entries.optJSONObject(i);
                    if (item == null) continue;
                    String kind = item.optString("kind", "").trim().toLowerCase(Locale.US);
                    String label = item.optString("label", "").replaceAll("\\s+", " ").trim();
                    String val = item.optString("value", "").trim();
                    String note = item.optString("note", "").trim();
                    if (label.isEmpty() && val.isEmpty()) continue;

                    if ("contact".equals(kind) && !label.isEmpty() && !val.isEmpty()) {
                        String norm = normalizeMemoryKey(label);
                        if (!norm.isEmpty() && !contacts.has(norm)) {
                            contacts.put(norm, new JSONObject().put("name", label).put("phone", val).put("note", note));
                            added++;
                        }
                    } else if ("shortcut".equals(kind) && !label.isEmpty() && !val.isEmpty()) {
                        String norm = normalizeMemoryKey(label);
                        if (!norm.isEmpty() && !shortcuts.has(norm)) {
                            shortcuts.put(norm, new JSONObject().put("name", label).put("value", val));
                            added++;
                        }
                    } else {
                        String factTxt = (!label.isEmpty() && !val.isEmpty()) ? (label + ": " + val) : (!label.isEmpty() ? label : val);
                        String low = factTxt.replaceAll("\\s+", " ").trim().toLowerCase(Locale.US);
                        if (!low.isEmpty() && !existingFacts.contains(low)) {
                            existingFacts.add(low);
                            facts.put(new JSONObject().put("id", "f_" + System.currentTimeMillis() + "_" + i).put("text", factTxt));
                            added++;
                        }
                    }
                }
                while (facts.length() > MAX_MEMORY_FACTS) {
                    facts.remove(0);
                }
                if (added > 0) {
                    saveMemoryJsonLocked(context, root);
                }
            } catch (JSONException ignored) {
            }
        }
        return added;
    }

    static DiscoveredLaptop parsePairingUri(Uri uri) {
        if (uri == null) return null;
        if (!"jarvis".equalsIgnoreCase(uri.getScheme()) || !"pair".equalsIgnoreCase(uri.getHost())) {
            return null;
        }
        String ip = safeStr(uri.getQueryParameter("ip"));
        String host = safeStr(uri.getQueryParameter("host"));
        String portStr = safeStr(uri.getQueryParameter("port"));
        String tok = safeStr(uri.getQueryParameter("token"));
        String fp = safeStr(uri.getQueryParameter("fp"));
        String tlsStr = safeStr(uri.getQueryParameter("tls"));
        if (ip.isEmpty() || tok.isEmpty()) return null;
        int port = 49272;
        try {
            if (!portStr.isEmpty()) port = Integer.parseInt(portStr);
        } catch (NumberFormatException ignored) {
        }
        boolean tls = !"0".equals(tlsStr);
        return new DiscoveredLaptop(host.isEmpty() ? ip : host, ip + ":" + port, port, tls, fp, tok);
    }

    static List<DiscoveredLaptop> discoverLaptopsOnLan(Context context, long timeoutMs) {
        Map<String, DiscoveredLaptop> found = new LinkedHashMap<>();
        WifiManager.MulticastLock mLock = null;
        NsdManager nsdMgr = null;
        NsdManager.DiscoveryListener nsdDisc = null;
        try {
            if (context != null) {
                try {
                    WifiManager wm = (WifiManager) context.getApplicationContext().getSystemService(Context.WIFI_SERVICE);
                    if (wm != null) {
                        mLock = wm.createMulticastLock("jarvis_lan_disc");
                        mLock.setReferenceCounted(false);
                        mLock.acquire();
                    }
                } catch (Exception ignored) {
                }
                try {
                    nsdMgr = (NsdManager) context.getSystemService(Context.NSD_SERVICE);
                    if (nsdMgr != null) {
                        final NsdManager mgrRef = nsdMgr;
                        nsdDisc = new NsdManager.DiscoveryListener() {
                            @Override public void onDiscoveryStarted(String regType) {}
                            @Override public void onDiscoveryStopped(String serviceType) {}
                            @Override public void onStartDiscoveryFailed(String serviceType, int err) {}
                            @Override public void onStopDiscoveryFailed(String serviceType, int err) {}
                            @Override public void onServiceLost(NsdServiceInfo info) {}
                            @Override
                            public void onServiceFound(NsdServiceInfo serviceInfo) {
                                try {
                                    mgrRef.resolveService(serviceInfo, new NsdManager.ResolveListener() {
                                        @Override public void onResolveFailed(NsdServiceInfo si, int err) {}
                                        @Override
                                        public void onServiceResolved(NsdServiceInfo si) {
                                            InetAddress addr = si.getHost();
                                            if (addr == null) return;
                                            String ip = addr.getHostAddress();
                                            int p = si.getPort() > 0 ? si.getPort() : 49272;
                                            synchronized (found) {
                                                if (!found.containsKey(ip + ":" + p)) {
                                                    found.put(ip + ":" + p, new DiscoveredLaptop(
                                                            si.getServiceName(), ip, p, true, ""));
                                                }
                                            }
                                        }
                                    });
                                } catch (Exception ignored) {
                                }
                            }
                        };
                        nsdMgr.discoverServices("_jarvis._tcp.", NsdManager.PROTOCOL_DNS_SD, nsdDisc);
                    }
                } catch (Exception ignored) {
                    nsdDisc = null;
                }
            }

            try (DatagramSocket sock = new DatagramSocket()) {
                sock.setBroadcast(true);
                sock.setSoTimeout(350);
                String nonce = UUID.randomUUID().toString().replace("-", "").substring(0, 12);
                byte[] probe = ("JARVIS_DISCOVER_V1:" + nonce).getBytes(StandardCharsets.UTF_8);

                List<InetAddress> targets = new ArrayList<>();
                targets.add(InetAddress.getByName("255.255.255.255"));
                try {
                    Enumeration<NetworkInterface> nifs = NetworkInterface.getNetworkInterfaces();
                    while (nifs != null && nifs.hasMoreElements()) {
                        NetworkInterface nif = nifs.nextElement();
                        if (nif.isLoopback() || !nif.isUp()) continue;
                        for (InterfaceAddress ia : nif.getInterfaceAddresses()) {
                            if (ia.getBroadcast() != null) targets.add(ia.getBroadcast());
                        }
                    }
                } catch (Exception ignored) {
                }

                for (InetAddress bcast : targets) {
                    try {
                        sock.send(new DatagramPacket(probe, probe.length, bcast, 49273));
                    } catch (Exception ignored) {
                    }
                }

                long deadline = SystemClock.elapsedRealtime() + Math.max(600L, timeoutMs);
                byte[] buf = new byte[2048];
                while (SystemClock.elapsedRealtime() < deadline) {
                    DatagramPacket pkt = new DatagramPacket(buf, buf.length);
                    try {
                        sock.receive(pkt);
                        String body = new String(pkt.getData(), 0, pkt.getLength(), StandardCharsets.UTF_8).trim();
                        JSONObject obj = new JSONObject(body);
                        if (!"jarvis_sync".equals(obj.optString("service"))) continue;
                        String ip = obj.optString("ip", pkt.getAddress().getHostAddress());
                        int port = obj.optInt("port", 49272);
                        String host = obj.optString("host", ip);
                        boolean tls = obj.optBoolean("tls", true);
                        String fp = obj.optString("cert_sha256", "");
                        synchronized (found) {
                            found.put(ip + ":" + port, new DiscoveredLaptop(host, ip, port, tls, fp));
                        }
                    } catch (SocketTimeoutException ignored) {
                    } catch (Exception ignored) {
                    }
                }
            }
        } catch (Exception ignored) {
        } finally {
            if (nsdMgr != null && nsdDisc != null) {
                try { nsdMgr.stopServiceDiscovery(nsdDisc); } catch (Exception ignored) {}
            }
            if (mLock != null && mLock.isHeld()) {
                try { mLock.release(); } catch (Exception ignored) {}
            }
        }
        synchronized (found) {
            return new ArrayList<>(found.values());
        }
    }

    static PairRequestInfo requestLaptopPairing(DiscoveredLaptop target) throws Exception {
        String base = (target.tls ? "https://" : "http://") + target.ip + ":" + target.port;
        String nonce = UUID.randomUUID().toString().replace("-", "");
        JSONObject body = new JSONObject()
                .put("device_name", Build.MODEL != null ? Build.MODEL : "Android Phone")
                .put("nonce", nonce);
        byte[] resBytes = executeRawLanHttp(
                base + "/api/pair/request", "POST", "", target.certSha256,
                body.toString().getBytes(StandardCharsets.UTF_8), false);
        JSONObject obj = new JSONObject(new String(resBytes, StandardCharsets.UTF_8));
        if (!obj.optBoolean("ok", false)) {
            throw new IllegalStateException(obj.optString("error", "Pairing request rejected."));
        }
        return new PairRequestInfo(
                obj.optString("request_id", ""),
                obj.optString("verify_code", ""),
                nonce,
                target.ip,
                target.port,
                target.tls,
                target.certSha256
        );
    }

    static JSONObject pollLaptopPairStatus(PairRequestInfo req) throws Exception {
        String base = (req.tls ? "https://" : "http://") + req.host + ":" + req.port;
        String path = "/api/pair/status?request_id=" + Uri.encode(req.requestId)
                + "&nonce=" + Uri.encode(req.nonce);
        byte[] resBytes = executeRawLanHttp(base + path, "GET", "", req.certSha256, null, false);
        return new JSONObject(new String(resBytes, StandardCharsets.UTF_8));
    }

    private static String buildSyncBaseUrl(Context context, String host) {
        if (host.startsWith("https://") || host.startsWith("http://")) {
            return host.replaceAll("/+$", "");
        }
        String scheme = SecurePrefs.isSyncTlsEnabled(context) ? "https://" : "http://";
        return scheme + (host.contains(":") ? host : (host + ":49272"));
    }

    public static byte[] synthesizeViaLaptop(Context context, String text, String voiceProfile, String emotion) {
        if (context == null || text == null || text.trim().isEmpty()) return null;
        String host = SecurePrefs.getSyncHost(context);
        String token = SecurePrefs.getSyncToken(context);
        if (host.isEmpty() || token.isEmpty()) return null;
        try {
            String baseUrl = buildSyncBaseUrl(context, host);
            JSONObject req = new JSONObject()
                    .put("text", text)
                    .put("voice_profile", voiceProfile == null ? "teen_girl" : voiceProfile)
                    .put("emotion", emotion == null ? "" : emotion);
            return executeRawLanHttp(
                    baseUrl + "/api/tts", "POST", token, SecurePrefs.getSyncCertFp(context),
                    req.toString().getBytes(StandardCharsets.UTF_8), true);
        } catch (Exception ignored) {
            return null;
        }
    }

    public static String syncWithLaptop(Context context, String action, String value) {
        if (context == null) return "Sync unavailable.";
        String host = SecurePrefs.getSyncHost(context);
        String token = SecurePrefs.getSyncToken(context);
        if (host.isEmpty() || token.isEmpty()) {
            return "Laptop Sync is not configured yet. Open Settings (⋮) -> LAPTOP SYNC and tap AUTO-PAIR WI-FI or scan your laptop QR code.";
        }
        String baseUrl = buildSyncBaseUrl(context, host);
        String certFp = SecurePrefs.getSyncCertFp(context);

        String act = action == null ? "ping" : action.trim().toLowerCase(Locale.US);
        String val = value == null ? "" : value.trim();
        try {
            if ("ping".equals(act)) {
                JSONObject res = sendSyncRequest(baseUrl + "/api/ping", "GET", token, certFp, null);
                boolean awake = res.optBoolean("keep_awake", false);
                return "Connected cleanly over encrypted LAN to '" + res.optString("host", host)
                        + "' (Stay-Awake: " + (awake ? "ON" : "OFF") + ").";
            }
            if ("stay_awake_on".equals(act) || "stay_awake_off".equals(act) || "keep_awake".equals(act)) {
                JSONObject req = new JSONObject().put(
                        "action", "stay_awake_off".equals(act) ? "off" : "on");
                JSONObject res = sendSyncRequest(baseUrl + "/api/keep_awake", "POST", token, certFp, req);
                return res.optString("message", "Updated laptop Stay-Awake mode.");
            }
            if ("command".equals(act)) {
                if (val.isEmpty()) return "Tell me what command to send to your laptop.";
                JSONObject req = new JSONObject().put("command", val);
                JSONObject res = sendSyncRequest(baseUrl + "/api/command", "POST", token, certFp, req);
                return res.optString("message", "Sent command to laptop: " + val);
            }
            if ("push_notes".equals(act) || "pull_notes".equals(act) || "sync_notes".equals(act)) {
                SharedPreferences notePrefs = context.getSharedPreferences("jarvis_notes", Context.MODE_PRIVATE);
                String localNotes = notePrefs.getString("notes_blob", "");
                JSONObject req = new JSONObject().put("mode", "merge").put("notes_text", localNotes);
                JSONObject res = sendSyncRequest(baseUrl + "/api/notes", "POST", token, certFp, req);
                String merged = res.optString("notes_text", "");
                notePrefs.edit().putString("notes_blob", merged).apply();
                return "Synced notes seamlessly between your phone and laptop!";
            }
            if ("push_wake_words".equals(act)) {
                String words = !val.isEmpty() ? val
                        : context.getSharedPreferences("jarvis_prefs", Context.MODE_PRIVATE).getString("wake_words", "jarvis");
                JSONObject res = sendSyncRequest(baseUrl + "/api/wake_words", "POST", token, certFp,
                        new JSONObject().put("wake_words", words));
                return "Synced wake words to laptop: " + res.optJSONArray("wake_words");
            }
            if ("pull_wake_words".equals(act) || "sync_wake_words".equals(act)) {
                JSONObject res = sendSyncRequest(baseUrl + "/api/wake_words", "GET", token, certFp, null);
                JSONArray arr = res.optJSONArray("wake_words");
                if (arr == null || arr.length() == 0) {
                    return "No custom wake words found on laptop.";
                }
                StringBuilder sb = new StringBuilder();
                for (int i = 0; i < arr.length(); i++) {
                    if (i > 0) sb.append(", ");
                    sb.append(arr.optString(i, ""));
                }
                return "WAKE_WORDS_PULLED:" + sb.toString();
            }
            if ("sync_memory".equals(act)) {
                JSONArray localMem = exportMemoryEntriesJson(context);
                JSONObject res = sendSyncRequest(baseUrl + "/api/memory", "POST", token, certFp,
                        new JSONObject().put("entries", localMem));
                JSONArray merged = res.optJSONArray("entries");
                int added = mergeMemoryEntriesJson(context, merged);
                int total = merged != null ? merged.length() : localMem.length();
                return "Synced contacts and memory with laptop (" + total + " total, " + added + " added on phone).";
            }
            if ("sync_timers".equals(act)) {
                JSONObject res = sendSyncRequest(baseUrl + "/api/timers", "GET", token, certFp, null);
                JSONArray arr = res.optJSONArray("timers");
                if (arr == null || arr.length() == 0) {
                    return "No timers are currently running on your laptop.";
                }
                StringBuilder sb = new StringBuilder("Laptop timers: ");
                for (int i = 0; i < arr.length(); i++) {
                    JSONObject t = arr.optJSONObject(i);
                    if (t == null) continue;
                    int rem = Math.max(0, t.optInt("remaining_seconds", 0));
                    if (i > 0) sb.append(", ");
                    sb.append(t.optString("label", "Timer"))
                            .append(" (").append(rem / 60).append("m ").append(rem % 60).append("s left)");
                }
                return sb.toString();
            }
            if ("set_laptop_timer".equals(act)) {
                String[] parts = val.split("\\|", 2);
                double mins = 1.0;
                String lbl = "Phone Timer";
                try {
                    mins = Double.parseDouble(parts[0].trim());
                } catch (Exception ignored) {
                }
                if (parts.length > 1 && !parts[1].trim().isEmpty()) {
                    lbl = parts[1].trim();
                }
                JSONObject res = sendSyncRequest(baseUrl + "/api/timers", "POST", token, certFp,
                        new JSONObject().put("action", "set").put("minutes", mins).put("label", lbl));
                return res.optString("message", "Set timer on laptop: " + lbl);
            }
            if ("sync_all".equals(act)) {
                JSONObject ping = sendSyncRequest(baseUrl + "/api/ping", "GET", token, certFp, null);
                SharedPreferences notePrefs = context.getSharedPreferences("jarvis_notes", Context.MODE_PRIVATE);
                JSONObject noteRes = sendSyncRequest(baseUrl + "/api/notes", "POST", token, certFp,
                        new JSONObject().put("mode", "merge").put("notes_text", notePrefs.getString("notes_blob", "")));
                notePrefs.edit().putString("notes_blob", noteRes.optString("notes_text", "")).apply();

                JSONArray localMem = exportMemoryEntriesJson(context);
                JSONObject memRes = sendSyncRequest(baseUrl + "/api/memory", "POST", token, certFp,
                        new JSONObject().put("entries", localMem));
                int added = mergeMemoryEntriesJson(context, memRes.optJSONArray("entries"));

                JSONObject timerRes = sendSyncRequest(baseUrl + "/api/timers", "GET", token, certFp, null);
                int tCount = timerRes.optJSONArray("timers") != null ? timerRes.optJSONArray("timers").length() : 0;

                return "Full TLS sync complete with '" + ping.optString("host", host)
                        + "': notes merged, " + added + " new memories added, " + tCount + " laptop timer(s) active.";
            }
            if ("push_clipboard".equals(act)) {
                String txt = !val.isEmpty() ? val : getPhoneClipboard(context);
                if (txt.isEmpty()) return "Phone clipboard is empty right now.";
                JSONObject res = sendSyncRequest(baseUrl + "/api/clipboard", "POST", token, certFp,
                        new JSONObject().put("text", txt).put("paste", false));
                return res.optString("message", "Sent clipboard text to laptop (" + txt.length() + " chars).");
            }
            if ("pull_clipboard".equals(act)) {
                JSONObject res = sendSyncRequest(baseUrl + "/api/clipboard", "GET", token, certFp, null);
                String txt = res.optString("text", "");
                if (txt.isEmpty()) return "Laptop clipboard is empty right now.";
                setPhoneClipboard(context, txt);
                return "Copied laptop clipboard to phone (" + txt.length() + " chars).";
            }
            return "Unknown laptop sync action: " + act;
        } catch (Exception exc) {
            return "Could not reach laptop at " + baseUrl + ": " + exc.getMessage();
        }
    }

    private static final Object RING_LOCK = new Object();
    private static MediaPlayer activeRingPlayer;
    private static final Handler MAIN_HANDLER = new Handler(Looper.getMainLooper());
    private static final Runnable STOP_RING_RUNNABLE = DeviceTools::stopRingPhone;

    public static String getPhoneClipboard(Context context) {
        if (context == null) return "";
        final String[] holder = new String[]{""};
        final CountDownLatch latch = new CountDownLatch(1);
        Runnable readTask = () -> {
            try {
                ClipboardManager cm = (ClipboardManager) context.getSystemService(Context.CLIPBOARD_SERVICE);
                if (cm != null && cm.hasPrimaryClip() && cm.getPrimaryClip() != null && cm.getPrimaryClip().getItemCount() > 0) {
                    CharSequence cs = cm.getPrimaryClip().getItemAt(0).coerceToText(context);
                    if (cs != null) holder[0] = cs.toString();
                }
            } catch (Exception ignored) {
            } finally {
                latch.countDown();
            }
        };
        if (Looper.myLooper() == Looper.getMainLooper()) {
            readTask.run();
        } else {
            MAIN_HANDLER.post(readTask);
            try { latch.await(1500, TimeUnit.MILLISECONDS); } catch (InterruptedException ignored) {}
        }
        return holder[0];
    }

    public static boolean setPhoneClipboard(Context context, String text) {
        if (context == null || text == null) return false;
        final boolean[] ok = new boolean[]{false};
        final CountDownLatch latch = new CountDownLatch(1);
        Runnable writeTask = () -> {
            try {
                ClipboardManager cm = (ClipboardManager) context.getSystemService(Context.CLIPBOARD_SERVICE);
                if (cm != null) {
                    cm.setPrimaryClip(ClipData.newPlainText("JARVIS Sync", text));
                    ok[0] = true;
                }
            } catch (Exception ignored) {
            } finally {
                latch.countDown();
            }
        };
        if (Looper.myLooper() == Looper.getMainLooper()) {
            writeTask.run();
        } else {
            MAIN_HANDLER.post(writeTask);
            try { latch.await(1500, TimeUnit.MILLISECONDS); } catch (InterruptedException ignored) {}
        }
        return ok[0];
    }

    public static String ringPhoneAloud(Context context, int durationSeconds) {
        if (context == null) return "Ring failed.";
        stopRingPhone();
        int sec = Math.max(3, Math.min(30, durationSeconds));
        try {
            Uri tone = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM);
            if (tone == null) tone = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE);
            if (tone == null) tone = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION);
            MediaPlayer mp = new MediaPlayer();
            if (Build.VERSION.SDK_INT >= 21) {
                mp.setAudioAttributes(new AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_ALARM)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                        .build());
            } else {
                mp.setAudioStreamType(AudioManager.STREAM_ALARM);
            }
            mp.setDataSource(context, tone);
            mp.setLooping(true);
            mp.prepare();
            mp.start();
            synchronized (RING_LOCK) {
                activeRingPlayer = mp;
            }
            MAIN_HANDLER.postDelayed(STOP_RING_RUNNABLE, sec * 1000L);
            return "Ringing your phone aloud for " + sec + " seconds.";
        } catch (Exception exc) {
            return "Couldn't ring phone: " + exc.getMessage();
        }
    }

    public static String stopRingPhone() {
        MAIN_HANDLER.removeCallbacks(STOP_RING_RUNNABLE);
        synchronized (RING_LOCK) {
            if (activeRingPlayer != null) {
                try { activeRingPlayer.stop(); } catch (Exception ignored) {}
                try { activeRingPlayer.release(); } catch (Exception ignored) {}
                activeRingPlayer = null;
            }
        }
        return "Stopped phone ringing.";
    }

    public static String uploadFileUriToLaptop(Context context, Uri fileUri) {
        if (context == null || fileUri == null) return "No file selected.";
        String host = SecurePrefs.getSyncHost(context);
        String token = SecurePrefs.getSyncToken(context);
        if (host.isEmpty() || token.isEmpty()) {
            return "Pair with laptop over Wi-Fi first before dropping files.";
        }
        try {
            String filename = "phone_file";
            ContentResolver cr = context.getContentResolver();
            try (Cursor c = cr.query(fileUri, null, null, null, null)) {
                if (c != null && c.moveToFirst()) {
                    int idx = c.getColumnIndex(OpenableColumns.DISPLAY_NAME);
                    if (idx >= 0 && c.getString(idx) != null) {
                        filename = c.getString(idx);
                    }
                }
            } catch (Exception ignored) {}

            ByteArrayOutputStream bos = new ByteArrayOutputStream();
            try (InputStream is = cr.openInputStream(fileUri)) {
                if (is == null) return "Could not open selected file.";
                byte[] buf = new byte[8192];
                int n;
                int total = 0;
                while ((n = is.read(buf)) >= 0) {
                    total += n;
                    if (total > 12 * 1024 * 1024) {
                        return "File exceeds 12 MB Wi-Fi quick-drop limit.";
                    }
                    bos.write(buf, 0, n);
                }
            }
            byte[] raw = bos.toByteArray();
            String b64 = Base64.encodeToString(raw, Base64.NO_WRAP);
            String baseUrl = buildSyncBaseUrl(context, host);
            JSONObject res = sendSyncRequest(baseUrl + "/api/files", "POST", token,
                    SecurePrefs.getSyncCertFp(context),
                    new JSONObject().put("filename", filename).put("data_base64", b64));
            return "Sent '" + res.optString("filename", filename) + "' (" + Math.max(1, raw.length / 1024)
                    + " KB) to laptop Downloads/JarvisDrops!";
        } catch (Exception exc) {
            return "File drop failed: " + exc.getMessage();
        }
    }

    public static String downloadSharedFileFromLaptop(Context context, String fileId, String suggestedName) {
        if (context == null || fileId == null || fileId.isEmpty()) return "Missing file id.";
        String host = SecurePrefs.getSyncHost(context);
        String token = SecurePrefs.getSyncToken(context);
        if (host.isEmpty() || token.isEmpty()) return "Laptop Sync not configured.";
        try {
            String baseUrl = buildSyncBaseUrl(context, host);
            String url = baseUrl + "/api/files?id=" + URLEncoder.encode(fileId, "UTF-8");
            byte[] data = executeRawLanHttp(url, "GET", token, SecurePrefs.getSyncCertFp(context), null, true, 12000);
            String fname = (suggestedName == null || suggestedName.trim().isEmpty())
                    ? ("jarvis_" + System.currentTimeMillis())
                    : suggestedName.replaceAll("[\\\\/:*?\"<>|]", "_");

            if (Build.VERSION.SDK_INT >= 29) {
                ContentValues cv = new ContentValues();
                cv.put(MediaStore.Downloads.DISPLAY_NAME, fname);
                cv.put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/JARVIS");
                Uri dest = context.getContentResolver().insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, cv);
                if (dest != null) {
                    try (OutputStream os = context.getContentResolver().openOutputStream(dest)) {
                        if (os != null) os.write(data);
                    }
                    return "Downloaded '" + fname + "' (" + Math.max(1, data.length / 1024) + " KB) to Downloads/JARVIS.";
                }
            }
            File dir = new File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS), "JARVIS");
            if (!dir.exists()) dir.mkdirs();
            File out = new File(dir, fname);
            try (FileOutputStream fos = new FileOutputStream(out)) {
                fos.write(data);
            }
            return "Downloaded '" + fname + "' (" + Math.max(1, data.length / 1024) + " KB) to " + out.getAbsolutePath();
        } catch (Exception exc) {
            return "Failed downloading file from laptop: " + exc.getMessage();
        }
    }

    public static void pushPhoneStateToLaptop(Context context) {
        if (context == null) return;
        String host = SecurePrefs.getSyncHost(context);
        String token = SecurePrefs.getSyncToken(context);
        if (host.isEmpty() || token.isEmpty()) return;
        try {
            TelemetrySnapshot snap = getTelemetrySnapshot(context);
            JSONObject body = new JSONObject()
                    .put("device_name", Build.MODEL != null ? Build.MODEL : "Android Phone")
                    .put("battery_percent", snap.batteryPercent)
                    .put("charging", snap.batteryCharging)
                    .put("notifications", JarvisNotificationService.exportRecentNotificationsJson(12));
            String baseUrl = buildSyncBaseUrl(context, host);
            sendSyncRequest(baseUrl + "/api/phone/state", "POST", token, SecurePrefs.getSyncCertFp(context), body);
        } catch (Exception ignored) {
        }
    }

    public static boolean pollAndHandlePhoneCommands(Context context, int waitSec) {
        if (context == null) return false;
        String host = SecurePrefs.getSyncHost(context);
        String token = SecurePrefs.getSyncToken(context);
        if (host.isEmpty() || token.isEmpty()) return false;
        try {
            String baseUrl = buildSyncBaseUrl(context, host);
            String certFp = SecurePrefs.getSyncCertFp(context);
            String dev = Build.MODEL != null ? URLEncoder.encode(Build.MODEL, "UTF-8") : "Android";
            String url = baseUrl + "/api/phone/poll?device=" + dev + "&wait=" + Math.max(0, Math.min(12, waitSec));
            byte[] raw = executeRawLanHttp(url, "GET", token, certFp, null, true, (waitSec + 5) * 1000);
            JSONObject res = new JSONObject(new String(raw, StandardCharsets.UTF_8));
            JSONArray cmds = res.optJSONArray("commands");
            if (cmds == null || cmds.length() == 0) return true;

            for (int i = 0; i < cmds.length(); i++) {
                JSONObject c = cmds.optJSONObject(i);
                if (c == null) continue;
                String cmdId = c.optString("id", "");
                String action = c.optString("action", "");
                JSONObject params = c.optJSONObject("params");
                if (params == null) params = new JSONObject();

                boolean ok = true;
                String msg = "Done.";
                JSONObject data = new JSONObject();

                if ("ring_phone".equals(action)) {
                    String mode = params.optString("mode", "ring");
                    msg = "stop".equalsIgnoreCase(mode)
                            ? stopRingPhone()
                            : ringPhoneAloud(context, params.optInt("duration_seconds", 12));
                } else if ("get_status".equals(action)) {
                    pushPhoneStateToLaptop(context);
                    TelemetrySnapshot st = getTelemetrySnapshot(context);
                    msg = (Build.MODEL != null ? Build.MODEL : "Phone") + ": " + st.batteryPercent + "%";
                } else if ("read_notifications".equals(action)) {
                    pushPhoneStateToLaptop(context);
                    msg = JarvisNotificationService.readRecentNotifications(
                            context, params.optString("filter", ""), params.optInt("limit", 5));
                } else if ("reply_notification".equals(action)) {
                    msg = JarvisNotificationService.replyToNotification(
                            context, params.optString("target", ""), params.optString("message", ""));
                } else if ("set_clipboard".equals(action)) {
                    String txt = params.optString("text", "");
                    ok = setPhoneClipboard(context, txt);
                    msg = ok ? ("Copied text to phone clipboard (" + txt.length() + " chars).") : "Failed setting phone clipboard.";
                } else if ("get_clipboard".equals(action)) {
                    String txt = getPhoneClipboard(context);
                    data.put("text", txt);
                    msg = txt.isEmpty() ? "Phone clipboard is empty." : "Fetched phone clipboard.";
                } else if ("fetch_file".equals(action)) {
                    msg = downloadSharedFileFromLaptop(
                            context, params.optString("id", ""), params.optString("filename", ""));
                } else {
                    ok = false;
                    msg = "Unsupported phone command: " + action;
                }

                if (!cmdId.isEmpty()) {
                    sendSyncRequest(baseUrl + "/api/phone/result", "POST", token, certFp,
                            new JSONObject()
                                    .put("command_id", cmdId)
                                    .put("ok", ok)
                                    .put("message", msg)
                                    .put("data", data));
                }
            }
            return true;
        } catch (Exception ignored) {
            return false;
        }
    }

    private static JSONObject sendSyncRequest(
            String urlStr, String method, String token, String certFp, JSONObject body
    ) throws Exception {
        byte[] bodyBytes = body != null ? body.toString().getBytes(StandardCharsets.UTF_8) : null;
        byte[] raw = executeRawLanHttp(urlStr, method, token, certFp, bodyBytes, true);
        String text = new String(raw, StandardCharsets.UTF_8);
        return text.isEmpty() ? new JSONObject() : new JSONObject(text);
    }

    private static byte[] executeRawLanHttp(
            String urlStr,
            String method,
            String token,
            String expectedCertFp,
            byte[] bodyBytes,
            boolean signHmac
    ) throws Exception {
        return executeRawLanHttp(urlStr, method, token, expectedCertFp, bodyBytes, signHmac, 7500);
    }

    private static byte[] executeRawLanHttp(
            String urlStr,
            String method,
            String token,
            String expectedCertFp,
            byte[] bodyBytes,
            boolean signHmac,
            int readTimeoutMs
    ) throws Exception {
        URL url = new URL(urlStr);
        HttpURLConnection conn = (HttpURLConnection) url.openConnection();
        if (conn instanceof HttpsURLConnection) {
            HttpsURLConnection sconn = (HttpsURLConnection) conn;
            sconn.setSSLSocketFactory(buildPinnedSslContext(expectedCertFp).getSocketFactory());
            sconn.setHostnameVerifier((hostname, session) -> true);
        }
        conn.setRequestMethod(method);
        conn.setConnectTimeout(4500);
        conn.setReadTimeout(Math.max(4000, readTimeoutMs));

        byte[] safeBody = bodyBytes != null ? bodyBytes : new byte[0];
        if (signHmac) {
            String ts = String.valueOf(System.currentTimeMillis() / 1000L);
            String nonce = UUID.randomUUID().toString().replace("-", "").substring(0, 16);
            String pathOnly = url.getPath();
            if (url.getQuery() != null && !url.getQuery().isEmpty()) {
                pathOnly += "?" + url.getQuery();
            }
            String sig = computeHmacHex(token, ts, nonce, method.toUpperCase(Locale.US), pathOnly, safeBody);
            conn.setRequestProperty("X-Jarvis-Timestamp", ts);
            conn.setRequestProperty("X-Jarvis-Nonce", nonce);
            conn.setRequestProperty("X-Jarvis-Signature", sig);
        }
        if (bodyBytes != null) {
            conn.setDoOutput(true);
            conn.setRequestProperty("Content-Type", "application/json; charset=UTF-8");
            try (OutputStream os = conn.getOutputStream()) {
                os.write(bodyBytes);
            }
        }
        int code = conn.getResponseCode();
        InputStream is = code >= 400 ? conn.getErrorStream() : conn.getInputStream();
        ByteArrayOutputStream raw = new ByteArrayOutputStream();
        if (is != null) {
            byte[] buf = new byte[4096];
            int n;
            while ((n = is.read(buf)) >= 0) {
                raw.write(buf, 0, n);
            }
        }
        conn.disconnect();
        if (code >= 400) {
            throw new IllegalStateException("HTTP " + code + ": " + new String(raw.toByteArray(), StandardCharsets.UTF_8));
        }
        return raw.toByteArray();
    }

    private static SSLContext buildPinnedSslContext(String expectedSha256Hex) throws Exception {
        final String pin = expectedSha256Hex == null ? "" : expectedSha256Hex.trim().toLowerCase(Locale.US);
        TrustManager[] tm = new TrustManager[]{
                new X509TrustManager() {
                    @Override public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
                    @Override public void checkClientTrusted(X509Certificate[] c, String authType) {}
                    @Override
                    public void checkServerTrusted(X509Certificate[] chain, String authType) throws CertificateException {
                        if (chain == null || chain.length == 0) {
                            throw new CertificateException("Empty server certificate chain");
                        }
                        if (!pin.isEmpty()) {
                            try {
                                byte[] dig = MessageDigest.getInstance("SHA-256").digest(chain[0].getEncoded());
                                StringBuilder hex = new StringBuilder();
                                for (byte b : dig) hex.append(String.format(Locale.US, "%02x", b & 0xFF));
                                if (!pin.equals(hex.toString())) {
                                    throw new CertificateException("TLS certificate fingerprint mismatch");
                                }
                            } catch (CertificateException ce) {
                                throw ce;
                            } catch (Exception exc) {
                                throw new CertificateException(exc);
                            }
                        }
                    }
                }
        };
        SSLContext sc = SSLContext.getInstance("TLS");
        sc.init(null, tm, new SecureRandom());
        return sc;
    }

    private static String computeHmacHex(
            String token, String ts, String nonce, String method, String path, byte[] body
    ) throws Exception {
        Mac mac = Mac.getInstance("HmacSHA256");
        mac.init(new SecretKeySpec(token.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
        mac.update((ts + "\n" + nonce + "\n" + method + "\n" + path + "\n").getBytes(StandardCharsets.UTF_8));
        if (body != null && body.length > 0) mac.update(body);
        byte[] res = mac.doFinal();
        StringBuilder sb = new StringBuilder(res.length * 2);
        for (byte b : res) sb.append(String.format(Locale.US, "%02x", b & 0xFF));
        return sb.toString();
    }
}
