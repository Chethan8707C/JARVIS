package com.jarvis.mobile;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.ImageFormat;
import android.graphics.SurfaceTexture;
import android.graphics.drawable.GradientDrawable;
import android.hardware.camera2.CameraAccessException;
import android.hardware.camera2.CameraCaptureSession;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraDevice;
import android.hardware.camera2.CameraManager;
import android.hardware.camera2.CaptureRequest;
import android.hardware.camera2.params.StreamConfigurationMap;
import android.media.Image;
import android.media.ImageReader;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.SystemClock;
import android.util.Size;
import android.view.Gravity;
import android.view.Surface;
import android.view.TextureView;
import android.view.View;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;

import com.google.zxing.BinaryBitmap;
import com.google.zxing.PlanarYUVLuminanceSource;
import com.google.zxing.Result;
import com.google.zxing.common.HybridBinarizer;
import com.google.zxing.qrcode.QRCodeReader;

import java.nio.ByteBuffer;
import java.util.Arrays;
import java.util.Locale;

/**
 * In-app Camera2 + ZXing QR code scanner for pairing with J.A.R.V.I.S. laptop HUD.
 */
public class QrScannerActivity extends Activity {

    static final String EXTRA_QR_TEXT = "extra_qr_text";
    private static final int REQ_CAMERA = 301;

