package com.jarvis.mobile;

import android.accessibilityservice.AccessibilityService;
import android.accessibilityservice.GestureDescription;
import android.graphics.Path;
import android.graphics.Rect;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.util.DisplayMetrics;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/**
 * Lightweight Android AccessibilityService enabling J.A.R.V.I.S. to inspect open app screens,
 * tap UI elements, type text into fields, scroll, and press navigation buttons cleanly.
 */
public class JarvisAccessibilityService extends AccessibilityService {

    private static final int MAX_SCAN_DEPTH = 18;
    private static final int MAX_SCAN_NODES = 75;
    private static volatile JarvisAccessibilityService activeInstance;

    public static JarvisAccessibilityService getInstance() {
        return activeInstance;
    }

    public static boolean isConnected() {
        return activeInstance != null;
    }

    public String getActivePackageName() {
        try {
            AccessibilityNodeInfo root = getRootInActiveWindow();
            if (root != null && root.getPackageName() != null) {
                return root.getPackageName().toString();
            }
        } catch (Exception ignored) {
        }
        return "";
    }

    @Override
    protected void onServiceConnected() {
        super.onServiceConnected();
        activeInstance = this;
    }

    @Override
    public boolean onUnbind(android.content.Intent intent) {
        activeInstance = null;
        return super.onUnbind(intent);
    }

    @Override
    public void onDestroy() {
        activeInstance = null;
        super.onDestroy();
    }

    @Override
    public void onAccessibilityEvent(AccessibilityEvent event) {
        // On-demand root window inspection keeps idle overhead near zero.
    }

    @Override
    public void onInterrupt() {}

    public String inspectScreenUi(String query) {
        AccessibilityNodeInfo root = getRootInActiveWindow();
        if (root == null) {
            return "Unable to read the active app screen right now.";
        }
        String pkg = root.getPackageName() != null ? root.getPackageName().toString() : "unknown";
        List<NodeSnapshot> nodes = collectVisibleNodes(root);
        String needle = query == null ? "" : query.trim().toLowerCase(Locale.US);

        List<NodeSnapshot> chosen = new ArrayList<>();
        if (!needle.isEmpty()) {
            for (NodeSnapshot n : nodes) {
                if (n.label.toLowerCase(Locale.US).contains(needle)) {
                    chosen.add(n);
                }
            }
        }
        if (chosen.isEmpty()) {
            chosen.addAll(nodes);
        }

        StringBuilder sb = new StringBuilder();
        sb.append("Active package: ").append(pkg).append('\n');
        int limit = Math.min(40, chosen.size());
        for (int i = 0; i < limit; i++) {
            NodeSnapshot n = chosen.get(i);
            sb.append("- [").append(n.shortType).append("] \"")
                    .append(n.label.isEmpty() ? "(unlabeled)" : truncate(n.label, 55))
                    .append("\" at (").append(n.cx).append(", ").append(n.cy).append(')');
            if (n.editable) sb.append(" [editable]");
            else if (n.clickable) sb.append(" [clickable]");
            sb.append('\n');
        }
        if (limit == 0) {
            sb.append("No readable controls detected cleanly.");
        }
        return sb.toString().trim();
    }

