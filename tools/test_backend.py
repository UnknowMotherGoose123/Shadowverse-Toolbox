"""界面后台的端到端自测：开真的本地服务，用迷你游戏目录走一遍「选目录 → 改设置 → 一键替换 → 存 / 载入配置 → 全部还原」。

和网页一样发 HTTP 请求。不联网、不碰用户自己的配置和游戏（数据目录、LOCALAPPDATA、用户目录都指到临时目录）。

用法：python tools/test_backend.py        （全部通过退出码 0）
"""
import base64
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import warnings

warnings.filterwarnings('ignore', module='UnityPy')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_minigame as mini  # noqa: E402
from test_minigame import CARD, FAILS, OTHER, TMP_ROOT, check, files_color, make_game, tree  # noqa: E402


class Client:
    def __init__(self, port):
        self.base = f'http://127.0.0.1:{port}'

    def call(self, path, body=None, headers=None, raw=False):
        """返回 (状态码, 内容)。body 不是 None 就发 POST。"""
        h = {'X-SVWB': '1', 'Content-Type': 'application/json'} if body is not None else {}
        h.update(headers or {})
        data = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, headers={k: v for k, v in h.items() if v is not None})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                b = r.read()
                return r.status, b if raw else json.loads(b)
        except urllib.error.HTTPError as ex:
            b = ex.read()
            try:
                return ex.code, json.loads(b)
            except ValueError:
                return ex.code, b

    def wait(self, seconds=90):
        """等后台的任务做完，返回最后的状态。"""
        end = time.time() + seconds
        while time.time() < end:
            st = self.call('/api/state')[1]
            if not st.get('task') and not st.get('loading'):
                return st
            time.sleep(0.1)
        raise SystemExit('等了太久，任务还没做完')


def check_custom_styles(tmp):
    """自定义卡面的卡在游戏里装备了卡牌风格时，风格资源行也要用原版那张贴图；语音不动，选了异画/风格/互换的不改。"""
    from types import SimpleNamespace

    from svwb_skinswap.core_cards import CardsMixin

    def res(rid, tex, head):
        r = [0] * 53
        r[0], r[1], r[2], r[26], r[38] = rid, tex, head, tex / 1000, f'voice{rid}'
        return r

    class Tables(dict):
        def __init__(self):
            super().__init__(CardMaster=[[1, 1, 100, 0, 0, 0, 1, 2], [2, 1, 110, 0, 0, 1, 1, 2], [5, 5, 500, 0, 0, 0, 5, 5]],
                             CardResourceMaster=[res(100, 100, 100), res(110, 110, 100), res(102, 102, 102), res(112, 112, 102),
                                                 res(500, 500, 500), res(502, 502, 502)],
                             CardStyleResource=[[9, 1, 102, 0, 0, 0], [9, 2, 112, 0, 0, 0], [0, 1, 100, 0, 101, 0], [8, 5, 502, 0, 0, 0]])
            self.new = {}

        def original_table(self, name):
            return json.loads(json.dumps(self[name]))

        table = original_table

        def set_table(self, name, rows, high=False):
            self.new[name] = {r[0]: r for r in rows}

    open(os.path.join(tmp, 'cc.png'), 'wb').close()

    def run(ok=True, **kw):
        sw = SimpleNamespace(custom_cards={'1': {'cid': 1, 'normal': {'file': 'cc.png', 'sha1': 'x'}}}, card_art=[], card_style={},
                             custom_cards_dir=tmp, TEX_PREFIX='T/', FACE_COLS=CardsMixin.FACE_COLS, faces_effective=lambda: [],
                             _rows=lambda: {'T/100': {'h': 'x'}, 'sound/Windows/d/Japanese(JP)/voice100.pck': {'h': 'v'}},
                             _file_ok=lambda row: ok, VOICE_COLS=CardsMixin.VOICE_COLS, _card_banks=CardsMixin._card_banks)
        sw._custom_hidden, sw._custom_all = (lambda: CardsMixin._custom_hidden(sw)), (lambda: sw.custom_cards)
        sw.__dict__.update(kw)
        mm = Tables()
        n = CardsMixin._rewrite_custom_styles(sw, mm)
        return n, mm.new.get('CardResourceMaster') or {}
    n, new = run()
    check(n and new[102][1:3] == [100, 100] and new[112][1:3] == [110, 100] and new[102][26] == new[100][26],
          '装备了卡牌风格的卡（普通、闪卡）也显示自定义卡面')
    check(new[102][38] == 'voice102' and new[502][1] == 502, '风格的语音不变，别的卡的风格不动')
    every = {'1': {'cid': 1, 'normal': {'file': 'cc.png', 'sha1': 'x'}}}
    check(run(custom_cards={}, _custom_all=lambda: every)[0] == n, '增量替换没轮到这张卡时，风格也照样用自定义卡面')
    pic = {'file': 'cc.png', 'sha1': 'x', 'src': '1000110100'}
    new = run(custom_cards={'1': {'cid': 1, 'normal': pic, 'voice': pic}})[1]
    check(new[102][38] == new[100][38] and new[502][38] == 'voice502', '连一代语音一起换的，装备了风格也用这张卡自己的语音包')
    check(not run(card_art=[1])[0] and not run(card_style={'1': 9})[0] and not run(faces_effective=lambda: [[1, 5]])[0]
          and not run(ok=False)[0], '同一张卡选了异画、风格、互换，或卡图没下载时不改')


