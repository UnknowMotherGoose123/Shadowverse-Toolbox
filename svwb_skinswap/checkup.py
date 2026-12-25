"""体检（2026-12-14）：在游戏日志里找已知错误、对照工具的替换时间、把体检结果写成文本。

这里只放「读文件、算结果」的纯逻辑（方便单独测试），读游戏状态、拼界面数据在 server.Backend.checkup。
全部只读：不写游戏目录，也不改工具数据目录。

游戏日志（Player.log）里的已知错误，特征都是照用户真实日志定的（gamelogs 里 12-09～12-13 的备份）：
- 开局被踢回标题：界面上弹「未能正常跳转至已开始的对战。请返回标题画面后重返对战。」，这句话本身不写日志。
  日志里看得到的是对战场景被「软重启」卸掉：`[HybridCLR]SceneManagerHook:UnloadSceneAsync:Battle`
  紧跟着 `Wizard2.Application.<OnSoftwareResetAsync>`（正常打完一局回主页不走软重启）。
  打了诊断补丁（设置里「诊断：记录开局被踢的原因」）时，前面还有 `UnityEngine.Debug:LogError(Object)`
  + `Wizard2.View.<StartDirectionAsync>d__` 打出的真正原因（例如 BattleStartCutin.LoadLeaderAssetAsync 空引用）。
  国服的主页背景也是 Battle 场景，但从主页软重启时卸的是 Home（见 20261209-234041 那份），不会误判。
- 资源同步失败：`[Wizard2AssetDownloader::SetNtDownloadErrorInfo] error code:…;url:…/manifests/…`。
  失败后没进过主页（没有 `ChangeScene:Home`）的话，下次启动游戏会把资源索引清空、要求重新下载约 30 GB
  （见 core.SkinSwapper.last_sync_failed 的注释，2026-12-12 实测）。
"""
import io
import os
import re
import time
import zipfile

from . import memuse, privacy

# 备份的游戏日志文件名：日志最后写入的时间（≈ 那次游戏退出的时间）+ 国服/国际服，见 server.Backend._backup_game_logs
LOG_NAME_RE = re.compile(r'^(\d{8}-\d{6})_(.+)\.log$')

KIND_LABEL = {'kick': '开局被踢回标题', 'sync': '资源同步失败'}

_EXC_RE = re.compile(rb'^([A-Za-z_][\w.`]*(?:Exception|Error)):\s?(.*)$')
_APPLY_RE = re.compile(r'^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\] \[(?:ok|warn)\] (替换完成|已全部还原|还原了 \d+ 个条目)(.*)$')

SYNC_MARK = b'[Wizard2AssetDownloader::SetNtDownloadErrorInfo]'
RESET_MARKS = (b'OnSoftwareResetAsync', b'SoftwareResetCoreAsync')
DIAG_MARKS = (b'<StartDirectionAsync>d__', b'<LoadResourceAsync>d__')


def parse_log_name(name):
    """'20261213-213518_国服.log' → (时间戳, '国服')；认不出返回 (None, '')。"""
    m = LOG_NAME_RE.match(os.path.basename(name))
    if not m:
        return None, ''
    try:
        return time.mktime(time.strptime(m.group(1), '%Y%m%d-%H%M%S')), m.group(2)
    except (ValueError, OverflowError):
        return None, ''


def _exc_reason(lines, lo, hi):
    """lines[lo:hi] 里第一个异常：'NullReferenceException（出错位置）'；没有返回 ''。"""
    for k in range(lo, hi):
        m = _EXC_RE.match(lines[k].strip())
        if not m:
            continue
        name = m.group(1).decode('utf-8', 'replace').rsplit('.', 1)[-1]
        where = ''
        for j in range(k + 1, min(hi, k + 4)):
            s = lines[j].strip()
            if s.startswith(b'at '):
                where = s[3:].split(b' (', 1)[0].decode('utf-8', 'replace')
                break
        msg = m.group(2).decode('utf-8', 'replace').strip()
        out = name + (f'（{where}）' if where else '') + (f'：{msg}' if msg and not where else '')
        return out[:200]
    return ''