    public String clickElementByText(String elementText) {
        String needle = elementText == null ? "" : elementText.trim().toLowerCase(Locale.US);
        if (needle.isEmpty()) {
            return "Specify which button or text element to tap.";
        }
        AccessibilityNodeInfo root = getRootInActiveWindow();
        if (root == null) {
            return "No active screen available to tap.";
        }
        List<NodeSnapshot> nodes = collectVisibleNodes(root);
        NodeSnapshot exact = null;
        NodeSnapshot partial = null;
        NodeSnapshot editOnly = null;

        String rawTrim = elementText.trim();
        String normDigits = rawTrim.matches(".*[a-zA-Z].*") ? "" : rawTrim.replaceAll("\\D", "");
        String tail10 = normDigits.length() >= 10 ? normDigits.substring(normDigits.length() - 10) : normDigits;

        for (NodeSnapshot n : nodes) {
            String low = n.label.toLowerCase(Locale.US);
            if (low.isEmpty()) continue;
            boolean digitMatch = !tail10.isEmpty() && tail10.length() >= 7
                    && n.label.replaceAll("\\D", "").contains(tail10);
            if (n.editable) {
                if (editOnly == null && (low.equals(needle) || low.contains(needle) || digitMatch)) {
                    editOnly = n;
                }
                continue;
            }
            if (low.equals(needle)) {
                if (exact == null || (!exact.clickable && n.clickable)) {
                    exact = n;
                }
            } else if (low.contains(needle) || digitMatch) {
                if (partial == null || (!partial.clickable && n.clickable)) {
                    partial = n;
                }
            }
        }
        NodeSnapshot target = exact != null ? exact : partial;
        if (target == null) {
            if (editOnly != null) {
                return "WARNING: Only found editable input box containing '" + elementText
                        + "' — did not tap the search box itself. Use inspect_screen_ui() or scroll_app_screen() to locate the actual result row.";
            }
            return "Could not find '" + elementText + "' on screen. Try inspect_screen_ui() or scroll_app_screen().";
        }

        boolean clicked = performClickUpTree(target.node);
        if (!clicked && Build.VERSION.SDK_INT >= 24) {
            clicked = performTapGesture(target.cx, target.cy);
        }
        if (clicked) {
            return "Tapped '" + truncate(target.label, 45) + "' at (" + target.cx + ", " + target.cy + ").";
        }
        return "Found '" + truncate(target.label, 45) + "' at (" + target.cx + ", " + target.cy + "), but click did not register.";
    }

    public String verifyScreenContains(String expectedText) {
        String raw = expectedText == null ? "" : expectedText.trim();
        if (raw.isEmpty()) {
            return "Specify expected text to verify on screen.";
        }
        AccessibilityNodeInfo root = getRootInActiveWindow();
        if (root == null) {
            return "NOT_VERIFIED: No active window available.";
        }
        String normDigits = raw.matches(".*[a-zA-Z].*") ? "" : raw.replaceAll("\\D", "");
        String tail10 = normDigits.length() >= 10 ? normDigits.substring(normDigits.length() - 10) : normDigits;
        String needle = raw.toLowerCase(Locale.US);

        for (NodeSnapshot n : collectVisibleNodes(root)) {
            if (n.editable || n.label.isEmpty()) continue;
            if (!tail10.isEmpty() && tail10.length() >= 7) {
                String candDigits = n.label.replaceAll("\\D", "");
                if (candDigits.contains(tail10)) {
                    return "VERIFIED: Found '" + raw + "' visible on screen ('" + truncate(n.label, 45) + "').";
                }
            }
            if (n.label.toLowerCase(Locale.US).contains(needle)) {
                return "VERIFIED: Found '" + raw + "' visible on screen ('" + truncate(n.label, 45) + "').";
            }
        }
        return "NOT_VERIFIED: '" + raw + "' is NOT visibly open outside input boxes on screen — STOP before typing or sending anything to the wrong chat or page!";
    }

    public String clickHeaderOrSendButton(String kind) {
        AccessibilityNodeInfo root = getRootInActiveWindow();
        if (root == null) return "";
        DisplayMetrics dm = getResources().getDisplayMetrics();
        int screenH = dm.heightPixels;
        for (NodeSnapshot n : collectVisibleNodes(root)) {
            String low = n.label.toLowerCase(Locale.US);
            if ("send".equals(kind) && !n.editable && n.cy >= screenH * 0.40f && (low.equals("send") || low.equals("send message"))) {
                boolean ok = performClickUpTree(n.node);
                if (!ok && Build.VERSION.SDK_INT >= 24) ok = performTapGesture(n.cx, n.cy);
                if (ok) return "SENT";
            }
        }
        return "";
    }

