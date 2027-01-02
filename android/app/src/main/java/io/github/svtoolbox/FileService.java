package io.github.svtoolbox;

import android.os.ParcelFileDescriptor;
import android.os.Process;

import java.io.File;
import java.io.FileNotFoundException;

/** 由 Shizuku 以 shell 身份（uid 2000）启动的文件服务，只做最基本的文件操作，具体处理都在 App 里的 Python。 */
public class FileService extends IFileService.Stub {

    public FileService() {
    }

    @Override
    public void destroy() {
        stopTrackerLog();                       // 不然 logcat 子进程会留着
        System.exit(0);
    }

    @Override
    public String list(String path) {
        File[] fs = new File(path).listFiles();
        if (fs == null) return null;
        StringBuilder sb = new StringBuilder();
        for (File f : fs) {
            sb.append(f.isDirectory() ? 'd' : 'f').append('\t')
              .append(f.length()).append('\t')
              .append(f.lastModified()).append('\t')
              .append(f.getName()).append('\n');
        }
        return sb.toString();
    }

    @Override
    public long size(String path) {
        File f = new File(path);
        return f.exists() ? f.length() : -1;
    }

    @Override
    public ParcelFileDescriptor open(String path, String mode) {
        int m;
        switch (mode) {
            case "w":
                m = ParcelFileDescriptor.MODE_WRITE_ONLY | ParcelFileDescriptor.MODE_CREATE | ParcelFileDescriptor.MODE_TRUNCATE;
                break;
            case "rw":
                m = ParcelFileDescriptor.MODE_READ_WRITE | ParcelFileDescriptor.MODE_CREATE;
                break;
            default:
                m = ParcelFileDescriptor.MODE_READ_ONLY;
        }
        try {
            return ParcelFileDescriptor.open(new File(path), m);
        } catch (FileNotFoundException e) {
            return null;
        }
    }

    @Override
    public boolean mkdirs(String path) {
        File f = new File(path);
        return Process.myUid() == 0 ? OwnerFix.mkdirs(f) : f.isDirectory() || f.mkdirs();
    }

    @Override
    public boolean rename(String from, String to) {
        if (Process.myUid() == 0 && !OwnerFix.beforeRename(from, to)) return false;
        return new File(from).renameTo(new File(to));
    }

    /** 以前以 root 身份写坏归属的文件改回游戏自己的。返回 "改好的个数 没改成的个数"；不是 root、或不是影之诗的目录返回空字符串。 */
    @Override
    public String fixOwners(String root) {
        if (Process.myUid() != 0 || root == null || root.contains("..")) return "";
        String norm = root.replace('\\', '/').toLowerCase(java.util.Locale.ROOT);
        if (!norm.matches(".*/android/data/[a-z0-9._]*(yzs|shadowverse)[a-z0-9._]*(/.*)?")
                && !norm.matches("/data/(?:user/\\d+|data)/[a-z0-9._]*(yzs|shadowverse)[a-z0-9._]*(/.*)?")) {
            return "";
        }
        String r = OwnerFix.fixTree(root);
        return r == null ? "" : r;
    }

    @Override
    public boolean delete(String path) {
        return new File(path).delete();
    }

    @Override
    public ParcelFileDescriptor listTree(String root) {
        ParcelFileDescriptor[] pipe;
        try {
            pipe = ParcelFileDescriptor.createPipe();
        } catch (java.io.IOException e) {
            return null;
        }
        final ParcelFileDescriptor w = pipe[1];
        new Thread(() -> {
            try (java.io.Writer out = new java.io.BufferedWriter(new java.io.OutputStreamWriter(
                    new ParcelFileDescriptor.AutoCloseOutputStream(w), java.nio.charset.StandardCharsets.UTF_8), 1 << 16)) {
                walk(new File(root), "", out);
            } catch (java.io.IOException ignored) {
            }
        }).start();
        return pipe[0];
    }

    private static void walk(File dir, String rel, java.io.Writer out) throws java.io.IOException {
        File[] fs = dir.listFiles();
        if (fs == null) return;
        for (File f : fs) {
            String r = rel.isEmpty() ? f.getName() : rel + "/" + f.getName();
            boolean d = f.isDirectory();
            out.write((d ? "d" : "f") + "\t" + f.length() + "\t" + f.lastModified() + "\t" + r + "\n");
            if (d && !isLink(f)) walk(f, r, out);      // 链接不跟进去：可能绕回上层，一直列不完
        }
    }

    private static boolean isLink(File f) {
        try {
            return android.system.OsConstants.S_ISLNK(android.system.Os.lstat(f.getPath()).st_mode);
        } catch (android.system.ErrnoException e) {
            return false;
        }
    }