def scan_game_log(data):
    """在一份游戏日志里找已知错误。返回
    {'kicks': [{'diag': 有诊断补丁的记录, 'reason': 原因或 ''}], 'sync': 同步失败次数, 'syncHome': 失败后进过主页}。"""
    lines = data.split(b'\n')
    n = len(lines)
    kicks, diag_at = [], []
    sync, last_sync = 0, -1
    last_battle = -1
    for i, ln in enumerate(lines):
        if b'LoadScene Battle' in ln:
            last_battle = i
        if SYNC_MARK in ln:
            sync += 1
            last_sync = i
        if b'Debug:LogError(Object)' in ln and any(any(d in w for d in DIAG_MARKS) for w in lines[i + 1:i + 4]):
            diag_at.append(i)
        if b'UnloadSceneAsync:Battle' in ln and any(any(r in w for r in RESET_MARKS) for w in lines[i + 1:i + 8]):
            lo = last_battle if 0 <= last_battle < i and i - last_battle < 3000 else max(0, i - 400)
            diag = any(lo <= d < i for d in diag_at)
            kicks.append({'diag': diag, 'reason': _exc_reason(lines, lo, i) if diag else '', 'at': i})
    # 诊断补丁记下了原因、后面却没看到软重启（日志被截断等）：也算一次
    # （一次被踢会打出两处诊断记录：内层 LoadResourceAsync、外层 StartDirectionAsync，挨得近的算同一次）
    for d in diag_at:
        if not any(0 <= k['at'] - d < 3000 or (k.get('orphan') and 0 <= d - k['at'] < 400) for k in kicks):
            lo = last_battle if 0 <= last_battle < d else max(0, d - 400)
            kicks.append({'diag': True, 'reason': _exc_reason(lines, lo, min(n, d + 1)), 'at': d, 'orphan': True})
    home = last_sync >= 0 and any(b'ChangeScene:Home' in w for w in lines[last_sync:])
    return {'kicks': [{'diag': k['diag'], 'reason': k['reason']} for k in sorted(kicks, key=lambda x: x['at'])],
            'sync': sync, 'syncHome': bool(home)}


class LogScanner:
    """扫描 gamelogs 目录（按文件名、大小、修改时间缓存，界面轮询时不重复读）。"""

    def __init__(self):
        self._cache = {}

    def scan_file(self, path):
        try:
            st = os.stat(path)
        except OSError:
            return None
        key = (path, st.st_size, st.st_mtime_ns)
        hit = self._cache.get(path)
        if hit and hit[0] == key:
            return hit[1]
        try:
            res = scan_game_log(memuse.read_tail(path))
        except OSError:
            return None
        self._cache[path] = (key, res)
        return res

    def sessions(self, log_dir, limit=30):
        """gamelogs 里最近 limit 份日志（旧的在前）：[{'file','time','tag','kicks','sync','syncHome'}]。"""
        try:
            names = [f for f in os.listdir(log_dir) if f.endswith('.log')]
        except OSError:
            return []
        items = []
        for f in names:
            t, tag = parse_log_name(f)
            if t is None:
                try:
                    t = os.path.getmtime(os.path.join(log_dir, f))
                except OSError:
                    continue
            items.append((t, f, tag))
        items.sort()
        out = []
        for t, f, tag in items[-limit:]:
            res = self.scan_file(os.path.join(log_dir, f))
            if res is None:
                continue
            out.append({'file': f, 'time': t, 'tag': tag, **res})
        return out


def apply_times(log_paths):
    """工具日志（recent.log.old、recent.log）里每次真正写了游戏的替换/还原：[(时间戳, '替换完成：…')]，旧的在前。
    「游戏里已经是这个替换方案」那种没写文件的不算；演示模式的不算。"""
    out = []
    for p in log_paths:
        try:
            with open(p, encoding='utf-8', errors='replace') as fp:
                for line in fp:
                    m = _APPLY_RE.match(line)
                    if not m or '演示模式' in m.group(3):
                        continue
                    try:
                        t = time.mktime(time.strptime(m.group(1), '%Y-%m-%d %H:%M:%S'))
                    except (ValueError, OverflowError):
                        continue
                    text = (m.group(2) + m.group(3)).split('。', 1)[0].strip()      # 去掉「。启动游戏即可看到效果」
                    out.append((t, text[:120]))
        except OSError:
            continue
    out.sort()
    return out


FIRST_WINDOW = 3 * 3600         # 最早那份日志前面没有更早的游戏记录：替换在它退出前 3 小时内才算「刚替换过」


def annotate(sessions, applies):
    """给每次游戏标上「这次游戏前工具刚替换过吗」：
    上一次游戏退出之后、这次游戏退出之前有过替换/还原，就是这次游戏是替换后第一次开（justApplied）。
    lastApply：这次游戏退出前最近一次替换/还原。sessions 要旧的在前（LogScanner.sessions 的顺序）。"""
    for k, s in enumerate(sessions):
        t = s['time']
        prev = sessions[k - 1]['time'] if k else t - FIRST_WINDOW
        before = [a for a in applies if a[0] <= t]
        s['lastApply'] = {'time': before[-1][0], 'text': before[-1][1]} if before else None
        just = [a for a in before if a[0] > prev]
        s['justApplied'] = {'time': just[-1][0], 'text': just[-1][1]} if just else None
        s['firstKnown'] = k == 0
    return sessions


