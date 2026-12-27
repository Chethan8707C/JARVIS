package com.jarvis.mobile;

import android.app.Notification;
import android.app.PendingIntent;
import android.app.RemoteInput;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Bundle;
import android.provider.Settings;
import android.service.notification.NotificationListenerService;
import android.service.notification.StatusBarNotification;

import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.LinkedList;
import java.util.List;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Hands-free Android NotificationListenerService that captures incoming WhatsApp/SMS/OTP/call
 * notifications for voice reading, optional auto-announce, and RemoteInput quick replies.
 */
public class JarvisNotificationService extends NotificationListenerService {

    static final String KEY_AUTO_ANNOUNCE_NOTIFS = "auto_announce_notifs";
    private static final int MAX_CACHED_NOTIFS = 30;
    private static final Pattern OTP_HINT_PATTERN = Pattern.compile(
            "\\b(otp|code|verification|passcode|pin|login)\\b", Pattern.CASE_INSENSITIVE);
    private static final Pattern OTP_DIGITS_PATTERN = Pattern.compile("\\b(\\d{4,8})\\b");

    interface AutoAnnounceListener {
        void onNotificationAnnouncement(String summaryText);
    }

    static final class CapturedNotification {
        final String key;
        final String packageName;
        final String appName;
        final String title;
        final String text;
        final String otpCode;
        final long timestampMs;
        final Notification.Action replyAction;
        final RemoteInput remoteInput;

        CapturedNotification(
                String key,
                String packageName,
                String appName,
                String title,
                String text,
                String otpCode,
                long timestampMs,
                Notification.Action replyAction,
                RemoteInput remoteInput
        ) {
            this.key = key;
            this.packageName = packageName;
            this.appName = appName;
            this.title = title;
            this.text = text;
            this.otpCode = otpCode;
            this.timestampMs = timestampMs;
            this.replyAction = replyAction;
            this.remoteInput = remoteInput;
        }
    }

    private static final Object LOCK = new Object();
    private static final LinkedList<CapturedNotification> CACHE = new LinkedList<>();
    private static volatile boolean connected = false;
    private static volatile AutoAnnounceListener announceListener;
    private static volatile Runnable bridgeSyncListener;
    private static final java.util.Map<String, Long> RECENT_ANNOUNCE_STAMPS = new java.util.HashMap<>();

    static void setAutoAnnounceListener(AutoAnnounceListener listener) {
        announceListener = listener;
    }

    static void setBridgeSyncListener(Runnable listener) {
        bridgeSyncListener = listener;
    }

    static org.json.JSONArray exportRecentNotificationsJson(int limit) {
        org.json.JSONArray arr = new org.json.JSONArray();
        int maxCount = Math.max(1, Math.min(25, limit <= 0 ? 12 : limit));
        synchronized (LOCK) {
            int i = 0;
            for (CapturedNotification n : CACHE) {
                try {
                    arr.put(new org.json.JSONObject()
                            .put("app_name", n.appName)
                            .put("package", n.packageName)
                            .put("title", n.title)
                            .put("text", n.text)
                            .put("otp", n.otpCode)
                            .put("timestamp_ms", n.timestampMs)
                            .put("can_reply", n.replyAction != null));
                } catch (Exception ignored) {
                }
                i++;
                if (i >= maxCount) break;
            }
        }
        return arr;
    }

    static boolean isConnected() {
        return connected;
    }

    static boolean isNotificationAccessEnabled(Context context) {
        if (context == null) return false;
        if (connected) return true;
        try {
            String flat = Settings.Secure.getString(
                    context.getContentResolver(), "enabled_notification_listeners");
            if (flat == null || flat.isEmpty()) return false;
            ComponentName cn = new ComponentName(context, JarvisNotificationService.class);
            return flat.contains(cn.flattenToString()) || flat.contains(context.getPackageName());
        } catch (Exception ignored) {
            return false;
        }
    }

