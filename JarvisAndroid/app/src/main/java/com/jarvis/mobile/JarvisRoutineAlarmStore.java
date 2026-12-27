package com.jarvis.mobile;

import android.app.AlarmManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Build;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Calendar;
import java.util.Collections;
import java.util.Date;
import java.util.List;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Persistent wall-clock / daily AlarmManager alarms and custom multi-step voice routines on Android.
 */
public final class JarvisRoutineAlarmStore {

    private static final String PREFS_NAME = "jarvis_alarms_routines";
    private static final String KEY_ALARMS_JSON = "alarms_json";
    private static final String KEY_ROUTINES_JSON = "routines_json";
    private static final Object STORE_LOCK = new Object();

    private static final Pattern CLOCK_PATTERN = Pattern.compile(
            "^(\\d{1,2})(?:[:.](\\d{1,2}))?(?::(\\d{1,2}))?\\s*(a\\.?m\\.?|p\\.?m\\.?)?$",
            Pattern.CASE_INSENSITIVE
    );
    private static final Pattern WAIT_PATTERN = Pattern.compile(
            "^(?:wait|pause|delay|sleep)\\s+(\\d+(?:\\.\\d+)?)\\s*(?:s|sec|secs|second|seconds)?$",
            Pattern.CASE_INSENSITIVE
    );

    public interface StepExecutor {
        String runCommand(String directive);
    }

    public static final class AlarmItem {
        public final int id;
        public final int hour24;
        public final int minute;
        public final String repeat;
        public final String label;
        public final long nextTriggerMs;
        public final boolean enabled;

        public AlarmItem(
                int id,
                int hour24,
                int minute,
                String repeat,
                String label,
                long nextTriggerMs,
                boolean enabled
        ) {
            this.id = id;
            this.hour24 = hour24;
            this.minute = minute;
            this.repeat = repeat;
            this.label = label;
            this.nextTriggerMs = nextTriggerMs;
            this.enabled = enabled;
        }

        public String formattedTime() {
            int h12 = hour24 % 12;
            if (h12 == 0) h12 = 12;
            String ap = hour24 < 12 ? "AM" : "PM";
            return String.format(Locale.US, "%d:%02d %s", h12, minute, ap);
        }

        public JSONObject toJson() throws JSONException {
            return new JSONObject()
                    .put("id", id)
                    .put("hour24", hour24)
                    .put("minute", minute)
                    .put("repeat", repeat)
                    .put("label", label)
                    .put("nextTriggerMs", nextTriggerMs)
                    .put("enabled", enabled);
        }

        public static AlarmItem fromJson(JSONObject obj) {
            if (obj == null) return null;
            int id = obj.optInt("id", -1);
            int h = obj.optInt("hour24", -1);
            int m = obj.optInt("minute", -1);
            if (id < 0 || h < 0 || h > 23 || m < 0 || m > 59) return null;
            return new AlarmItem(
                    id,
                    h,
                    m,
                    normalizeRepeat(obj.optString("repeat", "once")),
                    obj.optString("label", "Alarm"),
                    obj.optLong("nextTriggerMs", 0L),
                    obj.optBoolean("enabled", true)
            );
        }
    }

    public static final class RoutineItem {
        public final String id;
        public final String name;
        public final List<String> triggers;
        public final List<String> steps;

        public RoutineItem(String id, String name, List<String> triggers, List<String> steps) {
            this.id = id;
            this.name = name;
            this.triggers = triggers;
            this.steps = steps;
        }

        public JSONObject toJson() throws JSONException {
            return new JSONObject()
                    .put("id", id)
                    .put("name", name)
                    .put("triggers", new JSONArray(triggers))
                    .put("steps", new JSONArray(steps));
        }

        public static RoutineItem fromJson(JSONObject obj) {
            if (obj == null) return null;
            String id = obj.optString("id", "").trim();
            String name = obj.optString("name", "").trim();
            if (id.isEmpty() || name.isEmpty()) return null;
            List<String> tr = new ArrayList<>();
            JSONArray ta = obj.optJSONArray("triggers");
            if (ta != null) {
                for (int i = 0; i < ta.length(); i++) {
                    String s = ta.optString(i, "").trim();
                    if (!s.isEmpty()) tr.add(s);
                }
            }
            List<String> st = new ArrayList<>();
            JSONArray sa = obj.optJSONArray("steps");
            if (sa != null) {
                for (int i = 0; i < sa.length(); i++) {
                    String s = sa.optString(i, "").trim();
                    if (!s.isEmpty()) st.add(s);
                }
            }
            if (st.isEmpty()) return null;
            return new RoutineItem(id, name, tr, st);
        }
    }

