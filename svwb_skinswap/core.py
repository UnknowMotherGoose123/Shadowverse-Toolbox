"""影之诗 Worlds Beyond 主战者皮肤替换 —— 核心逻辑。

思路：游戏的资源索引是 Persistent/meta（SQLite），按资源名找到 dat/ 下的缓存文件。
把「来源皮肤 B」的每个资源改写成「目标皮肤 A」的名字（包内容器路径、Wwise 银行/事件 ID、
口型数据名、CAB 名等），然后**原地**写进 A 自己的缓存文件（大小保持完全一致），meta 一字不改。
被改的原文件先备份，还原时原样拷回。字幕在 Master/mastermemory.bytes 中同理处理。

2026-12-21 拆开（原来 8000 多行一个文件）：
  core_base.py     类定义之前的全部内容：常量、资源包改写和定长、一代主战者的子进程任务等
  core_meta.py     MetaMixin：读游戏资源：资源索引（只读）、皮肤目录、别的 Mod 改过的文件、官方原版取回、meta 健康检查和一键恢复、国际服
  core_backup.py   BackupMixin：原版备份（卸载重装也不丢的另一份）和还原
  core_apply.py    ApplyMixin：增量替换、中途取消、一键替换的主流程和写入
  core_run.py      RunMixin：一次替换从头到尾的各个阶段（生成、一代、主数据、代码补丁、写入、存状态）
  core_swap.py     SwapPlan、SwapBuilder：普通换皮排计划、读来源、并行生成（core_apply._compute 用）
  core_classic_gen.py  ClassicRunner：一代主战者的并行生成（core_classic._classic_files 用）
  core_compute.py  ComputeMixin：生成替换内容：后台预先计算、逐项生成、结果缓存
  core_classic.py  ClassicMixin：一代（怀旧服）主战者：方案、边框槽位、生成和后台提前生成、标签
  core_cards.py    CardsMixin：卡牌类：主数据改写（名字、字幕、演出）、异画、卡牌风格、联动风格、卡面互换、自定义卡面
  core_scene.py    SceneMixin：场景类：登录界面、记牌器和诊断补丁状态、乐园小人、主页插画语音、卡背、战场背景
  core.py          这里：导出 core_base 的全部名字（外面照旧用 core.xxx），组装 SkinSwapper
                   （__init__、状态记录、需要重新替换的原因留在这里）
手机外壳会改写 core.MIRROR、core.game_running（svapp.py）：用到 MIRROR 的 __init__ 留在这个文件里，
game_running 在 core 里没有调用的地方，所以改写照样生效。
"""
from . import errlog
from . import memuse  # noqa: F401  要在 numpy 之前（见 memuse.py）
from . import core_base as _core_base

# core_base 的全部名字（包括带下划线的内部名字、导入的模块）都在 core 上，外面和测试照旧用 core.xxx
globals().update({_k: _v for _k, _v in vars(_core_base).items() if not _k.startswith('__')})

# 这个文件里的方法自己用到的（显式写出来，读代码和检查工具都看得到出处）
from .core_base import (_level_log, _texfit, aside_name, BACKUP_DIRNAME, check_state_schema, classic, classic_lowimg_stale, custom_cards_stale, find_persistent,
    fit_bundle, gamefs, hashlib, hotfix, json, LSM_COLS_FIX, MASTER_NAME, MIRROR, MIRROR_STATE, norm_faces,
    norm_foil_scenes, norm_styles, os, parkpatch, read_json, sha1, sleeve1, stagemod, stamped, STATE_SCHEMA, StateBusy, StateNewer, swap_list, threading,
    titlescreen, xstyle)  # noqa: E402,F811
from .core_meta import MetaMixin  # noqa: E402
from .core_backup import BackupMixin  # noqa: E402
from .core_apply import ApplyMixin  # noqa: E402
from .core_compute import ComputeMixin  # noqa: E402
from .core_run import RunMixin  # noqa: E402
from .core_classic import ClassicMixin  # noqa: E402
from .core_cards import CardsMixin  # noqa: E402
from .core_scene import SceneMixin  # noqa: E402


