"""代码审查修复（#1-#13）的离线回归测试：不依赖游戏文件、不联网、只在临时目录读写。

用法：python tools/test_audit_fixes.py
全部通过最后打印 ALL_AUDIT_FIX_TESTS_OK。
"""
import errno
import os
import shutil
import struct
import sys
import tempfile
import types
import zipfile
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, 'android', 'app', 'src', 'main', 'python')]
sys.stdout.reconfigure(encoding='utf-8')

BAD = []


def ok(name, cond, info=''):
    print(('通过' if cond else '不通过'), name, '' if cond else info)
    if not cond:
        BAD.append(name)


def make_android_intl_sw(tmp):
    """构造一个最小手机国际服 SkinSwapper（无 GameAssembly.dll）。"""
    from svwb_skinswap import core
    sw = core.SkinSwapper.__new__(core.SkinSwapper)
    sw.meta = '/data/user/0/jp.co.cygames.ShadowverseWorldsBeyond/files/meta'
    sw.persist = os.path.dirname(sw.meta)
    sw.data_dir = os.path.join(tmp, 'empty_data')
    os.makedirs(sw.data_dir, exist_ok=True)
    sw.card_art = [10101110]
    sw.card_quiet = [10101110]
    sw.card_style = {}
    sw.card_style_keepvoice = []
    sw.card_style_facevoice = []
    sw.card_faces = [[10101110, 10101120, False, True]]
    sw.card_setfx = []
    sw.custom_cards = {}
    sw.frame_gold_cards = [10101110]
    sw.foil_scenes = ['battle']
    sw.swaps = []
    sw.home_swaps = []
    sw.sleeves = []
    sw.sleeve_fx = {}
    sw.names = {}
    sw.avatar = []
    sw.title_screen = {'mode': 'off'}
    sw.classic = []
    sw.classic_frames = False
    sw.classic_noframe = []
    sw.classic_addframe = []
    sw.classic_adjust = {}
    sw.classic_evo1 = []
    sw.classic_zevo = False
    sw.stages = []
    sw.diag_battle = False
    sw.tracker_on = False
    sw.allow_grow = False
    sw.state = {
        'files': {}, 'applied': [], 'grow': False,
        'card_art': [], 'card_quiet': [], 'card_style': {},
        'xstyles': [], 'card_style_keepvoice': [], 'card_style_facevoice': [],
        'card_faces': [], 'card_setfx': [], 'sleeve_fx': {}, 'names': {},
        'avatar': [], 'park': [], 'title': None, 'title_custom': False,
        'title_sig': '', 'pet': None, 'classic': [], 'classic_frames': False,
        'classic_noframe': [], 'classic_addframe': [], 'classic_hosts': {},
        'classic_adjust': {}, 'classic_evo1': [], 'classic_zevo': False,
        'vsown': [], 'frame_gold': False, 'frame_gold_cards': [],
        'foil_scenes': [], 'hotfix': {}, 'hotfix_old': [],
    }
    sw.log = lambda *_a, **_k: None
    return sw


