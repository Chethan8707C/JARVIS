package com.jarvis.mobile;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.media.AudioAttributes;
import android.media.MediaPlayer;
import android.media.RingtoneManager;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;

/**
 * Receives Android AlarmManager wall-clock triggers and system boot/time broadcasts
 * so J.A.R.V.I.S. daily/once alarms persist and fire reliably.
 */
public class JarvisAlarmReceiver extends BroadcastReceiver {

    public static final String ACTION_ALARM_FIRED = "com.jarvis.mobile.ACTION_ALARM_FIRED";
    public static final String ACTION_ALARM_ALERT_UI = "com.jarvis.mobile.ACTION_ALARM_ALERT_UI";
    public static final String EXTRA_ALARM_ID = "alarm_id";
    public static final String EXTRA_ALARM_LABEL = "alarm_label";
    private static final String CHANNEL_ALARMS = "jarvis_alarms_ch";

    @Override
    public void onReceive(Context context, Intent intent) {
        if (context == null || intent == null) return;
        String action = intent.getAction();

        if (Intent.ACTION_BOOT_COMPLETED.equals(action)
                || Intent.ACTION_MY_PACKAGE_REPLACED.equals(action)
                || Intent.ACTION_TIME_CHANGED.equals(action)
                || Intent.ACTION_TIMEZONE_CHANGED.equals(action)) {
            JarvisRoutineAlarmStore.rescheduleAllEnabledAlarms(context);
            return;
        }

        if (ACTION_ALARM_FIRED.equals(action)) {
            int alarmId = intent.getIntExtra(EXTRA_ALARM_ID, -1);
            String label = intent.getStringExtra(EXTRA_ALARM_LABEL);
            JarvisRoutineAlarmStore.AlarmItem fired = JarvisRoutineAlarmStore.handleAlarmFired(context, alarmId);
            if ((label == null || label.trim().isEmpty()) && fired != null) {
                label = fired.label;
            }
            if (label == null || label.trim().isEmpty()) {
                label = "Alarm";
            }

            postAlarmNotification(context, alarmId, label);
            playBriefChime(context);

            Intent uiBroadcast = new Intent(ACTION_ALARM_ALERT_UI);
            uiBroadcast.setPackage(context.getPackageName());
            uiBroadcast.putExtra(EXTRA_ALARM_LABEL, label);
            context.sendBroadcast(uiBroadcast);
        }
    }

    private void postAlarmNotification(Context context, int alarmId, String label) {
        NotificationManager nm = (NotificationManager) context.getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm == null) return;

        Uri soundUri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM);
        if (soundUri == null) {
            soundUri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION);
        }

        if (Build.VERSION.SDK_INT >= 26) {
            NotificationChannel ch = new NotificationChannel(
                    CHANNEL_ALARMS,
                    "J.A.R.V.I.S. Clock Alarms",
                    NotificationManager.IMPORTANCE_HIGH
            );
            ch.setDescription("Scheduled wall-clock and daily recurring alarms");
            if (soundUri != null) {
                ch.setSound(soundUri, new AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_ALARM)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                        .build());
            }
            nm.createNotificationChannel(ch);
        }

        Intent openIntent = new Intent(context, MainActivity.class);
        openIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        openIntent.putExtra(EXTRA_ALARM_LABEL, label);
        int piFlags = Build.VERSION.SDK_INT >= 23
                ? (PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE)
                : PendingIntent.FLAG_UPDATE_CURRENT;
        PendingIntent openPi = PendingIntent.getActivity(context, 4200 + Math.max(0, alarmId), openIntent, piFlags);

        Notification.Builder b = Build.VERSION.SDK_INT >= 26
                ? new Notification.Builder(context, CHANNEL_ALARMS)
                : new Notification.Builder(context);
        b.setSmallIcon(R.drawable.ic_jarvis_notif)
                .setContentTitle("J.A.R.V.I.S. Alarm")
                .setContentText(label)
                .setAutoCancel(true)
                .setContentIntent(openPi);
        if (Build.VERSION.SDK_INT < 26) {
            b.setPriority(Notification.PRIORITY_HIGH);
            if (soundUri != null) b.setSound(soundUri);
        }
        try {
            nm.notify(5000 + Math.max(0, alarmId), b.build());
        } catch (SecurityException ignored) {
        }
    }

    private void playBriefChime(Context context) {
        Uri uri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM);
        if (uri == null) uri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION);
        if (uri == null) return;
        try {
            MediaPlayer mp = new MediaPlayer();
            if (Build.VERSION.SDK_INT >= 21) {
                mp.setAudioAttributes(new AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_ALARM)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                        .build());
            }
            mp.setDataSource(context.getApplicationContext(), uri);
            mp.setLooping(false);
            mp.prepare();
            mp.start();
            new Handler(Looper.getMainLooper()).postDelayed(() -> {
                try {
                    if (mp.isPlaying()) mp.stop();
                    mp.release();
                } catch (Exception ignored) {
                }
            }, 4500L);
        } catch (Exception ignored) {
        }
    }
}