    @Override
    public boolean isRunning(String pkg) {
        try {
            java.lang.Process p = Runtime.getRuntime().exec(new String[]{"pidof", pkg});
            java.io.ByteArrayOutputStream bo = new java.io.ByteArrayOutputStream();
            byte[] buf = new byte[256];
            int n;
            try (java.io.InputStream in = p.getInputStream()) {
                while ((n = in.read(buf)) > 0) bo.write(buf, 0, n);
            }
            p.waitFor();
            return bo.toString("UTF-8").trim().length() > 0;
        } catch (Exception e) {
            return false;
        }
    }

    /**
     * 「现在关闭游戏并替换」：以 shell 身份 am force-stop（和系统设置里的「强行停止」一样）。
     * 只认影之诗的包名（带 yzs 或 shadowverse：国服 com.netease.yzs*、日服/国际服 *Shadowverse*），
     * 比 Python 端找游戏目录的规则更窄（不认单独的 cygames），免得误选了别的 Cygames 游戏时把它结束。
     * 返回空字符串表示命令执行了；游戏是否真的退出由调用方接着用 isRunning 看。
     */
    @Override
    public String forceStop(String pkg, int userId) {
        if (pkg == null || !pkg.matches("[A-Za-z0-9._]+")) return "包名不合法";
        String low = pkg.toLowerCase(java.util.Locale.ROOT);
        if (!(low.contains("yzs") || low.contains("shadowverse"))) {
            return "只能关闭影之诗：" + pkg;
        }
        if (userId < 0) userId = 0;
        try {
            ProcessBuilder pb = new ProcessBuilder("am", "force-stop", "--user", String.valueOf(userId), pkg);
            pb.redirectErrorStream(true);
            java.lang.Process p = pb.start();
            java.io.ByteArrayOutputStream bo = new java.io.ByteArrayOutputStream();
            byte[] buf = new byte[4096];
            int n;
            try (java.io.InputStream in = p.getInputStream()) {
                while ((n = in.read(buf)) > 0) bo.write(buf, 0, n);
            }
            int code = p.waitFor();
            String out = bo.toString("UTF-8").trim();
            if (code != 0) return "am force-stop 返回 " + code + (out.isEmpty() ? "" : "：" + out);
            // 进程退出要一点时间：最多等 3 秒，免得界面立刻刷新时还显示「游戏正在运行」
            for (int i = 0; i < 15 && isRunning(pkg); i++) Thread.sleep(200);
            return "";
        } catch (Exception e) {
            return "执行 am force-stop 失败：" + e;
        }
    }

    private java.lang.Process trk;

    /**
     * 记牌器：跟着游戏的系统日志（Unity 标签）往后读，挑出记牌器补丁写的行送进管道。固定命令，只认国服的包名。
     * since：从哪一刻开始（秒，如 1734860498.361）；空 = 系统还留着的全部。
     * 别的行不外传，只每隔几秒报一个「#条数」：分得清「手机关了应用日志」和「还没有记牌器的内容」。
     */
    @Override
    public synchronized ParcelFileDescriptor trackerLog(String pkg, String since) {
        if (pkg == null || !pkg.matches("[A-Za-z0-9._]+") || !pkg.toLowerCase(java.util.Locale.ROOT).contains("yzs")) return null;
        if (since == null || !since.matches("(\\d{1,12}\\.\\d{3})?")) return null;
        stopTrackerLog();
        final java.lang.Process p;
        final ParcelFileDescriptor[] pipe;
        try {
            pipe = ParcelFileDescriptor.createPipe();
        } catch (java.io.IOException e) {
            return null;
        }
        try {
            java.util.List<String> c = new java.util.ArrayList<>(
                    java.util.Arrays.asList("logcat", "-b", "main", "-v", "epoch"));
            if (!since.isEmpty()) {
                c.add("-T");
                c.add(since);
            }
            c.add("-s");
            c.add("Unity:I");
            p = new ProcessBuilder(c).redirectErrorStream(true).start();
        } catch (java.io.IOException e) {
            for (ParcelFileDescriptor f : pipe) {
                try {
                    f.close();
                } catch (java.io.IOException ignored) {
                }
            }
            return null;
        }
        trk = p;
        Thread t = new Thread(() -> pumpTracker(p, pipe[1]), "tracker-log");
        t.setDaemon(true);
        t.start();
        return pipe[0];
    }

