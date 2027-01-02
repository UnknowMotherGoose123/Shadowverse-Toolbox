package io.github.svtoolbox;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.graphics.Color;
import android.graphics.Typeface;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import rikka.shizuku.Shizuku;

/**
 * 影之诗工具箱手机版。
 * 先在准备页检查 Shizuku（读写游戏目录要靠它）；准备好后在后台启动电脑版的界面服务（Python，svapp.py），
 * 再用内置浏览器全屏显示和电脑版一样的界面。
 */
public class MainActivity extends Activity {
    private static final int REQ_SHIZUKU = 1;
    private static final String GAME_PKG = "com.netease.yzs";
    /** 官服、B 站服与国际服：装了任意一个就能用（桌面图标查询兜底其它渠道/版本包名）。 */
    private static final String[] GAME_PKGS = {
            GAME_PKG, GAME_PKG + ".bili", GAME_PKG + ".bilibili",
            "jp.co.cygames.ShadowverseWorldsBeyond", "com.cygames.ShadowverseWorldsBeyond", "com.cygames.ShadowverseWB"
    };

    private final Handler ui = new Handler(Looper.getMainLooper());
    private TextView status;
    private TextView log;
    private Button actionBtn;
    private WebView web;
    private int port;
    private boolean waitOverlay;          // 用户去系统设置里开悬浮窗权限了，回来时接着开小窗
    private boolean resumed;              // 界面正显示着（下拉通知栏、分屏时没有焦点也算）
    private boolean reopenWeb;            // 界面的网页进程被系统结束了，回到前台时重建
    private volatile boolean starting;

    private final Shizuku.OnRequestPermissionResultListener permListener = (code, result) -> {
        if (code == REQ_SHIZUKU) ui.post(this::refresh);
    };
    private final Shizuku.OnBinderReceivedListener binderListener = () -> ui.post(this::refresh);

    private static volatile MainActivity current;

    /** 热更新包装好后由 Python（svapp._restart_app）调用：开独立进程的 RestartActivity，本进程退出，它再把主界面打开。 */
    public static void restartApp() {
        MainActivity a = current;
        if (a == null) return;
        a.runOnUiThread(() -> {
            Intent i = new Intent(a, RestartActivity.class);
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            i.putExtra(RestartActivity.EXTRA_PID, android.os.Process.myPid());
            a.startActivity(i);
            a.finishAffinity();
            Runtime.getRuntime().exit(0);
        });
    }

    /** 闪退时把原因写到 files/crash.txt，下次打开在准备页显示（2026-12-08 新版闪退、拿不到日志）。 */
    private static void installCrashLog(Activity a) {
        final java.io.File f = new java.io.File(a.getExternalFilesDir(null), "crash.txt");
        final Thread.UncaughtExceptionHandler prev = Thread.getDefaultUncaughtExceptionHandler();
        if (prev != null && prev.getClass().getName().startsWith(MainActivity.class.getName())) return;
        Thread.setDefaultUncaughtExceptionHandler(new Thread.UncaughtExceptionHandler() {
            @Override
            public void uncaughtException(Thread th, Throwable e) {
                try (java.io.PrintWriter w = new java.io.PrintWriter(new java.io.FileOutputStream(f))) {
                    w.println(new java.util.Date() + "  线程 " + th.getName() + "  安卓 " + android.os.Build.VERSION.SDK_INT
                            + "  " + android.os.Build.MANUFACTURER + " " + android.os.Build.MODEL);
                    e.printStackTrace(w);
                } catch (Throwable ignored) {
                }
                if (prev != null) prev.uncaughtException(th, e);
            }
        });
    }