def test_android_intl_guards(tmp):
    from svwb_skinswap import server_content_cards, server_system
    sw = make_android_intl_sw(tmp)
    ok('#1 手机国际服 _can_card_art/_can_foil/_can_gold 均为 False',
       not sw._can_card_art() and not sw._can_foil() and not sw._can_gold())
    ok('#1 手机国际服不启用异画与代码闪卡',
       sw._effective_card_art() == [] and sw.quiet_effective() == [] and not sw.uses_foil_code())
    logs = []
    sw.log = lambda msg, *_a, **_k: logs.append(msg)
    ok('#1 _rewrite_cards 直接跳过并记日志',
       sw._rewrite_cards(None) == 0 and any('不支持' in x for x in logs), logs)
    ok('#2 手机国际服 home_voice_map 返回空字典', sw.home_voice_map([(1001, 1002, ('home',))]) == {})

    # _foil_faces 返回空，且 _rewrite_card_faces 在 can_art=False 时走普通卡面而不跳过
    cm = {
        10101110: [10101110, 1, 10101110, 0, 0, 0, 10101110, 10101110, 0],
        10101120: [10101120, 2, 10101120, 0, 0, 0, 10101120, 10101120, 10101122],
        10101122: [10101122, 2, 10101122, 0, 0, 2, 10101120, 10101120, 10101122],
    }
    ok('#1 _foil_faces 手机国际服返回空（不写异画）', sw._foil_faces(cm) == [])

    # #1 & #3：未应用过旧版异画/暗金框时，不误报「有未应用的修改」
    sw.card_faces = []
    sw.game_overwrote = lambda *a, **k: None
    sw.stage_swaps_effective = lambda: []
    sw.setfx_effective = lambda: []
    sw.style_voice_sig = lambda: ([], [])
    sw.applied_style_voice = lambda: ([], [])
    sw.classic_effective = lambda: []
    sw.classic_noframe_effective = lambda *a, **k: []
    sw.classic_addframe_effective = lambda *a, **k: []
    sw.classic_adjust_effective = lambda *a, **k: {}
    sw.classic_zevo_wanted = lambda *a, **k: False
    sw.evo1_ids = lambda *a, **k: []
    sw.sleeve_fx_effective = lambda *a, **k: {}
    sw.avatar_effective = lambda: []
    sw.park_rules = lambda: []
    sw.title_code = lambda: None
    sw.title_sig = lambda: ''
    sw.pet_code = lambda: None
    sw.custom_cards_effective = lambda: {}
    sw.tracker_wanted = lambda: False
    sw.tracker_applied = lambda: False
    sw.tracker_outdated = lambda: False
    sw.diag_applied = lambda: False
    sw.xstyles_effective = lambda: set()
    sw.xstyles_missing = lambda: set()
    sw.logic_stale = lambda: False
    reasons_clean = list(sw._update_reasons_iter([]))
    ok('#1/#3 手机国际服无残留时不误报未应用',
       not any('卡面异画' in r or '暗金' in r for r in reasons_clean), reasons_clean)

    # 旧版 v2.8.5 曾写入过 card_art 或 frame_gold：提示重替换以恢复
    sw.state['card_art'] = [10101110]
    sw.state['frame_gold'] = True
    reasons_dirty = list(sw._update_reasons_iter([]))
    ok('#1/#3 有 v2.8.5 残留记录时提示重新替换恢复',
       any('卡面异画' in r for r in reasons_dirty) and any('暗金' in r for r in reasons_dirty), reasons_dirty)

    # _ck_code_patches 不应把手机国际服报成「已损坏」
    sys_stub = types.SimpleNamespace(
        cfg={'card_art': [10101110], 'diag_battle': False},
        _ck=server_system.SystemMixin._ck,
        _card_art=lambda: [10101110],
    )
    items_left, _ = server_system.SystemMixin._ck_code_patches(sys_stub, sw)
    sw.state['card_art'] = []
    items_clean, _ = server_system.SystemMixin._ck_code_patches(sys_stub, sw)
    ok('#1 体检不把手机国际服报成已损坏',
       items_left[0]['status'] == 'warn' and '恢复' in items_left[0]['value']
       and items_clean[0]['status'] == 'off' and items_clean[0]['value'] == '不支持',
       (items_left, items_clean))

    # server_content_cards 的有效值辅助函数
    fake_b = types.SimpleNamespace(
        sw=sw, demo=False,
        cfg={'card_art': [10101110], 'card_quiet': [10101110], 'frame_gold': True, 'frame_gold_cards': [10101110]},
    )
    ok('#1/#3 后台 dirty 有效值按能力过滤',
       server_content_cards.CardSettings._card_art_eff(fake_b) == []
       and server_content_cards.CardSettings._card_quiet_eff(fake_b) == []
       and server_content_cards.CardSettings._frame_gold_eff(fake_b) == [])

    # Bug 1：card_faces 中同时选了 card_style 或 card_art 的卡由那边优先，不应导致永久 dirty / 未应用
    from svwb_skinswap import server_tasks
    faces_cfg = [[10101110, 10101120, True, False, False], [10102110, 10102120, True, False, False]]
    faces_eff = [[10102110, 10102120, True, False, False]]
    sw_ok = make_android_intl_sw(tmp)
    sw_ok.card_art = []
    sw_ok.card_style = {10101110: 999}
    sw_ok.card_faces = faces_cfg
    sw_ok.state['card_style'] = {'10101110': 999}
    sw_ok.state['card_faces'] = faces_eff
    sw_ok.style_voice_sig = lambda: ([], [])
    sw_ok.applied_style_voice = lambda: ([], [])
    sw_ok.logic_stale = lambda: False
    fb = types.SimpleNamespace(
        sw=sw_ok, demo=False,
        cfg={'card_art': [], 'card_quiet': [], 'card_style': {'10101110': 999}, 'card_faces': faces_cfg,
             'foil_scenes': [], 'card_setfx': [], 'card_style_rename': {}, 'swaps': [], 'home_swaps': [],
             'sleeves': [], 'mods': [], 'classic': [], 'custom_cards': {}, 'stages': {}, 'stage_swaps': []},
        _card_art=lambda: [], _card_art_eff=lambda: [], _card_art_applied=lambda: [],
        _card_quiet=lambda: [], _card_quiet_eff=lambda: [], _card_quiet_applied=lambda: [],
        _card_style=lambda: {10101110: 999}, _card_style_applied=lambda: {10101110: 999},
        _style_rename=lambda: {}, _style_rename_applied=lambda: {},
        _foil_scenes_eff=lambda: [], _foil_scenes_applied=lambda: [],
        _card_setfx_eff=lambda: [], _card_setfx_applied=lambda: [],
        _custom_cards=lambda: {}, _custom_cards_applied=lambda: {},
        _stages=lambda: {}, _stages_applied=lambda: {},
        _stage_swaps_want=lambda: {}, _stage_swaps_applied=lambda: {},
        _sleeve_fx_want=lambda: {},
        _engine_swaps=lambda: [], _applied=lambda: [],
        _classic_plan=lambda: [], _classic_applied=lambda: [],
        _avatar=lambda: [], _avatar_applied=lambda: [],
        _names=lambda: {}, _names_applied=lambda: {},
        _home_pairs=lambda: [], _home_applied=lambda: [],
        _sleeve_pairs=lambda: [], _sleeve_applied=lambda: [],
        _mods_plan=lambda: [], _mods_applied=lambda: [],
        _frame_gold_eff=lambda: [], _frame_gold_applied=lambda: [],
        _group_label=lambda *_a: '', _card_name=lambda c: str(c),
        _card_faces=lambda: faces_cfg,
        _card_faces_applied=lambda: faces_eff,
    )
    fb._card_faces_eff = lambda: server_content_cards.CardSettings._card_faces_eff(fb)
    fb._applied_all = lambda: []
    items = server_tasks.TasksMixin.apply_groups(fb)['groups']
    card_item = next((x for x in items if x['key'] == 'cards'), None)
    ok('Bug1 卡面互换被风格/异画覆盖时有效名单与已应用一致，不误报待写入',
       fb._card_faces_eff() == faces_eff and card_item is not None and card_item['status'] == 'done',
       (fb._card_faces_eff(), card_item))