def check_crest_faces():
    """带纹章的卡换成没有纹章的卡面：纹章的贴图编号不动（不然图标是白框）；来源卡也有纹章图标的一起换。"""
    from types import SimpleNamespace

    from svwb_skinswap.core_cards import CardsMixin

    def res(rid, tex):
        r = [0] * 53
        r[0], r[1], r[2] = rid, tex, tex
        return r

    class Tables(dict):
        new = {}

        def original_table(self, name):
            return json.loads(json.dumps(self[name]))

        table = original_table

        def set_table(self, name, rows, high=False):
            self.new = {r[0]: r for r in rows}

    def card(cid, tex):
        return [cid, cid, tex, 0, 0, 0, cid, 0, 0]
    # 1 带纹章 2（风格里的纹章资源 104）和激奏版 3，共用贴图 100；5 没有纹章，6 有纹章图标
    data = {'CardMaster': [card(1, 100), card(2, 102), card(3, 103), card(5, 500), card(6, 600)],
            'BaseCardMaster': [[1, 1], [2, 5], [3, 4], [5, 1], [6, 1]],
            'CardResourceMaster': [res(100, 100), res(102, 100), res(103, 100), res(104, 100), res(500, 500), res(600, 600)],
            'CardStyleResource': [[9, 2, 104, 104, 0, 0]], 'MasterTextLabel': []}
    rows = {'Card/IconCrest/CRT_100': {'h': '100'}, 'Card/IconCrest/CRT_600': {'h': '600'}}

    def run(src, missing=None):
        sw = SimpleNamespace(faces_effective=lambda: [[1, src, False, False]], _rows=lambda: rows, _file_ok=lambda row: row['h'] != missing,
                             TEX_PREFIX='T/', FACE_COLS=CardsMixin.FACE_COLS, VOICE_COLS=CardsMixin.VOICE_COLS,
                             CREST_ICON=CardsMixin.CREST_ICON, _face_variants=CardsMixin._face_variants,
                             _crest_resources=CardsMixin._crest_resources, _has_evo=lambda rows, tex: False)
        sw._crest_icon_ok = lambda rows, tex: CardsMixin._crest_icon_ok(sw, rows, tex)
        mm = Tables(data)
        CardsMixin._rewrite_card_faces(sw, mm)
        return [mm.new[i][1] for i in (100, 103, 102, 104)]
    check(run(5) == [500, 500, 100, 100], '卡面互换：来源卡没有纹章图标时，纹章保持原样，卡和激奏版照换')
    check(run(6) == [600, 600, 600, 600], '卡面互换：来源卡有纹章图标时，纹章一起换')
    check(run(6, missing='600') == [600, 600, 100, 100], '卡面互换：来源卡的纹章图标没下载时，纹章保持原样')


def voice_pck(bank, suffixes):
    """合成一个和游戏同样结构的卡牌语音包：每个事件一个动作、一个流式声音。"""
    import struct

    from svwb_skinswap import wwise

    def item(t, iid, body):
        return bytes([t]) + struct.pack('<II', 4 + len(body), iid) + body
    items = []
    for i, x in enumerate(suffixes, 1):
        items.append(item(2, i, struct.pack('<IBIIIB', 0x40001, 2, 900 + i, 0, 10, 1) + b'\0' * 8))
        items.append(item(3, 100 + i, struct.pack('<HI', 0x403, i) + b'\0' * 6))
        items.append(item(4, wwise.fnv1(f'Play_{bank}_{x}'), b'\x01' + struct.pack('<I', 100 + i)))
    hirc = struct.pack('<I', len(items)) + b''.join(items)
    bkhd = struct.pack('<II', 154, wwise.fnv1(bank)) + b'\0' * 12
    pk = wwise.Pck.__new__(wwise.Pck)
    pk.ver, pk.lang_blob, pk.exts = 1, b'\0' * 4, []
    pk.banks = [{'id': wwise.fnv1(bank), 'block': 1, 'lang': 0,
                 'payload': b''.join(t + struct.pack('<I', len(b)) + b for t, b in ((b'BKHD', bkhd), (b'HIRC', hirc)))}]
    pk.sounds = [{'id': 900 + i, 'block': 1, 'lang': 0, 'payload': b'old%d' % i} for i in range(1, len(suffixes) + 1)]
    return pk.build()


def wav(freq, sec=0.2):
    import math
    import struct
    import wave
    b = io.BytesIO()
    with wave.open(b, 'wb') as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(22050)
        w.writeframes(b''.join(struct.pack('<h', int(9000 * math.sin(6.2832 * freq * i / 22050))) for i in range(int(22050 * sec))))
    return b.getvalue()


def sleeve_blink_tests():
    print('[一代动态卡背的眨眼]')
    from svwb_skinswap import sleeve1
    layers = ('Back1', 'Front1', 'Middle1', 'Distortion1')

    def run(kw, face='tx_face_1', flash=1.0, level=100):
        """一代材质：中层是闭眼贴图、背层是普通特效；返回二代材质的 (贴图槽, 数值, 颜色, 关键字)。"""
        fx = {'kw': kw, 't': {'_MiddleTex': [face, 6.8, 7.3, -3.0, -5.3], '_Back1Tex': ['tx_foil_dust', 1, 1, 0, 0]},
              'f': {'_Middle_Flash': flash, '_MiddleFlashMin': 0.001, '_MiddleFlashMax': 0.0035, '_MiddleFlashSpeed': 2.1, '_Middle_RenderType': 3.0},
              'c': {'_MiddleColor': [0.5, 0.5, 0.5, 1.0], '_Back1Color': [0.5, 0.2, 0.1, 1.0]}}
        fx['f']['_Back1_RenderType'] = 1.0
        T = {f'_{x}Tex': {} for x in layers}
        F = {f'{p}{x}{k}': 9.0 for x in layers for p, ks in (('_', ('_Flash', 'FlashMin', 'FlashMax', 'FlashSpeed', '_RenderType', 'IntensityU')),
                                                             ('_Flag', ('Flash', 'RenderType'))) for k in ks}
        C = {f'_{x}Color': {} for x in layers}
        return T, F, C, sleeve1.fx_params(T, F, C, fx, {face: 7, 'tx_foil_dust': 8}, level)
    T, F, C, kw = run(['USE_MIDDLE', 'USE_BACK1', 'USE_FRONT_1_2_FLASH'])
    check([F[k] for k in ('_FlagMiddle1Flash', '_Middle1_Flash', '_Middle1FlashMin', '_Middle1FlashMax', '_Middle1FlashSpeed', '_FlagMiddle1RenderType')]
          == [1.0, 1.0, 0.001, 0.0035, 2.1, 1.0] and 'USE_FLASH' in kw, '眨眼的参数原样照搬，闪烁打开（以前关掉了，闭眼贴图一直盖在脸上）')
    lin = lambda x: x ** 2.2 if x > 1 else ((x + 0.055) / 1.055) ** 2.4                                # noqa: E731
    mid = lambda lv: lin(run(['USE_MIDDLE', 'USE_BACK1'], level=lv)[2]['_Middle1Color']['r'])             # noqa: E731
    back = lambda lv: lin(run(['USE_MIDDLE', 'USE_BACK1'], level=lv)[2]['_Back1Color']['r'])             # noqa: E731
    check(all(abs(mid(v) - 0.5) < 1e-6 for v in (0, 100, 200)), '闭眼贴图按原来的亮度显示、不发黑，也不跟着特效亮度变')
    check(all(abs(back(v) - 0.5 * v / 100) < 1e-6 for v in (50, 100, 200)), '特效亮度：100% 和一代一样亮，写进材质的颜色补过线性空间')
    check([sleeve1.shade((0.5, 0.4, 0.3, 0.8), 3, v) for v in (50, 200)] == [(0.5, 0.4, 0.3, 0.4), (1.0, 0.8, 0.6, 0.8)]
          and [sleeve1.norm_level(v) for v in (-5, 999, '60', None, 'x')] == [0, 200, 60, 100, 100], '透明混合的层调暗是变透明，不变黑；亮度限制在 0～200')
    check(kw == ['USE_MIDDLE1_2', 'USE_DISTORTION1', 'USE_FLASH'] and F['_Distortion1IntensityU'] == 0 and F['_FlagBack1Flash'] == 9.0 - 9.0,
          '没有扭曲层时也用二代编译过的组合，扭曲强度是 0')
    T, F, C, kw = run(['USE_MIDDLE', 'USE_BACK1'])
    check(F['_FlagMiddle1Flash'] == 0 and 'USE_FLASH' not in kw, '一代没开闪烁的照旧不闪')
    from svwb_skinswap.core_scene import SceneMixin
    from types import SimpleNamespace
    sw = SimpleNamespace(sleeve1=SimpleNamespace(fx=lambda b: {'t': 1} if b != 'c1_3' else None), sleeve_fx={'c1_1': 60, 'c1_3': 60})
    sw.sleeve_level = lambda b: SceneMixin.sleeve_level(sw, b)
    got = SceneMixin.sleeve_fx_effective(sw, [['11', 'c1_1', ['sleeve']], ['12', 'c1_2', ['sleeve']], ['13', 'c1_3', ['sleeve']], ['14', '15', ['sleeve']]])
    check(got == {'11': 60}, '只有方案里调过亮度的一代动态卡背才算数')


