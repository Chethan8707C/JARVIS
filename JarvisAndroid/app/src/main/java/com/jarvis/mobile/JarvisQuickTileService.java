package com.jarvis.mobile;

import android.Manifest;
import android.annotation.TargetApi;
import android.app.PendingIntent;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;
import android.service.quicksettings.Tile;
import android.service.quicksettings.TileService;

/**
 * Android 7.0+ Quick Settings tile to trigger or toggle J.A.R.V.I.S. listening from any app.
 */
@TargetApi(Build.VERSION_CODES.N)
public class JarvisQuickTileService extends TileService {

    @Override
    public void onStartListening() {
        super.onStartListening();
        Tile tile = getQsTile();
        if (tile == null) return;
        boolean running = JarvisBackgroundService.isRunning();
        tile.setState(running ? Tile.STATE_ACTIVE : Tile.STATE_INACTIVE);
        if (Build.VERSION.SDK_INT >= 29) {
            tile.setSubtitle(running ? "Listening" : "Tap to Talk");
        }
        tile.updateTile();
    }

    @Override
    public void onClick() {
        super.onClick();
        boolean hasMic = Build.VERSION.SDK_INT < 23
                || checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED;

        if (hasMic) {
            getSharedPreferences(JarvisBackgroundService.PREFS_NAME, MODE_PRIVATE)
                    .edit()
                    .putBoolean(JarvisBackgroundService.KEY_BG_SERVICE, true)
                    .apply();
            JarvisBackgroundService.startOrUpdate(
                    this, JarvisBackgroundService.ACTION_LISTEN_NOW, false);
            Tile tile = getQsTile();
            if (tile != null) {
                tile.setState(Tile.STATE_ACTIVE);
                if (Build.VERSION.SDK_INT >= 29) {
                    tile.setSubtitle("Listening");
                }
                tile.updateTile();
            }
            return;
        }

        Intent intent = new Intent(this, MainActivity.class);
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        if (Build.VERSION.SDK_INT >= 34) {
            PendingIntent pi = PendingIntent.getActivity(
                    this, 21, intent, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
            startActivityAndCollapse(pi);
        } else {
            startActivityAndCollapse(intent);
        }
    }
}
