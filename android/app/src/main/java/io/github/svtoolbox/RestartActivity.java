package io.github.svtoolbox;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;
import android.os.Process;

/**
 * 热更新包装好后重启 App 用（和 ProcessPhoenix 一个思路）：这个页面跑在独立进程（:restart），
 * 主进程退出后由它重新打开主界面，然后自己也退出。直接在主进程里重开界面的话，Python 还是旧代码。
 */
public class RestartActivity extends Activity {
    static final String EXTRA_PID = "main_pid";

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        int pid = getIntent().getIntExtra(EXTRA_PID, -1);
        if (pid > 0) Process.killProcess(pid);          // 保险：主进程还没退的话结束它
        Intent i = new Intent(this, MainActivity.class);
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TASK);
        startActivity(i);
        finish();
        Runtime.getRuntime().exit(0);
    }
}