    public String readTopHeaderSummary() {
        AccessibilityNodeInfo root = getRootInActiveWindow();
        if (root == null) return "";
        DisplayMetrics dm = getResources().getDisplayMetrics();
        int maxTopY = Math.max(260, (int) (dm.heightPixels * 0.24f));
        StringBuilder sb = new StringBuilder();
        for (NodeSnapshot n : collectVisibleNodes(root)) {
            if (!n.editable && n.cy <= maxTopY && !n.label.isEmpty()) {
                if (sb.length() > 0) sb.append(" | ");
                sb.append(n.label);
            }
        }
        return sb.toString();
    }

    public boolean hasScreenErrorPhrase() {
        AccessibilityNodeInfo root = getRootInActiveWindow();
        if (root == null) return false;
        for (NodeSnapshot n : collectVisibleNodes(root)) {
            String low = n.label.toLowerCase(Locale.US);
            if (low.contains("isn't on whatsapp") || low.contains("not on whatsapp")
                    || low.contains("shared via url is invalid") || low.contains("couldn't find")) {
                return true;
            }
        }
        return false;
    }

    public String tapCoordinates(int x, int y) {
        if (Build.VERSION.SDK_INT < 24) {
            return "Coordinate tapping requires Android 7.0+ (API 24); use tap_ui_element with the button name instead.";
        }
        boolean ok = performTapGesture(x, y);
        return ok
                ? "Tapped screen at (" + x + ", " + y + ")."
                : "Tap gesture at (" + x + ", " + y + ") was cancelled.";
    }

