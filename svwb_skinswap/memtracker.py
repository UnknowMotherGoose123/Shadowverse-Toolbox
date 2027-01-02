# -*- coding: utf-8 -*-
"""国际服记牌器：只读游戏进程的内存，拿自己这边的手牌、场上、牌库张数和打出过的牌（2026-12-19 加的）。

国服靠改热更新代码让游戏写日志（hotfix._tracker_bodies）；国际服的逻辑编译在 GameAssembly.dll 里，没有能这样改的代码。
这里不改游戏文件、不往游戏里写任何东西，只用 ReadProcessMemory 读：
  BattleViewServerData._players[0]（自己，BattleStatePlayerMpo）→ HandCards / FieldCards / DeckCount / Turn / PlayedCardIds …
  DeckInfoList.DeckInfoDataList → DeckInfo.CardList：自己的卡组（按赛制分的清单）
游戏是 Unity 2022.3 的 il2cpp：每个类在内存里有一个 Il2CppClass，带名字和字段表（名字 → 偏移）。按名字现找、偏移现读，
不写死地址，游戏更新后只要类和字段没改名就还能用。对手那一份（_players[1]）只读一项：打出过的牌（PlayedCardIds，
游戏的「已打出的牌」页面就有），手牌、场上都不读。加入手牌的衍生牌是哪张只在服务器推来的明细里，用完就丢，隔一会儿读一次内存接不住，所以没有对手的衍生法术。
只收挂在 DeckInfoList 里的 DeckInfo：扫码、好友分享、一起玩来的别人的卡组是单独的 DeckInfo，不挂在清单里，不读也不存
（2026-12-19 按游戏的类型表核对：用到 DeckInfoList 的都是「我的卡组」界面，外加练习里电脑对手的，赛制 127）。
例外是双选：它的卡组不在清单里，按赛制号认（别人分享来的卡组码解析出来不带双选的赛制号）；选到一半的不要，满 30 张才收。
魔力增幅：手牌里每张牌自己的次数读得到，总次数按这些数字推算（Battle.boost）；两个字段没有就不读，别的照常。

卡组：只在选卡组的界面和结算界面才在内存里，开打后就没了，所以大厅里要勤看，见过的记在本机（store）下次接着用。
服务器不说这局用的是哪副，靠牌的编号顺序和手牌认（pick_deck）；仍分不出来由用户在小窗里选（choices）。
练习里电脑对手的卡组（赛制 127）不要。
只有小窗开着（一直有人调 touch）时才读，小窗关掉就停（stop），一直没人要数据也会停；同一次开游戏里接着读时，这局的记录不丢。扫描分小块、低优先级，别让游戏掉帧。
"""
import json
import os
import re
import struct
import threading
import time
from collections import Counter

from .cardtracker import PICK_MODES, PICK_SIZE, PORTAL, Battle, deck_start

PROCESS = 'shadowversewb.exe'
VIEW, DECK, DECKS = 'BattleViewServerData', 'DeckInfo', 'DeckInfoList'
CHUNK = 4 << 20
PIECE = 64 << 10
# Il2CppClass（Unity 2022.3，64 位）：名字、命名空间、自己（element_class、klass 两处都指向自己，用来认真假）、父类、字段表
K_NAME, K_NS, K_ELEM, K_PARENT, K_SELF, K_FIELDS, K_HEAD = 0x10, 0x18, 0x40, 0x58, 0x78, 0x80, 0x88
FIELD = 0x20                              # FieldInfo：名字、类型、所属类、偏移 int32、token
ARR_LEN, ARR_DATA, LIST_ITEMS, LIST_SIZE = 0x18, 0x20, 0x10, 0x18
PLAYER = ('handcards', 'fieldcards', 'deckcount', 'turn', 'isfirstside', 'isendmulligan', 'playedcardids')
CPU_MODE, PRESET_MODES = 127, (90, 93)     # 赛制：电脑对手的卡组；官方预设、体验卡组（自己组的是 1 等）
KEEP = 60                                 # 本机最多记几副见过的卡组
IDLE = 75                                 # 这么多秒没人要数据就停。小窗被游戏盖住、最小化时浏览器可能一分钟才让它要一次，不能比这短
POLL = 0.3                                # 对局中多久看一次有没有新状态（没变化时只读几个指针）
STALE = 40                                # 对局这么久没变化：可能已经结束，隔一会儿找一次新的对局
GAP = 2.0, 8.0                            # 没有对局时、对局没动静时，隔多久找一次
FAILS = 10                                # 连着这么多次读不到，才当这局的对象没了（偶尔一次多半是游戏正在换）
GONE = 60                                 # 游戏开着这么多秒、整遍找了几次都没有要找的类名：多半是游戏更新改了名


class MemError(RuntimeError):
    pass


class Layout(MemError):
    """类找到了但字段和预期不一样（游戏更新改了名）。"""


def _norm(name):
    m = re.match(r'<(\w+)>k__BackingField$', name)
    return (m.group(1) if m else name).lstrip('_').lower()