def cardvoice_tests(tmp):
    print('[一代卡牌语音]')
    from types import SimpleNamespace

    from svwb_skinswap import cardvoice as cv, core_base, wwise
    from svwb_skinswap.core_cards import CardsMixin
    have = {'1', '2', '3', '4', '2_evo', '1_enh'}
    got = [cv.line_for(x, have) for x in ('1_mode2', '9_10133130', '1_enh', '2_evo', '4_evo', '3_sp', '5_skill_1', '10', 'zz')]
    check(got == ['1', '1', '1_enh', '2_evo', '4', '3', '', '', None], '二代事件和一代语音按编号对上，一代没有的静音，认不出的不动')
    lines = {'1': wav(400), '2': wav(500), '3': wav(600), '4': wav(700)}
    data = voice_pck('dx_1', ['1', '2', '3', '3_sp', '5', '1_mode1', 'odd'])
    out, n, mute = cv.rewrite(data, 'dx_1', ['Play_dx_1_1,Play_dx_1_1_mode1'], lines)
    pk = wwise.Pck(out)
    ev, sounds = cv._bank_events(pk.banks[0]['payload'])
    media = {x: sounds[ev[wwise.fnv1(f'Play_dx_1_{x}')][0]] for x in ('1', '1_mode1', '2', '3', '3_sp')}
    secs = {t: b for t, b in wwise.bnk_sections(pk.banks[0]['payload'])}
    check((n, mute) == (5, 1) and media['1'] == media['1_mode1'] and media['3'] == media['3_sp'] and len(secs[b'DIDX']) == 36,
          '同一句只存一份，几个事件共用')
    check(ev[wwise.fnv1('Play_dx_1_5')] == [] and [x['id'] for x in pk.sounds] == [907], '没有的那句静音，不认识的事件连声音一起保留')
    check(cv.rewrite(data, 'dx_other', [], lines) == (None, 0, 0), '一个事件都对不上时不改')
    zp = os.path.join(tmp, 'v.zip')
    with open(zp, 'wb') as fp:
        fp.write(cv.pack_lines(lines))
    check(cv.read_lines(zp) == lines and cv.pack_lines(lines) == cv.pack_lines(dict(reversed(lines.items()))), '语音小包存取一致')
    raw = core_base.xor_file(data, 7)
    dst = {'h': 'V', 'l': len(raw), 'c': core_base.checksum(raw), 'e': 7}
    sw = SimpleNamespace(custom_cards_dir=tmp, allow_grow=True, _cache_get=lambda k: None, _cache_put=lambda k, v: None,
                         _read_orig=lambda row: data, _base_sig=lambda row: '')
    made, note = CardsMixin._custom_voice_pck(sw, {'file': 'v.zip', 'sha1': 'x'}, 'dx_1', [], dst)
    check(made and '静音' in note and core_base.checksum(core_base.xor_file(made, 7)) == dst['c'], '写好的语音包校验值和资源索引一致')
    check(CardsMixin._custom_voice_pck(sw, {'file': 'no.zip', 'sha1': 'x'}, 'dx_1', [], dst)[0] is None, '语音文件丢了会说明，不会写坏')
    hidden_voice_tests()
    style_voice_tests()
    style_name_tests()


def style_name_tests():
    """风格的文本编号、标签和卡牌编号不同，普通和闪卡共用卡名，衍生卡用自己的标签。"""
    from types import SimpleNamespace
    from svwb_skinswap import core
    tables = {
        'CardMaster': [[1, 1, 100, 0, 0, 0], [2, 1, 110, 0, 0, 1], [3, 3, 130, 0, 0, 0]],
        'BaseCardMaster': [], 'CardResourceMaster': [],
        'CardStyleResource': [[9, 1, 102, 42, 0], [9, 2, 112, 42, 0], [9, 3, 132, 43, 0], [8, 1, 103, 44, 0]],
        'CardText': [[42, 'CN_1_4'], [43, 'CN_3_2'], [44, 'CN_1']],
    }
    labels = {'CN_1': '原名', 'CN_1_4': '风格名', 'CN_3': '衍生', 'CN_3_2': '衍生风格', 'FT_1': '原文'}
    mm = SimpleNamespace(header=tables, table=tables.__getitem__, set_table=lambda k, v, **kw: tables.update({k: v}))
    sw = core.SkinSwapper.__new__(core.SkinSwapper)
    sw._rows, sw._master, sw._labels = lambda: {}, lambda rows: mm, lambda rows: (labels, None)
    sw.xstyles_supported, sw.xstyles_effective = lambda: False, lambda: {}
    sw._classic_labels = sw._classic_evo_labels = lambda *a: 0
    sw.names, sw.card_art, sw.card_faces = {}, [], []
    sw.card_style, sw.card_style_rename = {1: 9}, {}
    styles = sw.card_style_list()[0]['styles']
    check({s['sid']: s['cardName'] for s in styles} == {8: '', 9: '风格名'}, '风格显示真实卡名，和原版同名时不提供改名')

    def apply():
        tables['MasterTextLabel'] = list(labels.items())
        sw._master_texts(mm, [], [], [], None)
        return dict(tables['MasterTextLabel'])

    check(apply() == labels, '旧方案中游戏自带风格不改名')
    sw.card_style_rename = {'1': True}
    check(apply() == dict(labels, CN_1='风格名', CN_3='衍生风格'), '跟随风格改名，同组衍生卡各取自己的名字')
    sw.names = {'1': '手动名'}
    check(apply()['CN_1'] == '手动名', '手动卡名优先')
    sw.card_style = {1: 81101100}
    sw.xstyles_effective = lambda: {1: {'labels': {'CN_1': '联动名', 'FT_1': '联动说明'}}}
    check(apply()['CN_1'] == '手动名', '联动风格不会覆盖手动卡名')
    sw.names, sw.card_style_rename = {}, {}
    check(apply()['CN_1'] == '联动名', '旧方案中的联动包仍默认改名')
    sw.card_style_rename = {'1': False}
    check(apply() == dict(labels, FT_1='联动说明'), '联动关闭改名后仍可替换风味文字')