    private static void pumpTracker(java.lang.Process p, ParcelFileDescriptor w) {
        java.nio.charset.Charset u8 = java.nio.charset.StandardCharsets.UTF_8;
        try (java.io.OutputStream out = new ParcelFileDescriptor.AutoCloseOutputStream(w);
             java.io.BufferedReader in = new java.io.BufferedReader(new java.io.InputStreamReader(p.getInputStream(), u8))) {
            String l;
            long n = 0, told = 0;
            while ((l = in.readLine()) != null) {
                int i = l.indexOf(": ");
                if (i < 0) continue;
                n++;
                if (trackerLine(l.substring(i + 2))) out.write((l + "\n").getBytes(u8));
                long now = android.os.SystemClock.elapsedRealtime();
                if (told == 0 || now - told > 5000) {
                    told = now;
                    out.write(("#" + n + "\n").getBytes(u8));
                }
            }
        } catch (java.io.IOException ignored) {          // 读的那头关了，或 stopTrackerLog 结束了 logcat
        } finally {
            p.destroy();
        }
    }

    /** 记牌器补丁会写的几种行（svwb_skinswap/hotfix/tracker.py）。 */
    private static boolean trackerLine(String m) {
        return m.startsWith("Hand ") || m.startsWith("PlayCard") || m.startsWith("Card ") || m.startsWith("CardBack ")
                || m.startsWith("DeckList ") || m.startsWith("DeckSelect ") || m.contains("/deck/detail/?hash=");
    }

    @Override
    public synchronized void stopTrackerLog() {
        if (trk != null) {
            trk.destroy();
            trk = null;
        }
    }

    private static String run(String... cmd) throws Exception {
        java.lang.Process p = new ProcessBuilder(cmd).redirectErrorStream(true).start();      // 错误输出不读走，写满管道就会卡住
        java.io.ByteArrayOutputStream bo = new java.io.ByteArrayOutputStream();
        byte[] buf = new byte[65536];
        int n;
        try (java.io.InputStream in = p.getInputStream()) {
            while ((n = in.read(buf)) > 0) bo.write(buf, 0, n);
        }
        p.waitFor();
        return bo.toString("UTF-8");
    }

    /** 只读诊断：游戏包的版本信息 + 系统日志里和热更新/帧率有关的行（固定命令，不执行任意命令）。 */
    @Override
    public String diag(String pkg) {
        StringBuilder sb = new StringBuilder();
        if (pkg == null || !pkg.matches("[A-Za-z0-9._]+")) return "包名不合法";
        sb.append("== dumpsys package ").append(pkg).append(" ==\n");
        try {
            for (String line : run("dumpsys", "package", pkg).split("\n")) {
                String t = line.trim();
                if (t.startsWith("versionCode") || t.startsWith("versionName") || t.startsWith("lastUpdateTime")
                        || t.startsWith("firstInstallTime") || t.startsWith("codePath") || t.startsWith("primaryCpuAbi")
                        || t.startsWith("targetSdk") || t.startsWith("dataDir")) {
                    sb.append(t).append("\n");
                }
            }
        } catch (Exception e) {
            sb.append("读不了：").append(e).append("\n");
        }
        sb.append("== logcat（热更新 / HybridCLR / 帧率相关）==\n");
        try {
            java.util.regex.Pattern pat = java.util.regex.Pattern.compile(
                    "(?i)hybridclr|hotfix|framerate|frame rate|targetframe|vsync|application\\.bytes|view\\.bytes|version_android"
                    + "|\\.dll|md5|crc|checksum|verify|patch|loadassembly|assembly|unity.*(error|exception)");
            // Unity 的调用栈行（"I/Unity (123): Wizard2.Xxx:Method(...)"）占了绝大多数，没有信息量，去掉
            java.util.regex.Pattern frame = java.util.regex.Pattern.compile(
                    "/Unity\\s*\\(\\s*\\d+\\):\\s+[\\w.<>`$|]+[:.][\\w<>`$|]+\\(.*\\)\\s*$");
            java.util.ArrayList<String> hits = new java.util.ArrayList<>();
            for (String line : run("logcat", "-d", "-v", "time").split("\n")) {
                if (pat.matcher(line).find() && !frame.matcher(line).find()) hits.add(line);
            }
            // 留最前面和最后面各 300 行：游戏启动时加载热更新代码的日志在前面，最近的帧率设置在后面
            int n = hits.size();
            if (n > 600) sb.append("（共 ").append(n).append(" 行，只留最前和最后各 300 行）\n");
            for (int i = 0; i < n; i++) {
                if (n > 600 && i == 300) sb.append("……\n");
                if (n <= 600 || i < 300 || i >= n - 300) sb.append(hits.get(i)).append("\n");
            }
            if (hits.isEmpty()) sb.append("（没有相关的行：游戏可能还没启动过，或系统日志已被清空）\n");
        } catch (Exception e) {
            sb.append("读不了：").append(e).append("\n");
        }
        return sb.toString();
    }

    @Override
    public String whoami() {
        return "uid=" + Process.myUid() + " pid=" + Process.myPid();
    }
}
