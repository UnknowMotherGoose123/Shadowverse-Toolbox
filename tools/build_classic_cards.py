"""把下载好的一代卡面原画和语音打成数据包（.svcards），给工具「卡牌定制 → 一代卡面」用。读取见 svwb_skinswap/cards1.py。

用法：python tools/build_classic_cards.py <图片目录> <cards.json> <输出.svcards> [语音目录]
图片目录：<卡号><0 进化前|1 进化后>.webp（848×1024）；cards.json：[{id, name, jp, cls, set, type, rar, cost, token}]。
语音目录：<卡号>_<编号>.mp3（编号见 svwb_skinswap/cardvoice.py）。图片和语音都已经压过，zip 里只存不压。缺进化前原画的卡不收，会列出来。
"""
import json
import os
import re
import sys
import time
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from svwb_skinswap.cards1 import KIND  # noqa: E402


def main(src, meta, out, voice=''):
    with open(meta, encoding='utf-8') as fp:
        cards = json.load(fp)
    items, miss, no_evo, n = [], [], [], 0
    lines = {}
    for fn in sorted(os.listdir(voice)) if voice else ():
        m = re.fullmatch(r'(\d{9})_(\w+)\.mp3', fn)
        if m:
            lines.setdefault(m[1], []).append(m[2])
    tmp = out + '.tmp'
    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_STORED) as zo:
        for c in cards:
            a, b = (os.path.join(src, f'{c["id"]}{k}.webp') for k in '01')
            if not os.path.isfile(a):
                miss.append(f'{c["id"]} {c["name"]}')
                continue
            zo.write(a, f'img/{c["id"]}0.webp')
            n += 1
            evo = os.path.isfile(b)
            if evo:
                zo.write(b, f'img/{c["id"]}1.webp')
                n += 1
            elif c['type'] == 1:
                no_evo.append(f'{c["id"]} {c["name"]}')
            items.append({**c, 'evo': evo})
            if lines.get(str(c['id'])):
                items[-1]['voice'] = lines[str(c['id'])]
                for k in lines[str(c['id'])]:
                    zo.write(os.path.join(voice, f'{c["id"]}_{k}.mp3'), f'voice/{c["id"]}_{k}.mp3')
        zo.writestr('pack.json', json.dumps({'kind': KIND, 'made': time.strftime('%Y-%m-%d %H:%M:%S'), 'cards': items},
                                            ensure_ascii=False), zipfile.ZIP_DEFLATED)
    os.replace(tmp, out)
    print(f'写好 {out}：{len(items)} 张卡、{n} 张图、{sum(len(x.get("voice") or ()) for x in items)} 段语音，{os.path.getsize(out) >> 20} MB')
    print(f'缺原画没收 {len(miss)} 张：', '、'.join(miss))
    print(f'随从缺进化图 {len(no_evo)} 张：', '、'.join(no_evo))


if __name__ == '__main__':
    main(*sys.argv[1:])