def session_problems(s):
    """一次游戏里的问题：[('kick'|'sync', 说明)]。"""
    out = []
    for kk in s.get('kicks') or []:
        if kk.get('diag'):
            why = kk.get('reason') or '诊断补丁记下了错误，详情在游戏日志里'
            out.append(('kick', f'开局被踢回标题（未能正常跳转至已开始的对战），诊断补丁记下的原因：{why}'))
        else:
            out.append(('kick', '对战开局时被踢回标题（日志里没有具体原因：当时没打诊断补丁）'))
    if s.get('sync'):
        tail = ('，之后进过主页（后来同步成功了）' if s.get('syncHome') else
                '，之后没进过主页（这种情况下次启动游戏会清空资源索引、要求重新下载约 30 GB）')
        out.append(('sync', f'登录时同步资源清单失败 {s["sync"]} 次' + tail))
    return out


def fmt_time(t, with_year=False):
    if not t:
        return '—'
    return time.strftime('%Y-%m-%d %H:%M' if with_year else '%m-%d %H:%M', time.localtime(t))


def apply_note(s):
    """「那时工具是否刚替换过」的一句话。"""
    j, last = s.get('justApplied'), s.get('lastApply')
    if j:
        return f'这次游戏前工具刚替换过（{fmt_time(j["time"])} {j["text"]}）'
    if last:
        return f'这次游戏前工具没有刚替换（上次替换/还原在 {fmt_time(last["time"])}）'
    return '工具日志里没有这之前的替换记录'


def alert_for(sessions):
    """最近一次游戏有已知错误时，给顶部横幅的提示：{'file','time','kinds','text'}；没有返回 None。"""
    if not sessions:
        return None
    s = sessions[-1]
    probs = session_problems(s)
    if not probs:
        return None
    kinds = []
    for k, _ in probs:
        if k not in kinds:
            kinds.append(k)
    what = '、'.join(KIND_LABEL[k] for k in kinds)
    return {'file': s['file'], 'time': s['time'], 'kinds': kinds,
            'text': f'上次游戏（{fmt_time(s["time"])} 退出）出现了{what}，点这里体检'}


# ---------------------------------------------------------------- 报告文本
STATUS_TEXT = {'ok': '正常', 'warn': '注意', 'bad': '有问题', 'off': '—', 'info': ''}


def render_text(res, app_name='影之诗工具箱'):
    """体检结果（Backend.checkup 的返回值）写成纯文本，导出和手机分享用。"""
    out = [f'=== {app_name} v{res.get("version", "?")} 体检报告 ===',
           f'检查时间：{fmt_time(res.get("time"), True)}']
    if res.get('demo'):
        out.append('（演示模式：不读游戏数据）')
    if res.get('summary'):
        out.append(f'结论：{res["summary"]}')
    for sec in res.get('sections') or []:
        out += ['', f'【{sec["title"]}】']
        for it in sec.get('items') or []:
            tag = it.get('value') or STATUS_TEXT.get(it.get('status'), '')
            out.append(f'- {it["label"]}：{tag}')
            if it.get('hint'):
                out.append(f'    {it["hint"]}')
            for x in it.get('list') or []:
                out.append(f'    · {x}')
    return '\n'.join(out) + '\n'


LOG_MAX = 16 << 20                 # 每份游戏日志最多带这么多：平时只有几百 KB，出错刷屏时能有好几 GB


def build_zip(report_text, tool_log_text, game_logs):
    """导出用的压缩包：体检报告.txt、工具日志.txt、游戏日志/…。game_logs：[(包里的名字, 源文件路径)]，读不到的跳过。
    用户名、玩家编号、昵称这些都遮掉（privacy）；先把全部内容看一遍再写，一份里学到的编号和昵称在别的文件里也遮。"""
    def read(src):
        b = memuse.read_tail(src, LOG_MAX)
        head = b''
        if len(b) >= LOG_MAX:
            head = f'（日志很大，只留了最后 {LOG_MAX >> 20} MB）\n'.encode()
            cut = b.find(b'\n') + 1         # 切断的半行不要：半个路径、半个「userName:」遮盖规则认不出来
            b = b[cut or 1024:]
        return (head + b).decode('utf-8', 'surrogateescape')
    s = privacy.Scrubber()
    s.learn(report_text)
    s.learn(tool_log_text)
    for _arc, src in game_logs:
        try:
            with open(src, 'rb') as fp:
                s.learn(fp.read(4 << 20).decode('utf-8', 'replace'))      # 编号和昵称只在登录时写一次，在日志开头
            s.learn(read(src))
        except OSError:
            continue
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('体检报告.txt', s.clean(report_text).encode('utf-8-sig'))
        z.writestr('工具日志.txt', s.clean(tool_log_text).encode('utf-8-sig'))
        for arc, src in game_logs:
            try:
                z.writestr('游戏日志/' + arc, s.clean(read(src)).encode('utf-8', 'surrogateescape'))
            except OSError:
                continue
    return buf.getvalue()
