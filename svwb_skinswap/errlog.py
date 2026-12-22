"""被忽略的错误也留下记录。

有些步骤失败了不影响大局（读不到缩略图、某个目录打不开……），代码里用 except 接住、继续往下走。以前接住后什么都不写，
用户遇到怪问题时日志里一点线索都没有。现在这种地方调用 note()：照样继续，但第一次出错时把原因写进 app.log，
同一处之后只计次数；体检报告里会列出来（summary）。

只用标准库、自己绝不抛错，任何模块都能放心导入。可能的失败本来就很平常、不值得记的地方（关文件、日志本身写失败），
保持 except … pass，但要在那一行写明为什么（tools/test_quality.py 会查）。
"""
import os
import sys
import threading
import time

MAX_PLACES = 200                  # 最多记这么多处，再多只计总数，免得占内存
_lock = threading.Lock()
_seen = {}                        # (文件, 行号) → {'n', 'first', 'last', 'func', 'error'}
_dropped = 0


def _where(tb):
    """出错的 try 所在位置，和真正抛错的位置（同一个就只写一个）。"""
    def fmt(t):
        co = t.tb_frame.f_code
        return os.path.basename(co.co_filename), t.tb_lineno, co.co_name
    first = fmt(tb)
    while tb.tb_next:
        tb = tb.tb_next
    return first, fmt(tb)


def note(what=''):
    """在 except 里调用：记下当前正在处理的错误。what：可选，用一句话说明是在做什么。"""
    global _dropped
    try:
        _t, ex, tb = sys.exc_info()
        if ex is None or tb is None:
            return
        (f, ln, fn), (f2, ln2, fn2) = _where(tb)
        err = f'{type(ex).__name__}: {ex}'[:300]
        now = time.time()
        with _lock:
            r = _seen.get((f, ln))
            if r:
                r['n'] += 1
                r['last'], r['error'] = now, err
                return
            if len(_seen) >= MAX_PLACES:
                _dropped += 1
                return
            _seen[(f, ln)] = {'n': 1, 'first': now, 'last': now, 'func': fn, 'error': err}
        inner = '' if (f2, ln2) == (f, ln) else f'，出错在 {f2}:{ln2} {fn2}'
        print(f'[忽略的错误] {f}:{ln} {fn}{"（" + what + "）" if what else ""}：{err}{inner}', flush=True)
    except Exception:
        pass                      # 记录本身出错时不能再影响调用的地方


def summary(limit=50):
    """[一行文字]：这次运行里被忽略过的错误，次数多的在前。"""
    with _lock:
        rows = sorted(((k, dict(v)) for k, v in _seen.items()), key=lambda x: -x[1]['n'])
        dropped = _dropped
    out = [f'{f}:{ln} {r["func"]}  {r["n"]} 次  最近 {time.strftime("%H:%M:%S", time.localtime(r["last"]))}  {r["error"]}'
           for (f, ln), r in rows[:limit]]
    if len(rows) > limit or dropped:
        out.append(f'（另有 {max(0, len(rows) - limit)} 处没列出，{dropped} 次没记下）')
    return out


def reset():
    """清空记录（自测用）。"""
    global _dropped
    with _lock:
        _seen.clear()
        _dropped = 0
