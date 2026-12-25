"""伙伴显示补丁（petpatch）离线自测：内存里打补丁 → 逐条执行插入的代码 → 和乐园小人、登录界面补丁叠加 → 拆掉后逐字节一致。
用法：python tools/test_pet_patch.py <Presentation.bytes>（只读，不写游戏目录）"""
import os
import struct
import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from svwb_skinswap import parkpatch as pk, petpatch as pt  # noqa: E402
from svwb_skinswap.hotfix import _Asm, _parse_method_blob, _plain  # noqa: E402

bad = 0


def ck(ok, msg):
    global bad
    bad += not ok
    print(('  通过  ' if ok else '  失败  ') + msg)


def run_head(code, pet_id, is_self, n):
    """执行开头 n 字节，返回进入原代码时的伙伴编号。"""
    i, st, arg = 0, [], [None, pet_id, is_self]
    while i < n:
        op = code[i]
        if op in (0x03, 0x04):
            st.append(arg[op - 2])
            i += 1
        elif op in (0x2C, 0x2D):
            i += 2 + (code[i + 1] if bool(st.pop()) == (op == 0x2D) else 0)
        elif op == 0x20:
            st.append(struct.unpack_from('<i', code, i + 1)[0])
            i += 5
        elif op == 0x10:
            arg[code[i + 1]] = st.pop()
            i += 2
        else:
            raise ValueError(f'没见过的指令 {op:02x}')
    assert i == n and not st
    return arg[1]


def main(path):
    with open(path, 'rb') as fp:
        base = pk._unpatch_raw(bytes(_plain(fp.read())))[0]
    old = pt.site(_Asm(bytearray(base)))[2]['code']
    for rules, title in (((), None), (((1, 10, 20, 1),), (10000, 10001))):
        tag = '叠加乐园和登录界面' if title else '单独打'
        raw, changed = pk._apply_raw(base, rules, title, 1000201)
        a = _Asm(bytearray(raw))
        ck(changed and pk._current(a) == (tuple(rules), title, 1000201, True), f'{tag}：补丁都在')
        code = _parse_method_blob(a, pt.find_footer(a)['new_rva'])['code']
        n = len(code) - len(old)
        ck(code[n:] == old, f'{tag}：原来的代码一字不差')
        ck([run_head(code, p, s, n) for p, s in ((0, 1), (0, 0), (1000300, 1), (1000300, 0))] == [1000201, 0, 1000300, 1000300],
           f'{tag}：只改自己这边、没带伙伴的时候')
        ck(pk._apply_raw(raw, rules, title, 1000201) == (raw, False), f'{tag}：再打一次不变')
        ck(pk._apply_raw(raw, rules, title)[0] == pk._apply_raw(base, rules, title)[0], f'{tag}：只关伙伴显示，别的补丁不动')
        ck(pk._unpatch_raw(raw)[0] == base, f'{tag}：全部拆掉后逐字节一致')
    # 游戏更新改了其中一处：只有那一种打不上，另外两种照打（2026-12-25 审查）
    rules, title, pet = ((1, 10, 20, 1),), (10000, 10001), 1000201
    for mod, fn, want, label in ((pk, '_body', ((), title, pet), '乐园小人'), (pk, '_title_body', (rules, None, pet), '登录界面'),
                                 (pt, 'body', (rules, title, None), '伙伴显示')):
        real = getattr(mod, fn)

        def gone(*_a):
            raise pk.HotfixError('找不到')
        setattr(mod, fn, gone)
        try:
            raw, changed, why = pk._apply_known(base, rules, title, pet)
        finally:
            setattr(mod, fn, real)
        ck(changed and pk._current(_Asm(bytearray(raw))) == (*want, True) and len(why) == 1 and why[0].startswith(label), f'{label}认不出：另外两种照打')
        ck(pk._unpatch_raw(raw)[0] == base, f'{label}认不出：拆掉后逐字节一致')
    ck(pk._apply_known(base, rules, title, pet) == (*pk._apply_raw(base, rules, title, pet), []), '都认得出：和以前一样')
    print('全部通过' if not bad else f'{bad} 项没通过')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1]))
