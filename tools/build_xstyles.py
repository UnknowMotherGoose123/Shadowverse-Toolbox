"""国际服独有的卡牌风格 → svwb_skinswap/data/xstyles.zip（随工具分发，core 的「国际服风格」读它）。

做法（2026-12-08 用户：「国际服的巴哈姆特有一个哥斯拉卡面风格，移植到工具里作为可选项」）：
国服没有这些资源，工具又不往游戏里加新资源（不动 meta），所以把风格的文件提前转换成「放进国服这张卡自己的
资源位置」的成品：
  * 卡面贴图（主图、进化后、前后分层、低配材质、卡表横条）：以这张卡原版的包为底（两服同名包的 CAB、对象编号
    都一样，大多字节都相同），换上风格的图像；前景层清成透明，背景层也放风格插画，哪个界面都不露原版
  * 登场/攻击特效：风格的包，内部名字里的资源编号改成这张卡的（rewrite_bundle）
  * 语音/音效：风格的包，银行编号改成这张卡的，事件按这张卡的名字加别名（rewrite_pck）；写进游戏时工具再伪造校验值
  * 卡名、风味文字、立绘缩放参数：记在 index.json，替换时改主数据
用法：python tools/build_xstyles.py <国际服游戏目录> [输出 zip]"""
import io
import json
import os
import re
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import UnityPy  # noqa: E402
from PIL import Image  # noqa: E402

from svwb_skinswap import gamefs, texfit, classic  # noqa: E402
from svwb_skinswap.core import SkinSwapper, xor_file, bundle_cabs, rewrite_bundle, rep, tok  # noqa: E402

UnityPy.config.FALLBACK_UNITY_VERSION = "2022.3.0f1"
TEX = 'Assets/_Wizard2Resources/Card/Textures/'


def save_like(env, ref):
    """按 ref（原版包）的打包标志保存：游戏原包是 0x243（块信息在文件开头），UnityPy 默认 lz4 会把块信息放到文件末尾
    （0xc2）——工具写进游戏时末尾要补零，块信息在末尾的包补零后就读不出来了。"""
    flags = (int(ref.dataflags), int(getattr(ref, '_block_info_flags', 3)))
    try:
        return env.file.save(packer=flags)
    except Exception:
        return env.file.save(packer='lz4')

# 要移植的风格：src_res = 风格卡面资源（进化后 +1），dst_res = 国服这张卡原本的卡面资源；
# 特效/音效按资源编号 → 卡编号改名（国服巴哈姆特的特效叫 smn_10804110_1，哥斯拉的叫 smn_108041102_1）
STYLES = [
    {'sid': 81101100, 'src_sid': 1101100, 'card': 10804110, 'src_res': 108041102, 'dst_res': 108041100,
     'label': '哥斯拉（国际服联动）',
     # 国际服 BattleCardBgmMaster：打出这张卡（装着这个风格）战斗 BGM 换成联动曲。国服这张表是空的、也没有这首曲子，
     # 借一个国服有但没人用的音乐包位置放：主数据、游戏代码、已下载的剧情/对话/乐园等 4767 个资源包都没引用过。
     # 位置原版的事件名必须就是「Play_<包名>」：游戏播放时按事件编号查名字表（sound/WwiseIdMapping.bytes，加密）得到
     # 包名再加载，事件名不标准的查不到、不加载、没声音（2026-12-08 用户：王者基多拉没有 BGM——原来借的 mx_M45_Dammy
     # 原版事件是个没名字的编号）。哥斯拉借国服预埋的哥斯拉地城曲 GZ_MT05，王者基多拉借 M30（大小正好放得下）
     'bgm': ('mx_GZ_MT01', 'mx_GZ_MT05')},
    # 2026-12-08 用户：「武皇也有个联动风格一起加」——武皇的变貌·贝尔铁佐 → 王者基多拉
    {'sid': 81101200, 'src_sid': 1101200, 'card': 10924120, 'src_res': 109241202, 'dst_res': 109241200,
     'label': '王者基多拉（国际服联动）', 'bgm': ('mx_GZ_MT02', 'mx_M30')},
]
# CardResourceMaster 里照搬风格的列：25～37 立绘在卡框里的缩放/偏移（风格插画构图不同），51/52 卡被破坏时的特效和音效
# （王者基多拉是雷击，贝尔铁佐原本是斩击；用的是通用特效，替换时核对国服有这个特效才改）。
# 第 53 列国服四千多行一次都没用过（国际服王者基多拉为真），含义不明，不照搬
LAYOUT_COLS = list(range(25, 38)) + [51, 52]