    private String takeCrashLog() {
        java.io.File f = new java.io.File(getExternalFilesDir(null), "crash.txt");
        if (!f.isFile()) return null;
        try {
            byte[] b = java.nio.file.Files.readAllBytes(f.toPath());
            f.renameTo(new java.io.File(f.getPath() + ".seen"));
            return new String(b, java.nio.charset.StandardCharsets.UTF_8);
        } catch (Throwable t) {
            return null;
        }
    }

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        current = this;
        installCrashLog(this);
        if (!Python.isStarted()) Python.start(new AndroidPlatform(this));
        Python.getInstance().getModule("svboot").callAttr("setup", getExternalFilesDir(null).getAbsolutePath());
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        try {
            if (android.os.Build.VERSION.SDK_INT >= 30 && getWindow().getInsetsController() != null) {
                // 界面是深色的：状态栏、导航栏图标用浅色
                getWindow().getInsetsController().setSystemBarsAppearance(0,
                        android.view.WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                                | android.view.WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS);
            }
        } catch (Throwable ignored) {
        }
        showSetup();
        Shizuku.addRequestPermissionResultListener(permListener);
        Shizuku.addBinderReceivedListenerSticky(binderListener);
        runFromIntent(getIntent());
    }

    @Override
    protected void onResume() {
        super.onResume();
        resumed = true;
        if (waitOverlay) {
            waitOverlay = false;
            // 有的系统刚从设置页回来时还查不到新权限，稍等一下再看
            ui.postDelayed(() -> {
                if (android.provider.Settings.canDrawOverlays(this)) openTracker();
            }, 400);
        }
        if (reopenWeb && web == null) {
            reopenWeb = false;
            showWeb(port);
            return;
        }
        if (web == null) {
            refresh();
        } else if (!GameFs.ready() && GameFs.shizukuGranted()) {
            // 进网页后切到后台再切回时，如 `:fs` 子服务被系统回收则静默重连
            new Thread(() -> GameFs.bind(5000)).start();
        }
    }

    @Override
    protected void onPause() {
        resumed = false;
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        Shizuku.removeRequestPermissionResultListener(permListener);
        Shizuku.removeBinderReceivedListener(binderListener);
        ui.removeCallbacksAndMessages(null);
        if (current == this) current = null;
        if (fileCallback != null) {               // 还在选文件时界面关了：告诉网页没选，不然它一直占着
            fileCallback.onReceiveValue(null);
            fileCallback = null;
        }
        if (web != null) {
            android.view.ViewParent vp = web.getParent();
            if (vp instanceof android.view.ViewGroup) ((android.view.ViewGroup) vp).removeView(web);
            web.destroy();
            web = null;
        }
        super.onDestroy();
    }

    @Override
    public void onBackPressed() {
        if (web == null) { moveTaskToBack(true); return; }
        // 先让网页处理（关面板/菜单/弹窗、退回上一步或上一页），网页说没有可退的了再退到后台
        web.evaluateJavascript("(window.svBack && window.svBack()) ? 'y' : 'n'", v -> {
            if (v != null && v.contains("y")) return;
            if (web.canGoBack()) web.goBack();
            else moveTaskToBack(true);      // 不结束进程：后台的替换/预计算还在跑
        });
    }

    // ---------------------------------------------------------------- 准备页
    private void showSetup() {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setGravity(Gravity.CENTER_HORIZONTAL);
        root.setPadding(48, 40, 48, 32);
        root.setBackgroundColor(Color.rgb(18, 20, 28));

        TextView title = new TextView(this);
        title.setText("影之诗工具箱");
        title.setTextColor(Color.rgb(233, 185, 73));
        title.setTextSize(22);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        root.addView(title);

        status = new TextView(this);
        status.setTextColor(Color.rgb(220, 220, 220));
        status.setTextSize(15);
        status.setGravity(Gravity.CENTER);
        status.setPadding(0, 24, 0, 24);
        root.addView(status);

        actionBtn = new Button(this);
        actionBtn.setAllCaps(false);
        root.addView(actionBtn);

        log = new TextView(this);
        log.setTextColor(Color.rgb(150, 150, 160));
        log.setTextSize(12);
        log.setTextIsSelectable(true);
        ScrollView sv = new ScrollView(this);
        sv.addView(log);
        root.addView(sv, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1));
        setContentView(fitBars(root));
        String crash = takeCrashLog();
        if (crash != null) say("上次闪退的原因（截图发给作者）：\n" + crash);
    }

    private void setAction(String text, Runnable r) {
        actionBtn.setText(text);
        actionBtn.setVisibility(text == null ? View.GONE : View.VISIBLE);
        actionBtn.setOnClickListener(r == null ? null : v -> r.run());
    }

    /** 按当前情况更新准备页；都准备好了就启动界面。 */
    private void refresh() {
        if (web != null || starting || status == null) return;
        if (!gameInstalled()) {
            status.setText("没有找到影之诗（官服、B 站服或国际服都可以）。\n请先安装游戏并登录，进游戏把资源下载完。");
            setAction("重新检查", this::refresh);
            return;
        }
        if (!GameFs.shizukuRunning()) {
            status.setText("需要 Shizuku 才能读写游戏文件。\n请安装 Shizuku，打开它并用「无线调试」启动（手机重启后要重新启动），再回到这里。");
            setAction(installed("moe.shizuku.privileged.api") ? "打开 Shizuku" : "重新检查",
                    installed("moe.shizuku.privileged.api") ? this::openShizuku : this::refresh);
            return;
        }
        if (!GameFs.shizukuGranted()) {
            status.setText("Shizuku 已经在运行，还需要允许本工具使用它。");
            setAction("授权 Shizuku", () -> {
                try {
                    Shizuku.requestPermission(REQ_SHIZUKU);
                } catch (Throwable t) {
                    say("申请授权失败：" + t);
                }
            });
            return;
        }
        startUi();
    }

    private void startUi() {
        starting = true;
        status.setText("正在启动…（第一次打开要读一会儿游戏资源）");
        setAction(null, null);
        new Thread(() -> {
            try {
                if (!GameFs.ready() && !GameFs.bind(15000)) {
                    throw new IllegalStateException("文件服务没有启动（" + GameFs.missingReason() + "）");
                }
                String dataDir = new java.io.File(getFilesDir(), "toolbox").getAbsolutePath();
                int port = Python.getInstance().getModule("svapp").callAttr("start", dataDir).toInt();
                ui.post(() -> showWeb(port));
            } catch (Throwable t) {
                ui.post(() -> {
                    starting = false;
                    status.setText("启动失败：" + t.getMessage());
                    setAction("重试", this::refresh);
                });
            }
        }).start();
    }

    // ---------------------------------------------------------------- 界面（和电脑版同一套网页）
    @SuppressLint("SetJavaScriptEnabled")
    private void showWeb(int port) {
        if (isFinishing() || isDestroyed()) return;       // 启动到一半界面已经关了
        this.port = port;
        web = new WebView(this);
        web.setBackgroundColor(Color.rgb(18, 20, 28));
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setUseWideViewPort(true);           // 按网页的 viewport（手机宽度）排版，竖屏用 app.css 的窄屏规则
        s.setLoadWithOverviewMode(true);
        s.setSupportZoom(false);
        s.setTextZoom(100);                   // 不跟系统字体大小走，免得排版挤乱
        final String home = "http://127.0.0.1:" + port + "/";
        web.setWebViewClient(new WebViewClient() {
            /** 打游戏时内存紧张，系统可能先结束网页的渲染进程；不处理的话整个 App（Python、记牌器小窗）会跟着被结束。 */
            @Override
            public boolean onRenderProcessGone(WebView view, android.webkit.RenderProcessGoneDetail d) {
                if (web == view) {
                    if (view.getParent() instanceof ViewGroup) ((ViewGroup) view.getParent()).removeView(view);
                    view.destroy();
                    web = null;
                    if (resumed) showWeb(MainActivity.this.port);      // 正看着界面：马上重建
                    else reopenWeb = true;
                }
                return true;
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest req) {
                Uri u = req.getUrl();
                if ("127.0.0.1".equals(u.getHost())) return false;
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, u));     // 外部链接交给手机浏览器
                } catch (Exception ignored) {
                }
                return true;
            }
        });
        // 网页里的 <input type=file>（设置页：背景图片、导入配置）：WebView 默认不弹选择框，要自己接系统的选文件
        web.setWebChromeClient(new android.webkit.WebChromeClient() {
            @Override
            public boolean onShowFileChooser(WebView view, android.webkit.ValueCallback<Uri[]> cb,
                                             FileChooserParams params) {
                if (fileCallback != null) fileCallback.onReceiveValue(null);
                fileCallback = cb;
                boolean image = false;
                for (String t : params.getAcceptTypes()) {
                    if (t != null && t.startsWith("image/")) image = true;
                }
                Intent i = new Intent(Intent.ACTION_GET_CONTENT);
                i.addCategory(Intent.CATEGORY_OPENABLE);
                i.setType(image ? "image/*" : "*/*");
                try {
                    startActivityForResult(Intent.createChooser(i, image ? "选择背景图片" : "选择文件"), REQ_FILE);
                } catch (Exception e) {
                    fileCallback = null;
                    cb.onReceiveValue(null);
                    return false;
                }
                return true;
            }
        });
        web.addJavascriptInterface(new Bridge(), "SvApp");   // 网页只加载本机 127.0.0.1 的界面
        setContentView(fitBars(web));
        web.loadUrl(home);
        starting = false;
    }

    private static final int REQ_FILE = 4711;
    private static final int REQ_NOTE = 4712;
    private android.webkit.ValueCallback<Uri[]> fileCallback;

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        if (requestCode == REQ_FILE) {
            if (fileCallback != null) {
                fileCallback.onReceiveValue(android.webkit.WebChromeClient.FileChooserParams.parseResult(resultCode, data));
                fileCallback = null;
            }
            return;
        }
        super.onActivityResult(requestCode, resultCode, data);
    }

    /** 给网页用的小接口：诊断报告的「复制」「分享」。 */
    private class Bridge {
        @android.webkit.JavascriptInterface
        public boolean copy(String text) {
            try {
                android.content.ClipboardManager cm =
                        (android.content.ClipboardManager) getSystemService(CLIPBOARD_SERVICE);
                cm.setPrimaryClip(android.content.ClipData.newPlainText("影之诗工具箱诊断", text));
                return true;
            } catch (Exception e) {
                return false;
            }
        }

        /** 更新窗口的「打开更新页面」：用系统浏览器打开，只放行本仓库在 GitHub 上的页面。 */
        @android.webkit.JavascriptInterface
        public boolean openUrl(String url) {
            if (url == null || !url.startsWith("https://github.com/UnknowMotherGoose123/Shadowverse-Toolbox")) return false;
            try {
                startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
                return true;
            } catch (Exception e) {
                return false;
            }
        }

        /** 打开记牌器小窗。返回 ""=开了，"perm"=没有悬浮窗权限（网页先说明，再调 trackerPerm），其它=开不了的原因。 */
        @android.webkit.JavascriptInterface
        public String tracker() {
            return openTracker();
        }

        @android.webkit.JavascriptInterface
        public void trackerPerm() {
            runOnUiThread(() -> {
                Uri me = Uri.parse("package:" + getPackageName());
                waitOverlay = true;
                for (String a : new String[]{android.provider.Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                        android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS}) {      // 个别系统没有第一个页面
                    try {
                        startActivity(new Intent(a, me));
                        return;
                    } catch (Exception ignored) {
                    }
                }
                waitOverlay = false;
            });
        }

        @android.webkit.JavascriptInterface
        public void share(String text) {
            runOnUiThread(() -> {
                try {
                    Intent i = new Intent(Intent.ACTION_SEND);
                    i.setType("text/plain");
                    i.putExtra(Intent.EXTRA_SUBJECT, "影之诗工具箱诊断报告");
                    i.putExtra(Intent.EXTRA_TEXT, text);
                    startActivity(Intent.createChooser(i, "分享诊断报告"));
                } catch (Exception ignored) {
                }
            });
        }
    }

    /** 开记牌器小窗；安卓 13 起第一次开时顺便申请通知权限（小窗开着时有一条通知，点「关闭小窗」能关；不给也能用）。 */
    private String openTracker() {
        String r = TrackerOverlayService.open(this, port);
        if (r.isEmpty() && android.os.Build.VERSION.SDK_INT >= 33
                && checkSelfPermission("android.permission.POST_NOTIFICATIONS") != PackageManager.PERMISSION_GRANTED
                && !getPreferences(MODE_PRIVATE).getBoolean("askedNote", false)) {
            getPreferences(MODE_PRIVATE).edit().putBoolean("askedNote", true).apply();
            runOnUiThread(() -> requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"}, REQ_NOTE));
        }
        return r;
    }

    // ---------------------------------------------------------------- 工具
    /**
     * 新版安卓（目标 SDK 35 起）强制界面铺满全屏，内容会画到状态栏和底部手势条下面
     * （2026-12-08 现象：顶栏被状态栏盖住）。套一层容器，按系统给的状态栏 / 导航栏 / 刘海 / 输入法高度留出边距，
     * 空出来的地方用和界面一样的深色。旧版安卓系统自己会让开，这里拿到的边距是 0，不受影响。
     */
    private View fitBars(View content) {
        try {
            return fitBarsImpl(content);
        } catch (Throwable t) {
            say("留出状态栏位置失败（" + t + "），按原样显示");
            if (content.getParent() instanceof ViewGroup) ((ViewGroup) content.getParent()).removeView(content);
            return content;
        }
    }

    private View fitBarsImpl(View content) {
        android.widget.FrameLayout box = new android.widget.FrameLayout(this);
        box.setBackgroundColor(Color.rgb(18, 20, 28));
        box.addView(content, new android.widget.FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        box.setOnApplyWindowInsetsListener((v, insets) -> {
            try {
                int l, t, r, b;
                if (android.os.Build.VERSION.SDK_INT >= 30) {
                    android.graphics.Insets bars = insets.getInsets(
                            android.view.WindowInsets.Type.systemBars() | android.view.WindowInsets.Type.displayCutout());
                    android.graphics.Insets ime = insets.getInsets(android.view.WindowInsets.Type.ime());
                    l = bars.left;
                    t = bars.top;
                    r = bars.right;
                    b = Math.max(bars.bottom, ime.bottom);     // 打字时输入法弹出来，界面让到输入法上面
                } else {
                    l = insets.getSystemWindowInsetLeft();
                    t = insets.getSystemWindowInsetTop();
                    r = insets.getSystemWindowInsetRight();
                    b = insets.getSystemWindowInsetBottom();
                }
                v.setPadding(l, t, r, b);
            } catch (Throwable ignored) {
            }
            return insets;
        });
        box.requestApplyInsets();
        // 2026-12-11：2.5.3 还是被状态栏压住。换成网页界面时 setContentView 换上新容器，上面这次请求发生在
        // 挂上窗口之前，系统不一定再把状态栏高度发给新容器（边距一直是 0）。挂上窗口后再请求一次
        box.addOnAttachStateChangeListener(new View.OnAttachStateChangeListener() {
            @Override
            public void onViewAttachedToWindow(View v) {
                v.requestApplyInsets();
            }

            @Override
            public void onViewDetachedFromWindow(View v) {
            }
        });
        return box;
    }

    /**
     * 手机上装没装影之诗：先查已知包名（官服、B 站服），再看所有带桌面图标的应用里有没有包名带
     * yzs / shadowverse 的（B 站服等渠道服包名不固定，和 Python 端找游戏目录的规则一致）。
     */
    private boolean gameInstalled() {
        for (String p : GAME_PKGS) if (installed(p)) return true;
        try {
            Intent i = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER);
            for (ResolveInfo ri : getPackageManager().queryIntentActivities(i, 0)) {
                String p = ri.activityInfo == null ? "" : ri.activityInfo.packageName;
                String low = p == null ? "" : p.toLowerCase(java.util.Locale.ROOT);
                if (low.contains("yzs") || low.contains("shadowverse")) return true;
            }
        } catch (Exception ignored) {
        }
        return false;
    }

    private boolean installed(String pkg) {
        try {
            getPackageManager().getPackageInfo(pkg, 0);
            return true;
        } catch (PackageManager.NameNotFoundException e) {
            return false;
        }
    }

    private void openShizuku() {
        Intent i = getPackageManager().getLaunchIntentForPackage("moe.shizuku.privileged.api");
        if (i != null) startActivity(i);
    }

    private void say(String s) {
        ui.post(() -> {
            if (log != null) log.append(s + "\n");
        });
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        runFromIntent(intent);
    }

    /** 开发用：adb shell am start -n io.github.svtoolbox/.MainActivity --es run 模块.函数
     *  在后台跑这个 Python 函数，结果写到 Android/data/io.github.svtoolbox/files/result.txt。 */
    private void runFromIntent(Intent intent) {
        String target = intent == null ? null : intent.getStringExtra("run");
        if (target == null || !target.contains(".")) return;
        // 2026-12-19 审查：这个界面对外开放，正式版里别的 App 也能带着 run 参数来调用。只在调试版、或放了开发代码目录时才认
        // （files/py 由 adb 放，别的 App 写不进来）
        if (!BuildConfig.DEBUG && !new java.io.File(getExternalFilesDir(null), "py").isDirectory()) return;
        intent.removeExtra("run");
        new Thread(() -> {
            String out;
            long t0 = System.currentTimeMillis();
            try {
                if (!GameFs.ready()) GameFs.bind(5000);
                int dot = target.lastIndexOf('.');
                PyObject r = Python.getInstance().getModule(target.substring(0, dot)).callAttr(target.substring(dot + 1));
                out = String.valueOf(r);
            } catch (Throwable t) {
                java.io.StringWriter sw = new java.io.StringWriter();
                t.printStackTrace(new java.io.PrintWriter(sw));
                out = "出错：\n" + sw;
            }
            out = target + "（" + (System.currentTimeMillis() - t0) + " ms）\n" + out;
            say(out);
            try (java.io.FileOutputStream fo = new java.io.FileOutputStream(new java.io.File(getExternalFilesDir(null), "result.txt"))) {
                fo.write(out.getBytes(java.nio.charset.StandardCharsets.UTF_8));
            } catch (Exception ignored) {
            }
        }).start();
    }
}