    private TextureView textureView;
    private TextView hintView;
    private HandlerThread bgThread;
    private Handler bgHandler;
    private CameraDevice cameraDevice;
    private CameraCaptureSession captureSession;
    private ImageReader imageReader;
    private final QRCodeReader qrReader = new QRCodeReader();
    private volatile boolean finishedScan = false;
    private long lastDecodeMs = 0L;
    private int scanWidth = 640;
    private int scanHeight = 480;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.parseColor("#050A14"));

        textureView = new TextureView(this);
        root.addView(textureView, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT));

        // Viewfinder reticle
        View reticle = new View(this);
        GradientDrawable boxBg = new GradientDrawable();
        boxBg.setColor(Color.TRANSPARENT);
        boxBg.setStroke(6, Color.parseColor("#00F0FF"));
        boxBg.setCornerRadius(18f);
        reticle.setBackground(boxBg);
        int sizePx = Math.round(240f * getResources().getDisplayMetrics().density);
        FrameLayout.LayoutParams retLp = new FrameLayout.LayoutParams(sizePx, sizePx, Gravity.CENTER);
        root.addView(reticle, retLp);

        // Top prompt
        hintView = new TextView(this);
        hintView.setText("POINT CAMERA AT J.A.R.V.I.S. LAPTOP QR CODE");
        hintView.setTextColor(Color.parseColor("#00F0FF"));
        hintView.setTextSize(13f);
        hintView.setGravity(Gravity.CENTER);
        hintView.setBackgroundColor(Color.parseColor("#AA050A14"));
        hintView.setPadding(24, 36, 24, 24);
        root.addView(hintView, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.WRAP_CONTENT,
                Gravity.TOP));

        // Bottom controls
        LinearLayout bar = new LinearLayout(this);
        bar.setOrientation(LinearLayout.HORIZONTAL);
        bar.setGravity(Gravity.CENTER);
        bar.setBackgroundColor(Color.parseColor("#CC050A14"));
        bar.setPadding(24, 24, 24, 32);

        Button btnPaste = new Button(this);
        btnPaste.setText("PASTE QR URI");
        btnPaste.setTextColor(Color.parseColor("#00F0FF"));
        btnPaste.setBackgroundColor(Color.parseColor("#2400F0FF"));
        btnPaste.setOnClickListener(v -> promptPasteUri());

        Button btnCancel = new Button(this);
        btnCancel.setText("CANCEL");
        btnCancel.setTextColor(Color.parseColor("#FFAE00"));
        btnCancel.setBackgroundColor(Color.parseColor("#24FFAE00"));
        btnCancel.setOnClickListener(v -> {
            setResult(RESULT_CANCELED);
            finish();
        });

        LinearLayout.LayoutParams bLp = new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f);
        bLp.setMargins(8, 0, 8, 0);
        bar.addView(btnPaste, bLp);
        bar.addView(btnCancel, bLp);
        root.addView(bar, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.WRAP_CONTENT,
                Gravity.BOTTOM));

        setContentView(root);
    }

    private void promptPasteUri() {
        EditText et = new EditText(this);
        et.setHint("jarvis://pair?host=...");
        new AlertDialog.Builder(this)
                .setTitle("Paste Pairing Link")
                .setView(et)
                .setPositiveButton("PAIR", (d, w) -> {
                    String txt = et.getText() != null ? et.getText().toString().trim() : "";
                    if (!txt.isEmpty()) {
                        deliverQrResult(txt);
                    }
                })
                .setNegativeButton("CANCEL", null)
                .show();
    }

    @Override
    protected void onResume() {
        super.onResume();
        startBackgroundThread();
        if (Build.VERSION.SDK_INT >= 23
                && checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.CAMERA}, REQ_CAMERA);
            return;
        }
        if (textureView.isAvailable()) {
            openCameraPreview(textureView.getWidth(), textureView.getHeight());
        } else {
            textureView.setSurfaceTextureListener(surfaceListener);
        }
    }

    @Override
    protected void onPause() {
        closeCamera();
        stopBackgroundThread();
        super.onPause();
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode == REQ_CAMERA) {
            if (grantResults.length > 0 && grantResults[0] == PackageManager.PERMISSION_GRANTED) {
                if (textureView.isAvailable()) {
                    openCameraPreview(textureView.getWidth(), textureView.getHeight());
                } else {
                    textureView.setSurfaceTextureListener(surfaceListener);
                }
            } else if (hintView != null) {
                hintView.setText("CAMERA PERMISSION DENIED — TAP PASTE QR URI BELOW");
            }
        }
    }

    private final TextureView.SurfaceTextureListener surfaceListener = new TextureView.SurfaceTextureListener() {
        @Override
        public void onSurfaceTextureAvailable(SurfaceTexture surface, int width, int height) {
            openCameraPreview(width, height);
        }
        @Override public void onSurfaceTextureSizeChanged(SurfaceTexture surface, int width, int height) {}
        @Override public boolean onSurfaceTextureDestroyed(SurfaceTexture surface) { return true; }
        @Override public void onSurfaceTextureUpdated(SurfaceTexture surface) {}
    };

    private void startBackgroundThread() {
        if (bgThread != null) return;
        bgThread = new HandlerThread("jarvis-qr-cam");
        bgThread.start();
        bgHandler = new Handler(bgThread.getLooper());
    }

    private void stopBackgroundThread() {
        if (bgThread != null) {
            bgThread.quitSafely();
            try { bgThread.join(600); } catch (InterruptedException ignored) {}
            bgThread = null;
            bgHandler = null;
        }
    }

    @SuppressWarnings("MissingPermission")
    private void openCameraPreview(int viewW, int viewH) {
        if (finishedScan || cameraDevice != null) return;
        CameraManager mgr = (CameraManager) getSystemService(Context.CAMERA_SERVICE);
        if (mgr == null) return;
        try {
            String chosenId = null;
            Size chosenSize = new Size(640, 480);
            for (String cid : mgr.getCameraIdList()) {
                CameraCharacteristics cc = mgr.getCameraCharacteristics(cid);
                Integer facing = cc.get(CameraCharacteristics.LENS_FACING);
                if (facing != null && facing == CameraCharacteristics.LENS_FACING_BACK) {
                    chosenId = cid;
                    chosenSize = pickPreviewSize(cc);
                    break;
                }
            }
            if (chosenId == null) {
                String[] all = mgr.getCameraIdList();
                if (all.length == 0) {
                    if (hintView != null) hintView.setText("NO CAMERA FOUND — USE PASTE QR URI BELOW");
                    return;
                }
                chosenId = all[0];
                chosenSize = pickPreviewSize(mgr.getCameraCharacteristics(chosenId));
            }
            scanWidth = chosenSize.getWidth();
            scanHeight = chosenSize.getHeight();
            imageReader = ImageReader.newInstance(scanWidth, scanHeight, ImageFormat.YUV_420_888, 2);
            imageReader.setOnImageAvailableListener(onFrameListener, bgHandler);

            mgr.openCamera(chosenId, new CameraDevice.StateCallback() {
                @Override
                public void onOpened(CameraDevice cam) {
                    cameraDevice = cam;
                    startPreviewSession();
                }
                @Override
                public void onDisconnected(CameraDevice cam) {
                    cam.close();
                    cameraDevice = null;
                }
                @Override
                public void onError(CameraDevice cam, int error) {
                    cam.close();
                    cameraDevice = null;
                }
            }, bgHandler);
        } catch (CameraAccessException | SecurityException exc) {
            if (hintView != null) {
                hintView.setText("CAMERA ERROR: " + exc.getMessage());
            }
        }
    }

    private static Size pickPreviewSize(CameraCharacteristics cc) {
        StreamConfigurationMap map = cc.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP);
        if (map == null) return new Size(640, 480);
        Size[] sizes = map.getOutputSizes(ImageFormat.YUV_420_888);
        if (sizes == null || sizes.length == 0) return new Size(640, 480);
        Size best = sizes[0];
        int bestDiff = Integer.MAX_VALUE;
        for (Size s : sizes) {
            if (s.getWidth() > 1280 || s.getHeight() > 960) continue;
            int diff = Math.abs(s.getWidth() - 640) + Math.abs(s.getHeight() - 480);
            if (diff < bestDiff) {
                bestDiff = diff;
                best = s;
            }
        }
        return best;
    }

    private void startPreviewSession() {
        if (cameraDevice == null || imageReader == null || !textureView.isAvailable()) return;
        try {
            SurfaceTexture st = textureView.getSurfaceTexture();
            st.setDefaultBufferSize(scanWidth, scanHeight);
            Surface previewSurface = new Surface(st);
            final CaptureRequest.Builder req = cameraDevice.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW);
            req.addTarget(previewSurface);
            req.addTarget(imageReader.getSurface());
            req.set(CaptureRequest.CONTROL_AF_MODE, CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_PICTURE);

            cameraDevice.createCaptureSession(
                    Arrays.asList(previewSurface, imageReader.getSurface()),
                    new CameraCaptureSession.StateCallback() {
                        @Override
                        public void onConfigured(CameraCaptureSession session) {
                            if (cameraDevice == null) return;
                            captureSession = session;
                            try {
                                session.setRepeatingRequest(req.build(), null, bgHandler);
                            } catch (CameraAccessException ignored) {}
                        }
                        @Override public void onConfigureFailed(CameraCaptureSession session) {}
                    },
                    bgHandler);
        } catch (CameraAccessException ignored) {}
    }

    private final ImageReader.OnImageAvailableListener onFrameListener = reader -> {
        Image img = null;
        try {
            img = reader.acquireLatestImage();
            if (img == null || finishedScan) return;
            long now = SystemClock.elapsedRealtime();
            if (now - lastDecodeMs < 180L) return;
            lastDecodeMs = now;

            int w = img.getWidth();
            int h = img.getHeight();
            Image.Plane yPlane = img.getPlanes()[0];
            ByteBuffer buf = yPlane.getBuffer();
            int rowStride = yPlane.getRowStride();
            byte[] lum = new byte[w * h];
            if (rowStride == w) {
                buf.get(lum, 0, Math.min(buf.remaining(), lum.length));
            } else {
                byte[] rowBuf = new byte[rowStride];
                for (int r = 0; r < h; r++) {
                    int toRead = Math.min(rowStride, buf.remaining());
                    if (toRead <= 0) break;
                    buf.get(rowBuf, 0, toRead);
                    System.arraycopy(rowBuf, 0, lum, r * w, Math.min(w, toRead));
                }
            }

            PlanarYUVLuminanceSource src = new PlanarYUVLuminanceSource(lum, w, h, 0, 0, w, h, false);
            BinaryBitmap bitmap = new BinaryBitmap(new HybridBinarizer(src));
            Result res = qrReader.decode(bitmap);
            if (res != null && res.getText() != null) {
                String txt = res.getText().trim();
                if (txt.toLowerCase(Locale.US).startsWith("jarvis://pair")) {
                    deliverQrResult(txt);
                }
            }
        } catch (com.google.zxing.ReaderException ignored) {
        } catch (Exception ignored) {
        } finally {
            if (img != null) img.close();
            qrReader.reset();
        }
    };

    private void deliverQrResult(String qrText) {
        if (finishedScan) return;
        finishedScan = true;
        runOnUiThread(() -> {
            Intent res = new Intent();
            res.putExtra(EXTRA_QR_TEXT, qrText);
            setResult(RESULT_OK, res);
            finish();
        });
    }

    private void closeCamera() {
        try {
            if (captureSession != null) {
                captureSession.close();
                captureSession = null;
            }
        } catch (Exception ignored) {}
        try {
            if (cameraDevice != null) {
                cameraDevice.close();
                cameraDevice = null;
            }
        } catch (Exception ignored) {}
        try {
            if (imageReader != null) {
                imageReader.close();
                imageReader = null;
            }
        } catch (Exception ignored) {}
    }
}