def rename_objects(data, b, a):
    """rewrite_bundle 只改容器路径和包名；特效里根节点、动画片段、动画控制器自己的名字也带着风格资源编号，
    一并改成这张卡的（和国服原版特效一致，免得有代码按名字找）。"""
    from svwb_skinswap.core import _rename_raw_name
    env = UnityPy.load(data)
    n = 0
    for o in env.objects:
        tn = o.type.name
        if tn == 'GameObject':
            tt = o.read_typetree()
            if tok(b).search(tt.get('m_Name') or ''):
                tt['m_Name'] = rep(tt['m_Name'], b, a)
                o.save_typetree(tt)
                n += 1
        elif tn in ('AnimationClip', 'AnimatorController', 'Material'):
            nm = o.read().m_Name
            if tok(b).search(nm or ''):
                o.set_raw_data(_rename_raw_name(o.get_raw_data(), rep(nm, b, a)))
                n += 1
    return save_like(env, UnityPy.load(data).file) if n else data


def event_names(crm_row, pck_name):
    """这个包可能用到的事件名：资源表行里的语音列（逗号分隔）+ 「Play_<银行名>」（特效音效包）。"""
    names = set()
    for v in crm_row:
        if isinstance(v, str) and v.startswith('Play_'):
            names.update(x.strip() for x in v.split(',') if x.strip())
    names.add('Play_' + os.path.basename(pck_name)[:-4])
    return names


def convert_pck(data, name_b, name_a, b, a, names, ren=None):
    """风格的语音/音效包 → 这张卡的银行编号；事件按名字一一加别名（原名字也保留）。
    rewrite_pck 只认得常规台词名，_1_mode1、_3_sp 这类认不出时会按编号顺序硬配，可能配错台词。"""
    from svwb_skinswap import wwise
    pk = wwise.Pck(data)
    new_id = wwise.fnv1(os.path.basename(name_a)[:-4])
    total, hit, which = 0, 0, []
    for bk in pk.banks:
        have = set(wwise.bank_event_ids(bk['payload']))
        total += len(have)
        aliases = {}
        for n in sorted(names):
            if wwise.fnv1(n) in have:
                nn = ren(n) if ren else rep(n, b, a)
                aliases[wwise.fnv1(nn)] = wwise.fnv1(n)
                which.append(nn)
        hit += len(aliases)
        bk['id'] = new_id
        bk['payload'] = wwise.rewrite_bank(bk['payload'], new_id, aliases)
    return pk.build(), (total, hit, ', '.join(which))


