package io.github.svtoolbox;

import android.content.ComponentName;
import android.content.ServiceConnection;
import android.content.pm.PackageManager;
import android.os.DeadObjectException;
import android.os.IBinder;
import android.os.Looper;
import android.os.ParcelFileDescriptor;
import android.os.RemoteException;

import rikka.shizuku.Shizuku;

/**
 * 游戏目录读写的入口（给 Python 用）：通过 Shizuku 启动的 FileService 访问 Android/data。
 * Python 里：fd = GameFs.openFd(path, "r")，再 os.fdopen(fd, "rb")。
 */
public final class GameFs {
    private static volatile IFileService svc;
    private static volatile boolean everBound;
    private static final Object lock = new Object();
    private static final Object bindLock = new Object();
    private static volatile long lastAutoBindAt;

    private GameFs() {
    }

    public static boolean shizukuRunning() {
        try {
            return Shizuku.pingBinder();
        } catch (Throwable t) {
            return false;
        }
    }

    public static boolean shizukuGranted() {
        try {
            return Shizuku.pingBinder() && Shizuku.checkSelfPermission() == PackageManager.PERMISSION_GRANTED;
        } catch (Throwable t) {
            return false;
        }
    }

    public static boolean ready() {
        IFileService s = svc;
        if (s == null) return false;
        try {
            if (s.asBinder().isBinderAlive()) return true;
        } catch (Throwable ignored) {
        }
        synchronized (lock) {
            if (svc == s) svc = null;
        }
        return false;
    }

    private static final ServiceConnection conn = new ServiceConnection() {
        @Override
        public void onServiceConnected(ComponentName name, IBinder binder) {
            synchronized (lock) {
                svc = IFileService.Stub.asInterface(binder);
                everBound = true;
                lock.notifyAll();
            }
        }

        @Override
        public void onServiceDisconnected(ComponentName name) {
            synchronized (lock) {
                svc = null;
                lock.notifyAll();
            }
        }
    };

    static final int SERVICE_REV = 6;     // 1：加了只读的 diag(pkg)；2：diag 的日志过滤改了；3：加了 forceStop；4：修死绑卡死与自动重连；5：加了 trackerLog（记牌器）；6：以 root 运行时写的文件归游戏所有，加了 fixOwners

    static Shizuku.UserServiceArgs args() {
        return new Shizuku.UserServiceArgs(new ComponentName(BuildConfig.APPLICATION_ID, FileService.class.getName()))
                .daemon(false)
                .processNameSuffix("fs")
                .debuggable(BuildConfig.DEBUG)
                // 文件服务自己的版本：Shizuku 按它判断要不要换掉正在跑的旧服务。
                // 服务加了方法（如 diag）就把末尾加一，不用为此改 App 的版本号
                .version(BuildConfig.VERSION_CODE * 100 + SERVICE_REV);
    }

    private static void clearDeadSvc() {
        IFileService s = svc;
        if (s == null) return;
        boolean alive = false;
        try {
            alive = s.asBinder().isBinderAlive();
        } catch (Throwable ignored) {
        }
        if (!alive) {
            synchronized (lock) {
                if (svc == s) svc = null;
            }
        }
    }

