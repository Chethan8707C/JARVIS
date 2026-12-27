package com.jarvis.mobile;

import android.app.ActivityManager;
import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.DashPathEffect;
import android.graphics.Paint;
import android.graphics.RadialGradient;
import android.graphics.RectF;
import android.graphics.Shader;
import android.os.Build;
import android.os.SystemClock;
import android.util.AttributeSet;
import android.view.View;

/**
 * Custom holographic Arc Reactor view tuned for low-end / low-RAM Android devices:
 * zero per-frame allocations in onDraw and adaptive frame-rate throttling.
 */
public class ArcReactorView extends View {

    public enum State {
        STANDBY,
        LISTENING,
        THINKING,
        SPEAKING
    }

    private State state = State.STANDBY;
    private float targetAudioLevel = 0f;
    private float smoothAudioLevel = 0f;
    private boolean animationsPaused = false;
    private boolean lowPowerDevice = false;

    private float curR = 0f;
    private float curG = 240f;
    private float curB = 255f;
    private float curSpeed = 0.45f;

    private float angleOuter = 0f;
    private float angleMid = 0f;
    private float angleInner = 0f;
    private long lastFrameMs = SystemClock.uptimeMillis();

    private final Paint haloPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint ringPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint dashPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint barPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint coreFillPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint coreStrokePaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint textPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final RectF arcBounds = new RectF();
    private final DashPathEffect dashEffect = new DashPathEffect(new float[]{18f, 12f, 6f, 12f}, 0f);

    // Cached RadialGradient parameters to avoid per-frame object/array allocations.
    private final int[] haloColors = new int[3];
    private final float[] haloStops = new float[]{0f, 0.55f, 1f};
    private float cachedHaloSize = -1f;
    private int cachedHaloColorKey = 0;

    public ArcReactorView(Context context) {
        super(context);
        init(context);
    }

    public ArcReactorView(Context context, AttributeSet attrs) {
        super(context, attrs);
        init(context);
    }

    public ArcReactorView(Context context, AttributeSet attrs, int defStyleAttr) {
        super(context, attrs, defStyleAttr);
        init(context);
    }

    private void init(Context context) {
        ActivityManager am = (ActivityManager) context.getSystemService(Context.ACTIVITY_SERVICE);
        if (am != null) {
            boolean isLowRam = Build.VERSION.SDK_INT >= 19 && am.isLowRamDevice();
            ActivityManager.MemoryInfo mi = new ActivityManager.MemoryInfo();
            am.getMemoryInfo(mi);
            lowPowerDevice = isLowRam || mi.totalMem <= (2500L * 1024L * 1024L);
        }

        ringPaint.setStyle(Paint.Style.STROKE);
        ringPaint.setStrokeCap(Paint.Cap.ROUND);

        dashPaint.setStyle(Paint.Style.STROKE);
        dashPaint.setPathEffect(dashEffect);

        barPaint.setStyle(Paint.Style.STROKE);
        barPaint.setStrokeCap(Paint.Cap.ROUND);

        coreFillPaint.setStyle(Paint.Style.FILL);
        coreStrokePaint.setStyle(Paint.Style.STROKE);

        textPaint.setTextAlign(Paint.Align.CENTER);
        textPaint.setFakeBoldText(true);
    }

    public void setAnimationsPaused(boolean paused) {
        this.animationsPaused = paused;
        if (!paused) {
            lastFrameMs = SystemClock.uptimeMillis();
            postInvalidate();
        }
    }

    public void setState(State nextState) {
        this.state = nextState;
        if (nextState != State.SPEAKING && nextState != State.LISTENING) {
            this.targetAudioLevel = 0f;
        }
        invalidate();
    }

    public State getState() {
        return state;
    }

    public void setAudioLevel(float level) {
        this.targetAudioLevel = Math.max(0f, Math.min(1f, level));
    }

    private static float lerp(float a, float b, float t) {
        return a + (b - a) * t;
    }