    private JarvisRoutineAlarmStore() {}

    public static String normalizeRepeat(String repeat) {
        String low = repeat == null ? "once" : repeat.trim().toLowerCase(Locale.US);
        if (low.contains("weekday") || low.contains("workday") || low.contains("mon-fri")) {
            return "weekdays";
        }
        if (low.contains("weekend") || low.contains("sat-sun")) {
            return "weekends";
        }
        if (low.contains("daily") || low.contains("everyday") || low.contains("every day")
                || low.contains("each day") || low.contains("recurring")) {
            return "daily";
        }
        return "once";
    }

    public static int[] parseClockTime(String rawTime) {
        if (rawTime == null) return null;
        String cleaned = rawTime.trim().toLowerCase(Locale.US);
        if (cleaned.isEmpty()) return null;
        if ("noon".equals(cleaned)) return new int[]{12, 0};
        if ("midnight".equals(cleaned)) return new int[]{0, 0};
        cleaned = cleaned.replaceFirst("^(?:at|for|by|around)\\s+", "").trim();
        Matcher m = CLOCK_PATTERN.matcher(cleaned);
        if (!m.matches()) return null;
        try {
            int hour = Integer.parseInt(m.group(1));
            int minute = m.group(2) != null ? Integer.parseInt(m.group(2)) : 0;
            String ampm = m.group(4) != null ? m.group(4).replace(".", "").toLowerCase(Locale.US) : "";
            if (minute < 0 || minute > 59) return null;
            if (!ampm.isEmpty()) {
                if (hour < 1 || hour > 12) return null;
                if ("am".equals(ampm)) {
                    if (hour == 12) hour = 0;
                } else if ("pm".equals(ampm)) {
                    if (hour != 12) hour += 12;
                }
            } else if (hour < 0 || hour > 23) {
                return null;
            }
            return new int[]{hour, minute};
        } catch (NumberFormatException exc) {
            return null;
        }
    }

    public static long computeNextTriggerMs(int hour24, int minute, String repeat, long nowMs) {
        Calendar cal = Calendar.getInstance();
        cal.setTimeInMillis(nowMs);
        cal.set(Calendar.HOUR_OF_DAY, hour24);
        cal.set(Calendar.MINUTE, minute);
        cal.set(Calendar.SECOND, 0);
        cal.set(Calendar.MILLISECOND, 0);

        if (cal.getTimeInMillis() <= nowMs + 1000L) {
            cal.add(Calendar.DAY_OF_YEAR, 1);
        }
        String norm = normalizeRepeat(repeat);
        if ("weekdays".equals(norm)) {
            while (cal.get(Calendar.DAY_OF_WEEK) == Calendar.SATURDAY
                    || cal.get(Calendar.DAY_OF_WEEK) == Calendar.SUNDAY) {
                cal.add(Calendar.DAY_OF_YEAR, 1);
            }
        } else if ("weekends".equals(norm)) {
            while (cal.get(Calendar.DAY_OF_WEEK) != Calendar.SATURDAY
                    && cal.get(Calendar.DAY_OF_WEEK) != Calendar.SUNDAY) {
                cal.add(Calendar.DAY_OF_YEAR, 1);
            }
        }
        return cal.getTimeInMillis();
    }

    private static PendingIntent buildAlarmPendingIntent(Context context, AlarmItem alarm) {
        Intent intent = new Intent(context.getApplicationContext(), JarvisAlarmReceiver.class);
        intent.setAction(JarvisAlarmReceiver.ACTION_ALARM_FIRED);
        intent.putExtra(JarvisAlarmReceiver.EXTRA_ALARM_ID, alarm.id);
        intent.putExtra(JarvisAlarmReceiver.EXTRA_ALARM_LABEL, alarm.label);
        intent.putExtra("alarm_repeat", alarm.repeat);
        int flags = Build.VERSION.SDK_INT >= 23
                ? (PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE)
                : PendingIntent.FLAG_UPDATE_CURRENT;
        return PendingIntent.getBroadcast(
                context.getApplicationContext(),
                3000 + alarm.id,
                intent,
                flags
        );
    }