def foil_outdated(st, have):
    """普卡闪卡：上次写进去的场景 have 现在还在不在。这一版游戏里认不出的场景（foil_lost）重新替换也打不上，不算。"""
    have = [s for s in have if s not in (st.get('foil_lost') or {})]
    return bool(have) and (st.get('foil') in ('orig', 'partial') or list(norm_foil_scenes(st.get('foil_scenes'))) != have)


class SkinSwapper(MetaMixin, BackupMixin, ApplyMixin, RunMixin, ComputeMixin, ClassicMixin, CardsMixin, SceneMixin):
    def __init__(self, game_dir, state_dir, log=print):
        self.persist = find_persistent(game_dir)
        if not self.persist:
            raise FileNotFoundError('在该目录下没有找到 Persistent/meta，请选择影之诗的安装目录')
        self.data_dir = os.path.dirname(self.persist)     # …_Data（热更新代码在它下面的 StreamingAssets）
        self.meta = os.path.join(self.persist, 'meta')
        self.dat = os.path.join(self.persist, 'dat')
        self.log = _level_log(log)
        self.state_dir = state_dir
        os.makedirs(state_dir, exist_ok=True)
        key = hashlib.md5(self.persist.lower().encode()).hexdigest()[:12]
        self.state_path = os.path.join(state_dir, f'state_{key}.json')
        self.backup_dir = os.path.join(state_dir, BACKUP_DIRNAME, key)
        self.cache_dir = os.path.join(state_dir, 'fitcache')
        _texfit.set_encode_cache(os.path.join(state_dir, 'texcache'))   # 贴图编码结果按内容缓存（和生成算法版本无关）
        self._io_lock = threading.RLock()      # 读写游戏文件互斥：替换/还原 与 后台预计算 不能同时进行
        # 替换中途取消（2026-12-21）：_apply_cancel 是这次替换的取消标记（None = 现在不能取消），
        # _apply_wb 是这次的写入缓冲（None = 还在等后台预计算；False = 嵌在别人的缓冲里，不能取消）
        self._cancel_lock = threading.Lock()
        self._apply_cancel = None
        self._apply_wb = None
        self._meta_cache_lock = threading.Lock()
        self._pre_lock = threading.Lock()
        self._pre = None
        self.card_art = []                      # 卡面换成动态异画的卡（普通卡 ID），见 _rewrite_cards
        self.card_style = {}                    # 卡牌风格：{普通卡 ID: 风格 ID}，见 _rewrite_card_styles
        self.card_quiet = []                    # 卡面异画里关掉入场立绘演出的卡（普通卡 ID），见 _quiet_summons
        self.card_style_keepvoice = []          # 卡牌风格里保留原版语音的卡（普通卡 ID），见 _rewrite_card_styles
        self.card_style_rename = {}             # {普通卡 ID 字符串: 是否显示风格卡名}
        self.card_style_facevoice = []          # 选了风格、语音却用卡面替换（一代卡面 / 卡面互换）那边的卡，见 facevoice_effective
        self.card_style_voice = True            # 总开关：风格的语音也一起换；关掉 = 所有风格都保留原版语音
        self.allow_grow = True                  # 放不进原文件时直接写入更大的文件（不降画质），见 fit_size；2026-12-06 实测游戏不核对大小
        self.frame_gold_cards = []              # 暗金卡框：要显示官方暗金框的普通卡 ID（逐张选），见 darkframe
        self._gold_rows = 0
        self.card_setfx = []                    # 兑换券专属入场特效：要加上的普通卡 ID（逐张选），见 darkframe.apply_setfx
        self._setfx_rows = 0
        self.foil_scenes = []                   # 普卡显示为闪卡的生效场景（'battle'|'deck'|'collection'）
        self.card_tracker = False               # 记牌器：自己的卡组和牌写进游戏日志（国服，hotfix._tracker_bodies）
        self.diag_battle = False                # 诊断：开局被踢回标题时把被吞掉的异常写进游戏日志（国服，hotfix._diag_bodies）
        self.title_screen = titlescreen.norm_cfg({})   # 登录界面设置（见 titlescreen）；自定义图片的本地路径见 title_image
        self.title_image = ''
        self.pet_show = 0                       # 伙伴显示：没带伙伴时对战里自己这边显示的伙伴编号，0 = 不改，见 petpatch
        self.names = {}                         # 卡牌改名：{基础卡 ID: 新名字}，见 _rewrite_master
        # 乐园小人：[(槽位, 原来的模型名, 显示成的模型名)]，只改 master 表里对应行的模型名，
        # 让同一个装扮部件直接加载另一个已有模型；见 _rewrite_master / AVATAR_SLOTS
        self.avatar = []
        self.card_faces = []                    # 卡面互换：[[目标卡, 来源卡, 语音也换]]（普通卡 ID），见 _rewrite_card_faces
        self.custom_cards = {}                  # 自定义卡面：{卡 ID: {'cid', 'fit', 'evoSame', 'normal', 'evo'}}
        self.custom_cards_dir = os.path.join(state_dir, 'custom_cards')
        self.stages = {}                        # 战场背景：{场地 ID: {'sid', 'file', 'sha1', 构图}}，见 stage.py
        self.stages_dir = os.path.join(state_dir, 'stages')
        self.stage_swaps = {}                   # 场景互换：{目标场地: {'scene', 'bgm'}}，见 stage.apply_swaps（只改主数据）
        self.mods_dir = os.path.join(state_dir, 'mods')
        self.classic_pack = None                # 一代主战者数据包（classic.Pack），由界面后端设置
        self.sleeve1 = None                     # 一代卡背数据包（sleeve1.SleevePack），由界面后端设置
        self.sleeve_fx = {}                     # 一代动态卡背的特效亮度 {'c1_编号': 百分数}，只存不是 100 的
        self.classic = []                       # 一代主战者：[[目标皮肤 ID, 一代主战者 ID]]，见 _classic_files
        self.classic_frames = True              # 一代主战者要不要连边框一起换（2026-12-04 用户要开关）
        # 每一组单独选：这些目标皮肤上的一代主战者不要边框（2026-12-04：有边框的一代主战者可以选要不要边框）
        self.classic_noframe = set()
        # 每一组单独选：这些没有专属边框的目标皮肤另外加一套一代边框（2026-12-24），见 classic_hosts_plan
        self.classic_addframe = set()
        # 一代主战者位置调整：{一代 ID: {'class': {'x','y','s'}, 'vs': {...}}}，只存调过的（2026-12-08，
        # 界面上的「位置调整」：入场立绘和主战者头像在框内的位置），见 classic.place_params
        self.classic_adjust = {}
        # 每一组单独选：这些目标皮肤上的一代主战者进化时卡牌照二代原样放中间；其余放左上角（2026-12-05 用户要开关）
        self.classic_evo1 = set()
        self.swap_evo1 = set()      # 二代换皮里打开了「一代进化动画」的目标皮肤（按我装备的那个皮肤编号）
        self.last_stats = {}
        self._stuck = {}                        # 这次没能还原的文件（原版备份丢了又取不回）：记录要留着，见 _revert_files
        self._busy_left = set()                 # 其中正被占用、解除后就能还原的：这次替换算没做完，见 _inc_finish
        self.last_unreverted = 0                # 上次「全部还原」有几个没还原成
        self.last_busy = 0                      # 其中几个是被别的程序占用
        self.mirror_dir = MIRROR(self.persist, key) if MIRROR else None
        self.state = self._load_state()
        self._register_online_code()
        self.adopted = 0
        if self.mirror_dir:
            try:
                self.adopted = self._adopt_mirror()
            except StateNewer:
                raise
            except Exception as ex:
                self.log(f'读取保留的备份失败：{ex}')

    # ------------------------------------------------------------ state
    def _load_state(self):
        """读替换记录。被占用读不了的抛 StateBusy：当成空记录接着用的话，游戏里改过的文件就认不出来了，以后也没法还原。
        内容坏了的先用上一份好的，再由 repair_state 对照备份补全。"""
        self.state_broken = ''
        st, why, busy = read_json(self.state_path)
        if busy:
            raise StateBusy(f'工具的替换记录正被别的程序占用，读不了（{why}）。请关掉可能占用它的程序'
                            '（杀毒软件、网盘同步、另一个工具窗口），再重新打开工具')
        if st is None and why:
            self.state_broken = why
            st = read_json(self.state_path + '.bak')[0]
        st = check_state_schema(st or {})
        if st.get('engine') != 'inplace':
            # 旧版（改 meta 的）记录：不再使用，只保留已应用列表为空
            st = {'engine': 'inplace', 'files': {}, 'applied': []}
        return st

    def _save_state(self):
        if self.state_broken and os.path.exists(self.state_path):
            os.replace(self.state_path, aside_name(self.state_path))         # 读不出来的那份另存，不覆盖
        self.state_broken = ''
        out = stamped(self.state, STATE_SCHEMA)
        text = json.dumps(out, ensure_ascii=False, indent=1)
        # 替换做到一半的不留副本：坏了的时候用最近一份完整的
        for p in (self.state_path,) + (() if self.state.get('inc_dirty') else (self.state_path + '.bak',)):
            with open(p + '.tmp', 'w', encoding='utf-8') as fp:
                fp.write(text)
                fp.flush()
                os.fsync(fp.fileno())           # 真的写到硬盘再改名：不然这时断电，留下的是一份全 0 的
            os.replace(p + '.tmp', p)
        if self.mirror_dir:
            try:
                gamefs.FS.makedirs(self.mirror_dir)
                gamefs.FS.write_atomic(f'{self.mirror_dir}/{MIRROR_STATE}',
                                       json.dumps(out, ensure_ascii=False).encode('utf-8'))
            except Exception as ex:
                self.log(f'保留状态失败：{ex}')

    def _deps(self):
        """{资源名: {它依赖的资源名}}（只读 meta 的 r 表；和 _rows 一样按 meta 文件缓存）。"""
        cached = getattr(self, '_deps_cache', None)
        if cached and getattr(self, 'hold_meta', False):
            return cached[1]            # 游戏开着不打开 meta（见 _rows）
        key = gamefs.FS.stat_key(self.meta)
        if key and cached and cached[0] == key:
            return cached[1]
        con = self._connect()
        try:
            names = {i: n for i, n in con.execute('select i,n from a')}
            out = {}
            for f, t in con.execute('select f,t from r where f<>t'):
                if f in names and t in names:
                    out.setdefault(names[f], set()).add(names[t])
        finally:
            con.close()
        if key:
            self._deps_cache = (key, out)
        return out

    def _fit_bundle(self, out, size, name, report, progress, k, total, cancel=None):
        """改写后的包放进 size 字节（见模块函数 fit_bundle；一代生成的子进程里直接调它）。"""
        return fit_bundle(out, size, name, report, self.allow_grow, progress, k, total, cancel)

    def game_overwrote(self, read_files=True):
        """游戏有没有把工具写过的文件换掉：返回原因（句子以「游戏」开头，界面据此和「设置有变化」区分），没有返回 None。
        read_files=False 只看资源索引（游戏开着时定时查，不读大文件）。"""
        files = self.state.get('files', {})
        if not files:
            return None
        # 游戏下载新版资源时存成新的哈希文件、资源索引改指过去，工具写过的旧文件原样留着——只比文件内容会一直说「仍然有效」。
        # 2026-12-11：游戏登录时悄悄换了主数据（不出更新界面），卡牌风格、异画、名字全变回原版，
        # 进化后字幕显示成「ET_excite_1000001306」，工具启动检查却说替换仍然有效。所以先看索引还指不指向写过的文件。
        try:
            cur_rows = self._rows()
        except Exception:
            cur_rows = None
        if cur_rows:
            moved = [rec.get('name') for h, rec in files.items()
                     if (r := cur_rows.get(rec.get('name'))) is not None and r.get('h') != h]
            if MASTER_NAME in moved:
                return '游戏下载了新的主数据（卡牌风格、卡面异画、主战者名字和字幕会变回原版），需要重新替换一次'
            if moved:
                return f'游戏更新替换了已改的资源（{moved[0]}）'
        if not read_files:
            return None
        for h, rec in files.items():
            p = self._path(h)
            st = rec.get('stat')
            if st and list(gamefs.FS.stat_key(p) or []) == list(st):
                continue            # 修改时间和大小都和写完时一样：没被动过，不用读整个文件算校验值（2026-12-11 提速）
            try:
                cur = gamefs.FS.read(p)
            except OSError:
                return f'游戏更新替换了已改的资源（{rec["name"]}）'
            if sha1(cur) != rec['new']:
                return f'游戏更新替换了已改的资源（{rec["name"]}）'
        return None

    def _update_reasons_iter(self, swaps):
        """逐条给出需要重新替换的原因（顺序和以前 needs_update 的判断顺序一样）。"""
        # 2026-12-11：游戏覆盖了写过的文件放最前面。以前放在最后，用户改过设置还没替换时原因只显示「卡面异画设置有变化」，
        # 看不出游戏刚下载新主数据把卡牌风格、名字全变回了原版
        moved = self.game_overwrote()
        if moved:
            yield moved
        want = sorted(swap_list(swaps), key=repr)
        have = sorted(swap_list(self.state.get('applied', [])), key=repr)
        if want != have:
            yield '替换方案有变化'
        eff_art = sorted(self._effective_card_art())
        if eff_art != sorted(map(int, self.state.get('card_art') or [])):
            yield '卡面异画设置有变化'
        if norm_styles(self.card_style) != norm_styles(self.state.get('card_style')):
            yield '卡牌风格设置有变化'
        if (getattr(self, 'card_style_rename', None) or {}) != (self.state.get('card_style_rename') or {}):
            yield '卡牌风格改名设置有变化'
        if self.quiet_effective() != sorted(map(int, self.state.get('card_quiet') or [])):
            yield '异画入场立绘设置有变化'
        if self.style_voice_sig() != self.applied_style_voice():
            yield '卡牌风格语音设置有变化'
        if {str(k): str(v) for k, v in (self.names or {}).items()} != (self.state.get('names') or {}):
            yield '卡牌改名设置有变化'
        if self.faces_effective() != norm_faces(self.state.get('card_faces')):
            yield '卡面互换设置有变化'
        if self.stage_swaps_effective() != stagemod.norm_stage_swaps(self.state.get('stage_swaps')):
            yield '场景互换设置有变化'
        can_gold = self._can_gold()
        eff_gold = sorted(int(c) for c in self.frame_gold_cards) if can_gold else []
        if (bool(eff_gold) != bool(self.state.get('frame_gold'))
                or eff_gold != sorted(int(c) for c in self.state.get('frame_gold_cards') or [])):
            yield '暗金卡框设置有变化'
        if self.setfx_effective() != sorted(map(int, self.state.get('card_setfx') or [])):
            yield '兑换券专属入场特效设置有变化'
        foil_sc, foil_have = norm_foil_scenes(self.foil_scenes), norm_foil_scenes(self.state.get('foil_scenes'))
        can_foil = self._can_foil()
        if can_foil and foil_sc != foil_have:
            yield '普卡显示为闪卡设置有变化'
        need_foil = self.uses_foil_code()
        need_home = self.home_voice_map(want)
        if need_foil or need_home or (self.frame_gold and can_gold) or (foil_have and can_foil):
            sts = self._code_patch().status(self.data_dir)
            if not self.is_intl():
                sts = hotfix.live_copies(sts)
            if need_foil and any(st['state'] in ('orig', 'partial') for st in sts):
                yield '游戏更新了代码文件，卡面异画需要重新替换一次'
            if need_home and any(st['home'] in ('orig', 'partial') for st in sts):
                yield '游戏更新了代码文件，主页插画的语音需要重新替换一次'
            if self.frame_gold and can_gold and any(st.get('frame_gold') in ('orig', 'partial') for st in sts):
                yield '游戏更新了代码文件，暗金卡框修复需要重新应用'
            if foil_have and can_foil and any(foil_outdated(st, foil_have) for st in sts):
                yield '游戏更新了代码文件，普卡显示为闪卡需要重新替换一次'
            # 2026-12-08 普卡闪卡第 2 版：补了战斗中复制出来的卡金字被刷掉、「查看与编辑牌组」没效果，打的是旧版就提示重打
            if foil_sc and not self.is_intl() and any(
                    st.get('foil') == 'patched' and st.get('foil_ver', hotfix.FOIL_VER) < hotfix.FOIL_VER for st in sts):
                yield '工具修复了普卡显示为闪卡（战斗中复制出来的卡卡名不是金色、查看与编辑牌组没效果），需要重新替换一次'
        if (any(sleeve1.is_classic(b) for _a, b, _p in have) and self.state.get('sleeve1_algo') != sleeve1.VER):
            # 一代卡背的处理方式更新了（2026-12-02：动态卡背载体贴图丢透明通道出黑斑，修好后要重新生成）
            yield '工具更新了一代卡背的生成方式（动态卡背的特效恢复成一代的亮度），需要重新替换一次'
        if self.sleeve_fx_effective(want) != self.applied_sleeve_fx():
            yield '一代动态卡背的特效亮度有变化'
        if stagemod.norm_stages(self.state.get('stages')) and self.state.get('stage_algo') != stagemod.VER:
            yield '工具修复了自定义战场背景泛白的问题，需要重新替换一次'
        if custom_cards_stale(self.state):
            yield '工具修复了自定义卡面在游戏里被拉长、牌组横条挡住卡名的问题，需要重新替换一次'
        yield from self._frame_reasons()
        if self.state.get('classic') and self.applied_adjust() != self.classic_adjust_effective(self.state.get('classic')):
            yield '一代主战者的位置调整有变化'
        if (self.state.get('classic')
                and classic_lowimg_stale(self.state.get('classic_vsimg_adj', 0), self.applied_adjust())):
            yield '工具修复了低画质时一代主战者（对战开场立绘、对战里的主战者）不跟着「位置调整」走的问题，需要重新替换一次'
        if (self.is_intl() and (self.state.get('classic') or self.state.get('applied'))
                and (self.state.get('lsm_cols') or 0) < LSM_COLS_FIX):
            yield '工具修复了国际服读错主战者皮肤数据的问题（专属边框、豪华进化、一代边框会出错），需要重新替换一次'
        if self.state.get('classic') or self.state.get('applied'):
            want_evo =self.evo1_ids(self.state.get('applied'), self.state.get('classic'))
            have_evo = self.applied_evo1()
            if have_evo is None and want_evo:
                yield '新增了「一代进化动画」（进化卡牌放左上角），需要重新替换一次'
            if have_evo is not None and have_evo != want_evo:
                yield '主战者「一代 / 二代进化动画」的选择有变化'
            if want_evo and have_evo == want_evo:
                try:
                    sts = hotfix.status(self.data_dir)
                    act = hotfix._active_copy([st['path'] for st in sts])
                    if any(st['path'] == act and st.get('evo') == 'patched'
                           and st.get('evo_ver', hotfix.EVO_VER) < hotfix.EVO_VER for st in sts):
                        yield '工具更新了游戏代码补丁（一代进化动画、开局诊断等），需要重新替换一次'
                    if any(st['path'] == act and (st.get('evo') != 'patched'
                                                  or sorted(st.get('evo_ids') or []) != want_evo) for st in sts):
                        yield '游戏更新了代码文件，一代进化动画需要重新替换一次'
                except Exception:
                    errlog.note()
        if (not self.is_intl() and (self.state.get('classic') or self.state.get('applied'))
                and 'vsown' not in self.state):
            # 2026-12-13 修：换了皮肤（选了进化演出/战斗边框）或放了一代主战者后，对战开场的 VS 画面显示原版立绘
            yield '工具修复了对战开场 VS 画面显示原版立绘（暂停菜单里却是替换后的）的问题，需要重新替换一次'
        if not self.is_intl():
            have_diag = self.diag_applied()
            if have_diag is not None and have_diag != bool(self.diag_battle):
                yield ('打开了「诊断：记录开局被踢的原因」，需要重新替换一次' if self.diag_battle
                              else '关掉了「诊断：记录开局被踢的原因」，需要重新替换一次把诊断补丁去掉')
            have_trk = self.tracker_applied()
            if self.tracker_outdated():
                yield '工具修复了记牌器让游戏卡顿的问题，需要重新替换一次'
            elif have_trk and self.tracker_wanted() and self.tracker_partial():
                yield '记牌器改进了：能记战绩和每副卡组的胜率、看魔力增幅次数和对手手里的衍生法术，需要重新替换一次'
            elif have_trk is not None and have_trk != self.tracker_wanted():
                yield ('记牌器要装进游戏（或游戏更新把它盖掉了），需要重新替换一次' if self.tracker_wanted()
                       else '卸下了记牌器，需要重新替换一次把它从游戏代码里去掉')
            # 一代「进化后立绘」（2026-12-08）：装着圣辉女剑士这类一代主战者，游戏当前那份代码里却没有补丁
            # （刚加的功能，或游戏更新把代码文件换掉了）→ 进化后还是进化前的样子
            if self.state.get('classic') and self.classic_zevo_wanted(self.state.get('classic')) \
                    and self.zevo_applied() is False:
                yield '一代主战者进化后换立绘和字幕（圣辉女剑士进化后面罩抬起、字幕换成进化形态台词）需要改游戏代码，需要重新替换一次'
        if self.state.get('opp_evo') and not self.is_intl():
            # 2026-12-07 试过「对手进化也全屏」（hotfix._opp_evo_point，对手主战者出框全屏），实测有问题，改回了游戏原版
            # （对手只在头像框里播）：打过的那次替换记录里有这个补丁点，重新替换时按记录还原、不再打
            yield '对手进化动画改回游戏原版（在对手头像框里播放），需要重新替换一次'
        if self.state.get('park') and not self.is_intl():
            try:
                if [list(x) for x in parkpatch.applied_rules(self.data_dir)] != [list(x) for x in self.state['park']]:
                    yield '游戏更新了代码文件，乐园小人「无变身套装替换」需要重新替换一次'
            except Exception:
                errlog.note()
        if not self.is_intl() and (self.state.get('applied') is not None or self.state.get('title') or self.state.get('pet')):
            try:
                yield from self._title_reasons()
                yield from self._pet_reasons()
            except Exception:
                errlog.note()
        if self.state.get('classic') and self.state.get('classic_algo') != classic.ALGO_VER:
            # 一代主战者的生成方式更新了（2026-12-01：换了新版工具后自动检查仍说「替换仍然有效」，游戏里还是旧效果）
            yield '工具更新了一代主战者的生成方式（进化时不再残留原主战者的特效），需要重新替换一次'
        if self.state.get('classic') and self.classic_pack and self.state.get('classic_ident') != self.classic_pack.ident:
            yield '一代主战者数据包已更新，需要重新替换一次'
        if not self.xstyles_supported():
            written_x = self.state.get('xstyles')
            if written_x is None:      # 旧版做的替换没记：选过联动风格就当写过
                written_x = [k for k, v in (self.state.get('card_style') or {}).items() if xstyle.is_xstyle(v)]
            if written_x:
                yield '手机版暂时去掉了国际服联动风格（哥斯拉、王者基多拉卡面显示不出来），需要重新替换一次恢复原版卡面'
        if self.logic_stale():
            yield '工具更新了替换方式（修复了换皮后名字、字幕可能拿错等问题），需要重新替换一次'
        files = self.state.get('files', {})
        if self.allow_grow and not self.state.get('grow') and files:
            yield '工具改成放不下时直接写入更大的文件（画质更好），需要重新替换一次'
        if not self.allow_grow and any(r.get('size') for r in files.values()):
            yield '关闭了「允许写入比原文件大的文件」，需要重新替换一次（压回原文件大小）'

    def update_reasons(self, swaps, first=False):
        """需要重新替换的全部原因（first=True 只要第一条）。后面的检查出错就停在那里，已经找到的照样返回。"""
        out = []
        it = self._update_reasons_iter(swaps)
        while True:
            try:
                r = next(it)
            except StopIteration:
                break
            except Exception:
                if not out:
                    raise
                break
            out.append(r)
            if first:
                break
        return out

    def needs_update(self, swaps):
        """返回 (是否需要更新, 原因)。"""
        r = self.update_reasons(swaps, first=True)
        return (True, r[0]) if r else (False, '没有变化')
