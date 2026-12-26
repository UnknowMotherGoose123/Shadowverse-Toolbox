"""国际服「普卡显示为闪卡」补丁离线自测：内存里按场景打补丁 → 读回 → 还原逐字节一致；某个场景认不出时别的场景照常。

用法：python tools/test_intl_patch.py <GameAssembly.dll>（只读，不写游戏目录）
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from svwb_skinswap import core, hotfix_intl as hx  # noqa: E402

BAD = []


def ck(ok, msg):
    print(('  通过  ' if ok else '  失败  ') + msg)
    if not ok:
        BAD.append(msg)


def put(raw, scenes):
    state, why, _have, edits, _lost = hx._foil_plan(raw, scenes)
    if state == 'unknown':
        raise SystemExit(f'认不出：{why}')
    out = bytearray(raw)
    for off, _orig, new in edits:
        out[off:off + len(new)] = new
    return bytes(out)


def main(path):
    with open(path, 'rb') as fp:
        base = put(fp.read(), ())
    every = hx.FOIL_SCENES
    ck(not hx._foil_plan(base, ())[4], '三个场景都认得出')
    for scenes in (*((s,) for s in every), every):
        new = put(base, scenes)
        got = hx._foil_plan(new, ())
        ck((got[0], tuple(got[2])) == ('patched', scenes) and put(new, ()) == base, f'{"、".join(scenes)}：读得回来，还原逐字节一致')
    # 2.6.1～2.7.6 查错了表（查不到卡，普通卡照旧显示）：查的必须是卡牌表，装着旧补丁的要认得出、能换成新的
    loc, pe = hx._foil_locate(base), hx._Pe(base)
    off = pe.off(loc['tryfind'])
    ck(hx._call_target(base, pe, off + 32) == hx._call_target(base, pe, hx._locate_premium(base) + 0x1d), '「按卡号查卡牌数据」查的是卡牌表')
    if loc['tryfind_old']:
        real = hx._foil_locate
        hx._foil_locate = lambda raw: {**real(raw), 'tryfind': loc['tryfind_old']}
        try:
            old = put(base, every)
        finally:
            hx._foil_locate = real
        got = hx._foil_plan(old, ())
        ck(got[0] == 'partial' and core.foil_outdated({'foil': got[0], 'foil_scenes': got[2], 'foil_lost': got[4]}, list(every)), '查错表的旧补丁：认得出，会提示重新替换')
        ck(put(old, every) == put(base, every) and put(old, ()) == base, '旧补丁换成新的和直接打一样，也能还原')
    sites = hx._FOIL_SITES['collection']
    hx._FOIL_SITES['collection'] = (('sp', 0, 'de ad be ef de ad be ef de ad be ef'), *sites)
    try:
        new = put(base, every)
        got = hx._foil_plan(new, ())
        ck((got[0], got[2], list(got[4])) == ('patched', ['battle', 'deck'], ['collection']) and put(new, ()) == base, '收藏认不出：对战、牌组照常打上，也能还原')
        st = {'foil': got[0], 'foil_scenes': got[2], 'foil_lost': got[4]}
        ck(not core.foil_outdated(st, list(every)) and core.foil_outdated({**st, 'foil': 'orig', 'foil_scenes': []}, list(every)), '认不出的场景不会一直催着重新替换，真被冲掉了照样提示')
    finally:
        hx._FOIL_SITES['collection'] = sites
    print('全部通过' if not BAD else f'{len(BAD)} 项没通过')
    return 1 if BAD else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1]))