def find_pid(name=PROCESS):
    """游戏进程号，没开返回 0。"""
    import ctypes
    from ctypes import wintypes as w

    class Entry(ctypes.Structure):
        _fields_ = [('dwSize', w.DWORD), ('cntUsage', w.DWORD), ('pid', w.DWORD), ('heap', ctypes.c_size_t), ('module', w.DWORD),
                    ('threads', w.DWORD), ('parent', w.DWORD), ('pri', w.LONG), ('flags', w.DWORD), ('exe', w.WCHAR * 260)]
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.CreateToolhelp32Snapshot.restype, k.CreateToolhelp32Snapshot.argtypes = w.HANDLE, [w.DWORD, w.DWORD]
    k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [w.HANDLE, ctypes.POINTER(Entry)]
    k.CloseHandle.argtypes = [w.HANDLE]
    h = k.CreateToolhelp32Snapshot(2, 0)
    if not h or h == w.HANDLE(-1).value:
        return 0
    try:
        e = Entry()
        e.dwSize = ctypes.sizeof(e)
        ok = k.Process32FirstW(h, ctypes.byref(e))
        while ok:
            if e.exe.lower() == name:
                return int(e.pid)
            ok = k.Process32NextW(h, ctypes.byref(e))
    finally:
        k.CloseHandle(h)
    return 0