    /** 启动文件服务（要先拿到 Shizuku 授权），最多等 timeoutMs 毫秒。 */
    public static boolean bind(long timeoutMs) {
        if (ready()) return true;
        // onServiceConnected 回调跑在主线程，不能在主线程阻塞等待
        if (Looper.myLooper() == Looper.getMainLooper()) return false;
        synchronized (bindLock) {
            if (ready()) return true;
            if (!shizukuGranted()) return false;
            boolean hadDead = everBound || svc != null;
            clearDeadSvc();
            if (hadDead) {
                // 上一个服务刚死、Shizuku 主线程回调可能还没清完缓存，先解绑清理再重新绑定
                try {
                    Shizuku.unbindUserService(args(), conn, false);
                } catch (Throwable ignored) {
                }
            }
            long deadline = System.currentTimeMillis() + Math.max(1000L, timeoutMs);
            for (int attempt = 0; attempt < 2 && !ready(); attempt++) {
                long leftTotal = deadline - System.currentTimeMillis();
                if (leftTotal <= 0 || !shizukuGranted()) break;
                if (attempt > 0) {
                    // 第一次没连上（常见于热更新重启时旧服务正在退出或卡住）：清掉旧绑定再试一次
                    clearDeadSvc();
                    try {
                        Shizuku.unbindUserService(args(), conn, false);
                    } catch (Throwable ignored) {
                    }
                    try {
                        Shizuku.unbindUserService(args(), conn, true);
                    } catch (Throwable ignored) {
                    }
                    try {
                        Thread.sleep(250);
                    } catch (InterruptedException e) {
                        break;
                    }
                    leftTotal = deadline - System.currentTimeMillis();
                    if (leftTotal <= 0 || !shizukuGranted()) break;
                }
                try {
                    Shizuku.bindUserService(args(), conn);
                } catch (Throwable ignored) {
                    continue;
                }
                long stepEnd = (attempt == 0 && leftTotal > 7000)
                        ? System.currentTimeMillis() + Math.min(6000L, leftTotal / 2)
                        : deadline;
                synchronized (lock) {
                    while (!ready()) {
                        long left = stepEnd - System.currentTimeMillis();
                        if (left <= 0) break;
                        try {
                            lock.wait(left);
                        } catch (InterruptedException e) {
                            break;
                        }
                    }
                }
            }
            return ready();
        }
    }

    /** 出于文件服务缺失给出的具体诊断提示。 */
    public static String missingReason() {
        if (!shizukuRunning()) return "Shizuku 没有运行，请打开 Shizuku 并用无线调试启动";
        if (!shizukuGranted()) return "还没有给本工具授权 Shizuku，请在 Shizuku 里允许本工具";
        return "Shizuku 没能拉起文件服务，请点重试或打开 Shizuku 重启它";
    }

    private static IFileService need() {
        if (!ready()) bind(8000);
        IFileService s = svc;
        if (s == null || !ready()) throw new IllegalStateException("文件服务没有启动（" + missingReason() + "）");
        return s;
    }

    private static IFileService rebindOnce(IFileService failed) {
        synchronized (lock) {
            if (svc == failed) svc = null;
        }
        bind(8000);
        return need();
    }

    public static String whoami() throws RemoteException {
        IFileService s = need();
        try {
            return s.whoami();
        } catch (DeadObjectException e) {
            return rebindOnce(s).whoami();
        }
    }

    public static String list(String path) throws RemoteException {
        IFileService s = need();
        try {
            return s.list(path);
        } catch (DeadObjectException e) {
            return rebindOnce(s).list(path);
        }
    }

    public static long size(String path) throws RemoteException {
        IFileService s = need();
        try {
            return s.size(path);
        } catch (DeadObjectException e) {
            return rebindOnce(s).size(path);
        }
    }

    /** 打开文件，返回可交给 Python os.fdopen 的文件描述符；失败返回 -1。 */
    public static int openFd(String path, String mode) throws RemoteException {
        IFileService s = need();
        ParcelFileDescriptor pfd;
        try {
            pfd = s.open(path, mode);
        } catch (DeadObjectException e) {
            pfd = rebindOnce(s).open(path, mode);
        }
        return pfd == null ? -1 : pfd.detachFd();
    }

    /** 整棵目录树（经管道传回），返回可交给 Python os.fdopen 的文件描述符；失败返回 -1。 */
    public static int listTreeFd(String root) throws RemoteException {
        IFileService s = need();
        ParcelFileDescriptor pfd;
        try {
            pfd = s.listTree(root);
        } catch (DeadObjectException e) {
            pfd = rebindOnce(s).listTree(root);
        }
        return pfd == null ? -1 : pfd.detachFd();
    }

    /** 只读诊断（游戏版本 + 相关系统日志）；文件服务是旧版、没有这个方法时返回说明文字。 */
    public static String diag(String pkg) {
        if (!ready()) bind(5000);
        IFileService s = svc;
        if (s == null || !ready()) return "文件服务没有启动（" + missingReason() + "）";
        try {
            return s.diag(pkg);
        } catch (DeadObjectException e) {
            try {
                return rebindOnce(s).diag(pkg);
            } catch (Exception e2) {
                return "文件服务不支持诊断（可能还是旧版服务，重启 Shizuku 或重新打开 App 后再试）：" + e2;
            }
        } catch (Exception e) {
            return "文件服务不支持诊断（可能还是旧版服务，重启 Shizuku 或重新打开 App 后再试）：" + e;
        }
    }

