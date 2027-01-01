"""各种文件格式读写的自测：加密、校验值、骨骼、语音包、音频解码、主数据、贴图、Mod 包。只用仓库自带的样本，不需要游戏。

用法：python tools/test_formats.py        （全部通过退出码 0）
"""
import hashlib
import io
import json
import os
import random
import struct
import sys
import types
import warnings
import zipfile

warnings.filterwarnings('ignore', module='UnityPy')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_minigame as mini  # noqa: E402
from test_minigame import FAILS, ROOT, check  # noqa: E402

from svwb_skinswap import (core, crypto, darkframe, hca, intl, modformat, skelbin, spine, texfit, wwise, wwvorbis,  # noqa: E402
                           xstyle, xxforge)
from svwb_skinswap.classic import convert, opp_evolve, paint  # noqa: E402
from svwb_skinswap.master import MasterMemory  # noqa: E402

DATA = os.path.join(ROOT, 'svwb_skinswap', 'data')
RND = random.Random(1)


def raises(fn, kind=Exception):
    try:
        fn()
    except kind:
        return True
    return False


def crypto_tests():
    print('[文件加密和校验值]')
    d = RND.randbytes(100_003)
    ok = all(crypto.xor_file(crypto.xor_file(d[:n], e), e) == d[:n] for n in (0, 1, 256, 257, 344, 345, 100_003) for e in (0, 1, -5, 2 ** 62))
    check(ok, '加密两次等于没加密（各种长度和密钥）')
    enc = crypto.xor_file(d, 12345)
    check(enc[:256] == d[:256] and enc[256:600] != d[256:600], '前 256 字节不加密，后面加密')
    np, crypto._np = crypto._np, None
    try:
        same = all(crypto.xor_file(d[:n], e) == want for n, e, want in ((100_003, 12345, enc), (300, 7, None)) if want)
    finally:
        crypto._np = np
    check(same, '没有 numpy 时算出来的一样')
    try:
        import xxhash
        ok = all(xxforge.xxh64(d[:n], s) == xxhash.xxh64_intdigest(d[:n], s) for n in (0, 1, 3, 4, 7, 8, 31, 32, 33, 63, 1000) for s in (0, 9))
        check(ok, '自己写的 xxh64 和 xxhash 库一致')
    except ImportError:
        print('  跳过  没有 xxhash')
    for n in (4096 + 8, 4096 + 17, 4096 + 31):
        body = d[:2000] + bytes(n - 2000)
        for target in (0, 0x1234567890ABCDEF, 2 ** 64 - 1):
            out = xxforge.forge(body, target, 2000)
            if not (len(out) == n and out[:2000] == body[:2000] and xxforge.xxh64(out) == target):
                check(False, f'凑校验值（长度 {n}，目标 {target:x}）')
                break
        else:
            check(True, f'凑出指定的校验值，正文和长度不变（长度除以 32 余 {n % 32}）')
    check(raises(lambda: xxforge.forge(d[:4104], 1, 4104), xxforge.ForgeError), '没有补零区可改时报错，不会改坏正文')