def style_voice_tests():
    """选了卡牌风格的卡，语音可以改用一代卡面 / 卡面互换那边的（2026-12-24）：看主数据里风格资源行的语音列。"""
    from svwb_skinswap import core

    def res(rid):
        return [rid] * 38 + [f'voice{rid}'] + [f'Play{rid}'] * 14
    # 卡 1（闪卡 2、激奏 3）有风格 9；卡 5（闪卡 6）是卡面互换的来源
    tables = {'CardMaster': [[1, 1, 100, 0, 0, 0, 1, 2], [2, 1, 110, 0, 0, 1, 1, 2], [3, 3, 130, 0, 0, 0, 3, 3],
                             [5, 5, 500, 0, 0, 0, 5, 6], [6, 5, 510, 0, 0, 1, 5, 6]],
              'CardResourceMaster': [res(x) for x in (100, 110, 130, 102, 112, 132, 500, 510)],
              'CardStyleResource': [[9, 1, 102, 0, 0, 0], [9, 2, 112, 0, 0, 0], [9, 3, 132, 0, 0, 0]]}

    class MM:
        def __init__(self):
            self.t = json.loads(json.dumps(tables))

        def table(self, n):
            return self.t[n]

        def original_table(self, n):
            return json.loads(json.dumps(tables[n]))

        def set_table(self, n, rows, high=False):
            self.t[n] = rows
    pic = {'file': 'a.png', 'sha1': 'x', 'src': '1000110100'}

    def run(**kw):
        sw = core.SkinSwapper.__new__(core.SkinSwapper)
        sw.__dict__.update(dict(card_art=[], card_style={1: 9}, card_faces=[], card_style_keepvoice=[], card_style_facevoice=[1],
                                card_style_voice=True, custom_cards={'1': {'cid': 1, 'normal': pic, 'voice': pic}}))
        sw.__dict__.update(kw)
        sw._xstyle_layout = sw._xstyle_bgm = lambda mm: 0
        mm = MM()
        sw._rewrite_card_styles(mm)
        crm = {r[0]: r for r in mm.table('CardResourceMaster')}
        return sw, [crm[x][38] for x in (102, 112, 132)], crm[102][1]
    face = [[1, 5, True, False, False]]
    sw, got, art = run()
    check(got == ['voice100', 'voice110', 'voice130'] and art == 102 and sw._custom_voice_hidden() == set(),
          '语音用一代的：读这张卡自己的语音包，插画还是风格的')
    check(run(card_faces=face)[1] == ['voice500', 'voice510', 'voice130'], '语音用卡面互换的：普通、闪卡各用来源卡对应的，激奏不动')
    sw, got, _art = run(card_style_facevoice=[])
    check(got == ['voice102', 'voice112', 'voice132'] and sw._custom_voice_hidden() == {1}, '没选时照旧用风格的语音')
    check(run(card_style_keepvoice=[1])[0].style_voice_sig() == [[], [[1, 'c1']]] and run(card_style_voice=False)[1][0] == 'voice100',
          '和「保留原版语音」不会同时算')
    off = [run(custom_cards={})[0], run(card_art=[1])[0], run(card_style={})[0], run(card_style={1: 81101100})[0],
           run(custom_cards={'1': {'cid': 1, 'normal': pic}})[0]]
    check(not any(s.facevoice_effective() for s in off), '没换语音、选了异画、没选风格、联动风格时不生效')


def hidden_voice_tests():
    """一代语音给卡牌风格、异画、卡面互换让位时要说明原因（2026-12-24：原来什么都不提示，以为换上了）。"""
    from svwb_skinswap import core
    from svwb_skinswap.core_base import MASTER_NAME
    from unittest import mock
    tables = {'CardMaster': [[7, 7, 70]], 'CardResourceMaster': [[70] + [''] * 60], 'MasterTextLabel': [['CN_7', '测试卡']]}
    pic = {'file': 'a.png', 'sha1': 'x', 'src': '1000110100'}
    for kw, by in (({'card_style': {'7': 1000700}}, '卡牌风格'), ({'card_art': [7]}, '动态异画'),
                   ({'card_faces': [[7, 8, True, False, False]]}, '卡面互换'), ({}, '')):
        sw = core.SkinSwapper.__new__(core.SkinSwapper)
        sw.card_art, sw.card_style, sw.card_faces, sw.card_style_facevoice = [], {}, [], []
        sw.custom_cards = {'7': {'cid': 7, 'normal': pic, 'voice': pic}}
        sw.__dict__.update(kw)
        report = []
        with mock.patch.object(sw, '_read_orig', lambda row: b'x'), \
                mock.patch('svwb_skinswap.core_custom_cards.MasterMemory', lambda data: mock.Mock(table=lambda n: tables[n])):
            sw._custom_card_voices({MASTER_NAME: {'h': 'M'}}, {}, {}, {}, report)
        want = f'测试卡：这张卡另外选了{by}' if by else '本来就没有语音'
        check(len(report) == 1 and want in report[0], f'一代语音让位给{by}时说明原因' if by else '没有让位时照常处理')


def png(color):
    from PIL import Image
    b = io.BytesIO()
    Image.new('RGB', (300, 400), color).save(b, 'PNG')
    return b.getvalue()


def guard_tests(c):
    print('[只收工具自己窗口发来的请求]')
    for what, h in (('没带专用请求头', {'X-SVWB': None}), ('从别的网站发来', {'Origin': 'https://evil.example'}),
                    ('来源是 null', {'Origin': 'null'}), ('Host 是别的域名', {'Host': 'evil.example'})):
        check(c.call('/api/names', {'names': {}}, h)[0] == 403, f'{what}：拒绝')
    check(c.call('/api/state', headers={'Host': 'evil.example'})[0] == 403, '读取接口也查 Host')
    check(c.call('/../server.py', raw=True)[0] in (400, 404) and c.call('/%2e%2e/server.py', raw=True)[0] in (400, 404)
          and c.call('/..%5cserver.py', raw=True)[0] in (400, 404), '不能用 .. 读到网页目录外面的文件')
    check(c.call('/api/nope', {})[0] == 404, '没有的接口返回 404')
    code, page = c.call('/', raw=True)
    check(code == 200 and b'<html' in page[:2000].lower(), '首页打得开')