def test_intl_meta_backup_guards(tmp):
    sw = make_android_intl_sw(tmp)
    ok('#4 国际服 _meta_backups 返回空', sw._meta_backups() == [])
    ok('#4 国际服 backup_meta_if_healthy 返回 False', sw.backup_meta_if_healthy() is False)
    try:
        sw.restore_meta()
        raised = ''
    except RuntimeError as ex:
        raised = str(ex)
    ok('#4 国际服 restore_meta 明确拒绝', '国际服' in raised, raised)


def test_svfs_cache_and_atomic(tmp):
    root = os.path.join(tmp, 'svfs_root')
    os.makedirs(os.path.join(root, 'a'), exist_ok=True)
    deleted = []

    def real(p):
        return os.path.join(root, p.lstrip('/'))

    class FakeGameFs:
        @staticmethod
        def list(p):
            r = real(p)
            if not os.path.isdir(r):
                return None
            out = []
            for n in os.listdir(r):
                f = os.path.join(r, n)
                out.append(f'{"d" if os.path.isdir(f) else "f"}\t{os.path.getsize(f)}\t0\t{n}')
            return '\n'.join(out)

        @staticmethod
        def mkdirs(p):
            os.makedirs(real(p), exist_ok=True)
            return True

        @staticmethod
        def rename(src, dst):
            os.replace(real(src), real(dst))
            return True

        @staticmethod
        def delete(p):
            deleted.append(p)
            r = real(p)
            if os.path.exists(r):
                os.remove(r)
            return True

    def glist(p):
        s = FakeGameFs.list(p)
        return None if s is None else [(a == 'd', int(b), int(c), n) for a, b, c, n in (x.split('\t', 3) for x in s.splitlines())]

    class FailWriter:
        def __init__(self, path):
            self.path = path

        def __enter__(self):
            open(self.path, 'wb').close()
            return self

        def __exit__(self, *_a):
            return False

        def write(self, _data):
            raise OSError('disk full')

    fake_mod = types.SimpleNamespace(
        GameFs=FakeGameFs,
        glist=glist,
        gopen=lambda p, mode='rb': FailWriter(real(p)) if 'w' in mode else open(real(p), mode),
    )
    with patch.dict(sys.modules, {'svmobile': fake_mod}):
        sys.modules.pop('svfs', None)
        import svfs
        try:
            fs = svfs.ShizukuFS()
            ok('#5 makedirs 前子目录不存在（已缓存父目录）', not fs.isdir('/a/sub'))
            fs.makedirs('/a/sub')
            ok('#5 makedirs 后立即清掉父目录缓存', fs.isdir('/a/sub'))
            try:
                fs.write_atomic('/a/file.bin', b'abc')
                err = False
            except OSError:
                err = True
            ok('#5 write_atomic 写失败时清理 .svwbtmp',
               err and '/a/file.bin.svwbtmp' in deleted and not os.path.exists(real('/a/file.bin.svwbtmp')), deleted)
        finally:
            sys.modules.pop('svfs', None)