class Process:
    """另一个进程的内存，只申请读的权限（PROCESS_VM_READ | PROCESS_QUERY_INFORMATION），没有写的入口。"""

    def __init__(self, pid):
        import ctypes
        from ctypes import wintypes as w
        self.c = ctypes
        self.pid = pid
        k = self.k = ctypes.WinDLL('kernel32', use_last_error=True)

        class Info(ctypes.Structure):
            _fields_ = [('base', ctypes.c_uint64), ('alloc', ctypes.c_uint64), ('aprot', w.DWORD), ('part', w.DWORD),
                        ('size', ctypes.c_uint64), ('state', w.DWORD), ('prot', w.DWORD), ('type', w.DWORD), ('pad', w.DWORD)]
        self.Info = Info
        k.OpenProcess.restype, k.OpenProcess.argtypes = w.HANDLE, [w.DWORD, w.BOOL, w.DWORD]
        k.ReadProcessMemory.argtypes = [w.HANDLE, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
        k.VirtualQueryEx.restype = ctypes.c_size_t
        k.VirtualQueryEx.argtypes = [w.HANDLE, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_size_t]
        k.GetExitCodeProcess.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
        k.CloseHandle.argtypes = [w.HANDLE]
        self.h = k.OpenProcess(0x0410, False, pid)
        if not self.h:
            raise MemError('读不了游戏：没有权限。游戏要是用管理员身份开的，工具也要用管理员身份打开'
                           if ctypes.get_last_error() == 5 else f'打不开游戏进程（错误 {ctypes.get_last_error()}）')
        self.dw = w.DWORD
        k.GetProcessTimes.argtypes = [w.HANDLE] + [ctypes.POINTER(ctypes.c_uint64)] * 4
        t = [ctypes.c_uint64() for _ in range(4)]
        k.GetProcessTimes(self.h, *[ctypes.byref(x) for x in t])
        self.ident = (pid, t[0].value)           # 进程号会被重复使用，连启动时间一起才算同一次开游戏

    def close(self):
        if self.h:
            self.k.CloseHandle(self.h)
            self.h = None

    def alive(self):
        c = self.dw()
        return bool(self.h and self.k.GetExitCodeProcess(self.h, self.c.byref(c)) and c.value == 259)

    def read(self, addr, n):
        """读 n 字节；读不到返回 None。"""
        if not 0x10000 <= addr < 0x7FFFFFFF0000:
            return None
        buf, got = self.c.create_string_buffer(n), self.c.c_size_t()
        if not self.k.ReadProcessMemory(self.h, addr, buf, n, self.c.byref(got)) or got.value != n:
            return None
        return buf.raw

    def ptr(self, addr):
        b = self.read(addr, 8)
        return struct.unpack('<Q', b)[0] if b else 0

    def text(self, addr, limit=160):
        """以 0 结尾的字符串；靠近页尾读不满时退一步少读点。"""
        for n in (limit, 4096 - addr % 4096):
            b = self.read(addr, n) if n else None
            if b and b'\0' in b:
                return b[:b.index(b'\0')].decode('utf-8', 'replace')
        return ''

    def regions(self, heap=True):
        """[(起点, 大小)]。heap=True 只要可读写的私有内存（托管对象和类都在这里），否则所有能读的。"""
        out, addr, i = [], 0x10000, self.Info()
        while addr < 0x7FFFFFFF0000 and self.k.VirtualQueryEx(self.h, addr, self.c.byref(i), self.c.sizeof(i)):
            p = i.prot & 0xFF
            if i.state == 0x1000 and not i.prot & 0x700:           # 已提交，不是保护页，也不是显卡用的（读起来很慢，里面也没有对象）
                if (i.type == 0x20000 and p == 0x04) if heap else p in (0x02, 0x04, 0x08, 0x20, 0x40, 0x80):
                    out.append((i.base, i.size))
            addr = i.base + i.size
        return out


class Reader:
    """在一个游戏进程里找类、找对象、读对局。"""

    def __init__(self, proc, stop=lambda: False):
        self.p, self.stop = proc, stop
        self.klass = {}                  # 类名 → 地址
        self.fld = {}                    # 类地址 → {字段名: 偏移}
        self.kname = {}                  # 类地址 → 名字
        self.managed = {}                # 内存块 → 是不是托管堆（有没有字符串对象）
        self.str_klass, self.str_names = 0, set()      # System.String 的类；它的名字在哪
        self.passes = 0
        self.holes = 0
        self.strings, self.full = {}, False
        self.whole, self.lost = set(), {}         # 见过完整名字的类名；类名 → 找了几次都没有完整的名字
        self.cost = {}                   # 给诊断看的：上次扫描用时、扫了多少

    # ---------------------------------------------------------------- 扫描
    def _chunks(self, regions, overlap=0):
        for base, size in regions:
            off = 0
            while off < size:
                if self.stop():
                    raise MemError('停止')
                n = min(CHUNK, size - off)
                b = self.p.read(base + off, min(n + overlap, size - off))
                if b:
                    yield (base, size), base + off, b
                else:                    # 游戏正好放掉了其中一小段，整块就读不了：拆小再读，别把 4 MB 全跳过
                    self.holes += 1
                    for o in range(off, off + n, PIECE):
                        b = self.p.read(base + o, min(PIECE + overlap, size - o)) or self.p.read(base + o, min(PIECE, size - o))
                        if b:
                            yield (base, size), base + o, b
                off += n
                time.sleep(0.001)        # 让出时间，别和游戏抢内存带宽

    def find_classes(self, names=(VIEW, DECKS)):
        """按名字找 Il2CppClass。先找名字字符串的位置，再找哪里存着指向它的指针。游戏还没用到的类找不到，过会儿再来。
        单独的卡组（DECK）顺便找，找不到不算没找齐：从清单里的卡组也能认出来，见 deck。"""
        import numpy as np
        t = time.perf_counter()
        want = [n for n in (*names, DECK) if n not in self.klass]
        need = [n for n in want if n not in self.strings]
        if need:
            pats = {n: n.encode() + b'\0' for n in need}
            hit, whole = {n: set() for n in need}, set()
            full_at = None                        # 名字找齐时在哪块内存
            for r, at, b in self._chunks(self.p.regions(heap=False), 64):
                if full_at and r != full_at:
                    break                         # 名字一般只有一处，先用找到的；不行下次再全找
                i = b.find(b'\0String\0') if not self.str_klass else -1
                while i >= 0:                     # 顺便找 System.String：知道了它就能认出托管堆，以后少扫四分之三
                    self.str_names.add(at + i + 1)
                    i = b.find(b'\0String\0', i + 1)
                for n, pat in pats.items():
                    i = b.find(pat)
                    while i >= 0:
                        hit[n].add(at + i)
                        if not i or b[i - 1] == 0:         # 前面也断开了才是完整的名字，不是别的名字的后半截
                            whole.add(n)
                        i = b.find(pat, i + 1)
                if not self.full and not full_at and all(v for n, v in hit.items() if n in names):
                    full_at = r                   # 名字都在同一张表里：把这块看完，String 也在里面
            self.strings.update({n: v for n, v in hit.items() if v})
            self.whole |= whole
        addr = {a: n for n in want for a in self.strings.get(n, ())}
        if addr:
            if not self.str_klass:
                addr.update(dict.fromkeys(self.str_names - set(addr), 'String'))
            keys = np.array(sorted(addr), dtype=np.uint64)
            for _r, at, b in self._chunks(self.p.regions()):
                v = np.frombuffer(b, dtype='<u8', count=len(b) // 8)
                near = np.nonzero((v >= keys[0]) & (v <= keys[-1]))[0]
                # 几处名字可能离得很远，中间会夹进大量不相干的数：先比对再逐个看
                for i in near[np.isin(v[near], keys)] if len(near) else ():
                    n = addr.get(int(v[i]))
                    k = at + int(i) * 8 - K_NAME
                    if n == 'String':
                        if not self.str_klass and self._is_class(k) and self.p.text(self.p.ptr(k + K_NS)) == 'System':
                            self.str_klass = k
                    elif n and n not in self.klass and self._is_class(k):
                        self.klass[n] = k
        for n in want:
            self.lost[n] = 0 if n in self.klass or n in self.whole else self.lost.get(n, 0) + 1
        self.cost['找类'] = round(time.perf_counter() - t, 2)
        if not self.full and any(n not in self.klass for n in names):
            self.full, self.strings = True, {}
        return all(n in self.klass for n in names)

    def _is_class(self, k):
        h = self.p.read(k, K_HEAD)
        return bool(h and struct.unpack_from('<Q', h, K_SELF)[0] == k and struct.unpack_from('<Q', h, K_ELEM)[0] == k)

    def find_objects(self, names=(VIEW, DECKS, DECK)):
        """每个类现有的对象 {类名: [地址]}。认得出托管堆以后只扫托管堆和新出现的内存块，隔几次全扫一遍。"""
        import numpy as np
        t, self.passes, total = time.perf_counter(), self.passes + 1, 0
        regs = self.p.regions()
        if self.str_klass and self.passes % 6:
            regs = [r for r in regs if self.managed.get(r, True)]
        out, strs = {n: [] for n in names}, Counter()
        for r, at, b in self._chunks(regs):
            total += len(b)
            v = np.frombuffer(b, dtype='<u8', count=len(b) // 8)
            for n in names:
                k = self.klass.get(n)
                if k:
                    # 类自己的结构里也有指向自己的指针，不是对象
                    out[n] += [x for x in (at + int(i) * 8 for i in np.nonzero(v == k)[0]) if not k <= x < k + 0x140]
            if self.str_klass:
                strs[r] += int(np.count_nonzero(v == self.str_klass))
        if self.str_klass:
            self.managed.update({r: strs[r] >= 8 for r in regs})
        self.cost.update({'找对象': round(time.perf_counter() - t, 2), '扫了MB': total >> 20})
        return out

    # ---------------------------------------------------------------- 读对象
    def class_of(self, obj):
        k = self.p.ptr(obj) if obj else 0
        if k and k not in self.kname:
            h = self.p.read(k, K_HEAD)
            ok = h and struct.unpack_from('<Q', h, K_SELF)[0] == k
            name = self.p.text(struct.unpack_from('<Q', h, K_NAME)[0]) if ok else ''
            if not name:
                return 0, ''
            self.kname[k] = name
        return k, self.kname.get(k, '')

    def fields(self, k):
        """{字段名（去掉下划线和自动属性的外壳，小写）: 偏移}，连父类的一起。"""
        if k in self.fld:
            return self.fld[k]
        out, cur = {}, k
        for _ in range(8):
            h = self.p.read(cur, K_HEAD) if cur else None
            if not h:
                break
            f = struct.unpack_from('<Q', h, K_FIELDS)[0]
            for i in range(400 if f else 0):
                b = self.p.read(f + i * FIELD, FIELD)
                if not b:
                    break
                name, _type, parent, off = struct.unpack_from('<QQQi', b)
                if parent != cur:                 # 到头了
                    break
                out.setdefault(_norm(self.p.text(name)), off)
            cur = struct.unpack_from('<Q', h, K_PARENT)[0]
        if out:
            self.fld[k] = out
        return out

    def obj(self, addr, cls, want):
        """读一个对象的几个字段：(类名, 取值函数)。取值函数 get(字段, 格式)。
        类名不是 cls 抛 MemError：扫描找来的地址可能只是别处存着这个类的地址（2026-12-19 真游戏：反射用的 RuntimeFieldInfo
        被当成卡组，报「游戏更新了」）。类名对、字段却不全才抛 Layout。"""
        k, name = self.class_of(addr)
        if name != cls:
            raise MemError(f'不是 {cls}')
        f = self.fields(k)
        miss = [x for x in want if x not in f]
        if miss:
            raise Layout(f'{name} 里没有 {"、".join(miss)}（现有：{"、".join(sorted(f))[:600]}）')
        n = max(f[x] for x in want) + 8
        b = self.p.read(addr, n)
        if not b:
            raise MemError('对象读不全')
        return name, lambda x, fmt='<i': struct.unpack_from(fmt, b, f[x])[0]

    def items(self, addr, limit=200, sure=False):
        """数组或 List 里的引用 [地址]；addr 为空返回 []。sure：确定这是个真对象（扫描来的可能是碰巧一样的数，认不出就跳过）。"""
        if not addr:
            return []
        _k, name = self.class_of(addr)
        if name == 'List`1':
            h = self.p.read(addr, 0x20)
            if not h:
                raise MemError('清单读不全')
            data, n = struct.unpack_from('<Q', h, LIST_ITEMS)[0] + ARR_DATA, struct.unpack_from('<i', h, LIST_SIZE)[0]
        elif name == 'ReadOnlyCollection`1':            # 只读外壳，里面才是真的清单
            return self.items(self.p.ptr(addr + 0x10), limit, sure)
        elif name.endswith('[]'):
            data, n = addr + ARR_DATA, self._len(addr)
        else:
            raise (Layout if sure and name else MemError)(
                f'没见过的清单类型 {name or "?"}（{"、".join(sorted(self.fields(_k)))[:300] if name else ""}）')
        if not 0 <= n <= limit:
            raise MemError(f'清单长度不对：{n}')
        b = self.p.read(data, n * 8) if n else b''
        if b is None:
            raise MemError('清单读不全')
        return list(struct.unpack(f'<{n}Q', b))

    def _len(self, arr):
        b = self.p.read(arr + ARR_LEN, 4)
        return struct.unpack('<i', b)[0] if b else -1

    def players(self, view):
        """BattleViewServerData → (_players 数组的地址, 自己的 BattleStatePlayerMpo)。"""
        _n, g = self.obj(view, VIEW, ('players',))
        arr = g('players', '<Q')
        _k, name = self.class_of(arr)
        if name != 'BattleStatePlayerMpo[]' or not 1 <= self._len(arr) <= 4:
            raise MemError('还没开始对局')
        return arr, self.p.ptr(arr + ARR_DATA)

    def _plays(self, pl):
        """出牌清单 ValueTuple<int, int>[]（卡号、风格号）→ [卡号]。"""
        n = self._len(pl) if pl else 0
        if not 0 <= n <= 1000:
            raise MemError(f'出牌清单长度不对：{n}')
        b = self.p.read(pl + ARR_DATA, n * 8) if n else b''
        if b is None:
            raise MemError('出牌清单读不全')
        return list(struct.unpack(f'<{n * 2}i', b))[::2]

    def foe(self, arr):
        """对手打出过的牌 [卡号]；读不出来返回 None，不影响自己这边。只读这一个字段，不读整个对象。
        两个人的对局才读：人更多时第二个不一定是对手。"""
        try:
            if self._len(arr) != 2:
                return None
            p = self.p.ptr(arr + ARR_DATA + 8)
            k, name = self.class_of(p)
            off = self.fields(k).get('playedcardids') if name == 'BattleStatePlayerMpo' else None
            return None if off is None else self._plays(self.p.ptr(p + off))
        except MemError:
            return None

    def state(self, me):
        """自己这边现在的样子。"""
        _n, g = self.obj(me, 'BattleStatePlayerMpo', PLAYER)

        def cards(lst, cls):
            out = {}
            for c in self.items(lst, 40, sure=True):
                k, name = self.class_of(c)
                if name not in (cls, ''):
                    raise Layout(f'{cls} 换成了 {name}')
                more = tuple(x for x in ('hasspellboost', 'spellboostcount') if x in self.fields(k)) if cls == 'BattleHandCardMpo' else ()
                _c, gc = self.obj(c, cls, ('uniqueid', 'cardid', *more))
                out[gc('uniqueid')] = gc('cardid')
                if len(more) == 2 and gc('hasspellboost', '<B'):
                    boost[gc('uniqueid')] = (gc('cardid'), gc('spellboostcount'))
            return out
        boost = {}                                # 能被增幅的手牌：编号 → (卡号, 次数)
        plays = self._plays(g('playedcardids', '<Q'))
        s = {'count': g('deckcount'), 'turn': g('turn'), 'first': bool(g('isfirstside', '<B')), 'ended': bool(g('isendmulligan', '<B')),
             'hand': cards(g('handcards', '<Q'), 'BattleHandCardMpo'),
             'field': cards(g('fieldcards', '<Q'), 'BattleFieldCardMpo'), 'plays': plays}
        s['boost'] = boost
        if not (0 <= s['count'] <= 200 and 0 <= s['turn'] <= 200):
            raise MemError('读到的数不合理')
        return s

    def deck_list(self, addr):
        """DeckInfoList → [DeckInfo 的地址]。"""
        _n, g = self.obj(addr, DECKS, ('deckinfodatalist',))
        return self.items(g('deckinfodatalist', '<Q'))

    def picked(self, addr):
        """单独的 DeckInfo 是不是双选的卡组。"""
        _n, g = self.obj(addr, DECK, ('deckformatid',))
        return g('deckformatid') in PICK_MODES

    def deck(self, addr):
        """DeckInfo → {'id', 'name', 'cls', 'mode', 'cards': [(卡号, 张数)]}；不是一副完整的牌返回 None。"""
        _n, g = self.obj(addr, DECK, ('cardlist', 'classid', 'deckformatid', 'deckname', 'deckid'))
        self.klass.setdefault(DECK, self.class_of(addr)[0])
        cards = []
        for c in self.items(g('cardlist', '<Q'), 60):
            _c, gc = self.obj(c, 'DeckCardInfo', ('cardid', 'numberofsheets'))
            cards.append((gc('cardid'), gc('numberofsheets')))
        if not cards or not all(c > 0 and 0 < n <= 40 for c, n in cards) or not 0 < g('classid') <= 20:
            return None
        s = g('deckname', '<Q')
        if s and not self.str_klass and self.class_of(s)[1] == 'String':
            self.str_klass = self.class_of(s)[0]
        n = struct.unpack('<i', self.p.read(s + 0x10, 4) or b'\0' * 4)[0] if s else 0
        name = (self.p.read(s + 0x14, n * 2) or b'').decode('utf-16-le', 'replace') if 0 < n <= 64 else ''
        return {'id': g('deckid'), 'name': name, 'cls': g('classid'), 'mode': g('deckformatid'), 'cards': cards}


# -------------------------------------------------------------------- 这局用的是哪副牌
def fits(order, uids):
    """几张牌的编号（uids：{编号: 底牌}）对不对得上这副卡组的排列。"""
    return deck_start(order, uids) is not None


def pick_deck(decks, hands, seen, uids=None):
    """decks: {键: {'cards': Counter(底牌), 'order': [按卡组排列展开的底牌], 'own': 自己组的, 'now': 这次开游戏见到的}}；
    hands: 换牌阶段见过的手牌 [Counter]（一定全来自牌库）；seen: 后来见过的底牌；uids: {编号: 底牌}。
    返回 (确定的键或 None, 还分不出来的键)。

    编号：对局里的牌按卡组排列顺序编号（2026-12-19 真对局三局核对：自己这副从 3 号排到 42 号，之后效果生成的从 83 号起），
    所以几张牌的编号对得上排列，就能认出是哪副，连只差一两张的也分得开。对不上（规律变了）再用手牌筛。"""
    if not decks:
        return None, []
    left = [k for k, d in decks.items() if fits(d.get('order') or [], uids or {})]
    if not left:
        left = [k for k, d in decks.items() if not any(h - d['cards'] for h in hands)]
        if not hands:
            # 中途才开始记：没有开局手牌可以对，见过的牌要大半都在卡组里才算
            left = [k for k in left if len(seen) >= 3 and len(seen & set(decks[k]['cards'])) >= 0.6 * len(seen)]
        if len(left) > 1:
            score = {k: len(seen & set(decks[k]['cards'])) for k in left}
            left = [k for k in left if score[k] == max(score.values())]
    for pref in ('own', 'now'):                # 还分不开：自己组的先于官方预设，这次见到的先于以前记下的
        if len(left) > 1:
            left = [k for k in left if decks[k].get(pref)] or left
    return (left[0], []) if len(left) == 1 else (None, left)


class Live:
    """和 cardtracker.Live 一样给小窗用：battle、deck、new_deck。数据由后台线程从游戏里读。"""

    def __init__(self, hash_of_card, base_of, pid=None, store=None):
        self.hash_of, self.base_of, self.fixed_pid = hash_of_card, base_of, pid
        self.rules = None                         # 哪些牌会发动增幅（cardtracker.Boost）
        self.lock = threading.RLock()
        self.thread, self.touched = None, 0.0
        self.quit = False
        self.stage, self.error = 'idle', ''       # idle / nogame 没开 / search 在找 / wait 等对局 / battle / error
        self.info = {}                            # 给诊断用：类、字段、扫描用时；不含牌
        self.new_deck = False
        self._clear()
        self.ident, self.rd = None, None          # 正在记的是哪一次开的游戏、它的 Reader
        self.view, self.known = None, {}          # 正在跟的对局对象；见过的 {对局对象: 当时的 _players}
        self.born, self.batch = {}, 0             # 卡组 → 第几批见到的（同一副改过以后分得出新旧）
        self.store = store                        # 见过的卡组记在这个文件里（只在本机）
        self.decks = self._load()
        self.born = dict.fromkeys(self.decks, 0)

    def _clear(self):
        self.battle, self.deck, self.history, self.hands, self.seen = None, None, [], [], set()
        self.uids = {}                            # 编号 → 第一次见到时的底牌（之后可能被效果变成别的）
        self.choices, self.chosen = [], None

    # ---------------------------------------------------------------- 对外
    def touch(self):
        """小窗来要数据了：没在读就开始读。"""
        with self.lock:
            self.touched = time.monotonic()
            if not self.quit and (self.thread is None or not self.thread.is_alive()):
                self.thread = threading.Thread(target=self._run, daemon=True, name='memtracker')
                self.thread.start()

    def stop(self):
        """小窗关了：马上停下，这局的记录留着，再打开接着记。"""
        self.touched = 0.0

    def close(self):
        self.quit = True

    def choose(self, key):
        """用户在小窗里点了是哪副牌；key 为空 = 点错了，重新选。"""
        with self.lock:
            if not self.history:
                return
            if key in self.decks:
                self.chosen = key
                self._rebuild(key)
            elif not key and self.chosen:
                self.chosen = self.deck = None
                self._match()
                if not self.deck:
                    self._rebuild(None)

    # ---------------------------------------------------------------- 后台
    def _stopped(self):
        return self.quit or not self.touched or time.monotonic() - self.touched > IDLE

    def _run(self):
        try:
            import ctypes
            k = ctypes.WinDLL('kernel32')
            k.GetCurrentThread.restype = ctypes.c_void_p
            k.SetThreadPriority.argtypes = [ctypes.c_void_p, ctypes.c_int]
            k.SetThreadPriority(k.GetCurrentThread(), -2)          # 最低：别和游戏抢
        except Exception:
            pass  # 调低线程优先级，失败了照常运行
        while not self._stopped():
            pid = self.fixed_pid or find_pid()
            if not pid:
                self.stage = 'nogame'
                time.sleep(1.5)
                continue
            proc, rest = None, 20
            try:
                proc = Process(pid)
                self._game(proc)
            except Layout as ex:
                self._fail(f'游戏里的对局数据和预期不一样，可能是更新了：{ex}')
                rest = 600                                     # 再试也一样，别每隔几秒就把内存扫一遍
            except MemError as ex:
                if str(ex) != '停止' and proc is None:
                    self._fail(str(ex))
            except Exception as ex:
                self._fail(f'读取出错：{ex!r}')
            finally:
                if proc:
                    proc.close()
            for _ in range(rest):
                if self._stopped():
                    break
                time.sleep(0.1)
        if self.stage != 'error':
            self.stage = 'idle'

    def _fail(self, text):
        self.stage = 'error'
        if text != self.error or self.info.get('错误') != text:
            print(f'[国际服记牌器] {text}', flush=True)
        self.error = self.info['错误'] = text

    def _game(self, proc):
        """守着一个游戏进程，直到它关掉或者没人要数据。停下后又接着读同一次开的游戏时，这局的记录、跟到哪儿都接着用。"""
        again = self.ident == proc.ident
        with self.lock:
            if not again:
                self._clear()
                for d in self.decks.values():
                    d['now'] = False
                self.ident, self.rd, self.view, self.known = proc.ident, None, None, {}
        rd, self.rd = self.rd or Reader(proc, self._stopped), None      # 出错退出的不再用，重新找
        rd.p = proc
        self.stage = 'search'
        try:
            self._follow(proc, rd)
        except MemError as ex:
            if not isinstance(ex, Layout):
                self.rd = rd
            raise
        self.rd = rd

    def _switch(self, view):
        """换一局跟。"""
        with self.lock:
            self.view = view
            self._clear()

    def _follow(self, proc, rd):
        known = self.known
        arr, views, fails, lost = None, [], 0, None
        changed = float('-inf')                               # 接着读时先找一次：停下的这段时间可能已经开了新的一局
        scanned, wait, start = 0.0, 3.0, time.monotonic()
        while proc.alive() and not self._stopped():
            now = time.monotonic()
            if VIEW not in rd.klass or DECKS not in rd.klass:
                if now - scanned >= wait:
                    rd.find_classes()
                    scanned, wait = time.monotonic(), min(20.0, wait * 1.5)     # 没进过对局时这个类还没建出来
                    self.info.update(rd.cost, 类=sorted(rd.klass))
                    gone = [n for n in (VIEW, DECKS) if n not in rd.klass and rd.lost.get(n, 0) >= 3]
                    if gone and scanned - start >= GONE:
                        # 连名字都没有，再找也多半没用：说出来，慢慢找（每次要翻几 GB 内存）
                        wait, why = GONE, f'没找到 {"、".join(gone)}，游戏可能更新了，要等工具跟着更新'
                        if VIEW in gone:
                            self._fail(why)
                        else:
                            self.info['错误'] = why            # 只是认不出卡组，打出的牌还能记
                    elif VIEW in rd.klass and DECKS in rd.klass:
                        scanned = 0.0
                if VIEW not in rd.klass:
                    if self.stage != 'error':
                        self.stage = 'wait' if DECKS in rd.klass else 'search'
                    time.sleep(0.5)
                    continue
            # 没有对局，或者这局很久没动静（多半结束了）：找找有没有新的
            # 间隔至少是上次扫描用时的一倍半：机器慢、内存大的时候不要一直占着一个核心
            if now - scanned >= max(GAP[self.view is not None], 1.5 * rd.cost.get('找对象', 0)) and (self.view is None or now - changed > STALE):
                hit = rd.find_objects()
                scanned = time.monotonic()
                self.info.update(rd.cost, 对局对象=len(hit[VIEW]), 卡组清单=len(hit[DECKS]))
                self._read_decks(rd, hit[DECKS], hit[DECK])
                views = []
                for v in hit[VIEW]:
                    try:
                        views.append((v, rd.players(v)[0]))
                    except Layout:
                        raise
                    except MemError:
                        continue
                self.info['有效对局'] = len(views)
                # 只换到没见过的、或者又有了动静的。上一局的对象可能一直没回收，对手想得久一点不能就跳回去
                new = [(v, a) for v, a in views if v not in (self.view, lost) and known.get(v) != a]
                known.update(views)
                if new:
                    self._switch(new[-1][0])
                    arr, fails, lost, changed = None, 0, None, time.monotonic()
                elif self.view is None and lost in [v for v, _a in views]:
                    self.view, arr, fails, lost, changed = lost, None, 0, None, time.monotonic()     # 还是刚才那局，记录接着用
                elif changed == float('-inf') and self.view is not None:
                    changed = time.monotonic()
            if self.view is None:
                self.stage = 'wait'
                time.sleep(0.5)
                continue
            for v, _a in views:                               # 有几个对局对象时（旧的还没回收），跟着在变的那个走
                if v != self.view and self._moved(rd, v, known.get(v)):
                    self._switch(v)
                    arr, fails, changed = None, 0, time.monotonic()
                    break
            try:
                a, me = rd.players(self.view)
                if a != arr:                                  # 服务器推来新状态时整份换新的
                    s = dict(rd.state(me), foe=rd.foe(a))
                    if rd.players(self.view)[0] == a:
                        arr, changed = a, time.monotonic()
                        known[self.view] = a
                        self._push(s)
                        self.info['字段'] = 'ok'
                self.stage, fails = 'battle', 0
            except Layout:
                raise
            except MemError:
                fails += 1
                if fails >= FAILS:                            # 这局的对象没了；记录留着给人看
                    lost, self.view, arr, fails = self.view, None, None, 0
            time.sleep(POLL)

    @staticmethod
    def _moved(rd, view, arr):
        try:
            return rd.players(view)[0] != arr
        except Layout:
            raise
        except MemError:
            return False

    @staticmethod
    def _picks(rd, addrs, why):
        """不在清单里的卡组中，是双选的那些。"""
        out = []
        for a in addrs:
            try:
                if rd.picked(a):
                    out.append(a)
            except Layout:
                raise
            except MemError as ex:
                why[str(ex)[:60]] += 1
        return out

    def _read_decks(self, rd, addrs, singles=()):
        found, why = {}, Counter()              # why：没认成卡组的原因（导出日志里有，不含牌）
        mine = {}
        for a in addrs:
            try:
                mine.update(dict.fromkeys(rd.deck_list(a)))
            except Layout:
                raise
            except MemError as ex:
                why[str(ex)[:60]] += 1
        for a in [*mine, *self._picks(rd, [x for x in singles if x not in mine], why)]:
            try:
                d = rd.deck(a)
            except Layout:
                raise
            except MemError as ex:
                why[str(ex)[:60]] += 1
                continue
            if not d:
                why['清单是空的或数字不对'] += 1
                continue
            if d['mode'] == CPU_MODE:
                why['电脑的卡组'] += 1
                continue
            order = [self.base_of(cid) for cid, n in d['cards'] for _ in range(n)]
            c = Counter(order)
            if a not in mine and len(order) != PICK_SIZE:
                why['双选还没选完'] += 1
            elif not 30 <= sum(c.values()) <= 60:
                why[f'共 {sum(c.values())} 张'] += 1
            else:
                key = self._key(d['cls'], c)
                if key not in found or d['mode'] not in PRESET_MODES and not found[key]['own']:
                    found[key] = {'id': d['id'], 'name': d['name'], 'cls': d['cls'], 'mode': d['mode'], 'cards': c, 'order': order,
                                  'own': d['mode'] not in PRESET_MODES, 'now': True}
        with self.lock:
            self._remember(found)                             # 开打后大厅的卡组对象会被回收，见过的留着
            self.info['卡组'] = len(self.decks)
            self.info['不算卡组'] = dict(why)
            if self.history:
                self._match()

    def _load(self):
        """以前记下的卡组。文件坏了就当没有。没有 id 的是 v2.6.6 记的，里面可能混进了别人分享的卡组，不要。"""
        out = {}
        try:
            with open(self.store, encoding='utf-8') as fp:
                for d in json.load(fp):
                    order = [int(x) for x in d['order']]
                    c = Counter(order)
                    out[self._key(d['cls'], c)] = {'id': int(d['id']), 'name': str(d['name']), 'cls': int(d['cls']), 'mode': int(d['mode']), 'cards': c,
                                                   'order': order, 'own': int(d['mode']) not in PRESET_MODES, 'now': False}
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return out

    @staticmethod
    def _key(cls, cards):
        return f'{cls}.' + '.'.join(f'{x}x{n}' for x, n in sorted(cards.items()))

    def _remember(self, found):
        self.batch += 1
        fresh = {k: d for k, d in found.items() if k not in self.decks or {**self.decks[k], 'now': 0} != {**d, 'now': 0}}
        for k, d in found.items():
            self.decks.pop(k, None)                           # 挪到最后：最近见过的
            self.decks[k] = d
            self.born.setdefault(k, self.batch)
        fresh = self._drop_old(found) or fresh
        own = [k for k in self.decks if self.decks[k]['own']]
        for k in own[:-KEEP]:
            del self.decks[k]
            self.born.pop(k, None)
        if len(self.born) > KEEP * 4:
            for k in [x for x in self.born if x not in self.decks][:-KEEP * 2]:
                self.born.pop(k, None)
        if not fresh or not self.store:
            return
        try:
            tmp = self.store + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as fp:
                json.dump([{x: d[x] for x in ('id', 'name', 'cls', 'mode', 'order')} for d in self.decks.values()], fp, ensure_ascii=False)
            os.replace(tmp, self.store)
        except OSError as ex:
            self.info['存卡组'] = repr(ex)

    def _drop_old(self, found):
        """同一副卡组（赛制、卡组编号一样）改过以后，只留最新的，不然两个同名的分不清。返回有没有删。"""
        same, n = {}, 0
        for k, d in self.decks.items():
            if d['own']:
                same.setdefault((d['mode'], d['id']), []).append(k)
        for ks in same.values():
            now = [k for k in ks if k in found]
            if len(ks) < 2 or not now:
                continue
            # 刚改完时旧清单可能还没回收，新旧两份都见得到：后出现的是新的（同一批出现的分不出，都留着）
            top = max(self.born.get(k, 0) for k in now)
            for k in ks:
                if (k not in found or self.born.get(k, 0) < top) and not (self.deck and self.deck['key'] == k):
                    del self.decks[k]                         # 正在用的那副先不删
                    n += 1
        return n

    def _push(self, s):
        """新的一份状态。"""
        with self.lock:
            conv = lambda d: {u: self.base_of(c) for u, c in d.items()}                        # noqa: E731
            s = dict(s, hand=conv(s['hand']), field=conv(s['field']), plays=[self.base_of(c) for c in s['plays']],
                     boost={u: (self.base_of(c), n) for u, (c, n) in s.get('boost', {}).items()})
            last = self.history[-1] if self.history else None
            if last and (last['ended'] and (not s['ended'] or s['first'] != last['first']) or s['turn'] < last['turn'] or s['plays'][:len(last['plays'])] != last['plays']):
                self._clear()                                 # 同一个界面对象接着打下一局
                last = None
            foe = s.get('foe')
            s['foe'] = [self.base_of(c) for c in foe] if foe is not None else last and last['foe']      # 这次没读到：沿用上次的
            if last and s != last and {**s, 'foe': 0} == {**last, 'foe': 0}:      # 只有对手出了牌：自己这边不用重算
                last['foe'] = self.battle.foe = s['foe']
                return
            if s == last:
                return
            if not s['ended']:
                self.hands.append(Counter(s['hand'].values()))
            elif self.history and not last['ended']:
                self.hands.append(Counter(s['hand'].values()))            # 换完牌的手牌也全来自牌库
            self.seen |= set(s['hand'].values()) | set(s['plays'])
            for u, c in s['hand'].items():                    # 场上的牌可能不是从手里来的，只记手牌
                self.uids.setdefault(u, c)
            self.history.append(s)
            before = self.deck and self.deck['key']
            self._match()
            if self.battle is None or (self.deck and self.deck['key']) != before:
                self._rebuild(self.deck and self.deck['key'])
            else:
                self._feed(s)

    def _match(self):
        key, left = pick_deck(self.decks, self.hands, self.seen, self.uids)
        if self.chosen:
            d = self.decks.get(self.chosen)
            if d and not (key and key != self.chosen and (any(h - d['cards'] for h in self.hands)
                                                          or fits(self.decks[key]['order'], self.uids) and not fits(d['order'], self.uids))):
                return
            self.chosen = None                                # 后来见到的牌说明点错了：改用认出来的
        self.choices = left
        if key and (not self.deck or self.deck['key'] != key):
            self._rebuild(key)

    def _rebuild(self, key):
        d = self.decks.get(key) if key else None
        self.deck = None
        if d:
            hashes = [self.hash_of.get(c) for c in sorted(d['cards']) for _ in range(d['cards'][c])]
            mode = d['mode'] if d['own'] else 1                # 官方预设的赛制号官网不认
            code = f'{mode}.{d["cls"]}' + ''.join('.' + h for h in hashes if h)
            self.deck = {'key': key, 'code': code, 'url': PORTAL + code, 'mode': d['mode'], 'cls': d['cls'], 'name': d['name'],
                         'cards': d['cards'], 'unknown': hashes.count(None), 'pick': d['mode'] in PICK_MODES}
            self.choices = []
        self.battle = Battle(d['cards'], d.get('order'), self.rules) if d else Battle(None, None, self.rules)
        for s in self.history:
            self._feed(s)

    def _feed(self, s):
        self.battle.state(s['count'], s['turn'], s['first'], s['ended'], s['hand'], s['field'], s['plays'])
        self.battle.foe = s['foe']
        if s['boost']:
            self.battle.boosted(0, s['boost'])
        if s['plays'] != self.battle.plays or self.battle.joined_late:
            self.battle.play(list(s['plays']))
