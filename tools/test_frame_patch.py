"""加边框补丁（hotfix._frame_bodies）离线自测：内存里打补丁 → 小模拟器执行插进去的代码 → 和别的补丁叠加 → 还原逐字节一致。
用法：python tools/test_frame_patch.py <View.bytes>（只读，不写游戏目录）"""
import os
import shutil
import struct
import sys
import tempfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from svwb_skinswap import hotfix as h  # noqa: E402
from svwb_skinswap.hotfix import evo, ops  # noqa: E402

bad = 0
FRAMES = {1003: (9011, 9012, 9013, 9014, 9015, 9016), 1105: (9021, 9022, 9023, 9024, 9025, 9026)}


def ck(ok, msg):
    global bad
    bad += not ok
    print('  ✓' if ok else '  ✗', msg)


def run(code, who, ldpath, fmt, skin, is_super):
    """执行插进去的一段：进来时栈顶是原来的路径，返回落到 LoadOnScene 时的栈。"""
    st, pc, steps = ['原路径'], 0, 0
    while pc < len(code):
        steps += 1
        assert steps < 500, '死循环'
        if code.startswith(who, pc):
            st.append(skin)
            pc += len(who)
        elif code.startswith(ldpath, pc):
            st.append('头像{0}')
            pc += len(ldpath)
        elif code.startswith(fmt, pc):
            v, f = st.pop(), st.pop()
            st.append(f.replace('{0}', str(v)))
            pc += len(fmt)
        else:
            op = code[pc]
            if op == 0x20:
                st.append(struct.unpack_from('<i', code, pc + 1)[0])
                pc += 5
            elif op == 0x40:
                y, x = st.pop(), st.pop()
                pc += 5 + (struct.unpack_from('<i', code, pc + 1)[0] if x != y else 0)
            elif op == 0x26:
                st.pop()
                pc += 1
            elif op == 0x38:
                pc += 5 + struct.unpack_from('<i', code, pc + 1)[0]
            elif op == 0x04:
                st.append(is_super)
                pc += 1
            elif op == 0x2D:
                pc += 2 + (code[pc + 1] if st.pop() else 0)
            elif op == 0x2B:
                pc += 2 + code[pc + 1]
            else:
                raise AssertionError(f'没料到的指令 {op:02x}')
        assert len(st) <= 3, '栈比声明的深'
    assert pc == len(code), '跳到了插入代码外面'
    return st


def test_revert(raw):
    """整套代码补丁打上再还原，要和打之前逐字节一样（2026-12-24：以前代码段长度少还原一个字节，手机版一直以为还有补丁）。"""
    top = tempfile.mkdtemp(prefix='svwb_frame_')
    try:
        p = os.path.join(top, 'files', 'Hotfix', 'Android', 'Release', 'View.bytes')
        os.makedirs(os.path.dirname(p))
        with open(p, 'wb') as fp:
            fp.write(raw)
        st = h.status(top)[0]
        if {st['state'], st['home'], st['frame_gold'], st['foil'], st['evo']} != {'orig'}:
            print('  - 这份代码已经打过补丁，没法核对还原（传一份原版的 View.bytes 才能查）')
            return
        for name, kw in (('卡面', {}), ('卡面、主页语音、暗金框', {'home': True, 'frame_gold': True}), ('只有暗金框', {'card': False, 'frame_gold': True}),
                         ('全部一起', {'home': True, 'frame_gold': True, 'foil_scenes': ('battle', 'deck'), 'evo_ids': (1001,), 'zevo': True,
                                   'vsown_ids': (1203,), 'tracker': True, 'frames': FRAMES})):
            rec, wrong, _skip = h.apply(top, **kw)
            with open(p, 'rb') as fp:
                changed = fp.read() != raw
            h.revert(rec)
            with open(p, 'rb') as fp:
                ck(not wrong and changed and fp.read() == raw, f'{name}：打上再还原，逐字节一致')
    finally:
        shutil.rmtree(top, ignore_errors=True)


def main(path):
    with open(path, 'rb') as fp:
        raw = fp.read()
    test_revert(raw)
    plain = bytes(h._plain(raw))
    plain = h._evo_unpatch_raw(plain)[0]
    a = h._Asm(bytearray(plain))
    sites, ldpath, fmt = ops._frame_sites(a)
    ck(len(sites) == 4 and len({s[0] for s in sites}) == 2, '两个方法、四处读边框图的地方都认得出')
    ok = True
    for _row, _rva, _at, who, kind in sites:
        code = ops._frame_insert(who, kind, FRAMES, ldpath, fmt)
        for skin in (1003, 1105, 1004, 1203):
            for sup in (False, True):
                want = '原路径' if skin not in FRAMES else f'头像{FRAMES[skin][kind + (2 if sup and kind > 1 else 0)]}'
                ok &= run(code, who, ldpath, fmt, skin, sup) == [want]
    ck(ok, '名单里的六张图各去各的包读，名单外的路径不变，栈平衡')
    new, ch = h._evo_apply_raw(plain, (), vsown=(1401,), frames=FRAMES)
    b = h._Asm(bytearray(new))
    s = h._evo_state(b)
    ck(ch and s['evo'] == 'patched' and s['vsown'] == [1401] and s['frames'] == FRAMES, '打上后两份名单都读得回来')
    for row in sorted({x[0] for x in sites}):
        off, n = b.code(b.method(row)[1])
        ins = ops._decode_il(bytes(b.raw[off:off + n]))
        pos = {o for o, _b, _k, _t in ins}
        old = [x[1][0] for x in ops._decode_il(ops._parse_method_blob(a, a.method(row)[1])['code'])]
        ck(all(t in pos for _o, _b, k, t in ins if k in ('short', 'long')) and len(ins) > len(old), f'方法 {row}：所有跳转都落在指令开头')
    ck(not h._evo_apply_raw(new, (), vsown=(1401,), frames=FRAMES)[1], '名单没变：不重打')
    moved = {**FRAMES, 1003: (9031, 9012, 9013, 9014, 9015, 9016)}
    ck(h._evo_apply_raw(new, (), vsown=(1401,), frames=moved)[0] == h._evo_apply_raw(plain, (), vsown=(1401,), frames=moved)[0],
       '只换了一张图的位置：会重打')
    ck(h._evo_unpatch_raw(new)[0] == plain, '摘掉后和原版逐字节一致')
    ck(h._evo_apply_raw(new, (), vsown=(1401,))[0] == h._evo_apply_raw(plain, (), vsown=(1401,))[0], '取消加边框：和从没加过一样')
    mix, _c = h._evo_apply_raw(plain, (1406,), diag=True, zevo=True, vsown=(1203,), tracker=True, frames=FRAMES)
    s = h._evo_state(h._Asm(bytearray(mix)))
    ck(s['evo'] == 'patched' and s['diag'] and s['zevo'] and s['tracker'] and s['frames'] == FRAMES and s['vsown'] == [1203]
       and h._evo_unpatch_raw(mix)[0] == plain, '和进化、诊断、进化后立绘、开场立绘、记牌器补丁叠加，还原一致')
    ck(evo.split_vsids((1, 2)) == ((1, 2), {}) and evo.split_vsids(evo.join_vsids((1, 2), FRAMES)) == ((1, 2), FRAMES), '旧格式的名单照常读')
    ck(ops.norm_frames({'1003': [1, 2], 'x': (1,) * 6, 1004: range(1, 7)}) == {1004: (1, 2, 3, 4, 5, 6)}, '写法不对的名单不要')
    print('问题', bad, '个')
    return bool(bad)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1]))
