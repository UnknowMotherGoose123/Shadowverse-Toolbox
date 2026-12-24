package io.github.svtoolbox;

// File service run by Shizuku as the shell user (apps cannot access other apps' Android/data).
// Keep this file ASCII-only: the aidl tool decodes it with the system charset.
interface IFileService {
    // Shizuku's reserved destroy transaction
    void destroy() = 16777114;

    // One line per entry: "d|f<TAB>size<TAB>mtime-ms<TAB>name"; null if the directory does not exist
    String list(String path) = 1;

    // File size, or -1 if missing
    long size(String path) = 2;

    // mode: "r" / "w" (truncate) / "rw"
    ParcelFileDescriptor open(String path, String mode) = 3;

    boolean mkdirs(String path) = 4;

    boolean rename(String from, String to) = 5;

    boolean delete(String path) = 6;

    // Identity of the service process, for debugging (should be uid=2000 shell)
    String whoami() = 7;

    // Whole tree under root, streamed through a pipe (too big for one binder call):
    // one line per entry "d|f<TAB>size<TAB>mtime-ms<TAB>path relative to root"
    ParcelFileDescriptor listTree(String root) = 8;

    // Whether a process of this package is running (pidof, run as shell)
    boolean isRunning(String pkg) = 9;

    // Read-only diagnostics for a package: "dumpsys package" version lines and
    // "logcat -d" lines about hotfix / HybridCLR / frame rate. Fixed commands only.
    String diag(String pkg) = 10;

    // Force-stop the game ("am force-stop --user <userId> <pkg>", run as shell), for
    // "close the game now and apply". Only Shadowverse packages are accepted.
    // Returns "" when the command ran, otherwise the reason it did not.
    String forceStop(String pkg, int userId) = 11;

    // Deck tracker: follow the game's own log ("logcat -s Unity:I", fixed command) from
    // `since` (epoch seconds like 1734860498.361, empty = whatever is still buffered).
    // Only the lines written by our tracker patch go into the pipe, plus "#<n>" = number of
    // Unity lines seen so far (tells "no log at all" from "nothing for us yet").
    // Only the Chinese-server packages are accepted; null if not started.
    ParcelFileDescriptor trackerLog(String pkg, String since) = 12;

    void stopTrackerLog() = 13;

    // Only when the service runs as root: give files under the game's data directory that are
    // not owned by the game back to it (files written as root cannot be read by the game).
    // Returns "<fixed> <failed>", or "" when there is nothing to do here (not root, other package).
    String fixOwners(String root) = 14;
}