    /**
     * 「现在关闭游戏」：强行停止游戏（am force-stop，以 shell 身份）。返回空字符串表示命令执行了，否则是原因。
     * Python 端用 hasattr(GameFs, 'forceStop') 判断外壳支不支持，旧外壳（只装了更新包）不显示这个按钮。
     */
    public static String forceStop(String pkg, int userId) {
        if (!ready()) bind(5000);
        IFileService s = svc;
        if (s == null || !ready()) return "文件服务没有启动（" + missingReason() + "）";
        try {
            String r = s.forceStop(pkg, userId);
            // 新服务从不返回 null；旧服务（没有这个方法）不认事务码时代理读到的是 null，当成不支持
            return r == null ? "文件服务不支持关闭游戏（可能还是旧版服务，重启 Shizuku 或重新打开 App 后再试）" : r;
        } catch (DeadObjectException e) {
            try {
                String r = rebindOnce(s).forceStop(pkg, userId);
                return r == null ? "文件服务不支持关闭游戏（可能还是旧版服务，重启 Shizuku 或重新打开 App 后再试）" : r;
            } catch (Exception e2) {
                return "文件服务不支持关闭游戏（可能还是旧版服务，重启 Shizuku 或重新打开 App 后再试）：" + e2;
            }
        } catch (Exception e) {
            return "文件服务不支持关闭游戏（可能还是旧版服务，重启 Shizuku 或重新打开 App 后再试）：" + e;
        }
    }

    /**
     * 记牌器：跟着游戏日志读（见 FileService.trackerLog），返回可交给 Python os.fdopen 的文件描述符；开不了返回 -1。
     */
    public static int trackerLogFd(String pkg, String since) throws RemoteException {
        IFileService s = need();
        ParcelFileDescriptor pfd;
        try {
            pfd = s.trackerLog(pkg, since);
        } catch (DeadObjectException e) {
            pfd = rebindOnce(s).trackerLog(pkg, since);
        }
        return pfd == null ? -1 : pfd.detachFd();
    }

    /** 停止读日志。文件服务已经不在了就不用管（logcat 是它的子进程，管道断了会自己退出）。 */
    public static void stopTrackerLog() {
        IFileService s = svc;
        if (s == null) return;
        try {
            s.stopTrackerLog();
        } catch (Exception ignored) {
        }
    }

    /** 游戏进程是否在运行（文件服务没启动时按冷却自动重连一次，连不上则返回 false）。 */
    public static boolean isRunning(String pkg) {
        if (!ready()) {
            long now = System.currentTimeMillis();
            if (now - lastAutoBindAt >= 12000 && shizukuGranted()) {
                lastAutoBindAt = now;
                bind(4000);
            }
        }
        IFileService s = svc;
        if (s == null || !ready()) return false;
        try {
            return s.isRunning(pkg);
        } catch (DeadObjectException e) {
            synchronized (lock) {
                if (svc == s) svc = null;
            }
            return false;
        } catch (RemoteException e) {
            return false;
        }
    }

    public static boolean mkdirs(String path) throws RemoteException {
        IFileService s = need();
        try {
            return s.mkdirs(path);
        } catch (DeadObjectException e) {
            return rebindOnce(s).mkdirs(path);
        }
    }

    public static boolean rename(String from, String to) throws RemoteException {
        IFileService s = need();
        try {
            return s.rename(from, to);
        } catch (DeadObjectException e) {
            return rebindOnce(s).rename(from, to);
        }
    }

    /**
     * 文件服务以 root 运行时，把以前写成 root 的游戏文件改回游戏自己的，返回 "改好的个数 没改成的个数"，不用改返回 ""。
     * Python 端用 hasattr(GameFs, 'fixOwners') 判断外壳支不支持（只装了更新包的旧外壳没有）。
     */
    public static String fixOwners(String root) throws RemoteException {
        IFileService s = need();
        try {
            return s.fixOwners(root);
        } catch (DeadObjectException e) {
            return rebindOnce(s).fixOwners(root);
        }
    }

    public static boolean delete(String path) throws RemoteException {
        IFileService s = need();
        try {
            return s.delete(path);
        } catch (DeadObjectException e) {
            return rebindOnce(s).delete(path);
        }
    }
}