    private static void scheduleWithAlarmManager(Context context, AlarmItem alarm) {
        AlarmManager am = (AlarmManager) context.getSystemService(Context.ALARM_SERVICE);
        if (am == null || !alarm.enabled || alarm.nextTriggerMs <= 0L) return;
        PendingIntent pi = buildAlarmPendingIntent(context, alarm);
        try {
            if (Build.VERSION.SDK_INT >= 31) {
                if (am.canScheduleExactAlarms()) {
                    am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, alarm.nextTriggerMs, pi);
                } else {
                    am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, alarm.nextTriggerMs, pi);
                }
            } else if (Build.VERSION.SDK_INT >= 23) {
                am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, alarm.nextTriggerMs, pi);
            } else if (Build.VERSION.SDK_INT >= 19) {
                am.setExact(AlarmManager.RTC_WAKEUP, alarm.nextTriggerMs, pi);
            } else {
                am.set(AlarmManager.RTC_WAKEUP, alarm.nextTriggerMs, pi);
            }
        } catch (SecurityException secEx) {
            try {
                if (Build.VERSION.SDK_INT >= 23) {
                    am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, alarm.nextTriggerMs, pi);
                } else {
                    am.set(AlarmManager.RTC_WAKEUP, alarm.nextTriggerMs, pi);
                }
            } catch (Exception ignored) {
            }
        } catch (Exception ignored) {
        }
    }

    private static void cancelWithAlarmManager(Context context, AlarmItem alarm) {
        AlarmManager am = (AlarmManager) context.getSystemService(Context.ALARM_SERVICE);
        if (am == null) return;
        try {
            am.cancel(buildAlarmPendingIntent(context, alarm));
        } catch (Exception ignored) {
        }
    }

    private static List<AlarmItem> loadAlarmsLocked(Context context) {
        SharedPreferences sp = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE);
        String raw = sp.getString(KEY_ALARMS_JSON, "[]");
        List<AlarmItem> out = new ArrayList<>();
        try {
            JSONArray arr = new JSONArray(raw);
            for (int i = 0; i < arr.length(); i++) {
                AlarmItem item = AlarmItem.fromJson(arr.optJSONObject(i));
                if (item != null) out.add(item);
            }
        } catch (JSONException ignored) {
        }
        return out;
    }

    private static void saveAlarmsLocked(Context context, List<AlarmItem> alarms) {
        JSONArray arr = new JSONArray();
        for (AlarmItem item : alarms) {
            try {
                arr.put(item.toJson());
            } catch (JSONException ignored) {
            }
        }
        context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
                .edit()
                .putString(KEY_ALARMS_JSON, arr.toString())
                .apply();
    }

    public static List<AlarmItem> listAlarms(Context context) {
        synchronized (STORE_LOCK) {
            return loadAlarmsLocked(context);
        }
    }

    public static String addOrUpdateAlarm(Context context, String timeStr, String label, String repeat) {
        int[] hm = parseClockTime(timeStr);
        if (hm == null) {
            return "Couldn't understand clock time '" + (timeStr == null ? "" : timeStr)
                    + "'. Try formats like '7:00 AM' or '21:30'.";
        }
        String cleanLabel = (label == null || label.trim().isEmpty()) ? "Alarm" : label.trim();
        String normRepeat = normalizeRepeat(repeat);
        long nowMs = System.currentTimeMillis();
        long nextMs = computeNextTriggerMs(hm[0], hm[1], normRepeat, nowMs);

        AlarmItem saved;
        synchronized (STORE_LOCK) {
            List<AlarmItem> alarms = loadAlarmsLocked(context);
            int maxId = 0;
            for (AlarmItem a : alarms) {
                if (a.id > maxId) maxId = a.id;
            }
            int nextId = maxId + 1;
            saved = new AlarmItem(nextId, hm[0], hm[1], normRepeat, cleanLabel, nextMs, true);
            alarms.add(saved);
            saveAlarmsLocked(context, alarms);
        }
        scheduleWithAlarmManager(context, saved);

        String dayLabel = new SimpleDateFormat("EEE, MMM d 'at' h:mm a", Locale.US)
                .format(new Date(saved.nextTriggerMs));
        String repNote = "once".equals(normRepeat) ? "" : (" (" + normRepeat + ")");
        return "Set alarm '" + cleanLabel + "' for " + dayLabel + repNote + ".";
    }

    public static String cancelAlarm(Context context, String target) {
        String q = target == null ? "all" : target.trim().toLowerCase(Locale.US);
        if (q.isEmpty()) q = "all";
        int removed = 0;
        synchronized (STORE_LOCK) {
            List<AlarmItem> alarms = loadAlarmsLocked(context);
            List<AlarmItem> kept = new ArrayList<>();
            for (AlarmItem a : alarms) {
                boolean hit = "all".equals(q) || "*".equals(q)
                        || String.valueOf(a.id).equals(q)
                        || a.label.toLowerCase(Locale.US).contains(q)
                        || a.formattedTime().toLowerCase(Locale.US).contains(q);
                if (hit) {
                    cancelWithAlarmManager(context, a);
                    removed++;
                } else {
                    kept.add(a);
                }
            }
            if (removed > 0) {
                saveAlarmsLocked(context, kept);
            }
        }
        if (removed == 0) {
            return "all".equals(q) ? "No scheduled alarms were active." : ("No alarm matched '" + target + "'.");
        }
        return "Cancelled " + removed + " alarm(s).";
    }

    public static AlarmItem handleAlarmFired(Context context, int alarmId) {
        AlarmItem fired = null;
        long nowMs = System.currentTimeMillis();
        synchronized (STORE_LOCK) {
            List<AlarmItem> alarms = loadAlarmsLocked(context);
            List<AlarmItem> updated = new ArrayList<>();
            for (AlarmItem a : alarms) {
                if (a.id == alarmId) {
                    fired = a;
                    if (!"once".equals(a.repeat)) {
                        long nextMs = computeNextTriggerMs(a.hour24, a.minute, a.repeat, nowMs + 2000L);
                        AlarmItem nextAlarm = new AlarmItem(a.id, a.hour24, a.minute, a.repeat, a.label, nextMs, true);
                        updated.add(nextAlarm);
                        scheduleWithAlarmManager(context, nextAlarm);
                    }
                } else {
                    updated.add(a);
                }
            }
            saveAlarmsLocked(context, updated);
        }
        return fired;
    }

    public static void rescheduleAllEnabledAlarms(Context context) {
        long nowMs = System.currentTimeMillis();
        synchronized (STORE_LOCK) {
            List<AlarmItem> alarms = loadAlarmsLocked(context);
            List<AlarmItem> nextList = new ArrayList<>();
            boolean changed = false;
            for (AlarmItem a : alarms) {
                if (!a.enabled) continue;
                long trig = a.nextTriggerMs;
                if (trig <= nowMs) {
                    if ("once".equals(a.repeat)) {
                        changed = true;
                        continue;
                    }
                    trig = computeNextTriggerMs(a.hour24, a.minute, a.repeat, nowMs);
                    changed = true;
                }
                AlarmItem refreshed = new AlarmItem(a.id, a.hour24, a.minute, a.repeat, a.label, trig, true);
                nextList.add(refreshed);
                scheduleWithAlarmManager(context, refreshed);
            }
            if (changed) {
                saveAlarmsLocked(context, nextList);
            }
        }
    }

    public static String formatAlarmsPromptBlock(Context context) {
        List<AlarmItem> alarms = listAlarms(context);
        if (alarms.isEmpty()) return "";
        StringBuilder sb = new StringBuilder("SCHEDULED PHONE CLOCK ALARMS:\n");
        int count = Math.min(8, alarms.size());
        for (int i = 0; i < count; i++) {
            AlarmItem a = alarms.get(i);
            sb.append("- ").append(a.label).append(" at ").append(a.formattedTime())
                    .append(" (").append(a.repeat).append(")\n");
        }
        return sb.toString().trim();
    }

    // -------------------- Custom Multi-Step Routines --------------------

    private static String normalizePhrase(String raw) {
        if (raw == null) return "";
        return raw.toLowerCase(Locale.US)
                .replaceAll("[^a-z0-9\\s]", " ")
                .replaceAll("\\s+", " ")
                .trim();
    }

    public static List<String> parseSteps(String rawActions) {
        if (rawActions == null || rawActions.trim().isEmpty()) return Collections.emptyList();
        String[] chunks = rawActions.split("[;\\n]+|\\bthen\\b|\\band also\\b");
        List<String> steps = new ArrayList<>();
        for (String c : chunks) {
            String trimmed = c == null ? "" : c.trim();
            if (!trimmed.isEmpty()) steps.add(trimmed);
        }
        return steps;
    }

    private static List<RoutineItem> loadRoutinesLocked(Context context) {
        SharedPreferences sp = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE);
        String raw = sp.getString(KEY_ROUTINES_JSON, "[]");
        List<RoutineItem> out = new ArrayList<>();
        try {
            JSONArray arr = new JSONArray(raw);
            for (int i = 0; i < arr.length(); i++) {
                RoutineItem item = RoutineItem.fromJson(arr.optJSONObject(i));
                if (item != null) out.add(item);
            }
        } catch (JSONException ignored) {
        }
        return out;
    }

    private static void saveRoutinesLocked(Context context, List<RoutineItem> list) {
        JSONArray arr = new JSONArray();
        for (RoutineItem item : list) {
            try {
                arr.put(item.toJson());
            } catch (JSONException ignored) {
            }
        }
        context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
                .edit()
                .putString(KEY_ROUTINES_JSON, arr.toString())
                .apply();
    }

    public static List<RoutineItem> listRoutines(Context context) {
        synchronized (STORE_LOCK) {
            return loadRoutinesLocked(context);
        }
    }

    public static String saveRoutine(Context context, String name, String actionsRaw, String triggerPhrasesRaw) {
        String cleanName = name == null ? "" : name.trim();
        if (cleanName.isEmpty()) return "Give your routine a name (e.g. 'Coding Mode').";
        List<String> steps = parseSteps(actionsRaw);
        if (steps.isEmpty()) {
            return "Add at least one action step (separated by ';' or 'then').";
        }
        List<String> triggers = new ArrayList<>();
        triggers.add(cleanName);
        if (triggerPhrasesRaw != null && !triggerPhrasesRaw.trim().isEmpty()) {
            for (String p : triggerPhrasesRaw.split("[,;|\\n]+")) {
                String t = p.trim();
                if (!t.isEmpty() && !triggers.contains(t)) triggers.add(t);
            }
        }
        String normTarget = normalizePhrase(cleanName);
        synchronized (STORE_LOCK) {
            List<RoutineItem> list = loadRoutinesLocked(context);
            List<RoutineItem> next = new ArrayList<>();
            boolean updated = false;
            String useId = "rt_" + normTarget.replace(" ", "_");
            for (RoutineItem r : list) {
                if (normalizePhrase(r.name).equals(normTarget) || r.id.equalsIgnoreCase(cleanName)) {
                    useId = r.id;
                    updated = true;
                } else {
                    next.add(r);
                }
            }
            next.add(new RoutineItem(useId, cleanName, triggers, steps));
            saveRoutinesLocked(context, next);
            return (updated ? "Updated" : "Saved") + " routine '" + cleanName + "' with " + steps.size() + " step(s).";
        }
    }

    public static String deleteRoutine(Context context, String idOrName) {
        String target = normalizePhrase(idOrName);
        if (target.isEmpty()) return "Tell me which routine to delete.";
        synchronized (STORE_LOCK) {
            List<RoutineItem> list = loadRoutinesLocked(context);
            List<RoutineItem> kept = new ArrayList<>();
            RoutineItem removed = null;
            for (RoutineItem r : list) {
                if ("all".equals(target) || r.id.equalsIgnoreCase(idOrName) || normalizePhrase(r.name).equals(target)) {
                    removed = r;
                } else {
                    kept.add(r);
                }
            }
            if (removed == null) {
                return "No saved routine matched '" + idOrName + "'.";
            }
            saveRoutinesLocked(context, kept);
            return "all".equals(target) ? "Deleted all saved routines." : ("Deleted routine '" + removed.name + "'.");
        }
    }

    public static RoutineItem findRoutine(Context context, String idOrName) {
        String norm = normalizePhrase(idOrName);
        if (norm.isEmpty()) return null;
        for (RoutineItem r : listRoutines(context)) {
            if (r.id.equalsIgnoreCase(idOrName) || normalizePhrase(r.name).equals(norm)) return r;
            for (String tr : r.triggers) {
                if (normalizePhrase(tr).equals(norm)) return r;
            }
        }
        return null;
    }

    public static RoutineItem matchRoutineTrigger(Context context, String userText) {
        String clean = normalizePhrase(userText);
        if (clean.isEmpty()) return null;
        clean = clean.replaceFirst("^(?:please\\s+|run\\s+|start\\s+|activate\\s+|turn on\\s+|enable\\s+)", "").trim();
        for (RoutineItem r : listRoutines(context)) {
            for (String tr : r.triggers) {
                if (normalizePhrase(tr).equals(clean)) return r;
            }
            if (normalizePhrase(r.name).equals(clean)) return r;
        }
        return null;
    }

    private static String joinWith(String sep, List<String> items) {
        if (items == null || items.isEmpty()) return "";
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < items.size(); i++) {
            if (i > 0) sb.append(sep);
            sb.append(items.get(i));
        }
        return sb.toString();
    }

    public static String listRoutinesSummary(Context context) {
        List<RoutineItem> list = listRoutines(context);
        if (list.isEmpty()) return "No custom routines saved yet.";
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < list.size(); i++) {
            RoutineItem r = list.get(i);
            if (i > 0) sb.append('\n');
            sb.append(i + 1).append(". ").append(r.name).append(" -> ").append(joinWith(" -> ", r.steps));
        }
        return sb.toString();
    }

    public static String formatRoutinesPromptBlock(Context context) {
        List<RoutineItem> list = listRoutines(context);
        if (list.isEmpty()) return "";
        StringBuilder sb = new StringBuilder("SAVED CUSTOM VOICE ROUTINES:\n");
        int count = Math.min(10, list.size());
        for (int i = 0; i < count; i++) {
            RoutineItem r = list.get(i);
            sb.append("- ").append(r.name).append(": ").append(joinWith("; ", r.steps)).append('\n');
        }
        return sb.toString().trim();
    }

    public static String executeRoutineSteps(
            Context context,
            RoutineItem routine,
            JarvisBrain brainRef,
            DeviceTools.AudioPermissionRequester audioPermRequester,
            JarvisBrain.TaskActionsListener taskActionsListener,
            StepExecutor fallbackExecutor
    ) {
        if (routine == null || routine.steps.isEmpty()) return "Routine has no steps.";
        List<String> outcomes = new ArrayList<>();
        for (String step : routine.steps) {
            String low = step.toLowerCase(Locale.US).trim();
            Matcher waitM = WAIT_PATTERN.matcher(low);
            if (waitM.matches()) {
                try {
                    double secs = Math.max(0.2, Math.min(10.0, Double.parseDouble(waitM.group(1))));
                    Thread.sleep(Math.round(secs * 1000.0));
                    outcomes.add("Waited " + secs + "s");
                } catch (Exception ignored) {
                }
                continue;
            }
            if (low.contains("flashlight") || low.contains("torch")) {
                String act = (low.contains("off") || low.contains("disable")) ? "off" : "on";
                outcomes.add(DeviceTools.controlTorch(context, act));
                continue;
            }
            if (low.contains("keep screen") || low.contains("stay awake") || low.contains("screen on")) {
                if (low.contains("laptop") || low.contains("pc")) {
                    outcomes.add(DeviceTools.syncWithLaptop(context,
                            low.contains("off") ? "stay_awake_off" : "stay_awake_on", ""));
                } else {
                    boolean en = !low.contains("off");
                    if (taskActionsListener != null) taskActionsListener.onKeepScreenOn(en);
                    outcomes.add(en ? "Keeping screen awake" : "Normal screen timeout");
                }
                continue;
            }
            if (low.startsWith("mute")) {
                outcomes.add(DeviceTools.controlVolume(context, "mute"));
                continue;
            }
            if (low.startsWith("unmute")) {
                outcomes.add(DeviceTools.controlVolume(context, "unmute"));
                continue;
            }
            if (low.startsWith("play music") || low.startsWith("start music") || low.contains("lofi") || low.contains("lo-fi")) {
                String q = low.replaceFirst("^(?:play|start)\\s+", "").replace("music", "").trim();
                outcomes.add(DeviceTools.playMusic(context, brainRef, q, "", audioPermRequester));
                continue;
            }
            if (low.startsWith("open website ") || low.contains("http://") || low.contains("https://")) {
                String site = low.replaceFirst("^open\\s+website\\s+", "").replaceFirst("^open\\s+", "").trim();
                outcomes.add(DeviceTools.openWebsite(context, site));
                continue;
            }
            if (low.startsWith("open ")) {
                String target = step.substring(5).trim();
                outcomes.add(DeviceTools.openApp(context, target));
                continue;
            }
            if (fallbackExecutor != null) {
                outcomes.add(fallbackExecutor.runCommand(step));
            } else {
                outcomes.add("Ran: " + step);
            }
        }
        return "Completed routine '" + routine.name + "' (" + outcomes.size() + " step(s)): "
                + joinWith(" | ", outcomes);
    }
}