def settings_tests(c):
    print('[改设置：不对的内容要拒绝]')
    for path, body in (('/api/names', {'names': []}), ('/api/names', {'names': {str(OTHER): '长' * 41}}),
                       ('/api/plan', {'plan': [{'target': '1001', 'source': '1002', 'parts': 'model'}]}),
                       ('/api/card_art', {'ids': 'x'}), ('/api/card_faces', {'pairs': {}}), ('/api/avatar', {'list': 'x'}),
                       ('/api/foil_scenes', {'scenes': 'battle'}), ('/api/card_style', {'styles': []}),
                       ('/api/card_style', {'styles': {'1': 9}, 'rename': {'1': 'false'}}),
                       ('/api/custom_cards', {'cid': 'x'}), ('/api/custom_cards', {'cid': CARD, 'data': ''}),
                       ('/api/custom_cards', {'cid': CARD, 'data': base64.b64encode(b'not an image').decode()}),
                       ('/api/stage_swap', {'target': 'x'}), ('/api/pet', {'id': 1000100}), ('/api/pet', {'id': 'x'}),
                       ('/api/profiles', {'action': 'save', 'name': ' '}),
                       ('/api/profiles', {'action': 'load', 'name': '没有'}), ('/api/profiles', {'action': 'import', 'file': {'a': 1}}),
                       ('/api/dir', {'path': os.path.join(TMP_ROOT, '没有这个目录')})):
        code, r = c.call(path, body)
        check(code == 400 and bool(r.get('error')), f'{path} {json.dumps(body, ensure_ascii=False)[:46]}：{str(r.get("error"))[:40]}')
    print('[改设置：存得住、读得回]')
    code, st = c.call('/api/card_style', {'styles': {'1': 9}, 'rename': {'1': True, '2': True}})
    check(code == 200 and st['cardStyleRename'] == {'1': True}, '只记住已选风格卡的改名开关')
    check(c.call('/api/card_style', {'styles': {'1': 9}})[1]['cardStyleRename'] == {'1': True}, '兼容未传改名开关的旧客户端')
    check(c.call('/api/card_style', {'styles': {}})[1]['cardStyleRename'] == {}, '恢复原版时清除改名偏好')
    code, st = c.call('/api/names', {'names': {str(OTHER): ' 新名字 ', 'x': '丢掉', '10001110': ''}})
    check(code == 200, '改名')
    code, st = c.call('/api/custom_cards', {'cid': CARD, 'fit': 'cover', 'data': 'data:image/png;base64,'
                                            + base64.b64encode(png((200, 40, 40))).decode()})
    check(code == 200 and str(CARD) in json.dumps(st.get('customCards')), '设自定义卡面')
    code, st = c.call('/api/stage_swap', {'action': 'set', 'target': 1, 'scene': 2})
    check(code == 200, '场景互换：' + str(st.get('error', '好了')))
    for path in ('/api/skins', '/api/homes', '/api/sleeve_list', '/api/stage_list', '/api/stage_swap_list', '/api/card_styles',
                 '/api/names', '/api/avatar', '/api/card_faces', '/api/cards', '/api/log', '/api/profiles', '/api/groups',
                 '/api/classic', '/api/mods', '/api/checkup'):
        code, r = c.call(path)
        check(code == 200 and isinstance(r, (dict, list)), f'{path} 读得出来' + ('' if code == 200 else f'：{r}'))


