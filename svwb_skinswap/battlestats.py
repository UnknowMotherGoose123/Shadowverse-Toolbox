"""战绩（2026-12-31）：把记牌器认出来的每局结果存下来，按卡组算胜率。只存在本机的 数据目录/battle_stats.json。

来源是游戏日志（见 hotfix/result.py、cardtracker.Live.results）。同一局可能读到好几次（边打边读、退出后再读备份的日志、
手机上重读），按这局状态行的内容算出的编号去重。日志里没有时间，记的是读到结果的时候；退出后才补读的记日志最后写入的时间。
"""
import json
import os
import threading
import time

from .cardtracker import CLASS_NAMES
from .core_base import aside_name, read_json

SCHEMA = 1
KEEP = 20000             # 最多留多少局
GONE = 5000              # 清空后记住多少局的编号：备份的日志里还有，不能又读回来
MARK = b'PlayCardAlly Battle '


class Busy(Exception):
    """文件被别的程序占用，读不了：不能当成空的接着存，会盖掉原来的。"""


class Stats:
    def __init__(self, path):
        self.path, self.lock, self.d, self.keys = path, threading.RLock(), None, set()

    def _load(self):
        if self.d is not None:
            return
        d, why, busy = read_json(self.path)
        if busy:
            raise Busy(why)
        if d is None and why:
            try:
                os.replace(self.path, aside_name(self.path))
            except OSError as ex:
                raise Busy(str(ex)) from ex
        d = d or {}
        self.d = {'schema': SCHEMA, 'games': [g for g in d.get('games') or [] if isinstance(g, dict) and g.get('k')],
                  'decks': dict(d.get('decks') or {}), 'gone': list(d.get('gone') or []), 'logs': list(d.get('logs') or []), 'cr_scan': d.get('cr_scan') or 0}
        if not self.d['cr_scan']:            # v2.8.9 及以前会漏掉一部分 CR 分：备份的日志重读一遍补上，只做一次
            self.d['logs'] = []
        self.keys = {g['k'] for g in self.d['games']} | set(self.d['gone'])

    def _save(self):
        tmp = self.path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as fp:
            json.dump(self.d, fp, ensure_ascii=False, separators=(',', ':'))
            fp.flush()
            os.fsync(fp.fileno())
        os.replace(tmp, self.path)

    @staticmethod
    def _set_cr(item, r):
        if r.get('cr_after', 0) > 0:
            item['cb'] = int(r.get('cr_before') or 0)
            item['ca'] = int(r['cr_after'])
            item['cg'] = int(r.get('cr_grade') or 0)
            return True
        return False

    def _fill_cr(self, r):
        """这局已经存过但没有 CR 分，这次读到了：补上。返回补了几局。"""
        old = next((g for g in self.d['games'] if g['k'] == r['key'] and 'ca' not in g), None) if r.get('cr_after', 0) > 0 else None
        return int(bool(old and self._set_cr(old, r)))

    def _put(self, results, when):
        """返回新存的和补上 CR 分的一共几局。"""
        n = 0
        for r in results:
            if r['deck'] and r['name']:
                self.d['decks'].setdefault(r['deck'], {})['name'] = r['name']
            if r['key'] in self.keys:
                n += self._fill_cr(r)
                continue
            self.keys.add(r['key'])
            if r['deck']:
                self.d['decks'].setdefault(r['deck'], {}).update(cls=r['cls'], pick=r['pick'])
            item = {'k': r['key'], 't': int(when), 'w': r['won'], 'm': r['type'], 'f': r['first'], 'n': r['turn'], 'd': r['deck']}
            self._set_cr(item, r)
            self.d['games'].append(item)
            n += 1
        return n

    def add(self, results, when):
        """存几局；已经有的不重复存。返回新存了几局。"""
        if not results:
            return 0
        with self.lock:
            self._load()
            n = self._put(results, when)
            if n:
                self.d['games'] = sorted(self.d['games'], key=lambda g: g['t'])[-KEEP:]
                self._save()
            return n

    def scan(self, folder, tag, live):
        """补读备份的游戏日志里没存过的对局。live()：新建一个 cardtracker.Live。返回新存了几局。"""
        with self.lock:
            self._load()
            try:
                names = sorted(f for f in os.listdir(folder) if f.endswith(f'_{tag}.log'))
            except OSError:
                return 0
            todo = [f for f in names if f not in self.d['logs']]
            n, scanned = 0, set()
            for f in todo:
                p = os.path.join(folder, f)
                try:
                    if not _has_result(p):
                        scanned.add(f)
                        continue
                    one = live()
                    one.poll(p)
                    if one.pos > 0:
                        n += self._put(one.take(), _log_time(f) or os.path.getmtime(p))
                        scanned.add(f)
                except OSError:
                    continue
            existing = set(names)
            new_logs = sorted((set(self.d['logs']) & existing) | scanned)
            if n or new_logs != self.d['logs'] or not self.d['cr_scan']:
                self.d['cr_scan'] = 1
                self.d['logs'] = new_logs            # 已经删掉的备份不用再记；读失败的下次重试
                self.d['games'] = sorted(self.d['games'], key=lambda g: g['t'])[-KEEP:]
                self._save()
            return n

    def clear(self):
        with self.lock:
            self._load()
            self.d['gone'] = (self.d['gone'] + [g['k'] for g in self.d['games']])[-GONE:]
            self.d['games'], self.d['decks'] = [], {}
            self._save()

    def view(self):
        """{'decks': [{name, cls, clsName, pick, code}], 'games': [[时间, 第几副, 赢没赢, 对战类型, 先手, 回合]]}。
        同名同职业的算同一副（改过几张牌不拆开）；没有名字的按卡组内容分；双选每次都不一样，按职业合在一起。"""
        with self.lock:
            self._load()
            at, decks, games = {}, [], []
            for g in reversed(self.d['games']):       # 从新到旧：链接用最近一次的卡组
                code = g.get('d') or ''
                d = self.d['decks'].get(code) or {}
                cls, name, pick = d.get('cls') or 0, d.get('name') or '', bool(d.get('pick'))
                key = ('双选', cls) if pick else (name, cls) if name else ('', code)
                if key not in at:
                    at[key] = len(decks)
                    decks.append({'name': '双选' if pick else name, 'cls': cls, 'clsName': CLASS_NAMES.get(cls, ''), 'pick': pick,
                                  'code': '' if pick else code})        # 双选 30 张，官方网站不认
                games.append([g['t'], at[key], 1 if g['w'] else 0, g['m'], 1 if g['f'] else 0, g['n'],
                              int(g.get('cb') or 0), int(g.get('ca') or 0), int(g.get('cg') or 0)])
            return {'decks': decks, 'games': games}


def _has_result(path):
    """先找有没有结算那一行：没有就不用逐行读。"""
    tail = b''
    with open(path, 'rb') as fp:
        for data in iter(lambda: fp.read(4 << 20), b''):
            if MARK in tail + data:
                return True
            tail = data[-len(MARK):]
    return False


def _log_time(name):
    """备份的文件名开头是日志最后写入的时间。"""
    try:
        return time.mktime(time.strptime(name[:15], '%Y%m%d-%H%M%S'))
    except ValueError:
        return 0