def main():
    game = sys.argv[1]
    out_zip = sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE, '..', 'svwb_skinswap', 'data', 'xstyles.zip')
    sw = SkinSwapper(game, os.path.join(os.environ.get('LOCALAPPDATA', '.'), 'SVWBSkinSwap'), log=lambda *a, **k: None)
    if not sw.is_intl():
        raise SystemExit('请给国际服的游戏目录')
    rows = sw._rows()
    mm = sw._master(rows)
    lab = {r[0]: r[1] for r in mm.table('MasterTextLabel')}
    crm = {r[0]: r for r in mm.table('CardResourceMaster')}
    cmt = {r[0]: r for r in mm.table('CardMaster')}
    deps = sw._deps()
    csr = mm.table('CardStyleResource')

    def plain(n):
        r = rows.get(n)
        if not r:
            return None
        p = sw._path(r['h'])
        if not os.path.isfile(p):
            return None
        d = gamefs.FS.read(p)
        return d if n.endswith('.pck') else xor_file(d, r['e'])

    index = {'ver': 1, 'styles': []}
    members = {}
    for st in STYLES:
        s0, d0, card = st['src_res'], st['dst_res'], st['card']
        pre = f'{st["sid"]}/'
        files = []

        def add(dst, data, kind):
            m = pre + re.sub(r'[^A-Za-z0-9_.()-]+', '_', dst)
            members[m] = data
            ent = {'name': dst, 'member': m, 'kind': kind}
            if kind == 'bundle':
                ent['cab'] = bundle_cabs(data)
            files.append(ent)
            print(f'  {dst}  ({len(data) >> 10} KB)', flush=True)

        def src_tex(n):
            d = plain(n)
            if d is None:
                raise SystemExit(f'国际服还没下载 {n}，先在游戏里看一次这个风格')
            env = UnityPy.load(d)
            return next(o.read() for o in env.objects if o.type.name == 'Texture2D')

        def put(dst, src_t):
            """国服（=国际服原卡）的 dst 包，换上 src_t 的图像（None = 全透明）。"""
            base = plain(dst)
            if base is None:
                print(f'  （国际服里没有 {dst}，跳过）')
                return
            env = UnityPy.load(base)
            t = next(o.read() for o in env.objects if o.type.name == 'Texture2D')
            sd = t.m_StreamData
            raw = src_t.image_data if src_t is not None else None
            same = (src_t is not None and (src_t.m_Width, src_t.m_Height, int(src_t.m_TextureFormat), src_t.m_MipCount)
                    == (t.m_Width, t.m_Height, int(t.m_TextureFormat), t.m_MipCount)
                    and sd and sd.path and sd.size == len(raw))
            if same:
                bufs = texfit._resS_bufs(env)
                node = texfit._node_name(sd.path)
                bufs[node][sd.offset:sd.offset + sd.size] = raw        # 原始压缩数据直接拷：同尺寸同格式，画质无损
                texfit._put_resS(env, bufs)
            else:
                img = src_t.image.convert('RGBA') if src_t is not None else Image.new('RGBA', (t.m_Width, t.m_Height), (0, 0, 0, 0))
                classic._set_textures(env, [(t, img, False)])
            add(dst, save_like(env, UnityPy.load(base).file), 'bundle')

        print(f'== 风格 {st["src_sid"]} → 卡 {card}（{st["label"]}）')
        for k in (0, 1):                                        # 0 = 未进化，1 = 进化后
            s, d = s0 + k, d0 + k
            if TEX + str(s) not in rows:
                continue
            main_t = src_tex(TEX + str(s))
            put(TEX + str(d), main_t)
            put(TEX + f'{d}_back', main_t)
            put(TEX + f'{d}_front', None)
            low_t = src_tex(f'Card/MaterialsLow/{s}_M')
            put(f'Card/MaterialsLow/{d}_M', low_t)
            put(f'Card/MaterialsLow/{d}_4_M', low_t)
            put(f'Card/MaterialsLow/{d}_3_M', None)
            put(f'Card/Header/log_{d}', src_tex(f'Card/Header/log_{s}'))
            if k == 0:
                th = main_t.image.convert('RGB')
                th.thumbnail((300, 300))
                b = io.BytesIO()
                th.save(b, 'PNG')
                members[pre + 'thumb.png'] = b.getvalue()
        # 闪卡材质（2026-12-09 用户截图：手机上闪卡版王者基多拉是一片暗绿色）。国服闪卡材质是给原卡做的，叠好几层
        # 原卡的前景、光效、遮罩，盖在新插画上就花了。国际服这个风格有自己的闪卡材质（风格行里闪卡那张的资源），
        # 放进国服闪卡材质的位置：外部引用的闪卡通用贴图、着色器包两服同名；引用的风格插画包改指国服这张卡的插画包
        foil_card = next((c for c, r in cmt.items() if r[6] == card and r[5] == 1 and str(c)[0] == '1'), None)
        sfoil = next((r[2] for r in csr if r[0] == st['src_sid'] and r[1] == foil_card), None)
        dfoil = cmt[foil_card][2] if foil_card else None
        for k in ((0, 1) if sfoil and dfoil else ()):
            n_src, n_dst = f'Card/Materials/{sfoil + k}_M', f'Card/Materials/{dfoil + k}_M'
            data, base = plain(n_src), plain(n_dst)
            if data is None or base is None:
                print(f'  （没有 {n_src} 或 {n_dst}，跳过闪卡材质）')
                continue
            cab_map = dict(zip(bundle_cabs(data), bundle_cabs(base)))
            tex_s, tex_d = plain(TEX + str(s0 + k)), plain(TEX + str(d0 + k))
            if tex_s and tex_d:
                cab_map.update(zip(bundle_cabs(tex_s), bundle_cabs(tex_d)))
            out = rename_objects(rewrite_bundle(data, sfoil + k, dfoil + k, cab_map), sfoil + k, dfoil + k)
            add(n_dst, save_like(UnityPy.load(out), UnityPy.load(base).file), 'bundle')
            # 它依赖的闪卡通用贴图包（Card/Common/Foil/Textures/…）：国服原闪卡材质的依赖清单里没有的，游戏不会加载，
            # 替换时工具从游戏里读出来并进材质包（core._xstyle_files，和卡背的共享包一样）
            files[-1]['deps'] = sorted(d for d in deps.get(n_src, ()) if d.startswith('Card/Common/'))
        # 特效、音效：名字里的风格资源编号 → 卡编号
        for n in sorted(rows):
            if not tok(s0).search(n) or not (n.startswith('Battle/Effect/Prefab/') or n.startswith('sound/')):
                continue
            dst = rep(n, s0, card)
            if 'English(US)' in n:
                continue                                         # 国服没有英文语音包
            data = plain(n)
            if data is None:
                raise SystemExit(f'国际服还没下载 {n}')
            if n.endswith('.pck'):
                out, s_ = convert_pck(data, n, dst, s0, card, event_names(crm[s0], n))
                add(dst.split('/Windows/', 1)[-1] if '/Windows/' in dst else dst, out, 'pck')
                files[-1]['name'] = dst
                print(f'    事件 {s_[0]}，按名字对上 {s_[1]}：{s_[2]}')
            else:
                base = plain(dst)
                if base is None:
                    print(f'  （国际服里没有 {dst}，这张卡原本没这个特效，跳过）')
                    continue
                cab_map = dict(zip(bundle_cabs(data), bundle_cabs(base)))
                out = rename_objects(rewrite_bundle(data, s0, card, cab_map), s0, card)
                env_o = UnityPy.load(out)
                add(dst, save_like(env_o, UnityPy.load(base).file), 'bundle')
        bgm = None
        if st.get('bgm'):
            src_b, slot = st['bgm']
            n_src, n_dst = f'sound/Windows/m/{src_b}.pck', f'sound/Windows/m/{slot}.pck'
            data = plain(n_src)
            if data is None:
                raise SystemExit(f'国际服还没下载 {n_src}')
            from svwb_skinswap import wwise as _ww
            slot_data = plain(n_dst)
            if slot_data is None or _ww.fnv1(f'Play_{slot}') not in [e for b_ in _ww.Pck(slot_data).banks
                                                                   for e in _ww.bank_event_ids(b_['payload'])]:
                raise SystemExit(f'借用的音乐位置 {slot} 原版事件名不是 Play_{slot}（游戏查不到名字就不加载），换一个')
            out, s_ = convert_pck(data, n_src, n_dst, None, None, {f'Play_{src_b}'},
                                  ren=lambda n_, a_=src_b, b_=slot: n_.replace(a_, b_))
            add(n_dst, out, 'pck')
            print(f'    背景音乐 {src_b} → {slot}：事件 {s_[0]}，按名字对上 {s_[1]}：{s_[2]}')
            bgm = slot
        # 卡名、风味文字（风格文本 = 原 key 加 _<风格文本编号末位>，哥斯拉是 _2）
        suf = '_' + str(s0)[-1]
        labels = {}
        for k_, v in lab.items():
            m = re.match(rf'^((?:CN|FT|SN|ET|CNE)_{card}(?:_\d+)?){re.escape(suf)}(_ENG)?$', k_)
            if m and isinstance(v, str):
                labels[m.group(1) + (m.group(2) or '')] = v
        layout = {str(i): crm[s0][i] for i in LAYOUT_COLS}
        index['styles'].append({'sid': st['sid'], 'srcSid': st['src_sid'], 'card': card, 'label': st['label'],
                                'name': labels.get(f'CN_{card}') or st['label'], 'dstRes': d0, 'srcRes': s0,
                                'layout': layout, 'labels': labels, 'files': files, 'thumb': pre + 'thumb.png',
                                'bgm': bgm})
        print('  文字', labels)
    os.makedirs(os.path.dirname(os.path.abspath(out_zip)), exist_ok=True)
    with zipfile.ZipFile(out_zip, 'w', zipfile.ZIP_STORED) as z:
        z.writestr('index.json', json.dumps(index, ensure_ascii=False, indent=1))
        for m, data in members.items():
            z.writestr(m, data)
    print('写出', out_zip, os.path.getsize(out_zip) >> 10, 'KB')


if __name__ == '__main__':
    main()