def cards1_tests(c, b, tmp):
    print('[一代卡面数据包]')
    import build_classic_cards
    from PIL import Image
    from svwb_skinswap import cards1
    check(c.call('/api/cards1_list')[1]['cards'] == [], '没导入时列表是空的')
    check(c.call('/api/custom_cards', {'action': 'set1', 'cid': CARD, 'src': '1000110100'})[0] == 400, '没导入时不能选')
    src, meta, pack = (os.path.join(tmp, n) for n in ('c1img', 'c1.json', 'c1.svcards'))
    os.makedirs(src)
    for k, col in (('1000110100', (200, 0, 0)), ('1000110101', (0, 200, 0)), ('1000120100', (0, 0, 200))):
        Image.new('RGB', cards1.ART, col).save(os.path.join(src, k + '.webp'), 'WEBP')
    with open(meta, 'w', encoding='utf-8') as fp:
        json.dump([{'id': i, 'name': n, 'jp': '', 'cls': 0, 'set': '基础卡', 'type': t, 'rar': 1, 'cost': 1, 'token': False}
                   for i, n, t in (('100011010', '随从', 1), ('100012010', '法术', 2), ('100013010', '缺图', 1))], fp)
    vo = os.path.join(tmp, 'c1vo')
    os.makedirs(vo)
    for k in ('100011010_1', '100011010_2_evo', '100013010_1'):
        with open(os.path.join(vo, k + '.mp3'), 'wb') as fp:
            fp.write(k.encode())
    build_classic_cards.main(src, meta, pack, vo)
    b._import_cards1_file(pack)
    b._import_cards1_file(pack)                      # 再导入一次：换成新的一份，旧的删掉
    b.LINK_MIN = 0
    b._import_cards1_file(pack)
    linked = b.cfg['cards1_pack']
    check(os.path.samefile(linked, pack) == (os.name == 'nt'), '同一个盘上的大数据包：连过去，不多占一份空间')
    b._cards1_pack()
    if os.name == 'nt':
        try:
            with open(pack, 'r+b'):
                wrote = True
        except PermissionError:
            wrote = False
        check(not wrote, '工具正在用的时候，连着的原文件不让覆盖')
    moved = pack + '.bak'
    os.rename(pack, moved)
    check(len(b._cards1_pack().items) == 2, '原文件挪走以后照样能用')
    os.rename(moved, pack)
    del b.LINK_MIN
    b._import_cards1_file(pack)
    check(os.path.isfile(pack) and not os.path.samefile(b.cfg['cards1_pack'], pack), '换成别的数据包：只删工具里的，原文件还在；小的照旧复制')
    st = c.call('/api/state')[1]
    check(st['cards1']['count'] == 2 and len(os.listdir(os.path.join(b.data_dir, 'cards1'))) == 1, '导入成功，缺图的不收，旧包清掉了')
    lst = c.call('/api/cards1_list')[1]['cards']
    check([x['evo'] for x in lst] == [True, False] and [x.get('voice') for x in lst] == [['1', '2_evo'], None] and st['cards1']['voiced'] == 1,
          '列表里标出了有没有进化图、有没有语音')
    code, img = c.call('/img/card1/1000110101', raw=True)
    check(code == 200 and Image.open(io.BytesIO(img)).size == (212, 256), '小图读得出来')
    check(c.call('/img/card1/1000120101', raw=True)[0] == 404, '没有的进化图返回 404')

    def pick(src_key, slot='normal', **kw):
        code, st = c.call('/api/custom_cards', {'action': 'set1', 'cid': CARD, 'src': src_key, 'slot': slot, **kw})
        return code, (st.get('customCards') or {}).get(str(CARD)) or {}

    check(pick('1000120101')[0] == 400 and pick('../../x')[0] == 400, '数据包里没有的卡号拒绝')
    code, it = pick('1000110100')
    check(code == 200 and (it['normalSrc'], it['evoSrc']) == ('1000110100', '1000110101'), '选随从：进化前后一起换')
    from svwb_skinswap import cardvoice, core_base
    vfile = os.path.join(b.data_dir, 'custom_cards', b._custom_cards()[str(CARD)]['voice']['file'])
    check(it['voiceSha1'] and cardvoice.read_lines(vfile) == {'1': b'100011010_1', '2_evo': b'100011010_2_evo'}, '语音默认一起换')
    sig = core_base.custom_cards_sig(b._custom_cards())
    off = c.call('/api/custom_cards', {'action': 'update', 'cid': CARD, 'voice': False})[1]['customCards'][str(CARD)]
    check(off['voiceSha1'] == '' and not os.path.exists(vfile) and core_base.custom_cards_sig(b._custom_cards()) != sig,
          '能单独关掉语音，没用的文件清掉，会提示重新替换')
    on = c.call('/api/custom_cards', {'action': 'update', 'cid': CARD, 'voice': True})[1]['customCards'][str(CARD)]
    check(on['voiceSha1'] == it['voiceSha1'] and pick('1000110100', voice=False)[1]['voiceSha1'] == '', '能再打开；选卡时也能不要语音')
    os.remove(os.path.join(b.data_dir, 'custom_cards', pick('1000110100') and b._custom_cards()[str(CARD)]['voice']['file']))
    check(b._drop_missing_images() == 1 and b._custom_cards()[str(CARD)]['normal'], '只丢了语音文件时卡面还在')
    left = [len(c.call('/api/custom_cards', {'action': 'clear', 'kind': k})[1]['customCards']) for k in ('own', 'c1')]
    check(left == [1, 0], '自定义卡面和一代卡面分开清空')
    it = pick('1000110100')[1]
    with Image.open(b.custom_card_file(it['normalUrl'].rsplit('/', 1)[1])) as im:
        check(im.size == cards1.TEX, '存成和游戏卡图一样的方图')
    code, it = pick('1000120100', 'evo')
    check((it['normalSrc'], it['evoSrc']) == ('1000110100', '1000120100'), '只换进化图，主图不动')
    code, it = pick('1000120100')
    check((it['normalSrc'], it['evoSrc'], it['evoSame'], it['voiceSha1']) == ('1000120100', '', True, ''), '选没有进化图、没有语音的卡：进化后也用主图，不换语音')
    code, st = c.call('/api/custom_cards', {'cid': CARD, 'data': base64.b64encode(png((9, 9, 9))).decode()})
    check(st['customCards'][str(CARD)]['normalSrc'] == '', '改成自己上传的图后不再算一代卡面')
    for fit in ('stretch', 'contain', 'cover'):
        code, st = c.call('/api/custom_cards', {'action': 'update', 'cid': CARD, 'fit': fit})
        check(code == 200 and st['customCards'][str(CARD)]['fit'] == fit, f'适配方式能选 {fit}')
    mine, theirs = ({str(CARD): {'cid': CARD, 'normal': {'file': 'a', 'sha1': 'b', **x}}} for x in ({}, {'src': '1000110100'}))
    check(core_base.custom_cards_stale({'custom_cards': mine}) and not core_base.custom_cards_stale({'custom_cards': theirs})
          and not core_base.custom_cards_stale({'custom_cards': mine, 'custom_algo': core_base.CUSTOM_VER})
          and not core_base.custom_cards_stale(None), '旧版做的自定义卡面会提示重新替换，一代卡面和新做的不提示')
    check_custom_styles(tmp)
    check_crest_faces()
    cardvoice_tests(tmp)
    sleeve_blink_tests()
    h = cards1.header_image(Image.new('RGB', cards1.TEX, (200, 0, 0)))
    check(h.size == (512, 128) and h.getpixel((100, 64))[3] == 0 and h.getpixel((500, 64)) == (200, 0, 0, 255), '牌组横条左边透明、右边是画')
    clear = Image.new('RGBA', (600, 900), (255, 0, 255, 0))
    check(cards1.header_image(clear).getpixel((500, 64)) == (0, 0, 0, 255), '上传的图带透明时横条垫黑底')
    c.call('/api/custom_cards', {'action': 'clear'})
    bad = os.path.join(tmp, 'bad.svcards')
    with open(bad, 'wb') as fp:
        fp.write(b'not a zip')
    try:
        b._import_cards1_file(bad)
        check(False, '坏的数据包要拒绝')
    except Exception as ex:
        check('不是一代卡面数据包' in str(ex) and c.call('/api/state')[1]['cards1']['count'] == 2, '坏的数据包拒绝，原来的还能用')
    check(len(os.listdir(os.path.join(b.data_dir, 'cards1'))) == 1, '坏包没有留在数据目录里')
    b._c1pack.close()                    # 不关的话 Windows 删不掉临时目录


def mod_zip(path, base, assets, kind='leader', labels=None):
    from svwb_skinswap import modformat
    modformat.write_zip(path, {'name': '测试 Mod', 'author': '作者', 'kind': kind, 'baseId': base, 'labels': labels or {},
                               'sleeve': {'id': base} if kind == 'sleeve' else {}}, assets)
    with open(path, 'rb') as fp:
        return fp.read()


