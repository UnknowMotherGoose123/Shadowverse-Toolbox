"""一代卡面数据包（.svcards，tools/build_classic_cards.py 生成）的读取。

2026-12-22 用户要求「把一代的所有卡面做成卡面替换的数据包」。数据包只当图库用：在「自定义卡面」里选一张一代卡面，
后端把图取出来存成自定义卡面的图片，后面的替换、还原、存配置都走自定义卡面原来的流程。

游戏里的卡图是把 848×1024 的原画压扁成方形存的（两代共用原画的卡逐张比过，压扁后和官方贴图一致，裁切的对不上），
所以取图时直接压成 1024×1024。牌组横条不能从压扁的图上裁，另外按官方的样子生成，见 header_image（自己上传的图也用它）。
"""
import io
import json
import os
import re
import threading
import zipfile

KIND = 'sv1-cards'
EXT = '.svcards'
ART = (848, 1024)              # 原画比例
TEX = (1024, 1024)             # 存成自定义卡面图片的尺寸（和游戏里的卡图一样是压扁的方图）
KEY_RE = re.compile(r'\d{9}[01]')


class CardPack:
    """一代卡面数据包（zip）：pack.json + img/<卡号><0 进化前|1 进化后>.webp + voice/<卡号>_<编号>.mp3（编号见 cardvoice.py，
    早先做的数据包没有语音）。读文件加锁：zipfile 对象不能多线程同时读。"""

    def __init__(self, path):
        self.path = path
        self._zf = zipfile.ZipFile(path)
        self._lock = threading.Lock()
        try:
            self.meta = json.loads(self._zf.read('pack.json').decode('utf-8'))
            if self.meta.get('kind') != KIND:
                raise ValueError('不是一代卡面数据包')
            self.items = {str(x['id']): x for x in self.meta['cards']}
        except Exception:
            self._zf.close()
            raise
        st = os.stat(path)
        self.ident = f'{st.st_size}-{int(st.st_mtime)}'
        self.voiced = sum(1 for x in self.items.values() if x.get('voice'))

    def has(self, key):
        """key = 9 位卡号 + 0（进化前）/ 1（进化后）。"""
        key = str(key)
        it = self.items.get(key[:9]) if KEY_RE.fullmatch(key) else None
        return bool(it and (key[9] == '0' or it.get('evo')))

    def _img(self, key):
        from PIL import Image
        with self._lock:
            data = self._zf.read(f'img/{key}.webp')
        im = Image.open(io.BytesIO(data))
        im.load()
        return im.convert('RGB')

    def texture(self, key):
        """可以直接当自定义卡面用的方图（PIL RGB）。"""
        from PIL import Image
        return self._img(key).resize(TEX, Image.LANCZOS)

    def thumb(self, key):
        """列表里的小图（JPEG 字节）。"""
        from PIL import Image
        im = self._img(key)
        im.thumbnail((212, 256), Image.BILINEAR)
        buf = io.BytesIO()
        im.save(buf, 'JPEG', quality=85)
        return buf.getvalue()

    def voices(self, cid):
        """这张一代卡的日语语音 {编号: mp3 字节}，没有返回空。"""
        cid = str(cid)
        keys = (self.items.get(cid) or {}).get('voice') or []
        with self._lock:
            return {k: self._zf.read(f'voice/{cid}_{k}.mp3') for k in keys}

    def close(self):
        try:
            self._zf.close()
        except Exception:
            pass  # 关文件失败没有影响


def header_image(im):
    """用卡面图生成牌组横条（512×128，带透明）：照官方的样子，左边留空放卡名，右边淡入一块正常比例的画。
    im 可以是压扁的方图，也可以是 848:1024 的图，都按整张卡面处理。"""
    from PIL import Image
    w, h, left, fade = 512, 128, 240, 64
    art = im.resize(ART, Image.LANCZOS)
    if art.mode == 'RGBA':                       # 上传的图可能带透明：垫黑底，不然会露出透明处的杂色
        art = Image.alpha_composite(Image.new('RGBA', ART, (0, 0, 0, 255)), art)
    art = art.convert('RGB')
    cw = 680
    ch = round(cw * h / (w - left))
    x, y = (ART[0] - cw) // 2, 80         # 比过几十张随从：从 80 开始取，脸基本都在里面
    part = art.crop((x, y, x + cw, y + ch)).resize((w - left, h), Image.LANCZOS)
    mask = Image.new('L', (w - left, 1), 255)
    mask.putdata([min(255, i * 255 // fade) for i in range(w - left)])
    part.putalpha(mask.resize((w - left, h)))
    out = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    out.paste(part, (left, 0))
    return out
