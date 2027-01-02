"""界面后台的一部分：战绩页（battlestats）。对局由记牌器的补丁写进游戏日志，这里负责收集和给界面看。"""
import os
import threading
import time

from . import battlestats, errlog
from .server_base import ApiError, cardtracker, MASTER_NAME


class RecordMixin:
    _rec = None                                 # battlestats.Stats
    _rec_live = None                            # 边打边读的那一份：(游戏目录+主数据, cardtracker.Live)
    _rec_lock = threading.Lock()

    def _rec_stats(self):
        if self._rec is None:
            self._rec = battlestats.Stats(os.path.join(self.data_dir, 'battle_stats.json'))
        return self._rec

    def _rec_on(self):
        """电脑版国服才有游戏日志可读；手机在记牌器小窗开着时收（_tracker_phone）。"""
        return bool(os.name == 'nt' and self.sw and not self.demo and not self.is_phone() and not self.sw.is_intl())

    def _rec_reader(self, sw):
        by_hash, base, _info = sw.tracker_cards()
        return cardtracker.Live(by_hash.get, base)

    def _rec_add(self, live, when=None):
        """收下这份日志里新出来的结果。存不进去的留着，下次再存。"""
        if not live.results:
            return 0
        got = live.take()
        try:
            return self._rec_stats().add(got, when or time.time())
        except (battlestats.Busy, OSError):
            live.results[:0] = got
            errlog.note()
            return 0

    def _rec_poll(self):
        """游戏开着时每隔几秒读一次日志新增的部分，这样每局的时间是准的。"""
        sw = self.sw
        if not self._rec_on() or not (self.cfg.get('card_tracker') or (self._trk_in and self._trk_in[1])):
            return
        path = sw.game_log_path()
        if not path:
            return
        key = (sw.data_dir, (sw._rows().get(MASTER_NAME) or {}).get('h'))
        with self._rec_lock:
            if not self._rec_live or self._rec_live[0] != key:
                self._rec_live = (key, self._rec_reader(sw))
            live = self._rec_live[1]
            live.poll(path)
            self._rec_add(live)

    def _rec_logs(self):
        """补读备份的游戏日志：工具没开着时打的也算进来。"""
        sw = self.sw
        if not self._rec_on():
            return
        try:
            n = self._rec_stats().scan(self._gamelogs_dir(), '国服', lambda: self._rec_reader(sw))
            if n:
                self.log(f'战绩：从游戏日志里补记了 {n} 局（包括补上 CR 分的）', 'info')
        except Exception as ex:                 # 在监视游戏的线程里调用：出什么错都不能让它停下
            errlog.note()
            self.log(f'战绩：这次没能补读游戏日志（{ex}），下次再试', 'debug')

    def record(self):
        """战绩页的内容。stage：nogame / intl 国际服不支持 / install 记牌器没装进游戏 / partial 装的是旧补丁 / ready。"""
        if not self.sw or self.demo:
            return {'stage': 'nogame', 'decks': [], 'games': []}
        try:
            out = self._rec_stats().view()
        except battlestats.Busy as ex:
            raise ApiError(f'战绩文件正被别的程序占用，读不了（{ex}）')
        if self.sw.is_intl():
            stage = 'intl'
        else:
            try:
                inst = self._tracker_installed()
                if not inst and self.is_phone() and self._trk_in and self._trk_in[1] is None:
                    stage = 'ready'             # Shizuku 临时读不到游戏代码：别误报没装
                else:
                    stage = 'install' if not inst else 'partial' if self._trk_in[2] else 'ready'
            except Exception:                   # 手机上 Shizuku 停了，读不到游戏文件：已经存下的照样能看
                errlog.note()
                stage = 'ready'
        return dict(out, stage=stage, phone=self.is_phone())

    def record_clear(self):
        try:
            self._rec_stats().clear()
        except (battlestats.Busy, OSError) as ex:
            raise ApiError(f'没能清空战绩：{ex}')
        return self.record()