def mod_tests(c, b, tmp, game, files):
    print('[第三方 Mod：导入、替换、删除]')
    from svwb_skinswap import texfit, crypto
    from PIL import Image
    before = tree(game)
    up = {'Content-Type': 'application/octet-stream', 'X-File-Name': 'mod.zip'}

    def painted(name, color):
        h, disk, e = files[name]
        return texfit.repaint_bundle_image(crypto.xor_file(disk, e), Image.new('RGBA', (300, 400), color + (255,)))
    thumb = f'UI/LeaderSkinThumbnail/utx_thumb_{mini.SKIN_B}'
    p = os.path.join(tmp, 'mod.zip')
    raw = mod_zip(p, mini.SKIN_B, [(thumb, painted(thumb, (30, 60, 220)))], labels={f'LSPT_N{mini.SKIN_B}': 'Mod 里的名字'})
    code, r = c.call('/api/mods/upload', raw, up)
    check(code == 200 and r.get('assetCount') == 1 and str(r.get('origId')) == mini.SKIN_B, f'主战者 Mod 导入，认出来自哪个皮肤（{str(r)[:80] if code != 200 else r["origId"]}）')
    mid = r['imported']
    c.call('/api/mods/act', {'action': 'rename', 'modId': mid, 'name': '改了名'})
    check(any(m.get('name') == '改了名' for m in c.call('/api/mods')[1].get('mods', [])), '改名')
    code, st = c.call('/api/mods/plan', {'items': [{'target': mini.SKIN_A, 'modId': mid}, {'target': '1003', 'modId': 'no-such'}]})
    check(code == 200 and [x['target'] for x in b.cfg['mods']] == [mini.SKIN_A], '用到一个主战者上；不存在的 Mod 不收')
    c.call('/api/apply', {})
    c.wait()
    got = mini.picture(mini.read(b.sw, files, f'UI/LeaderSkinThumbnail/utx_thumb_{mini.SKIN_A}')).getpixel((20, 60))
    check(mini.near(got, (30, 60, 220), 20), f'头像换成了 Mod 里的图（{got}）')
    from svwb_skinswap import core
    lab = {r[0]: r[1] for r in mini.MasterMemory(mini.read(b.sw, files, core.MASTER_NAME)).table('MasterTextLabel')}
    check(lab[f'LSPT_N{mini.SKIN_A}'] == 'Mod 里的名字', '名字用 Mod 里带的')

    sl = f'Sleeve/Materials/sleeve_{mini.SLEEVE_B}_M'
    raw = mod_zip(p, mini.SLEEVE_B, [(sl, painted(sl, (200, 40, 40)))], 'sleeve')
    code, r = c.call('/api/mods/upload', raw, up)
    check(code == 200 and r.get('kind') == 'sleeve', '卡背 Mod 导入，认得出是卡背')
    for what, body in (('不是压缩包', b'junk' * 100), ('里面没有认得的资源', mod_zip(p, '1', [('x/y.txt', b'hello')]))):
        code, e = c.call('/api/mods/upload', body, up)
        check(code == 400 and e.get('error'), f'{what}：不收（{str(e.get("error"))[:40]}）')
    import zipfile
    with zipfile.ZipFile(p, 'w') as z:
        z.writestr('../../evil.txt', b'x')
        z.writestr('assets/' + thumb, painted(thumb, (30, 60, 220)))
    with open(p, 'rb') as fp:
        c.call('/api/mods/upload', fp.read(), up)
    check(not any('evil.txt' in fs for _d, _s, fs in os.walk(tmp)), '压缩包里的 .. 路径写不到外面')
    check(c.call('/api/mods/import', {'path': 'C:\\Windows', 'data': base64.b64encode(b'junk').decode()})[0] == 400, '不收网页传来的本机路径')

    for m in c.call('/api/mods')[1].get('mods', []):
        held = open(os.path.join(b._mods_dir(), m['id'], 'manifest.json'), 'rb')      # 正被读着：等它放开再删（2026-12-24）
        threading.Timer(0.6, held.close).start()
        code, r = c.call('/api/mods/act', {'action': 'delete', 'modId': m['id']})
        check(code == 200, f'删除 Mod，文件正被读着也删得掉（{str(r)[:80] if code != 200 else "好了"}）')
    check(not b.cfg['mods'] and not c.call('/api/mods')[1].get('mods'), '删除 Mod 后方案里也没有了')
    c.call('/api/apply', {})
    c.wait()
    check(tree(game) == before, '再替换一次，回到用 Mod 之前的样子')


def card_mod_tests(c, b, files):
    import zipfile
    import zlib
    from unittest.mock import patch

    def vint(n):
        return bytes([128 | (n & 127)]) + vint(n >> 7) if n >= 128 else bytes([n])

    def block(header):
        data = vint(len(header)) + header
        return zlib.crc32(data).to_bytes(4, 'little') + data

    def upload(payload):
        return c.call('/api/custom_cards/upload', payload, {'Content-Type': 'application/octet-stream'})

    h, disk, _ = next(v for k, v in files.items() if k.endswith('Textures/108041100'))
    name = (h[:2] + '/' + h).encode()
    size = vint(len(disk))
    header = (b'\x02\x02' + size + b'\x04' + size + b' ' + zlib.crc32(disk).to_bytes(4, 'little')
              + vint(3072) + b'\x00' + vint(len(name)) + name)
    prefix = b'Rar!\x1a\x07\x01\x00' + block(b'\x01\x00\x00') + block(header)
    end = block(b'\x05\x00\x00')
    check(upload(prefix + disk[:-1] + bytes([disk[-1] ^ 1]) + end)[0] == 400 and not b._custom_cards(),
          '卡图包校验失败不会保存')
    folder = b._custom_cards_dir()
    before = tree(folder)
    with patch.object(b, '_save_cfg', side_effect=OSError('模拟配置写入失败')):
        check(upload(prefix + disk + end)[0] == 400 and not b._custom_cards() and tree(folder) == before,
              '卡图导入中途保存失败，撤销本次图片和配置')
    code, data = upload(prefix + disk + end)
    check(code == 200 and data['added'] == 1 and not b._custom_cards()[str(CARD)]['evoSame'],
          f'RAR5 卡图匹配主图，不覆盖进化图（{data.get("error")}）')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('dat/' + name.decode(), disk)
        z.writestr('Z' * 26, disk)
    code, data = upload(buf.getvalue())
    check(code == 200 and data['added'] == 0 and '未匹配 1' in data['message'], 'ZIP 卡图保留已有配置并报告未知编号')
    c.call('/api/custom_cards', {'action': 'clear'})