    @Override
    protected void onVisibilityChanged(View changedView, int visibility) {
        super.onVisibilityChanged(changedView, visibility);
        if (visibility == VISIBLE && !animationsPaused) {
            lastFrameMs = SystemClock.uptimeMillis();
            postInvalidate();
        }
    }

    @Override
    protected void onDraw(Canvas canvas) {
        super.onDraw(canvas);

        long now = SystemClock.uptimeMillis();
        float dt = Math.min(0.08f, Math.max(0.001f, (now - lastFrameMs) / 1000f));
        lastFrameMs = now;

        float targetR = 0f;
        float targetG = 240f;
        float targetB = 255f;
        float targetSpeed = 0.45f;
        float pulseSpeed = 1.8f;
        String coreLabel = "CORE READY";

        if (state == State.LISTENING) {
            targetG = 255f;
            targetSpeed = 1.9f;
            pulseSpeed = 5.5f;
            coreLabel = "LISTENING";
        } else if (state == State.THINKING) {
            targetR = 255f;
            targetG = 174f;
            targetB = 0f;
            targetSpeed = 2.9f;
            pulseSpeed = 6.0f;
            coreLabel = "COMPUTING";
        } else if (state == State.SPEAKING) {
            targetSpeed = 1.5f;
            pulseSpeed = 4.5f;
            coreLabel = "SPEAKING";
        }

        float blend = Math.min(1f, dt * 7f);
        curR = lerp(curR, targetR, blend);
        curG = lerp(curG, targetG, blend);
        curB = lerp(curB, targetB, blend);
        curSpeed = lerp(curSpeed, targetSpeed, blend);
        smoothAudioLevel = lerp(smoothAudioLevel, targetAudioLevel, Math.min(1f, dt * 14f));

        angleOuter = (angleOuter + dt * 26f * curSpeed) % 360f;
        angleMid = (angleMid - dt * 42f * curSpeed) % 360f;
        angleInner = (angleInner + dt * 66f * curSpeed) % 360f;

        int w = getWidth();
        int h = getHeight();
        float cx = w / 2f;
        float cy = h / 2f;
        float size = Math.min(w, h);
        if (size <= 0f) {
            return;
        }
        float tSec = now / 1000f;
        float pulse = 0.5f + 0.5f * (float) Math.sin(tSec * pulseSpeed);
        float waveBoost = (state == State.SPEAKING || state == State.LISTENING) ? smoothAudioLevel : 0f;

        int r = Math.round(curR);
        int g = Math.round(curG);
        int b = Math.round(curB);

        // Cached radial halo shader (rebuilt only when quantized color/size changes).
        float haloR = size * 0.46f + waveBoost * (size * 0.035f);
        int quantAlpha = (int) ((65 + waveBoost * 55) / 8f) * 8;
        int colorKey = (quantAlpha << 24) | ((r & 0xF8) << 16) | ((g & 0xF8) << 8) | (b & 0xF8);
        if (Math.abs(haloR - cachedHaloSize) > 3f || colorKey != cachedHaloColorKey) {
            cachedHaloSize = haloR;
            cachedHaloColorKey = colorKey;
            haloColors[0] = Color.argb(quantAlpha, r, g, b);
            haloColors[1] = Color.argb(20, r, g, b);
            haloColors[2] = Color.TRANSPARENT;
            haloPaint.setShader(new RadialGradient(
                    cx, cy, Math.max(10f, haloR),
                    haloColors,
                    haloStops,
                    Shader.TileMode.CLAMP
            ));
        }
        canvas.drawCircle(cx, cy, haloR, haloPaint);

        // Audio-reactive perimeter bars (lighter bar count on low-RAM phones).
        int bars = lowPowerDevice ? 28 : 40;
        float baseWaveR = size * 0.415f;
        barPaint.setStrokeWidth(Math.max(2f, size * 0.008f));
        barPaint.setColor(Color.argb((int) (110 + waveBoost * 135), r, g, b));
        for (int i = 0; i < bars; i++) {
            double theta = (i / (double) bars) * Math.PI * 2.0 + Math.toRadians(angleOuter * 0.3);
            float harmonic = (float) (
                    Math.abs(Math.sin(theta * 5.0 + tSec * 7.5)) * 0.6
                            + Math.abs(Math.cos(theta * 9.0 - tSec * 11.0)) * 0.4
            );
            float barLen;
            if (state == State.SPEAKING) {
                barLen = size * (0.012f + waveBoost * 0.068f * harmonic);
            } else if (state == State.LISTENING) {
                barLen = size * (0.012f + (0.25f * pulse + waveBoost * 1.15f) * 0.06f * harmonic);
            } else {
                barLen = size * 0.01f;
            }
            float cos = (float) Math.cos(theta);
            float sin = (float) Math.sin(theta);
            canvas.drawLine(
                    cx + cos * baseWaveR,
                    cy + sin * baseWaveR,
                    cx + cos * (baseWaveR + barLen),
                    cy + sin * (baseWaveR + barLen),
                    barPaint
            );
        }

        // Ring 1: Outer segmented arcs
        float r1 = size * 0.37f;
        arcBounds.set(cx - r1, cy - r1, cx + r1, cy + r1);
        ringPaint.setStrokeWidth(Math.max(2.5f, size * 0.013f));
        ringPaint.setColor(Color.argb(195, r, g, b));
        for (int i = 0; i < 4; i++) {
            canvas.drawArc(arcBounds, angleOuter + i * 90f + 8f, 68f, false, ringPaint);
        }

        // Ring 2: Counter-rotating dashed telemetry circle
        float r2 = size * 0.31f;
        arcBounds.set(cx - r2, cy - r2, cx + r2, cy + r2);
        dashPaint.setStrokeWidth(Math.max(3.5f, size * 0.02f));
        dashPaint.setColor(Color.argb((int) (140 + pulse * 75), r, g, b));
        canvas.save();
        canvas.rotate(angleMid, cx, cy);
        canvas.drawOval(arcBounds, dashPaint);
        canvas.restore();

        // Ring 3: Inner turbine coils
        float r3 = size * 0.245f;
        arcBounds.set(cx - r3, cy - r3, cx + r3, cy + r3);
        ringPaint.setStrokeWidth(Math.max(2.5f, size * 0.014f));
        ringPaint.setColor(Color.argb(225, r, g, b));
        for (int i = 0; i < 10; i++) {
            canvas.drawArc(arcBounds, angleInner + i * 36f, 18f, false, ringPaint);
        }

        // Core boundary
        float coreR = size * (0.18f + pulse * 0.012f + waveBoost * 0.022f);
        coreFillPaint.setColor(Color.argb((int) (34 + pulse * 24 + waveBoost * 35), r, g, b));
        coreStrokePaint.setStrokeWidth(Math.max(2f, size * 0.011f));
        coreStrokePaint.setColor(Color.argb(240, r, g, b));
        canvas.drawCircle(cx, cy, coreR, coreFillPaint);
        canvas.drawCircle(cx, cy, coreR, coreStrokePaint);

        // Center text readout
        textPaint.setColor(Color.rgb(212, 250, 255));
        textPaint.setTextSize(size * 0.048f);
        Paint.FontMetrics fm = textPaint.getFontMetrics();
        float textY = cy - (fm.ascent + fm.descent) / 2f;
        canvas.drawText(coreLabel, cx, textY, textPaint);

        if (!animationsPaused && getVisibility() == VISIBLE) {
            long frameDelayMs;
            if (lowPowerDevice) {
                frameDelayMs = (state == State.STANDBY) ? 55L : 33L;
            } else {
                frameDelayMs = (state == State.STANDBY) ? 33L : 16L;
            }
            postInvalidateDelayed(frameDelayMs);
        }
    }
}