    static String openNotificationAccessSettings(Context context) {
        if (context == null) return "Unable to open notification settings.";
        try {
            Intent intent = Build.VERSION.SDK_INT >= 22
                    ? new Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS)
                    : new Intent("android.settings.ACTION_NOTIFICATION_LISTENER_SETTINGS");
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            context.startActivity(intent);
            return "Opened Notification Access settings. Turn ON 'J.A.R.V.I.S. Notification Reader' once so I can read messages and OTPs aloud.";
        } catch (Exception exc) {
            return "Couldn't open Notification Access settings: " + exc.getMessage();
        }
    }

    @Override
    public void onListenerConnected() {
        super.onListenerConnected();
        connected = true;
        try {
            StatusBarNotification[] active = getActiveNotifications();
            if (active != null) {
                for (StatusBarNotification sbn : active) {
                    recordNotification(sbn, false);
                }
            }
        } catch (Exception ignored) {
        }
    }

    @Override
    public void onListenerDisconnected() {
        connected = false;
        super.onListenerDisconnected();
    }

    @Override
    public void onNotificationPosted(StatusBarNotification sbn) {
        recordNotification(sbn, true);
    }

    private void recordNotification(StatusBarNotification sbn, boolean allowAnnounce) {
        if (sbn == null) return;
        String pkg = sbn.getPackageName();
        if (pkg == null || pkg.equals(getPackageName()) || "android".equals(pkg) || "com.android.systemui".equals(pkg)) {
            return;
        }
        Notification notif = sbn.getNotification();
        if (notif == null) return;
        boolean isCall = Build.VERSION.SDK_INT >= 21
                && (Notification.CATEGORY_CALL.equals(notif.category) || Notification.CATEGORY_MESSAGE.equals(notif.category));
        if ((notif.flags & Notification.FLAG_ONGOING_EVENT) != 0 && !isCall) {
            return;
        }
        if ((notif.flags & Notification.FLAG_GROUP_SUMMARY) != 0) {
            return;
        }

        Bundle extras = notif.extras;
        String title = "";
        String text = "";
        if (extras != null) {
            CharSequence ct = extras.getCharSequence(Notification.EXTRA_TITLE);
            if (ct == null) ct = extras.getCharSequence(Notification.EXTRA_CONVERSATION_TITLE);
            CharSequence cb = extras.getCharSequence(Notification.EXTRA_BIG_TEXT);
            if (cb == null) cb = extras.getCharSequence(Notification.EXTRA_TEXT);
            title = ct != null ? ct.toString().trim() : "";
            text = cb != null ? cb.toString().trim() : "";
        }
        if (title.isEmpty() && text.isEmpty()) return;

        String appName = resolveAppLabel(pkg);
        String otp = "";
        String combined = title + " " + text;
        if (OTP_HINT_PATTERN.matcher(combined).find()) {
            Matcher dm = OTP_DIGITS_PATTERN.matcher(text);
            if (dm.find()) otp = dm.group(1);
        }

        Notification.Action foundReplyAction = null;
        RemoteInput foundRemoteInput = null;
        if (Build.VERSION.SDK_INT >= 20 && notif.actions != null) {
            for (Notification.Action act : notif.actions) {
                if (act == null) continue;
                RemoteInput[] ris = act.getRemoteInputs();
                if (ris != null && ris.length > 0 && act.actionIntent != null) {
                    foundReplyAction = act;
                    foundRemoteInput = ris[0];
                    break;
                }
            }
        }

        String key = sbn.getKey() != null ? sbn.getKey() : (pkg + ":" + title);
        CapturedNotification entry = new CapturedNotification(
                key, pkg, appName, title, text, otp,
                sbn.getPostTime() > 0 ? sbn.getPostTime() : System.currentTimeMillis(),
                foundReplyAction, foundRemoteInput
        );

        synchronized (LOCK) {
            for (int i = CACHE.size() - 1; i >= 0; i--) {
                if (CACHE.get(i).key.equals(key)) {
                    CACHE.remove(i);
                }
            }
            CACHE.addFirst(entry);
            while (CACHE.size() > MAX_CACHED_NOTIFS) {
                CACHE.removeLast();
            }
        }

        Runnable syncCb = bridgeSyncListener;
        if (syncCb != null) {
            try { syncCb.run(); } catch (Exception ignored) {}
        }

        if (allowAnnounce) {
            SharedPreferences sp = getSharedPreferences(JarvisBackgroundService.PREFS_NAME, MODE_PRIVATE);
            boolean autoOn = sp.getBoolean(KEY_AUTO_ANNOUNCE_NOTIFS, false);
            AutoAnnounceListener listener = announceListener;
            if (autoOn && listener != null) {
                String dedupe = appName + "|" + title + "|" + text;
                long now = System.currentTimeMillis();
                Long prev = RECENT_ANNOUNCE_STAMPS.get(dedupe);
                if (prev == null || (now - prev) > 12000L) {
                    RECENT_ANNOUNCE_STAMPS.put(dedupe, now);
                    String spoken;
                    if (!otp.isEmpty()) {
                        spoken = "Heads up, " + appName + " code is " + otp + ".";
                    } else if (!title.isEmpty() && !text.isEmpty()) {
                        spoken = "New " + appName + " message from " + title + ": " + text;
                    } else {
                        spoken = "Notification from " + appName + ": " + (text.isEmpty() ? title : text);
                    }
                    if (spoken.length() > 180) spoken = spoken.substring(0, 177) + "...";
                    listener.onNotificationAnnouncement(spoken);
                }
            }
        }
    }

    private String resolveAppLabel(String pkg) {
        try {
            PackageManager pm = getPackageManager();
            CharSequence lbl = pm.getApplicationLabel(pm.getApplicationInfo(pkg, 0));
            if (lbl != null && lbl.length() > 0) return lbl.toString();
        } catch (Exception ignored) {
        }
        if (pkg.contains("whatsapp")) return "WhatsApp";
        if (pkg.contains("messaging") || pkg.contains("mms")) return "Messages";
        if (pkg.contains("gm")) return "Gmail";
        if (pkg.contains("dialer")) return "Phone";
        return pkg;
    }

    static String readRecentNotifications(Context context, String filter, int limit) {
        if (!isNotificationAccessEnabled(context)) {
            return "NOTIFICATION_ACCESS_DISABLED: Notification Reader access is turned off. "
                    + "Call open_notification_access and ask the user to enable 'J.A.R.V.I.S. Notification Reader' once.";
        }
        String q = filter == null ? "" : filter.trim().toLowerCase(Locale.US);
        boolean wantOtpOnly = "otp".equals(q) || "code".equals(q);
        int maxCount = Math.max(1, Math.min(12, limit <= 0 ? 5 : limit));

        List<CapturedNotification> matches = new ArrayList<>();
        synchronized (LOCK) {
            for (CapturedNotification item : CACHE) {
                if (wantOtpOnly && item.otpCode.isEmpty()) continue;
                if (!q.isEmpty() && !wantOtpOnly) {
                    String hay = (item.appName + " " + item.title + " " + item.text).toLowerCase(Locale.US);
                    if (!hay.contains(q)) continue;
                }
                matches.add(item);
                if (matches.size() >= maxCount) break;
            }
        }
        if (matches.isEmpty()) {
            return wantOtpOnly
                    ? "No recent OTP or verification codes found in notifications."
                    : (q.isEmpty() ? "No recent notifications right now." : "No recent notifications matching '" + filter + "'.");
        }

        SimpleDateFormat fmt = new SimpleDateFormat("hh:mm a", Locale.US);
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < matches.size(); i++) {
            CapturedNotification n = matches.get(i);
            sb.append(i + 1).append(". [").append(n.appName).append(" • ")
                    .append(fmt.format(new Date(n.timestampMs))).append("] ");
            if (!n.title.isEmpty()) sb.append(n.title).append(": ");
            sb.append(n.text);
            if (!n.otpCode.isEmpty()) sb.append(" (OTP: ").append(n.otpCode).append(")");
            if (n.replyAction != null) sb.append(" [quick-reply available]");
            if (i < matches.size() - 1) sb.append('\n');
        }
        return sb.toString();
    }

    static String replyToNotification(Context context, String targetSenderOrApp, String message) {
        if (!isNotificationAccessEnabled(context)) {
            return "Notification Reader access isn't enabled yet. Call open_notification_access first.";
        }
        String body = message == null ? "" : message.trim();
        if (body.isEmpty()) {
            return "Tell me what reply text to send.";
        }
        String q = targetSenderOrApp == null ? "" : targetSenderOrApp.trim().toLowerCase(Locale.US);

        CapturedNotification target = null;
        synchronized (LOCK) {
            for (CapturedNotification n : CACHE) {
                if (n.replyAction == null || n.remoteInput == null) continue;
                if (q.isEmpty()) {
                    target = n;
                    break;
                }
                String hay = (n.appName + " " + n.title + " " + n.text).toLowerCase(Locale.US);
                if (hay.contains(q)) {
                    target = n;
                    break;
                }
            }
        }
        if (target == null) {
            return q.isEmpty()
                    ? "No recent reply-capable message notification found."
                    : "Could not find a recent reply-capable notification matching '" + targetSenderOrApp + "'.";
        }
        if (Build.VERSION.SDK_INT < 20) {
            return "Direct notification replies require Android 5.0+.";
        }
        try {
            Intent replyIntent = new Intent();
            Bundle results = new Bundle();
            results.putCharSequence(target.remoteInput.getResultKey(), body);
            RemoteInput.addResultsToIntent(new RemoteInput[]{target.remoteInput}, replyIntent, results);
            target.replyAction.actionIntent.send(context, 0, replyIntent);
            return "Sent reply to " + (target.title.isEmpty() ? target.appName : target.title)
                    + " (" + target.appName + "): " + body;
        } catch (PendingIntent.CanceledException exc) {
            return "Notification reply expired — open " + target.appName + " directly to reply.";
        } catch (Exception exc) {
            return "Couldn't send notification reply: " + exc.getMessage();
        }
    }

    static String clearCapturedNotifications() {
        synchronized (LOCK) {
            CACHE.clear();
        }
        return "Cleared cached notifications.";
    }
}
