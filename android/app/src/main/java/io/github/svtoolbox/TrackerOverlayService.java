package io.github.svtoolbox;

import android.annotation.SuppressLint;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.ServiceInfo;
import android.content.res.Configuration;
import android.graphics.Color;
import android.graphics.Outline;
import android.graphics.PixelFormat;
import android.hardware.display.DisplayManager;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.provider.Settings;
import android.util.DisplayMetrics;
import android.view.Display;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewConfiguration;
import android.view.ViewOutlineProvider;
import android.view.WindowManager;
import android.webkit.JavascriptInterface;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;

/**
 * 记牌器悬浮窗：前台服务（让本进程里的 Python 和 127.0.0.1 服务不被冻住）+ 盖在游戏上的小 WebView（tracker.html）。
 * 窗口的位置、大小、透明度、收起与否都存在 SharedPreferences，不经过 Python。
 */
public class TrackerOverlayService extends Service {
    static final String EXTRA_PORT = "port";
    private static final String ACT_CLOSE = "close";
    private static final int NOTE_ID = 7301;
    private static final String CHAN = "tracker";
    private static final int HEAD = 30, DOT = 46;                 // dp：能拖动的顶栏高度、收起后圆点的直径

    private final Handler ui = new Handler(Looper.getMainLooper());
    private WindowManager wm;
    private WindowManager.LayoutParams lp;
    private Root root;
    private WebView web;
    private SharedPreferences sp;
    private boolean small;
    private int port;
    /** 转屏时系统不一定通知服务（本 App 的界面锁定竖屏），所以直接盯着屏幕的变化。 */
    private final DisplayManager.DisplayListener onScreen = new DisplayManager.DisplayListener() {
        @Override
        public void onDisplayAdded(int id) {
        }

        @Override
        public void onDisplayRemoved(int id) {
        }

        @Override
        public void onDisplayChanged(int id) {
            if (id == Display.DEFAULT_DISPLAY) replace();
        }
    };
    private int lastW, lastH;

    /** 从界面（MainActivity）调用。返回 ""=开了，"perm"=还没有悬浮窗权限，其它=原因。 */
    static String open(Context c, int port) {
        if (!Settings.canDrawOverlays(c)) return "perm";
        Intent i = new Intent(c, TrackerOverlayService.class).putExtra(EXTRA_PORT, port);
        try {
            if (Build.VERSION.SDK_INT >= 26) c.startForegroundService(i);
            else c.startService(i);
            return "";
        } catch (RuntimeException e) {
            return "开不了记牌器小窗：" + e;
        }
    }

    @Override
    public IBinder onBind(Intent i) {
        return null;
    }

    @Override
    public int onStartCommand(Intent i, int flags, int id) {
        goForeground();                                           // 必须在 5 秒内调，放最前面
        if (i == null || ACT_CLOSE.equals(i.getAction())) {
            stopSelf();
            return START_NOT_STICKY;
        }
        port = i.getIntExtra(EXTRA_PORT, 0);
        if (root == null) {
            try {
                show();
            } catch (RuntimeException e) {                        // 权限刚被收回等：BadTokenException / SecurityException
                android.widget.Toast.makeText(this, "开不了记牌器小窗：" + e.getMessage(), android.widget.Toast.LENGTH_LONG).show();
                stopSelf();
            }
        } else setSmall(false);
        return START_NOT_STICKY;                                  // 进程没了 Python 也没了，系统单独拉起服务没有用
    }