    public String typeTextInField(String text, String fieldHint, boolean submit) {
        AccessibilityNodeInfo root = getRootInActiveWindow();
        if (root == null) {
            return "No active screen available for typing.";
        }
        List<NodeSnapshot> nodes = collectVisibleNodes(root);
        String hint = fieldHint == null ? "" : fieldHint.trim().toLowerCase(Locale.US);

        AccessibilityNodeInfo targetNode = null;
        AccessibilityNodeInfo focusedEditable = null;
        AccessibilityNodeInfo firstEditable = null;

        for (NodeSnapshot n : nodes) {
            if (!n.editable) continue;
            if (firstEditable == null) firstEditable = n.node;
            if (n.node.isFocused() && focusedEditable == null) focusedEditable = n.node;
            if (!hint.isEmpty() && n.label.toLowerCase(Locale.US).contains(hint)) {
                targetNode = n.node;
                break;
            }
        }
        if (targetNode == null) {
            targetNode = focusedEditable != null ? focusedEditable : firstEditable;
        }
        if (targetNode == null) {
            return "Could not find an editable text box on screen. Tap the search/input box first with tap_ui_element().";
        }

        targetNode.performAction(AccessibilityNodeInfo.ACTION_FOCUS);
        targetNode.performAction(AccessibilityNodeInfo.ACTION_CLICK);

        Bundle args = new Bundle();
        args.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text == null ? "" : text);
        boolean ok = targetNode.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args);
        if (!ok) {
            return "Could not enter text into that input field.";
        }

        if (submit) {
            try {
                Thread.sleep(160L);
            } catch (InterruptedException ignored) {
            }
            boolean submitted = false;
            if (Build.VERSION.SDK_INT >= 30) {
                submitted = targetNode.performAction(AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.getId());
            }
            if (!submitted) {
                AccessibilityNodeInfo refreshed = getRootInActiveWindow();
                if (refreshed != null) {
                    String[] submitWords = {"search", "send", "go", "submit", "done"};
                    for (NodeSnapshot cand : collectVisibleNodes(refreshed)) {
                        if (!cand.clickable && !cand.shortType.contains("Button")) continue;
                        String low = cand.label.toLowerCase(Locale.US);
                        for (String sw : submitWords) {
                            if (low.equals(sw) || low.contains(sw)) {
                                if (performClickUpTree(cand.node)) {
                                    submitted = true;
                                    break;
                                }
                            }
                        }
                        if (submitted) break;
                    }
                }
            }
        }
        return "Typed '" + truncate(text == null ? "" : text, 50) + "'" + (submit ? " and submitted." : ".");
    }

    public String scrollScreen(String direction) {
        boolean forward = direction == null || !"up".equalsIgnoreCase(direction.trim());
        AccessibilityNodeInfo root = getRootInActiveWindow();
        if (root != null) {
            AccessibilityNodeInfo scrollable = findScrollableNode(root, 0);
            if (scrollable != null) {
                int act = forward
                        ? AccessibilityNodeInfo.ACTION_SCROLL_FORWARD
                        : AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD;
                if (scrollable.performAction(act)) {
                    return "Scrolled " + (forward ? "down" : "up") + ".";
                }
            }
        }
        if (Build.VERSION.SDK_INT >= 24 && performSwipeGesture(forward)) {
            return "Swiped " + (forward ? "down" : "up") + ".";
        }
        return "Could not scroll this screen.";
    }

    public String pressNavAction(String action) {
        String key = action == null ? "back" : action.trim().toLowerCase(Locale.US);
        int code;
        if ("home".equals(key)) {
            code = GLOBAL_ACTION_HOME;
        } else if ("recents".equals(key) || "recent".equals(key)) {
            code = GLOBAL_ACTION_RECENTS;
        } else if ("notifications".equals(key) || "notification".equals(key)) {
            code = GLOBAL_ACTION_NOTIFICATIONS;
        } else {
            code = GLOBAL_ACTION_BACK;
            key = "back";
        }
        boolean ok = performGlobalAction(code);
        return ok ? "Pressed " + key + " button." : "Could not trigger " + key + ".";
    }

    private static boolean performClickUpTree(AccessibilityNodeInfo start) {
        AccessibilityNodeInfo cur = start;
        for (int hops = 0; cur != null && hops < 5; hops++) {
            if (cur.isClickable()) {
                if (cur.performAction(AccessibilityNodeInfo.ACTION_CLICK)) {
                    return true;
                }
            }
            cur = cur.getParent();
        }
        return false;
    }

    private boolean performTapGesture(int x, int y) {
        if (Build.VERSION.SDK_INT < 24) return false;
        Path path = new Path();
        path.moveTo(Math.max(1f, x), Math.max(1f, y));
        GestureDescription.StrokeDescription stroke = new GestureDescription.StrokeDescription(path, 0L, 60L);
        GestureDescription gesture = new GestureDescription.Builder().addStroke(stroke).build();
        return runGestureSync(gesture);
    }

    private boolean performSwipeGesture(boolean scrollDown) {
        if (Build.VERSION.SDK_INT < 24) return false;
        DisplayMetrics dm = getResources().getDisplayMetrics();
        float midX = dm.widthPixels * 0.5f;
        float startY = scrollDown ? dm.heightPixels * 0.72f : dm.heightPixels * 0.30f;
        float endY = scrollDown ? dm.heightPixels * 0.28f : dm.heightPixels * 0.72f;
        Path path = new Path();
        path.moveTo(midX, startY);
        path.lineTo(midX, endY);
        GestureDescription.StrokeDescription stroke = new GestureDescription.StrokeDescription(path, 0L, 240L);
        GestureDescription gesture = new GestureDescription.Builder().addStroke(stroke).build();
        return runGestureSync(gesture);
    }

    private boolean runGestureSync(GestureDescription gesture) {
        if (Build.VERSION.SDK_INT < 24) return false;
        if (Looper.myLooper() == Looper.getMainLooper()) {
            return dispatchGesture(gesture, null, null);
        }
        final CountDownLatch latch = new CountDownLatch(1);
        final boolean[] ok = {false};
        boolean dispatched = dispatchGesture(gesture, new GestureResultCallback() {
            @Override
            public void onCompleted(GestureDescription gestureDescription) {
                ok[0] = true;
                latch.countDown();
            }

            @Override
            public void onCancelled(GestureDescription gestureDescription) {
                ok[0] = false;
                latch.countDown();
            }
        }, new Handler(Looper.getMainLooper()));
        if (!dispatched) {
            return false;
        }
        try {
            latch.await(1800L, TimeUnit.MILLISECONDS);
        } catch (InterruptedException ignored) {
        }
        return ok[0];
    }

    private static AccessibilityNodeInfo findScrollableNode(AccessibilityNodeInfo node, int depth) {
        if (node == null || depth > 14) return null;
        if (node.isScrollable() && node.isVisibleToUser()) {
            return node;
        }
        int count = node.getChildCount();
        for (int i = 0; i < count; i++) {
            AccessibilityNodeInfo hit = findScrollableNode(node.getChild(i), depth + 1);
            if (hit != null) return hit;
        }
        return null;
    }

    private static List<NodeSnapshot> collectVisibleNodes(AccessibilityNodeInfo root) {
        if (root == null) return Collections.emptyList();
        List<NodeSnapshot> out = new ArrayList<>();
        scanRecursive(root, out, 0);
        return out;
    }

    private static void scanRecursive(AccessibilityNodeInfo node, List<NodeSnapshot> out, int depth) {
        if (node == null || depth > MAX_SCAN_DEPTH || out.size() >= MAX_SCAN_NODES) {
            return;
        }
        if (node.isVisibleToUser()) {
            Rect bounds = new Rect();
            node.getBoundsInScreen(bounds);
            if (bounds.width() >= 10 && bounds.height() >= 10) {
                String label = extractLabel(node);
                boolean clickable = node.isClickable();
                boolean editable = node.isEditable();
                if (editable || clickable || !label.isEmpty()) {
                    String cls = node.getClassName() != null ? node.getClassName().toString() : "View";
                    int dot = cls.lastIndexOf('.');
                    String shortType = dot >= 0 ? cls.substring(dot + 1) : cls;
                    out.add(new NodeSnapshot(
                            node,
                            shortType,
                            label,
                            bounds.centerX(),
                            bounds.centerY(),
                            clickable,
                            editable
                    ));
                }
            }
        }
        int count = node.getChildCount();
        for (int i = 0; i < count && out.size() < MAX_SCAN_NODES; i++) {
            scanRecursive(node.getChild(i), out, depth + 1);
        }
    }

    private static String extractLabel(AccessibilityNodeInfo node) {
        CharSequence t = node.getText();
        if (t != null && !t.toString().trim().isEmpty()) {
            return t.toString().replaceAll("\\s+", " ").trim();
        }
        CharSequence desc = node.getContentDescription();
        if (desc != null && !desc.toString().trim().isEmpty()) {
            return desc.toString().replaceAll("\\s+", " ").trim();
        }
        if (Build.VERSION.SDK_INT >= 26) {
            CharSequence hint = node.getHintText();
            if (hint != null && !hint.toString().trim().isEmpty()) {
                return hint.toString().replaceAll("\\s+", " ").trim();
            }
        }
        return "";
    }

    private static String truncate(String s, int max) {
        if (s == null || s.length() <= max) return s == null ? "" : s;
        return s.substring(0, max - 3) + "...";
    }

    private static final class NodeSnapshot {
        final AccessibilityNodeInfo node;
        final String shortType;
        final String label;
        final int cx;
        final int cy;
        final boolean clickable;
        final boolean editable;

        NodeSnapshot(
                AccessibilityNodeInfo node,
                String shortType,
                String label,
                int cx,
                int cy,
                boolean clickable,
                boolean editable
        ) {
            this.node = node;
            this.shortType = shortType;
            this.label = label;
            this.cx = cx;
            this.cy = cy;
            this.clickable = clickable;
            this.editable = editable;
        }
    }
}
