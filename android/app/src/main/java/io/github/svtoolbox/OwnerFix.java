package io.github.svtoolbox;

import android.system.ErrnoException;
import android.system.Os;
import android.system.OsConstants;
import android.system.StructStat;

import java.io.File;
import java.util.ArrayList;
import java.util.List;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * 文件服务以 root 身份运行时（Shizuku 用 root 启动，模拟器上常见），新建的文件归 root 所有，游戏自己读不了，
 * 会卡在标题画面「正在加载」；还原也是重新写文件，所以还原也没用（2026-12-24）。
 * 这里把写进 Android/data/包名 或（Root 模式下）私有目录 /data/user/<用户>/包名、/data/data/包名 下的文件改成和游戏自己的文件一样的归属。shell 身份运行时改不了归属，也不需要改。
 */
final class OwnerFix {
    private static final Pattern PKG = Pattern.compile("^(.*/Android/(?:data|obb)/[^/]+|/data/(?:user/\\d+|data)/[^/]+)(?:/.*)?$");
    private static final int FIRST_APP_UID = 10000;
    private static final int PERM = 07777;

    private OwnerFix() {
    }

    private static StructStat stat(String path) {
        try {
            return Os.lstat(path);
        } catch (ErrnoException e) {
            return null;
        }
    }

    /** path 属于哪个应用：那个应用的数据目录的归属；不在支持的数据目录下、或目录本身就不归应用所有时返回 null。 */
    private static StructStat app(String path) {
        Matcher m = PKG.matcher(path.replace('\\', '/'));
        StructStat s = m.matches() ? stat(m.group(1)) : null;
        return s != null && s.st_uid >= FIRST_APP_UID ? s : null;
    }

    /** 把 path 的归属改成 app 的；like 是它要替换掉的原文件（归应用所有时照它的权限，没有就用通常的）。已经对的、改好了的返回 true。 */
    private static boolean give(String path, StructStat app, StructStat like) {
        StructStat s = stat(path);
        if (s == null || OsConstants.S_ISLNK(s.st_mode)) return false;
        if (s.st_uid == app.st_uid) return true;
        boolean ok = like != null && like.st_uid == app.st_uid;
        int gid = ok ? like.st_gid : app.st_gid;
        int mode = ok ? like.st_mode & PERM : OsConstants.S_ISDIR(s.st_mode) ? app.st_mode & PERM : 0660;
        try {
            Os.chown(path, app.st_uid, gid);
            Os.chmod(path, mode);           // chown 会清掉特殊权限位，所以放在后面
        } catch (ErrnoException e) {
            StructStat now = stat(path);
            return now != null && now.st_uid == app.st_uid && (now.st_mode & PERM) == mode;
        }
        StructStat now = stat(path);
        return now != null && now.st_uid == app.st_uid;
    }

    /** 临时文件换进游戏之前先改好，换进去的那一刻游戏就读得了。 */
    static boolean beforeRename(String from, String to) {
        StructStat app = app(to);
        return app == null || give(from, app, stat(to));
    }

    /** 建目录，新建的每一层都归应用所有。 */
    static boolean mkdirs(File dir) {
        List<String> made = new ArrayList<>();
        for (File d = dir; d != null && !d.exists(); d = d.getParentFile()) made.add(d.getPath());
        boolean ok = dir.isDirectory() || dir.mkdirs();
        StructStat app = app(dir.getPath());
        if (app != null) for (String d : made) ok &= give(d, app, null);
        return ok;
    }

    /** root 下不归应用所有的文件和目录全部改回来。返回 "改好的个数 没改成的个数"；root 不是应用的数据目录返回 null。 */
    static String fixTree(String root) {
        StructStat app = app(root);
        if (app == null) return null;
        int[] n = new int[2];
        walk(new File(root), app, n);
        return n[0] + " " + n[1];
    }

    private static void walk(File f, StructStat app, int[] n) {
        StructStat s = stat(f.getPath());
        if (s == null || OsConstants.S_ISLNK(s.st_mode)) return;
        if (s.st_uid != app.st_uid) n[give(f.getPath(), app, null) ? 0 : 1]++;
        if (!OsConstants.S_ISDIR(s.st_mode)) return;
        File[] fs = f.listFiles();
        if (fs != null) for (File x : fs) walk(x, app, n);
    }
}