    private void goForeground() {
        NotificationManager nm = getSystemService(NotificationManager.class);
        Notification.Builder b;
        if (Build.VERSION.SDK_INT >= 26) {
            nm.createNotificationChannel(new NotificationChannel(CHAN, "记牌器小窗", NotificationManager.IMPORTANCE_LOW));
            b = new Notification.Builder(this, CHAN);
        } else b = new Notification.Builder(this);
        PendingIntent back = PendingIntent.getActivity(this, 0, new Intent(this, MainActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE);
        PendingIntent close = PendingIntent.getService(this, 1, new Intent(this, TrackerOverlayService.class)
                .setAction(ACT_CLOSE), PendingIntent.FLAG_IMMUTABLE);
        // 通知里不写任何卡组和牌的内容（通知使用权的 App 都能读到）
        Notification n = b.setSmallIcon(android.R.drawable.ic_menu_view).setContentTitle("记牌器小窗开着")
                .setContentText("点这里回到工具箱").setContentIntent(back).setOngoing(true)
                .addAction(new Notification.Action.Builder(null, "关闭小窗", close).build()).build();
        if (Build.VERSION.SDK_INT >= 34) startForeground(NOTE_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
        else startForeground(NOTE_ID, n);
    }

    private void show() {
        wm = getSystemService(WindowManager.class);
        sp = getSharedPreferences("tracker_win", MODE_PRIVATE);
        int type = Build.VERSION.SDK_INT >= 26 ? WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY
                : WindowManager.LayoutParams.TYPE_PHONE;
        // NOT_FOCUSABLE：不抢输入法和返回键，窗口外面的触摸照样给游戏（它自带 NOT_TOUCH_MODAL 的效果）
        lp = new WindowManager.LayoutParams(1, 1, type,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE | WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN
                        | WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS | WindowManager.LayoutParams.FLAG_HARDWARE_ACCELERATED,
                PixelFormat.TRANSLUCENT);
        lp.gravity = Gravity.TOP | Gravity.LEFT;
        lp.setTitle("SvwbTracker");
        lp.alpha = sp.getInt("alpha", 92) / 100f;
        if (Build.VERSION.SDK_INT >= 30) {
            lp.setFitInsetsTypes(0);
            lp.layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS;
        } else if (Build.VERSION.SDK_INT >= 28) {
            lp.layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES;
        }
        root = new Root(this);
        root.setClipToOutline(true);
        root.setOutlineProvider(new ViewOutlineProvider() {
            @Override
            public void getOutline(View v, Outline o) {
                o.setRoundRect(0, 0, v.getWidth(), v.getHeight(), small ? v.getHeight() / 2f : dp(10));
            }
        });
        addWeb();
        small = sp.getBoolean("small", false);
        place();
        wm.addView(root, lp);
        getSystemService(DisplayManager.class).registerDisplayListener(onScreen, ui);
    }

    private long webDiedAt;

    @SuppressLint("SetJavaScriptEnabled")
    private void addWeb() {
        web = new WebView(this);
        web.setBackgroundColor(Color.rgb(21, 19, 26));
        web.setOnLongClickListener(v -> true);                    // 服务里的窗口弹不出系统的选字菜单
        web.setHapticFeedbackEnabled(false);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setTextZoom(100);
        web.addJavascriptInterface(new Win(), "SvWin");
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                return !"127.0.0.1".equals(r.getUrl().getHost());  // 小窗里不去别的网站
            }

            @Override
            public boolean onRenderProcessGone(WebView v, RenderProcessGoneDetail d) {
                // 手机内存紧张时系统会结束网页进程：原地重建，对局记录在 Python 里，不受影响。
                // 返回 false 的话整个 App（连同 Python）会被系统结束
                if (web != v || root == null) return true;
                root.removeView(v);
                v.destroy();
                web = null;
                long now = android.os.SystemClock.elapsedRealtime();
                if (webDiedAt != 0 && now - webDiedAt < 60000) {          // 一分钟内又来一次：别反复重建
                    android.widget.Toast.makeText(TrackerOverlayService.this, "手机内存不够，记牌器小窗关了",
                            android.widget.Toast.LENGTH_LONG).show();
                    close();
                } else {
                    webDiedAt = now;
                    addWeb();
                }
                return true;
            }
        });
        root.addView(web, new FrameLayout.LayoutParams(-1, -1));
        web.loadUrl("http://127.0.0.1:" + port + "/tracker.html?win=1");
    }

    // ------------------------------------------------------------ 位置和大小
    private int dp(float v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    private DisplayMetrics screen() {
        DisplayMetrics m = new DisplayMetrics();
        getSystemService(DisplayManager.class).getDisplay(Display.DEFAULT_DISPLAY).getRealMetrics(m);
        return m;
    }

    /** 横屏、竖屏各记一份位置；转屏或收起后拉回屏幕里面。 */
    private void place() {
        DisplayMetrics m = screen();
        lastW = m.widthPixels;
        lastH = m.heightPixels;
        String k = m.widthPixels > m.heightPixels ? "l" : "p";
        lp.width = small ? dp(DOT) : Math.min(dp(sp.getInt("w", 176)), m.widthPixels / 2);
        lp.height = small ? dp(DOT) : Math.min(dp(sp.getInt("h", 260)), m.heightPixels - dp(24));
        lp.x = clamp(sp.getInt(k + "x", dp(8)), m.widthPixels - lp.width);
        lp.y = clamp(sp.getInt(k + "y", dp(48)), m.heightPixels - lp.height);
    }

    private static int clamp(int v, int max) {
        return Math.max(0, Math.min(v, Math.max(0, max)));
    }

    private void update() {
        if (root != null && root.isAttachedToWindow()) wm.updateViewLayout(root, lp);
        if (root != null) root.invalidateOutline();
    }

    private void setSmall(boolean v) {
        if (root == null) return;
        small = v;
        sp.edit().putBoolean("small", v).apply();
        place();
        update();
    }

    @Override
    public void onConfigurationChanged(Configuration c) {
        super.onConfigurationChanged(c);
        replace();
    }

    private void replace() {
        if (root == null) return;
        DisplayMetrics m = screen();
        if (m.widthPixels == lastW && m.heightPixels == lastH) return;    // 刷新率变了等：不动窗口，免得打断拖动
        place();
        update();
    }

    /** 按住顶栏（收起时是整个圆点）拖动；没拖动就把点击原样交给网页，圆点上的点击 = 展开。
     *  写在 dispatchTouchEvent 里：WebView 会要求父容器别拦截触摸，onInterceptTouchEvent 不可靠。 */
    private final class Root extends FrameLayout {
        private final int slop;
        private float dx, dy;
        private int sx, sy;
        private boolean grip, drag;

        Root(Context c) {
            super(c);
            slop = ViewConfiguration.get(c).getScaledTouchSlop();
        }

        @Override
        public boolean dispatchTouchEvent(MotionEvent e) {
            switch (e.getActionMasked()) {
                case MotionEvent.ACTION_DOWN:
                    grip = small || e.getY() < dp(HEAD);
                    drag = false;
                    dx = e.getRawX();
                    dy = e.getRawY();
                    sx = lp.x;
                    sy = lp.y;
                    break;
                case MotionEvent.ACTION_MOVE:
                    if (grip && !drag && Math.hypot(e.getRawX() - dx, e.getRawY() - dy) > slop) {
                        drag = true;
                        if (!small) {
                            MotionEvent c = MotionEvent.obtain(e);
                            c.setAction(MotionEvent.ACTION_CANCEL);
                            super.dispatchTouchEvent(c);
                            c.recycle();
                        }
                    }
                    if (drag) {
                        DisplayMetrics m = screen();
                        lp.x = clamp(sx + Math.round(e.getRawX() - dx), m.widthPixels - lp.width);
                        lp.y = clamp(sy + Math.round(e.getRawY() - dy), m.heightPixels - lp.height);
                        update();
                    }
                    break;
                case MotionEvent.ACTION_UP:
                case MotionEvent.ACTION_CANCEL:
                    if (drag) {
                        DisplayMetrics m = screen();
                        String k = m.widthPixels > m.heightPixels ? "l" : "p";
                        sp.edit().putInt(k + "x", lp.x).putInt(k + "y", lp.y).apply();
                        return true;
                    }
                    if (small && e.getActionMasked() == MotionEvent.ACTION_UP) setSmall(false);
                    break;
                default:
            }
            return drag || small || super.dispatchTouchEvent(e);
        }
    }

    /** 网页（tracker.html）用的：都在 JS 线程上被调用，转到主线程再动窗口。 */
    private final class Win {
        @JavascriptInterface
        public void close() {
            ui.post(TrackerOverlayService.this::close);
        }

        @JavascriptInterface
        public void small() {
            ui.post(() -> setSmall(true));
        }

        @JavascriptInterface
        public void size(int w, int h) {
            ui.post(() -> {
                if (root == null) return;
                sp.edit().putInt("w", Math.max(140, Math.min(320, w))).putInt("h", Math.max(120, Math.min(600, h))).apply();
                place();
                update();
            });
        }

        @JavascriptInterface
        public int alpha(int v) {                                  // 传 0 = 只问现在是多少
            int n = v <= 0 ? sp.getInt("alpha", 92) : Math.max(40, Math.min(100, v));
            if (v > 0) ui.post(() -> {
                if (root == null) return;
                sp.edit().putInt("alpha", n).apply();
                lp.alpha = n / 100f;
                update();
            });
            return n;
        }

        /** 窗口没有焦点，网页自己的 navigator.clipboard 会失败，由外壳来写。 */
        @JavascriptInterface
        public boolean copy(String text) {
            try {
                getSystemService(android.content.ClipboardManager.class)
                        .setPrimaryClip(android.content.ClipData.newPlainText("卡组码", text));
                return true;
            } catch (RuntimeException e) {
                return false;
            }
        }
    }

    private void close() {
        stopSelf();
    }

    @Override
    public void onDestroy() {
        getSystemService(DisplayManager.class).unregisterDisplayListener(onScreen);
        new Thread(() -> {                                            // 小窗关了就不再读日志（跨进程调用，不放主线程）
            try {
                com.chaquo.python.Python.getInstance().getModule("svapp").callAttr("stop_tracker");
            } catch (Throwable ignored) {
            }
            GameFs.stopTrackerLog();
        }).start();
        if (root != null) {
            try {
                wm.removeViewImmediate(root);
            } catch (RuntimeException ignored) {
            }
            root.removeAllViews();
            if (web != null) web.destroy();
            root = null;
            web = null;
        }
        super.onDestroy();
    }
}