def test_fps_and_locked_and_thirdmod(tmp):
    from svwb_skinswap import fps, server_tasks, thirdmod

    # #6 fps.refresh_rate on non-Windows
    with patch.object(fps.os, 'name', 'posix'):
        ok('#6 非 Windows 平台 fps.refresh_rate 安全返回 0', fps.refresh_rate() == 0)

    # #8 server_tasks._game_files_locked on dat/<subdir>/<file>
    game_dir = os.path.join(tmp, 'locked_game')
    os.makedirs(os.path.join(game_dir, 'dat', '22'), exist_ok=True)
    with open(os.path.join(game_dir, 'meta'), 'wb') as fp:
        fp.write(b'm')
    with open(os.path.join(game_dir, 'dat', '22', 'AABBCC'), 'wb') as fp:
        fp.write(b'd')
    sw_stub = types.SimpleNamespace(persist=game_dir)
    b_stub = types.SimpleNamespace(sw=sw_stub)
    ok('#8 _game_files_locked 探测 dat 子目录里的文件而不是打开目录',
       server_tasks.TasksMixin._game_files_locked(b_stub) is False)

    # #7 thirdmod ZIP MAX_FILES + bounded read
    z_many = os.path.join(tmp, 'many.zip')
    with zipfile.ZipFile(z_many, 'w') as zf:
        for i in range(thirdmod.MAX_FILES + 5):
            zf.writestr(f'f{i}.bin', b'x')
    cleanup = []
    try:
        thirdmod._collect(cleanup, z_many)
        many_err = ''
    except ValueError as ex:
        many_err = str(ex)
    finally:
        for fn in cleanup:
            fn()
    ok('#7 thirdmod 拒绝超过 MAX_FILES 数量的 ZIP', '超过' in many_err, many_err)

    z_big = os.path.join(tmp, 'big.zip')
    with zipfile.ZipFile(z_big, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('payload.bin', b'A' * 1024)
    with zipfile.ZipFile(z_big, 'r') as zf:
        info = zf.getinfo('payload.bin')
        # 模拟伪造的头部大小（声明 10 字节，实际解压 1024 字节），验证 _Entry.read(limit) 仍按真实字节截停
        ent = thirdmod._Entry('payload.bin', 10, lambda: zf.open(info))
        try:
            ent.read(limit=100)
            big_err = ''
        except ValueError as ex:
            big_err = str(ex)
    ok('#7 _Entry.read(limit) 按真实解压字节拒绝超限', '过大' in big_err, big_err)


def test_memtracker_backoff():
    from svwb_skinswap import memtracker
    live = memtracker.Live(lambda x: x, lambda x: x)
    live.touched = 100.0
    calls = []

    class FakeProc:
        def alive(self):
            return True

    class FakeReader:
        def __init__(self):
            self.klass = {}
            self.lost = {}
            self.cost = {}

        def find_classes(self):
            calls.append(1)
            # 模拟大厅界面：已找到 DeckInfoList 和 DeckInfo（len == 2），但没有 BattleViewServerData
            self.klass = {memtracker.DECKS: 1, memtracker.DECK: 2}

    ticks = [100.0]

    def fake_sleep(dt):
        ticks[0] += dt
        if ticks[0] >= 102.0:
            live.quit = True

    with patch.object(memtracker.time, 'monotonic', lambda: ticks[0]), \
         patch.object(memtracker.time, 'sleep', fake_sleep):
        live._follow(FakeProc(), FakeReader())
    ok('#9 国际服记牌器仅找到 2 个类但缺 VIEW 时保持退避不死循环', len(calls) == 1, calls)


def test_hotfix_intl_and_revert(tmp):
    from svwb_skinswap import hotfix_intl
    from svwb_skinswap.hotfix import ops as hotfix_ops

    # #11 _patch_cave Win64 ABI shadow space + legacy recognition
    cave_rva, cardid_rva, resume_rva = 0x2000, 0x3500, 0x1006
    new_cave = hotfix_intl._patch_cave(cave_rva, cardid_rva, resume_rva)
    call_target = (cave_rva + 10) + struct.unpack_from('<i', new_cave, 6)[0]
    jmp_target = (cave_rva + 17) + struct.unpack_from('<i', new_cave, 13)[0]
    ok('#11 _patch_cave 先 sub rsp,0x20 再 call，且目标地址准确',
       len(new_cave) == hotfix_intl.CAVE_FILL
       and new_cave[:6] == b'\x53\x48\x83\xec\x20\xe8'
       and new_cave[10:13] == b'\x8b\xc8\xe9'
       and call_target == cardid_rva and jmp_target == resume_rva,
       (new_cave.hex(), hex(call_target), hex(jmp_target)))

    leg_v1, leg_v2 = hotfix_intl._legacy_cave(new_cave)
    ok('#11 _looks_like_cave 正确区分新写法与两种旧写法',
       hotfix_intl._looks_like_cave(new_cave, 0)
       and hotfix_intl._looks_like_cave(new_cave, 0, legacy=False)
       and not hotfix_intl._looks_like_cave(new_cave, 0, legacy=True)
       and hotfix_intl._looks_like_cave(leg_v1, 0)
       and hotfix_intl._looks_like_cave(leg_v1, 0, legacy=True)
       and not hotfix_intl._looks_like_cave(leg_v1, 0, legacy=False)
       and hotfix_intl._looks_like_cave(leg_v2, 0)
       and not hotfix_intl._looks_like_cave(leg_v2, 0, legacy=True)
       and not hotfix_intl._looks_like_cave(leg_v2, 0, legacy=False))

    # #10 hotfix_intl partial state 不把 orig='' 写入 rec，且 hotfix.revert 拒绝空 orig
    pts = []
    buf = bytearray(b'\x90' * 32)
    buf[0:4] = b'\x11\x22\x33\x44'
    buf[8:12] = b'\xaa\xbb\xcc\xdd'
    hotfix_intl._add(pts, bytes(buf), 'p1', 0, b'\x11\x22\x33\x44', b'\x55\x66\x77\x88')
    hotfix_intl._add(pts, bytes(buf), 'p2', 8, b'', b'\xaa\xbb\xcc\xdd')
    st_name, _why, g_pts = hotfix_intl._group_state(bytes(buf), pts)
    filtered = [(o, None if d else a, b) for o, a, b, d in g_pts]
    todo = [(o, a, b) for o, a, b in filtered if a]
    ok('#10 partial 状态过滤掉已打且 orig 为空的补丁点',
       st_name == 'partial' and todo == [(0, b'\x11\x22\x33\x44', b'\x55\x66\x77\x88')], (st_name, todo))

    dll = os.path.join(tmp, 'fake.dll')
    with open(dll, 'wb') as fp:
        fp.write(b'\xaa\xbb\xcc\xdd\xee\xff')
    reverted = hotfix_ops.revert({dll: [{'off': 0, 'orig': '', 'new': 'aabbccdd'}]})
    ok('#10 hotfix.revert 拒绝 orig 为空的伪还原记录',
       reverted == 0 and open(dll, 'rb').read() == b'\xaa\xbb\xcc\xdd\xee\xff', reverted)


def test_dl_rollback_exdev(tmp):
    from svwb_dl import engine
    game = os.path.join(tmp, 'dl_game')
    per = os.path.join(game, 'Persistent')
    dat = os.path.join(per, 'dat', 'AA')
    stage = os.path.join(game, '_svwb_download', 'AA')
    backup = os.path.join(per, '_svwb_repair', '1')
    for d in (dat, stage, backup):
        os.makedirs(d, exist_ok=True)
    meta = os.path.join(per, 'meta')
    with open(meta, 'wb') as fp:
        fp.write(b'meta')
    before = os.stat(meta)

    plan = types.SimpleNamespace(
        game=game, persist=per, stage=stage, meta=meta, rows=[], total=0, done_n=0, done_bytes=0,
    )
    ins = engine.Installer(plan, set(), running=lambda: False)
    ins.rolled_back = 0

    # Case 1: saved is None + os.rename raises EXDEV
    src1 = os.path.join(stage, 'AA111111111111111111111111')
    dst1 = os.path.join(dat, 'AA111111111111111111111111')
    with open(dst1, 'wb') as fp:
        fp.write(b'new-content-1')
    w1, sum1 = engine.stamp(dst1), engine.file_sum(dst1)

    def raise_exdev(_s, _d):
        raise OSError(errno.EXDEV, 'cross-device link')

    with patch.object(os, 'rename', raise_exdev):
        ins._rollback_install(meta, before, [(src1, dst1, w1, sum1, None, None)])
    ok('#12 _rollback_install 新文件遇 EXDEV 跨盘回滚成功',
       ins.rolled_back == 1 and os.path.isfile(src1) and not os.path.exists(dst1)
       and open(src1, 'rb').read() == b'new-content-1' and not os.path.exists(src1 + '.svwbtmp'))

    # Case 2: saved is not None + os.replace(saved, dst) raises EXDEV (同盘 tmp -> dst 放行)
    src2 = os.path.join(stage, 'AA222222222222222222222222')
    dst2 = os.path.join(dat, 'AA222222222222222222222222')
    saved2 = os.path.join(backup, 'AA222222222222222222222222')
    with open(dst2, 'wb') as fp:
        fp.write(b'new-content-2')
    with open(saved2, 'wb') as fp:
        fp.write(b'old-content-2')
    w2, sum2, old_sum2 = engine.stamp(dst2), engine.file_sum(dst2), engine.file_sum(saved2)
    real_replace = os.replace

    def replace_exdev(s, d):
        if s == saved2 and d == dst2:
            raise OSError(errno.EXDEV, 'cross-device link')
        return real_replace(s, d)

    with patch.object(os, 'replace', replace_exdev):
        ins._rollback_install(meta, before, [(src2, dst2, w2, sum2, saved2, old_sum2)])
    ok('#12 _rollback_install 覆盖旧文件遇 EXDEV 跨盘恢复成功',
       ins.rolled_back == 2 and open(dst2, 'rb').read() == b'old-content-2'
       and open(src2, 'rb').read() == b'new-content-2'
       and not os.path.exists(saved2) and not os.path.exists(dst2 + '.svwbtmp'))


def test_boost_and_oppo_null_guard():
    from svwb_skinswap.hotfix import boost, oppo
    r = types.SimpleNamespace(
        i4=0x01000001, concat=0x0A000002, log=0x0A000003, tostr=0x0A000004,
        str=lambda _s: b'\x72\x01\x00\x00\x70',
        head=lambda _w=None: b'\x72\x02\x00\x00\x70',
        start=lambda _k: b'\x72\x03\x00\x00\x70\x0b',
        glue=lambda x, y: b'\x07' + x + y + b'\x28\x02\x00\x00\x0a\x0b',
        text=lambda _t: b'\x8c\x01\x00\x00\x01\x6f\x04\x00\x00\x0a',
        write=lambda: b'\x07\x28\x03\x00\x00\x0a',
    )
    players = b'\x03\x7b\x10\x00\x00\x0a'
    hands = 0x0A000020
    with patch.object(boost, '_generic_tok', side_effect=[0x0A000030, 0x0A000031]), \
         patch.object(boost, '_any_method_tok', side_effect=[0x0A000040, 0x0A000041, 0x0A000042, 0x0A000043]):
        b_il = boost._boost_hand(None, r, players, hands)
    pre_b = players + b'\x16\x9a' + oppo._call(hands)
    b_br = len(pre_b)
    b_off = struct.unpack_from('<i', b_il, b_br + 1)[0]
    ok('#13 _boost_hand 开头对己方 HandCards 判空并跳到末尾',
       b_il.startswith(pre_b + bytes([oppo.BRFALSE])) and b_br + 5 + b_off == len(b_il),
       (b_br, b_off, len(b_il)))

    with patch.object(oppo, '_generic_tok', return_value=0x0A000030):
        o_il = oppo._oppo_hand(None, r, players, hands)
    pre_o = players + b'\x17\x9a' + oppo._call(hands)
    o_br = len(pre_o)
    o_off = struct.unpack_from('<i', o_il, o_br + 1)[0]
    ok('#13 _oppo_hand 开头对对手 HandCards 判空并跳到末尾',
       o_il.startswith(pre_o + bytes([oppo.BRFALSE])) and o_br + 5 + o_off == len(o_il),
       (o_br, o_off, len(o_il)))


def test_fps_90_and_cooling():
    from svwb_skinswap import fps
    # 验证 90/120 帧字节常量、手机降发热常量与 _find_unique_pair 匹配/还原逻辑
    ok('#14 GETNUM_90 为 60/90 帧 IL 字节码',
       len(fps.GETNUM_90) == len(fps.GETNUM_ORIG) == len(fps.GETNUM_NEW)
       and fps.GETNUM_90[-2] == 90 and fps.GETNUM_NEW[-2] == 120)
    buf = b'\x00' + fps.CAM3D_VIEW_ORIG + b'\xaa\xbb'
    k1 = fps._find_unique_pair(buf, fps.CAM3D_VIEW_ORIG, fps.CAM3D_VIEW_COOL)
    buf2 = b'\x00' + fps.CAM3D_VIEW_COOL + b'\xaa\xbb'
    k2 = fps._find_unique_pair(buf2, fps.CAM3D_VIEW_ORIG, fps.CAM3D_VIEW_COOL)
    ok('#14 3D 相机分辨率 100% <-> 70% 原地识别可逆', k1 == 1 and k2 == 1 and fps.CAM3D_VIEW_COOL[-2] == 70)
    ok('#14 Spine RT 2048 -> 1024 与物理同步关闭字节等长',
       len(fps.SPINE_RT_ORIG) == len(fps.SPINE_RT_COOL) == 6 and len(fps.PHYS_SYNC_COOL) == 6)


def test_audit_round2(tmp):
    """全面审计（2027-01-01）修复项回归测试。"""
    import threading
    from svwb_skinswap import (battlestats, cardtracker, gamefs, hotfix_intl, hotpatch,
                               server_config, server_content_cards, server_record)
    from svwb_skinswap.classic import paint

    # 1. gamefs.buffered 线程隔离
    target_p = os.path.join(tmp, 'View.bytes')
    with open(target_p, 'wb') as f:
        f.write(b'ORIG')
    seen_other = []
    with gamefs.buffered():
        gamefs.FS.write_atomic(target_p, b'NEW!')
        def other():
            seen_other.append(gamefs.FS.read(target_p))
        th = threading.Thread(target=other)
        th.start()
        th.join(5)
        inside_self = gamefs.FS.read(target_p)
    ok('R2 gamefs.buffered 其他线程读底层文件，本线程读缓冲',
       inside_self == b'NEW!' and seen_other == [b'ORIG'] and open(target_p, 'rb').read() == b'NEW!',
       (inside_self, seen_other))

    # 2. battlestats.scan 读失败时不标记已扫
    st_dir = os.path.join(tmp, 'bs')
    os.makedirs(st_dir, exist_ok=True)
    log_p = os.path.join(st_dir, '20270101-120000_国服.log')
    with open(log_p, 'w', encoding='utf-8') as f:
        f.write('Hand 30 1 1 1 1/100 Field\nPlayCardAlly Battle 1 102\n')
    stats = battlestats.Stats(os.path.join(st_dir, 'battle_stats.json'))
    class FailLive:
        pos = 0
        def poll(self, _p):
            return False
        def take(self):
            return []
    stats.scan(st_dir, '国服', FailLive)
    ok('R2 battlestats.scan 读失败不标已扫', '20270101-120000_国服.log' not in stats.d['logs'])
    n_ok = stats.scan(st_dir, '国服', lambda: cardtracker.Live(lambda _h: None, lambda c: c))
    ok('R2 battlestats.scan 重试后补记成功', n_ok == 1 and '20270101-120000_国服.log' in stats.d['logs'])

    # 3. cardtracker.Live 未重选卡组开下一局（self.over=True）应重置
    lv = cardtracker.Live(lambda _h: None, lambda c: c)
    lv.feed('Hand 35 0 1 0 1/100 2/101 Field\nPlayCardAlly Battle 2 102\n')
    lv.feed('Hand 35 0 1 0 3/102 4/103 Field\nPlayCardAlly Battle 1 102\n')
    got = lv.take()
    ok('R2 cardtracker 未重选卡组开新局不丢战绩', len(got) == 2 and [g['won'] for g in got] == [False, True], got)

    # 4. server_record.record 手机版 Shizuku 断开（None）不误报 install
    rb = types.SimpleNamespace(
        sw=types.SimpleNamespace(is_intl=lambda: False), demo=False,
        is_phone=lambda: True, _trk_in=(None, None, False, 0),
        _tracker_installed=lambda: False,
        _rec_stats=lambda: types.SimpleNamespace(view=lambda: {'decks': [], 'games': []}),
    )
    ok('R2 手机 Shizuku 断开时不误报没装记牌器', server_record.RecordMixin.record(rb)['stage'] == 'ready')

    # 5. avatar slot 白名单防注入
    cleaned = server_config.clean_profile({'avatar': [['costume', '1', '2'], ['<b>x</b>', '1', '2']]})
    ok('R2 clean_profile 过滤非法 avatar slot', cleaned.get('avatar') == [['costume', '1', '2']], cleaned)
    fb_av = types.SimpleNamespace(
        cfg={}, lock=threading.Lock(), sw=None,
        _save_cfg=lambda: None, state=lambda: {},
    )
    server_content_cards.CardSettings.set_avatar(fb_av, [['costume', '1', '2'], ['x" onclick=1', '1', '2']])
    ok('R2 set_avatar 过滤非法 slot', fb_av.cfg['avatar'] == [['costume', '1', '2']], fb_av.cfg['avatar'])

    # 6. hotpatch.last_disabled 覆盖已存在 .seen
    hp_root = os.path.join(tmp, 'hp')
    os.makedirs(hp_root, exist_ok=True)
    with open(os.path.join(hp_root, 'disabled.json'), 'w', encoding='utf-8') as f:
        f.write('{"version":"2.8.8","disabled":1}')
    with open(os.path.join(hp_root, 'disabled.json.seen'), 'w', encoding='utf-8') as f:
        f.write('old')
    with patch.object(hotpatch, 'root_dir', return_value=hp_root):
        d = hotpatch.last_disabled()
    ok('R2 hotpatch.last_disabled Windows 下覆盖旧 .seen',
       d and d['version'] == '2.8.8' and not os.path.exists(os.path.join(hp_root, 'disabled.json')))

    # 7. hotfix_intl _upgrade_rec 同时兼容 +12 与 +6 旧跳板升级为 new_ord
    new_cave = hotfix_intl._patch_cave(0x2000, 0x3000, 0x100C)
    leg12, leg6 = hotfix_intl._legacy_cave(new_cave)
    ok('R2 hotfix_intl 旧跳板升级字节核对',
       len(leg12) == 17 and len(leg6) == 17 and leg12 != new_cave and leg6 != new_cave
       and hotfix_intl._looks_like_cave(new_cave, 0, legacy=False))

    # 8. classic/paint.fit_blend_modes 按 skel_path_id 过滤且缺失字段不抛 KeyError
    class Obj:
        def __init__(self, tt):
            self.type = types.SimpleNamespace(name='MonoBehaviour')
            self._tt = tt
        def read_typetree(self):
            return self._tt
    skel = {'slots': [{'name': 's1', 'blend': 'screen'}]}
    env = types.SimpleNamespace(objects=[
        Obj({'skeletonJSON': {'m_PathID': 10}, 'blendModeMaterials': {'requiresBlendModeMaterials': 1, 'screenMaterials': [{'pageName': 'main.png', 'material': {'m_PathID': 99}}]}}),
        Obj({'skeletonJSON': {'m_PathID': 20}, 'blendModeMaterials': {'requiresBlendModeMaterials': 1, 'screenMaterials': [{}]}}),
    ])
    n_chg = paint.fit_blend_modes(env, skel, 'main.png', skel_path_id=10)
    ok('R2 fit_blend_modes 按主骨骼 path_id 过滤不误删', n_chg == 0 and skel['slots'][0].get('blend') == 'screen')
    n_chg2 = paint.fit_blend_modes(env, skel, 'main.png', skel_path_id=20)
    ok('R2 fit_blend_modes 缺少字段不抛 KeyError', n_chg2 == 1 and 'blend' not in skel['slots'][0])


def test_review_0101(tmp):
    """36 项核对后修的（2027-01-01）：同时保存、手机文件列表、对局编号。"""
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor
    from svwb_skinswap import cardtracker, core_custom_cards, server_config, server_content_cards

    # 对局编号存在用户的战绩里：同一份日志算出来的必须一直不变，变了会把记过的局再记一遍
    lv = cardtracker.Live(lambda _h: None, lambda c: c)
    a, b = ' 1/100 2/101', ' 3/102 4/103'
    st = lambda n, t, e, h: f'Hand {n} {t} 1 {e}{h} Field\n'                            # noqa: E731
    lv.feed(st(35, 0, 0, a) + st(34, 1, 1, a) + 'PlayCardAlly Battle 1 102\n' + st(34, 1, 1, a) + st(35, 0, 0, b) + st(33, 2, 1, b)
            + 'PlayCardAlly Battle 2 102\n')
    keys = [g['key'] for g in lv.take()]
    ok('R3 对局编号和 v2.8.9 一样', keys == ['df635eb9736d063286af5aae4fd500e20246b451', 'c33f050af3bcdee4b8e7c4941d164be6a2988cc8'], keys)

    # 两份配置同时保存
    class Cfg(server_config.ConfigMixin):
        data_dir, cfg, lock, sw = tmp, {}, threading.RLock(), None
        log = lambda self, *a: None                                                     # noqa: E731
        state = profiles = _profile_data = lambda self: {}                              # noqa: E731
        _profile_summary = staticmethod(lambda d: '')

        def _load_profiles(self):
            got = super()._load_profiles()
            time.sleep(0.05)
            return got
    c = Cfg()
    with ThreadPoolExecutor(4) as ex:
        list(ex.map(lambda i: c.profile_action({'action': 'save', 'name': f'方案{i}'}), range(4)))
    names = sorted(p['name'] for p in c._load_profiles())
    ok('R3 同时保存几份配置：一份都不丢', names == [f'方案{i}' for i in range(4)], names)

    # 删一张卡面时刚好加了另一张
    pic = lambda n: {'cid': n, 'fit': 'cover', 'evoSame': True, 'evo': None, 'normal': {'file': f'{n}.png', 'sha1': 'x'}}   # noqa: E731

    class AddsFirst:
        def __enter__(self):
            fb.cfg['custom_cards']['3'] = pic(3)

        def __exit__(self, *_a):
            return False
    fb = types.SimpleNamespace(cfg={'custom_cards': {'1': pic(1), '2': pic(2)}}, lock=AddsFirst(), sw=None, _save_cfg=lambda: None,
                               state=lambda: {}, log=lambda *a: None, _card_name=str, _prune_custom_card_files=lambda: None)
    fb._custom_cards = lambda: dict(fb.cfg['custom_cards'])
    server_content_cards.CardSettings.set_custom_cards(fb, {'action': 'remove', 'cid': 1})
    ok('R3 删卡面不会盖掉刚加的另一张', sorted(fb.cfg['custom_cards']) == ['2', '3'], sorted(fb.cfg['custom_cards']))

    # 取消自定义卡面：不等正在做的那张做完
    stop, gate = threading.Event(), threading.Event()

    def cancel():
        if stop.is_set():
            raise KeyboardInterrupt
    with ThreadPoolExecutor(1) as ex:
        threading.Timer(0.2, stop.set).start()
        t0 = time.time()
        try:
            list(core_custom_cards._bounded_results(ex, lambda _t: gate.wait(10), [1, 2], 1, cancel))
            used = 99
        except KeyboardInterrupt:
            used = time.time() - t0
        gate.set()
    ok('R3 等结果时取消，马上停', used < 2, used)

    # 手机文件列表
    sizes = {'AB/a.bin': 10, 'CD/b.bin': 5}
    calls = {'tree': True, 'writes': []}

    class Fs:
        whoami = staticmethod(lambda: 'uid=2000')
        rename = staticmethod(lambda a, b: True)
        delete = staticmethod(lambda p: True)

        @staticmethod
        def listTreeFd(_r):
            if not calls['tree']:
                return -1
            r, w = os.pipe()
            text = ''.join(f'd\t0\t1\t{d}\n' for d in sorted({k.split('/')[0] for k in sizes})) + ''.join(f'f\t{s}\t1\t{k}\n' for k, s in sizes.items())
            os.write(w, text.encode())
            os.close(w)
            return r

        @staticmethod
        def list(d):
            one = d.rsplit('/', 1)[-1] + '/'
            hit = [(k[len(one):], s) for k, s in sizes.items() if k.startswith(one)]
            return ''.join(f'f\t{s}\t1\t{n}\n' for n, s in hit) if hit else None

    class Out:
        __enter__ = lambda self: self                                                   # noqa: E731
        __exit__ = lambda self, *a: False                                               # noqa: E731
        write = staticmethod(lambda b: calls['writes'].append(len(b)))
    with patch.dict(sys.modules, {'svmobile': types.SimpleNamespace(GameFs=Fs, glist=None, gopen=lambda p, mode='rb': Out())}):
        sys.modules.pop('svfs', None)
        import svfs
        try:
            fs = svfs.ShizukuFS()
            fs.TTL = 0.05
            first = fs.getsize('/x/dat/AB/a.bin')
            sizes['AB/a.bin'], calls['tree'] = 99, False
            time.sleep(0.1)
            ok('R3 手机预读目录失败时不用过期的列表', (first, fs.getsize('/x/dat/AB/a.bin')) == (10, 99))
            calls['tree'] = True
            fs.prefetch('/x/dat/')
            sizes.pop('CD/b.bin')
            time.sleep(0.1)
            ok('R3 目录没了以后不再当它还在', fs.getsize('/x/dat/CD/b.bin') == -1 and fs.getsize('/x/dat/AB/a.bin') == 99)
            big = os.path.join(tmp, 'big.bin')
            with open(big, 'wb') as fp:
                fp.write(bytes(3 << 20))
            fs.copy_in(big, '/x/dat/AB/a.bin')
            ok('R3 手机拷大文件是一块一块写的', sum(calls['writes']) == 3 << 20 and max(calls['writes']) <= 1 << 20, calls['writes'])
        finally:
            sys.modules.pop('svfs', None)


def main():
    tmp = tempfile.mkdtemp(prefix='svwb_audit_')
    try:
        test_android_intl_guards(tmp)
        test_intl_meta_backup_guards(tmp)
        test_svfs_cache_and_atomic(tmp)
        test_fps_and_locked_and_thirdmod(tmp)
        test_memtracker_backoff()
        test_hotfix_intl_and_revert(tmp)
        test_dl_rollback_exdev(tmp)
        test_boost_and_oppo_null_guard()
        test_fps_90_and_cooling()
        test_audit_round2(tmp)
        test_review_0101(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print('ALL_AUDIT_FIX_TESTS_OK' if not BAD else f'有 {len(BAD)} 项不通过：{BAD}')
    return 1 if BAD else 0


if __name__ == '__main__':
    sys.exit(main())