def main_test(tmp):
    from svwb_skinswap import server, updates
    game, data = os.path.join(tmp, 'game'), os.path.join(tmp, 'data')
    os.makedirs(data)
    files = make_game(game)
    origin = tree(game)
    updates._request = mini.no_network
    server.game_running = lambda: None
    # 演示模式建后台（不联网、不扫硬盘），停掉看游戏进程的线程，再当成普通模式用（和 test_checkup 一样）
    b = server.Backend(data, demo=True)
    b.quit_event.set()
    time.sleep(0.2)
    b.demo, b.quit_event = False, threading.Event()
    b._found_dirs = lambda *a, **k: {}
    server.Handler.backend, server.Handler.web_dir = b, os.path.join(mini.ROOT, 'svwb_skinswap', 'web')
    httpd = server.Server(('127.0.0.1', 0), server.Handler)
    b.httpd, b.port = httpd, httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    c = Client(b.port)
    try:
        guard_tests(c)
        check(c.call('/api/apply', {})[0] == 400, '没选游戏目录时不能替换')
        code, st = c.call('/api/dir', {'path': game})
        check(code == 200, '选迷你游戏目录')
        c.wait()
        card_mod_tests(c, b, files)
        settings_tests(c)
        check(tree(game) == origin, '改设置不会动游戏文件')

        print('[一键替换]')
        code, st = c.call('/api/apply', {})
        check(code == 200, '开始替换')
        c.wait()
        check(not (b.result or {}).get('error'), f'做完没有报错（{(b.result or {}).get("error")}）')
        check(files_color(b.sw, files) == 'red', '卡面换成了自己的图')
        applied = tree(game)
        check(applied != origin, '游戏文件改了')

        print('[配置：存、改、载入]')
        check(c.call('/api/profiles', {'action': 'save', 'name': '甲'})[0] == 200, '存成配置')
        exported = c.call('/api/profiles', {'action': 'export', 'name': '甲'})[1]['file']
        c.call('/api/names', {'names': {}})
        c.call('/api/custom_cards', {'action': 'clear'})
        c.call('/api/stage_swap', {'action': 'clear'})
        check(not b.cfg.get('names') and not b._custom_cards(), '清空了设置')
        check(c.call('/api/profiles', {'action': 'import', 'file': exported})[0] == 200, '导出的配置能再导入')
        code, r = c.call('/api/profiles', {'action': 'load', 'name': '甲'})
        c.wait()
        check(code == 200 and b.cfg['names'] == {str(OTHER): '新名字'} and str(CARD) in b._custom_cards(), '载入后设置回来了，图片也还在')
        c.call('/api/apply', {})
        c.wait()
        check(tree(game) == applied, '再替换一次，结果和之前一样')

        mod_tests(c, b, tmp, game, files)

        print('[重开工具]')
        with open(os.path.join(data, 'config.json'), encoding='utf-8') as fp:
            cfg = json.load(fp)
        check(cfg['names'] == {str(OTHER): '新名字'} and cfg['game_dir'] == game, '设置写进了配置文件')

        print('[全部还原]')
        check(c.call('/api/revert', {'clearPlan': True})[0] == 200, '开始还原')
        c.wait()
        check(tree(game) == origin, '还原后游戏目录和一开始逐字节一样')
        check(not b.cfg['names'] and not b._custom_cards(), '方案清空了')

        cards1_tests(c, b, tmp)

        print('[清理缓存]')
        keep = os.path.join(b.data_dir, 'backup', 'keep.bin')
        junk = os.path.join(b.data_dir, 'fitcache', 'x.bin')
        for p in (keep, junk):
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, 'wb') as fp:
                fp.write(bytes(5_000_000))
        check(c.call('/api/cache')[1]['bytes'] >= 5_000_000, '算得出缓存占了多少')
        check(c.call('/api/cache/clear', {})[0] == 200 and c.wait()['result']['ok'], '清理完成')
        check(c.call('/api/cache')[1]['bytes'] == 0 and os.path.isfile(keep), '缓存清空了，备份没动')

        print('[战场背景铺满]')
        from PIL import Image
        from svwb_skinswap import memuse, stage
        sky = {'1': {'sid': 1, 'file': 'a.png', 'sha1': 'x'}}
        mid = {'1': {'sid': 1, 'file': 'a.png', 'sha1': 'x', 'mode': 'panel'}}
        art = Image.new('RGBA', (40, 40), (255, 255, 255, 0))
        art.paste((200, 0, 0, 255), (10, 10, 30, 30))
        cut = stage.panel_source(art, {'mode': 'panel', 'white': 50, 'feather': 0})
        check(cut.getpixel((2, 2))[3] == 0 and cut.getpixel((20, 20)) == (227, 127, 127, 255), '透明图放中间一块：透明的地方还是透明，白化只改颜色')
        check(memuse.to_mode(art, 'RGB').getpixel((2, 2)) == (0, 0, 0), '透明图铺满：垫黑底')
        check(not stage.is_panel(stage.norm_stages(sky)['1']) and stage.is_panel(stage.norm_stages(mid)['1']), '分得清铺满和中间一块')
        m, fov, near = stage.camera_fixed(([0, 0, 0], [10, 0, 0]))
        check(abs(m[1, 3] + 200 / 512) < 1e-6 and abs(m[2, 2] * 512 - 1) < 1e-6 and (fov, near) == (60.0, 0.3), '没有相机预设时的固定镜头算得对')
        import numpy as np
        from PIL import Image
        axes = [np.array(a, float) for a in stage.BOX_FACES]
        check(all(np.allclose(a @ a.T, np.eye(3)) and np.linalg.det(a) > 0 for a in axes)
              and np.allclose(sum(a[2] for a in axes), 0), '围住镜头的六面朝向都对，没有装反的')
        faces = stage.project_faces(Image.new('RGB', (64, 36), (200, 80, 40)), 60.0, 64, 10)
        check(sorted(faces) == list(range(6)) and {len(v) for v in faces.values()} == {64 * 64 // 2}, '六个面都生成了贴图')
        old = b.sw.state
        for name, st in (('铺满', sky), ('中间一块', mid)):
            b.sw.state = dict(old, stages=st)
            why = [w for w in b.sw._update_reasons_iter([]) if '泛白' in w]
            b.sw.state = dict(old, stages=st, stage_algo=stage.VER)
            check(len(why) == 1 and not [w for w in b.sw._update_reasons_iter([]) if '泛白' in w], f'旧版做的战场背景（{name}）会提示重新替换，做过就不再提示')
        b.sw.state = old

        print('[导出诊断]')
        code, z = c.call('/api/checkup/export', raw=True)
        check(code == 200 and z[:2] == b'PK', '体检压缩包导得出来')
    finally:
        b.quit_event.set()
        httpd.shutdown()
        httpd.server_close()


if __name__ == '__main__':
    os.makedirs(TMP_ROOT, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix='svwb_backend_', dir=TMP_ROOT)
    os.environ['SVWB_KNOWN_DIRS'] = os.path.join(tmp, 'known_dirs.json')
    for k in ('LOCALAPPDATA', 'APPDATA', 'USERPROFILE', 'HOME'):
        os.environ[k] = tmp
    mini.remote.download = mini.no_network
    try:
        main_test(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print()
    print('全部通过' if not FAILS else f'{len(FAILS)} 项没通过')
    sys.stdout.flush()
    os._exit(1 if FAILS else 0)          # 后台线程可能还在收尾，不等它们