def encrypt_meta(plain, key):
    """照国际服的加密方案（intl._decrypt_copy_py 说明的那种）把普通 SQLite 加密，给解密测试用。"""
    import hashlib
    ps = 4096
    salt = RND.randbytes(16)
    mask = intl._KEY_MASK
    mk = hashlib.pbkdf2_hmac('sha256', bytes(k ^ mask[i % len(mask)] for i, k in enumerate(key)), salt, intl._CIPHER_ITER, 32)
    out = b''
    for no in range(1, len(plain) // ps + 1):
        pg = plain[(no - 1) * ps:no * ps]
        nonce = RND.randbytes(16)
        ctr = struct.unpack_from('<I', nonce, 12)[0] ^ no
        otk = intl._chacha20_block_py(mk, ctr, nonce[:12])
        ks = b''.join(intl._chacha20_block_py(otk[32:], ctr + 1 + i, nonce[:12]) for i in range(ps // 64))
        head = salt + pg[16:24] if no == 1 else b''
        body = head + bytes(a ^ b for a, b in zip(pg[len(head):ps - 32], ks)) + nonce
        out += body + intl._poly1305(otk[:32], body)
    return out


def intl_tests():
    print('[国际服资源索引解密]')
    import sqlite3
    import shutil
    import tempfile
    # RFC 8439 里给的示例（2.3.2 和 2.5.2）
    b = intl._chacha20_block_py(bytes(range(32)), 1, bytes.fromhex('000000090000004a00000000'))
    check(b[:16].hex() == '10f1e7e4d13b5915500fdd1fa32071c4', 'ChaCha20 和标准里的示例一致')
    k = bytes.fromhex('85d6be7857556d337f4452fe42d506a80103808afb0db2fd4abff6af4149f51b')
    check(intl._poly1305(k, b'Cryptographic Forum Research Group').hex() == 'a8061dc1305136c6c22b8baf0c0127a9', 'Poly1305 和标准里的示例一致')
    tmp = tempfile.mkdtemp(prefix='svwb_intl_', dir=mini.TMP_ROOT)
    try:
        p, enc, dst = (os.path.join(tmp, x) for x in ('plain.db', 'meta', 'out.db'))
        con = sqlite3.connect(p)
        con.execute('pragma user_version=1')
        con.close()
        with open(p, 'r+b') as fp:              # 每页末尾留 32 字节（放随机数和校验），Python 的 sqlite3 没有接口，直接改文件头
            fp.seek(20)
            fp.write(bytes([32]))
            fp.seek(105)
            fp.write((4096 - 32).to_bytes(2, 'big'))
        con = sqlite3.connect(p)
        con.execute('create table a (n text)')
        con.executemany('insert into a values (?)', [(f'资源{i}' * 20,) for i in range(200)])
        con.commit()
        con.close()
        key = intl.BUILTIN_KEY
        with open(p, 'rb') as fp:
            plain = fp.read()
        with open(enc, 'wb') as fp:
            fp.write(encrypt_meta(plain, key))
        check(intl.is_encrypted(enc) and not intl.is_encrypted(p), '认得出是不是加密的')
        intl._decrypt_copy_py(enc, dst, key)
        con = sqlite3.connect(dst)
        n = con.execute('select count(*), sum(length(n)) from a').fetchone()
        con.close()
        check(n == (200, sum(len(f'资源{i}') * 20 for i in range(200))), f'解开后内容完整（{len(plain) // 4096} 页）')
        check(raises(lambda: intl._decrypt_copy_py(enc, dst, b'x' * 44), intl.IntlError), '口令不对：马上报错')
        with open(enc, 'r+b') as fp:
            fp.truncate(5000)
        check(raises(lambda: intl._decrypt_copy_py(enc, dst, key), intl.IntlError), '文件不完整：报错')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def animation_tests():
    from unittest.mock import patch
    from svwb_skinswap.classic import fx

    print('[骨骼：关键帧写入和共用特效]')
    keys = [{'x': '1.5', 'y': None, 'curve': [0, 1, 2, 3, 4, 5, 6, 7]},
            {'time': 2, 'x': 0, 'curve': 'stepped'}, {'time': 3, 'y': -2}, {'time': 4}]
    writer = skelbin._W()
    skelbin._write_value_timeline(writer, keys, ('x', 'y'), 1)
    expected = struct.pack('>6fB8f3fB3fB', 0, 1.5, 1, 2, 0, 1, 2, *range(8), 3, 1, -2, 1, 4, 1, 1, 0)
    check(writer.b == expected, '两通道数值、默认值和三种曲线逐字节一致')
    writer = skelbin._W()
    skelbin._write_value_timeline(writer, [{'curve': ['1', 2, 3, 4]}, {'time': None, 'value': -0.0}], ('value',), 0)
    check(writer.b == struct.pack('>4fB4f', 0, 0, 0, -0.0, 2, 1, 2, 3, 4), '单通道保留负零，兼容字符串曲线')
    check(raises(lambda: skelbin._curve(writer, {'curve': [1, 2]}, 1), skelbin.SkelBinError), '曲线过短依旧报错')
    check(fx._anim_duration({'bones': {'b': [{'time': 5}, {'time': 1}]}, 'events': [{'time': '8'}]}) == 5,
          '时间未排序时也会取最大数值时间')

    tr = {'att': [0, 0], 'col': [], 'm': [], 'dv': {'0': [[1, 2], [2, 3]]}}
    effect = {'tracks': {'1': tr}, 'fps': 2, 'n': 2, 'dur': 1}
    base = {'bones': {'fx_1': {'other': []}}, 'attachments': {'default': {'other': {}}}}
    anims = {'a': base, 'b': base}
    with patch.object(fx, '_bake_tracks', wraps=fx._bake_tracks) as bake:
        fx._graft_animations(anims, dict.fromkeys(anims, effect), [{'v': None}], 'fx', {0: [1, 2]})
    a, b = anims.values()
    check(bake.call_count == 1 and a == b and 'other' in a['bones']['fx_1'] and 'other' in a['attachments']['default'],
          '共用特效只生成一次，保留原有轨道')
    a['attachments']['default']['fx_1']['a0']['deform'][1]['vertices'][0] = 9
    a['bones']['fx_1']['rotate'][0]['value'] = 9
    check(b['attachments']['default']['fx_1']['a0']['deform'][1]['vertices'][0] == 1
          and b['bones']['fx_1']['rotate'][0]['value'] == 0 and 'slots' not in base, '单独调整一个动作不会改动其它动作')

    raw = {'skeleton': {'spine': '4.2.38'}, 'bones': [{'name': 'root'}],
           'animations': {n: {'events': [{'name': n}]} for n in ('idle', 'hit', 'unused', 'z_idle')}}
    with patch.object(convert, 'convert_skeleton', wraps=convert.convert_skeleton) as run:
        portrait = convert.build_skeleton(raw, None, 'vs', iter(('00_idle', 'hit1', 'hit2', 'none')),
                                          anim_map={'hit1': 'hit', 'hit2': 'hit', '00_idle': 'missing'})
        selected = run.call_args.args[0]['animations']
        out = portrait['animations']
        check(set(selected) == {'hit', 'idle'} and len(raw['animations']) == 4 and out['hit1'] is out['hit2']
              and out['00_idle']['events'][0]['name'] == 'idle' and out['none'] == {},
              '先按全表匹配自定义和回退动作，入场立绘只转换需要的动画，原件不变')
        convert.build_skeleton(raw, None, 'vs', ['custom_loop'], anim_map={'custom_loop': 'hit'})
        check('idle' in run.call_args.args[0]['animations'], '自定义循环动作仍可叠加待机')
        convert.build_skeleton(raw, None, 'class', ['00_idle'])
        check(set(run.call_args.args[0]['animations']) == set(raw['animations']), '进化后形态保留整套动作')


def spine_tests():
    print('[骨骼：一代的格式转成二代的，JSON 转二进制]')
    with zipfile.ZipFile(os.path.join(DATA, 'classic_bg.zip')) as z:
        names = sorted(n for n in z.namelist() if n.endswith('skel.json'))
        for n in names:
            old = json.loads(z.read(n))
            d = convert.convert_skeleton(json.loads(z.read(n)))
            sk = spine.Skel(skelbin.json_to_skel(d))
            skins = d.get('skins') or []
            skins = list(skins) if isinstance(skins, dict) else [s['name'] for s in skins]
            ok = ([b[0] for b in sk.bones] == [b['name'] for b in d['bones']]
                  and list(sk.slots) == [s['name'] for s in d['slots']]
                  and sorted(sk.animation_names()) == sorted(d.get('animations') or {})
                  and set(skins) - {'default'} <= set(sk.skin_names())
                  and [b['name'] for b in old['bones']] == [b['name'] for b in d['bones']] and sorted(old['animations']) == sorted(d['animations']))
            check(ok, f'{n}（{old["skeleton"]["spine"]} 转 4.2）：{len(sk.bones)} 根骨骼、{len(sk.slots)} 个插槽、{len(sk.animation_names())} 个动画都在')
        want = ['00_idle', '01_damage_1', '01_damage_2', '10_extra_a', '10_extra_b', '11_result_win', '11_result_win_loop',
                '12_result_lose', '12_result_lose_loop']
        for n in names[:3]:
            raw = z.read(n)
            for kind in ('class', 'vs'):
                a = convert.build_skeleton(json.loads(raw), [-100, 500, 100, 700], kind, want)
                opp_evolve.settle_opponent_evolve(a)
                b = convert.build_skeleton(json.loads(raw), [-100, 500, 100, 700], kind, want, adjust={'x': 10, 'y': -20, 's': 1.1})
                opp_evolve.settle_opponent_evolve(b)
                clean = {k: v for k, v in a.items() if not k.startswith('_')}
                sk = spine.Skel(skelbin.json_to_skel(clean))
                r1, r2 = a['bones'][0], b['bones'][0]
                check(sorted(sk.animation_names()) == sorted(want) and (r1.get('x'), r1.get('y')) != (r2.get('x'), r2.get('y')),
                      f'{n} 摆到二代的位置（{kind}）：{len(want)} 个动作齐全，位置调整有作用')
    # 各种动画曲线和附件都写一遍，再完整读回来
    d = {'skeleton': {'spine': '4.2.38', 'width': 1, 'height': 1}, 'bones': [{'name': 'root'}, {'name': 'b', 'parent': 'root', 'x': 3}],
         'slots': [{'name': 's', 'bone': 'b', 'attachment': 'r', 'color': 'ff000080', 'blend': 'additive'}],
         'ik': [{'name': 'ik', 'order': 0, 'bones': ['b'], 'target': 'root'}],
         'events': {'hit': {'int': 1, 'string': 'x'}},
         'skins': [{'name': 'default', 'attachments': {'s': {
             'r': {'width': 2, 'height': 2}, 'm': {'type': 'mesh', 'uvs': [0, 0, 1, 0, 1, 1], 'triangles': [0, 1, 2], 'vertices': [0, 0, 1, 0, 1, 1], 'hull': 3},
             'c': {'type': 'clipping', 'end': 's', 'vertexCount': 3, 'vertices': [0, 0, 1, 0, 1, 1]}}}}],
         'animations': {'a': {'slots': {'s': {'rgba': [{'color': 'ffffffff'}, {'time': 1, 'color': '00000000', 'curve': 'stepped'}],
                                              'attachment': [{'name': 'm'}, {'time': 1, 'name': None}]}},
                              'bones': {'b': {'rotate': [{'value': 1, 'curve': [0, 1, 1, 2]}, {'time': 1, 'value': 90}],
                                              'translate': [{'x': 1}, {'time': 1, 'y': 2}], 'scale': [{'time': 1, 'x': 2}]}},
                              'ik': {'ik': [{'mix': 0.5}, {'time': 1}]}, 'events': [{'time': 0.5, 'name': 'hit'}]}}}
    sk = spine.Skel(skelbin.json_to_skel(d))
    check(sk.animation_names() == ['a'] and [b[0] for b in sk.bones] == ['root', 'b'], '裁剪、网格、约束、事件都能写出并读回')
    # 每种约束、附件、时间轴都有的骨骼：写出的字节和拆分前的代码完全一样（改写出代码时防止悄悄变样）
    with open(os.path.join(ROOT, 'tools', 'testdata', 'skel_full.json'), encoding='utf-8') as fp:
        out = skelbin.json_to_skel(json.load(fp))
    check(hashlib.sha1(out).hexdigest() == '5fd78d6d493295cb05bad9b431032118170bebdd', f'全功能骨骼写出来一个字节都没变（{len(out)} 字节）')
    bad = json.loads(json.dumps(d))
    bad['slots'][0]['bone'] = '没有这根骨骼'
    check(raises(lambda: skelbin.json_to_skel(bad)), '引用了不存在的骨骼：报错，不写出坏文件')
    check(raises(lambda: spine.Skel(b'\0' * 8 + b'\x043.8')), '版本不对的骨骼：报错')


class FakeMono:
    """假的骨骼资源对象：只有 rewrite_spine_bundle 用到的几个接口。"""
    type = types.SimpleNamespace(name='MonoBehaviour')

    def __init__(self, **blend):
        self.tt = {'skeletonJSON': {'m_PathID': 1}, 'blendModeMaterials': {
            'requiresBlendModeMaterials': 1, 'applyAdditiveMaterial': 0, 'additiveMaterials': [], 'multiplyMaterials': [],
            'screenMaterials': [], **blend}}

    def read_typetree(self):
        return json.loads(json.dumps(self.tt))

    def save_typetree(self, tt):
        self.tt = tt


def blend_tests():
    print('[骨骼：目标没备好的混合材质]')
    import check_apply
    from svwb_skinswap import unitypy
    mat = [{'pageName': 'p.png', 'material': {'m_PathID': 5}}]
    modes = ('normal', 'additive', 'multiply', 'screen')
    atlas = 'p.png\nsize:8,8\nfilter:Linear,Linear\na\nbounds:0,0,2,2\n'

    def skel():
        return {'skeleton': {'spine': '4.2.38'}, 'bones': [{'name': 'root'}],
                'slots': [{'name': m, 'bone': 'root', 'attachment': 'a', 'blend': m} for m in modes],
                'skins': [{'name': 'default', 'attachments': {m: {'a': {'width': 2, 'height': 2}} for m in modes}}]}

    def run(**blend):
        """(没修之前缺的材质, 修完还缺的, 各插槽修完后的混合模式, 叠加还换不换材质)"""
        o, d, real = FakeMono(**blend), skel(), unitypy.UnityPy
        before = check_apply.missing_blend_materials(o.tt, skelbin.json_to_skel(d), atlas)
        unitypy.UnityPy = types.SimpleNamespace(load=lambda _data: types.SimpleNamespace(objects=[o]))
        try:
            env = paint._load_target(b'')
        finally:
            unitypy.UnityPy = real
        paint.fit_blend_modes(env, d, 'p.png')
        out = skelbin.json_to_skel(d)
        return (sorted(m for m, _p in before), sorted(check_apply.missing_blend_materials(o.tt, out, atlas)),
                spine.Skel(out).slot_blends, o.tt['blendModeMaterials']['applyAdditiveMaterial'])
    check(run(multiplyMaterials=mat) == ([3], [], [0, 1, 2, 0], 0), '只备了正片叠底：滤色改成普通混合，正片叠底和叠加不动')
    check(run(screenMaterials=mat) == ([2], [], [0, 1, 0, 3], 0), '只备了滤色：正片叠底改成普通混合')
    check(run(multiplyMaterials=mat, screenMaterials=mat) == ([], [], [0, 1, 2, 3], 0), '都备齐了：一个插槽都不动')
    check(run(applyAdditiveMaterial=1, screenMaterials=mat) == ([1, 2], [], [0, 1, 0, 3], 0),
          '声明叠加要换材质却一份都没给：关掉声明，叠加插槽保持发光')
    check(run(applyAdditiveMaterial=1, additiveMaterials=mat, multiplyMaterials=mat, screenMaterials=mat) == ([], [], [0, 1, 2, 3], 1),
          '叠加材质备好了：声明和插槽都不动')
    check(run(requiresBlendModeMaterials=0) == ([], [], [0, 1, 2, 3], 0), '目标不换材质：一个插槽都不动')
    other = [{'pageName': '别的页.png', 'material': {'m_PathID': 5}}]
    check(run(multiplyMaterials=other, screenMaterials=mat) == ([2], [], [0, 1, 0, 3], 0), '材质是给别的图集页用的：不算备好')


def xfile(suffix):
    with zipfile.ZipFile(os.path.join(DATA, 'xstyles.zip')) as z:
        for s in json.loads(z.read('index.json'))['styles']:
            for f in s['files']:
                if f['name'].endswith(suffix):
                    return z.read(f['member'])
    raise SystemExit('样本里没有 ' + suffix)


def sound_tests():
    print('[语音包]')
    pcks = {n: wwise.Pck(xfile(n)) for n in ('dx_10804110.pck', 'fx_btl_10804110_1.pck', 'mx_GZ_MT05.pck')}
    for n, p in pcks.items():
        q = wwise.Pck(p.build())
        same = [[(e['id'], e['lang'], e['payload']) for e in g] for g in (p.banks, p.sounds, p.exts)] \
            == [[(e['id'], e['lang'], e['payload']) for e in g] for g in (q.banks, q.sounds, q.exts)]
        check(same and p.build() == q.build(), f'{n} 拆开再装回去，内容不变（{len(p.banks)} 个音频库、{len(p.sounds) + len(p.exts)} 条音频）')
    p = pcks['dx_10804110.pck']
    bnk = next(e['payload'] for e in p.banks if wwise.bank_event_ids(e['payload']))
    evs = wwise.bank_event_ids(bnk)
    check(b''.join(t + struct.pack('<I', len(b)) + b for t, b in wwise.bnk_sections(bnk)) == bnk, '音频库拆开再拼回去一样')
    media = wwise.event_media(bnk)
    b2 = wwise.rewrite_bank(bnk, 777, {123456: evs[0]})
    head = dict(wwise.bnk_sections(b2))[b'BKHD']
    check(struct.unpack_from('<I', head, 4)[0] == 777 and wwise.event_media(b2) == {**media, 123456: media[evs[0]]}, '给事件起别名：新名字播同一条，原来的不变')
    b3 = wwise.retarget_events(bnk, {evs[0]: evs[1], evs[1]: None})
    m3 = wwise.event_media(b3)
    check(m3[evs[0]] == media[evs[1]] and not m3[evs[1]] and all(m3[e] == media[e] for e in evs[2:]), '改播别的事件 / 静音，别的事件不受影响')
    check(wwise.fnv1('Play_dx_btl_1001') == wwise.fnv1('play_DX_btl_1001'), '事件名不分大小写')

    print('[音频解码]')
    wem = next((e['payload'] for e in p.sounds + p.exts), None)
    if wem is None:
        didx = dict(wwise.bnk_sections(bnk))
        _i, off, n = struct.unpack_from('<III', didx[b'DIDX'])
        wem = didx[b'DATA'][off:off + n]
    rate, pcm = wwvorbis.decode(wem)
    check(rate >= 16000 and len(pcm) > rate * 0.2 and 0.01 < abs(pcm).max() <= 1.5, f'游戏语音（Wwise Vorbis）能解出来：{rate} Hz，{len(pcm) / rate:.1f} 秒')
    with zipfile.ZipFile(os.path.join(DATA, 'classic_evo_voice.zip')) as z:
        blob = z.read(sorted(n for n in z.namelist() if n.endswith('.acb'))[0])
    rate, pcm = hca.decode_acb(blob, hca.SHADOWVERSE_KEY)
    check(rate >= 16000 and len(pcm) > rate * 0.2 and 0.01 < abs(pcm).max() <= 1.5, f'一代语音（HCA）能解出来：{rate} Hz，{len(pcm) / rate:.1f} 秒')
    import numpy as np
    smooth = float(np.abs(np.diff(pcm[:, 0])).mean() / np.abs(pcm[:, 0]).mean())
    check(smooth < 0.9, f'解出来的是声音不是噪声（相邻采样变化 {smooth:.2f}，密钥错时会超过 1）')
    check(raises(lambda: hca.decode_acb(b'x' * 1000, 0), hca.HCAError), '不是音频的文件：报错')


def master_tests():
    from svwb_skinswap import master
    a, b = b'A' * 8192, b'B' * 8192
    first = master._packed_block(a, True)
    check(master._packed_block(a, True) is first and master._packed_block(b, True) == master._lz4block(b, True)
          and master._packed_block(a, False) == master._lz4block(a, False), '等长改动、切换压缩模式都不会读到旧表')
    print('[主数据]')
    for f in sorted(os.listdir(core.NATIVE_MASTER_DIR)):
        import lzma
        with open(os.path.join(core.NATIVE_MASTER_DIR, f), 'rb') as fp:
            raw = lzma.decompress(fp.read())
        mm = MasterMemory(raw)
        intl = len(mm.header) == 210
        what = '国际服' if intl else '国服'
        check(xxforge.xxh64(raw[:0]) is not None and crypto.checksum(raw) & (2 ** 64 - 1) == int(f[:16], 16), f'{what}：校验值和文件名一致')
        check(MasterMemory(raw).build() == raw, f'{what}：没改过时原样装回去，逐字节一样')
        rows = mm.table('LeaderSkinMaster')
        check(all(len(r) == 11 and isinstance(r[2], str) for r in rows), f'{what}：主战者表按同样的列读出来')
        rows[0][2] = '改过的名字'
        mm.set_table('LeaderSkinMaster', rows)
        copied = mm.table('LeaderSkinMaster')
        rows[0][2] = '外部修改'
        copied[0][2] = '读取后修改'
        check(mm.table('LeaderSkinMaster')[0][2] == '改过的名字', f'{what}：写入快照不受外部修改影响')
        m2 = MasterMemory(mm.build())
        check(m2.table('LeaderSkinMaster')[0][2] == '改过的名字' and m2.table('LeaderSkinMaster')[1:] == rows[1:]
              and all(m2.raw_table(t) == mm.raw_table(t) for t in mm.header if t != 'LeaderSkinMaster'), f'{what}：改一张表，别的 {len(mm.header) - 1} 张表不变')
        import msgpack
        n = len(msgpack.unpackb(m2.raw_table('LeaderSkinMaster'), raw=False, strict_map_key=False,
                                ext_hook=lambda c, d: _inner(d))[0]) if not intl else 10
        check(n == (10 if intl else 11), f'{what}：写回去的列数和游戏原来的一样')

    print('[暗金卡框：逐张选]')
    _c, raw = mini.native_master()
    mm = MasterMemory(raw)
    gold = sorted(darkframe.gold_base_cards(mm))
    before = mm.table('CardStyleResource')
    n = darkframe.apply_to_master(mm, [gold[0]])
    cm = {r[0]: r[6] for r in mm.table('CardMaster')}
    key = {json.dumps(r) for r in before}
    add = [r for r in mm.table('CardStyleResource') if json.dumps(r) not in key]
    check(len(add) == n > 0 and {cm.get(r[1], r[1]) for r in add} == {gold[0]}, f'只给选中的那张卡加了暗金框（{len(gold)} 张可选，加了 {n} 行）')
    mm = MasterMemory(raw)
    check(darkframe.apply_to_master(mm, []) == 0 and mm.table('CardStyleResource') == before, '一张都不选时原版卡面不会带上暗金框')


def _inner(d):
    import lz4.block
    import msgpack
    u = msgpack.Unpacker()
    u.feed(d)
    n = u.unpack()
    return msgpack.unpackb(lz4.block.decompress(d[u.tell():], uncompressed_size=n), raw=False, strict_map_key=False)


def texture_tests():
    print('[贴图包]')
    from svwb_skinswap import _bc7worker
    for n in (0, 1, 63, 64, 65, 126, 128):
        # 用带非零 RGB 的透明块和非连续的块，检查坐标、填充和透明像素。
        data = bytearray(128 * 64)
        for i in range(n):
            k = i * 37 % 128
            data[(k // 16 * 4 * 64 + k % 16 * 4) * 4] = i + 1
        raw = bytes(data)
        part, w, h, mask = texfit._bc7_strip(raw, 64, 32)
        got = texfit._bc7_restore(_bc7worker.encode(part, w, h) if part else b'', mask)
        check(got == _bc7worker.encode(raw, 64, 32), f'BC7 跳过空白块，{n} 个非空块逐字节一致')
    from PIL import Image
    data = xfile('Card/Header/log_108041100')
    wh = mini.picture(data).size
    im = Image.new('RGBA', (900, 300), (20, 200, 60, 255))
    for fit in ('cover', 'contain'):
        out = texfit.repaint_bundle_image(data, im, fit)
        px = mini.picture(out)
        check(px.size == wh and mini.near(px.getpixel((wh[0] // 2, wh[1] // 2)), (20, 200, 60), 16), f'换图（{fit}）：尺寸不变，中间是新图的颜色')
    big = xfile('Card/Textures/108041100')
    small = texfit.shrink_bundle(big, 0.5)
    w1, w2 = mini.picture(big).size, mini.picture(small).size
    check(abs(w2[0] / w1[0] - 0.5) < 0.05 and mini.image_diff(small, big) < 3 and len(small) < len(big) / 2, f'缩小一半：{w1} → {w2}，画面不变')
    other = xfile('Card/Header/log_109241200')
    check(mini.image_diff(texfit.repaint_bundle(data, other), other) < 6, '把另一个包的图画进来')
    check(texfit.is_texture_only(data) == (not (texfit.types_of(data) - {'Texture2D', 'Sprite', 'AssetBundle'})), '认得出是不是纯贴图包')


def gpu_tests():
    """显卡 BC7 编码。没有合适显卡的电脑（GitHub 的机器）只查会不会退回处理器。"""
    print('[显卡贴图编码]')
    import numpy as np
    import texture2ddecoder
    from PIL import Image
    from svwb_skinswap import _bc7worker, gpubc7
    from unittest.mock import patch
    im = Image.new('RGBA', (128, 128), (21, 64, 190, 255))
    with patch.dict(texfit._ENC_CACHE, dir='mock'), patch.object(texfit, 'cache_get', return_value=None), \
            patch.object(texfit, 'cache_put'), patch.object(gpubc7, 'encode', return_value=None) as gpu_try:
        encoded = texfit.encode_image(im, 25)
        check(gpu_try.call_count == 1 and encoded == _bc7worker.encode(im.tobytes('raw', 'RGBA', 0, -1), 128, 128),
              '显卡不适用且缓存未命中时只尝试一次，CPU 输出不变')

    def error(enc, a):
        h, w = a.shape[:2]
        got = np.frombuffer(texture2ddecoder.decode_bc7(enc, w, h), np.uint8).reshape(h, w, 4)[::-1, :, [2, 1, 0, 3]]
        return float(((got.astype(float) - a) ** 2).mean())
    rng = np.random.default_rng(5)
    y, x = np.mgrid[0:256, 0:384]
    smooth = np.stack([x * 255 // 383, y, (x + y) * 255 // 640, np.full_like(x, 255)], -1).astype(np.uint8)
    edge = smooth.copy()
    edge[(x // 7 + y // 5) % 2 == 0, :3] = (240, 30, 60)
    alpha = edge.copy()
    alpha[..., 3] = np.clip(400 - np.hypot(x - 190, y - 128) * 3, 0, 255)
    alpha[alpha[..., 3] == 0] = 0
    noise = rng.integers(0, 256, smooth.shape, np.uint8)
    name = gpubc7.available()
    if name:
        for what, a in (('平滑渐变', smooth), ('一块里两种颜色', edge), ('透明边缘', alpha), ('杂色', noise)):
            im = Image.fromarray(a, 'RGBA')
            gpu, cpu = gpubc7.encode(im), _bc7worker.encode(im.tobytes('raw', 'RGBA', 0, -1), im.width, im.height)
            a1, b1 = error(gpu, a), error(cpu, a)
            check(len(gpu) == len(cpu) and a1 <= b1 * 1.1 + 0.05, f'{name}：{what}，误差不比处理器大（{a1:.2f} / {b1:.2f}）')
        big = Image.fromarray(np.tile(edge, (6, 22, 1)), 'RGBA')           # 8448×1536：要分几次送
        enc = gpubc7.encode(big)
        check(len(enc) == big.width * big.height and error(enc, np.asarray(big)) < 40, '大图分几次编码，拼起来位置正确')
        check(texfit.encode_image(big, 25) == enc, '贴图编码用上了显卡')
        check(gpubc7.encode(big.crop((0, 0, 1022, 1024))) is None and gpubc7.encode(big.crop((0, 0, 64, 64))) is None, '边长不是 4 的倍数、太小的图：交给处理器')
        gpubc7._gpu.run = lambda *a: (_ for _ in ()).throw(OSError('显卡被重置'))
        im = Image.fromarray(edge, 'RGBA')
        check(texfit._encode_image(im, 25) == _bc7worker.encode(im.tobytes('raw', 'RGBA', 0, -1), 384, 256) and not gpubc7.available(),
              '显卡中途出错：整张改用处理器，之后不再用')
    else:
        print('  跳过  这台电脑没有能用的显卡')
    gpubc7._gpu = None
    old, os.environ['SVWB_NO_GPU'] = os.environ.get('SVWB_NO_GPU'), '1'
    try:
        im = Image.fromarray(alpha, 'RGBA')
        check(gpubc7.available() == '' and texfit._encode_image(im, 25) == _bc7worker.encode(im.tobytes('raw', 'RGBA', 0, -1), 384, 256), '不用显卡时和以前逐字节一样')
    finally:
        os.environ.pop('SVWB_NO_GPU')
        if old is not None:
            os.environ['SVWB_NO_GPU'] = old
        gpubc7._gpu = None


def webp_tests():
    """一代主战者的大图：直接解码要和 Pillow 逐像素一样；省内存的几种写法结果不变。"""
    print('[WebP 大图和分条处理]')
    import io
    import json
    import tempfile
    import zipfile
    import numpy as np
    from PIL import Image, ImageFilter
    from svwb_skinswap import classic, webpdec
    from svwb_skinswap.classic import _base, paint
    rng = np.random.default_rng(3)
    y, x = np.mgrid[0:1100, 0:1201]
    a = np.stack([x % 256, y % 256, (x + y) % 256, np.clip(900 - np.hypot(x - 600, y - 550) * 2, 0, 255)], -1).astype(np.uint8)
    a[:200] = rng.integers(0, 256, a[:200].shape, np.uint8)
    im = Image.fromarray(a, 'RGBA')

    def webp(img, **k):
        b = io.BytesIO()
        img.save(b, 'WEBP', **k)
        return b.getvalue()
    lossy = webp(im, quality=80)
    if webpdec.available():
        for what, data in (('有损带透明', lossy), ('无损', webp(im, lossless=True, exact=True)), ('不透明', webp(im.convert('RGB'), quality=80))):
            got = webpdec.raw(data)
            with Image.open(io.BytesIO(data)) as want:
                check(got and got[:2] == im.size and bytes(got[2]) == want.convert('RGBA').tobytes(), f'{what}：和 Pillow 逐像素一样')
        moving = webp(im, save_all=True, append_images=[im.rotate(90)], duration=50)
        check([webpdec.raw(d) for d in (moving, lossy[:len(lossy) // 2], b'', b'RIFF1234WEBP', webp(im.resize((64, 64))))] == [None] * 5,
              '动画、残缺、空的、太小的：交给 Pillow')
    else:
        print('  跳过  这台电脑没有 libwebp')
    with tempfile.TemporaryDirectory(prefix='svwb_webp_') as d:
        p = os.path.join(d, 'a.svpack')
        with zipfile.ZipFile(p, 'w') as z:
            z.writestr('pack.json', json.dumps({'kind': classic.pack.PACK_KIND, 'leaders': []}))
            for n in 'abc':
                z.writestr(n, lossy)
        pk, reads = classic.Pack(p), []
        real, pk.read = pk.read, lambda n: reads.append(n) or real(n)
        want = pk.image('a').tobytes()
        with pk.remember(3_000_000):
            first = pk.image('a')
            first.paste((1, 2, 3, 4), (0, 0, 500, 500))
            same = pk.image('a').tobytes() == want
            for n in 'bcba':
                pk.image(n)
        check(same and first.getpixel((0, 0)) == (1, 2, 3, 4), '一批图片共用一张立绘：有人改了自己那份，别人拿到的不变')
        check(not webpdec.available() or reads == ['a', 'a', 'b', 'c', 'a'], '只留最近两张，重复用的不再解码')
        pk.image('a')
        check(pk._memo is None and reads[-1] == 'a', '这批做完就放掉')
        pk.close()
    tall = Image.fromarray(np.tile(a, (4, 1, 1)), 'RGBA')
    want = paint._premultiply(tall).tobytes()
    keep = tall.copy()
    check(paint._premultiply(keep, inplace=True) is keep and keep.tobytes() == want, '就地乘透明度：结果一样，不另占内存')
    for flt, pad in ((ImageFilter.GaussianBlur(8), 48), (ImageFilter.UnsharpMask(radius=1.1, percent=65, threshold=2), 16)):
        check(_base._par_filter(tall, flt, pad).tobytes() == tall.filter(flt).tobytes(), f'分条做滤镜和整张一样（{type(flt).__name__}）')


def mod_tests():
    print('[Mod 包和数据包]')
    import tempfile
    import shutil
    os.makedirs(mini.TMP_ROOT, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix='svwb_fmt_', dir=mini.TMP_ROOT)
    try:
        p = os.path.join(tmp, 'a.zip')
        data = xfile('Card/Header/log_108041100')
        man = modformat.write_zip(p, {'name': '名字' * 50, 'kind': 'leader', 'baseId': 1001, 'labels': {'LSPT_N1001': '第一行\n第二行'}},
                                  [('Card/Header/log_leader_1001', data)])
        r = modformat.read_zip_manifest(p)
        check(r and r['baseId'] == '1001' and len(r['name']) == 60 and r['labels'] == {'LSPT_N1001': '第一行\n第二行'}, '写出再读回，过长的名字截断')
        with zipfile.ZipFile(p) as z:
            check(z.read(man['assets'][0]['file']) == data and z.testzip() is None
                  and z.read('labels.txt').decode() == 'LSPT_N1001=第一行\\n第二行\n', '资源原样放进去，文字表换行写成 \\n')
        check(modformat.read_zip_manifest(b'junk') is None and modformat.norm_manifest({'format': 'other'}) is None, '不是 Mod 包：认得出来')
        check(modformat.sleeve_id('Sleeve/Materials/sleeve_123_M') == '123' and modformat.sleeve_id('x/sleeve_123_M') is None, '认得出卡背资源')

        good = os.path.join(DATA, 'xstyles.zip')
        check(xstyle.check_zip(good) >= 2, '联动风格数据包通过检查')
        b = io.BytesIO()
        with zipfile.ZipFile(good) as a, zipfile.ZipFile(b, 'w') as z:
            for n in a.namelist()[:-1] + ([a.namelist()[-1]] if a.namelist()[-1] == 'index.json' else []):
                if n == 'index.json' or n.endswith('.png'):
                    z.writestr(n, a.read(n))
        with open(p, 'wb') as fp:
            fp.write(b.getvalue())
        check(raises(lambda: xstyle.check_zip(p), ValueError), '数据包少了文件：不收')
        with open(p, 'wb') as fp:
            fp.write(b'PK\x03\x04 broken')
        check(raises(lambda: xstyle.check_zip(p), ValueError), '数据包坏了：不收')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    os.makedirs(mini.TMP_ROOT, exist_ok=True)
    crypto_tests()
    intl_tests()
    animation_tests()
    spine_tests()
    blend_tests()
    sound_tests()
    master_tests()
    texture_tests()
    gpu_tests()
    webp_tests()
    mod_tests()
    print()
    print('全部通过' if not FAILS else f'{len(FAILS)} 项没通过')
    sys.exit(1 if FAILS else 0)
