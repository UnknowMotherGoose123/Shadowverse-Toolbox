#!/usr/bin/env python3
"""更新包签名用的密钥（svwb_skinswap/patchsig.py）。

    python tools/patch_key.py new     生成一把新的，私钥存到仓库外面，屏幕上只显示公钥（要写进 patchsig.PATCH_KEYS）
    python tools/patch_key.py check   看现在能不能签名、和工具里的公钥对不对得上（发版流程第一步就跑它）

私钥从环境变量 SVTOOLBOX_PATCH_KEY 读；没有就读 SVTOOLBOX_PATCH_KEY_FILE 指的文件，默认 E:\\AndroidDev\\keystore\\patch_sign.key。
GitHub 上打包要把同一把私钥放进仓库的 Settings → Secrets and variables → Actions，名字就叫 SVTOOLBOX_PATCH_KEY。

私钥丢了，已经装出去的工具（2.6.8 之后的版本）就再也装不上新的更新包：拖进来安装的必须有这把私钥的签名；在线更新虽然收
没有签名的包，但只要带了签名就必须对得上，换一把新私钥签的包也会报「作者签名对不上」。没有私钥时，打标签发版会直接失败。
到那时只能换新密钥、发一版不附更新包的 Release：电脑版会改为下载完整 exe，手机版要手动下载新 APK。
所以一定要另外备份一份；绝不能提交或发给别人。
没丢、只是想换密钥：先把新公钥加进 patchsig.PATCH_KEYS，这一版仍用旧私钥签；等大家都升级了，再改用新私钥签。
"""
import os
import secrets
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from svwb_skinswap import patchsig  # noqa: E402

KEY_FILE = os.environ.get('SVTOOLBOX_PATCH_KEY_FILE') or r'E:\AndroidDev\keystore\patch_sign.key'


def load():
    """私钥（32 字节）；没有返回 None；有但不能用抛 SystemExit（报错里不带私钥内容）。"""
    text = os.environ.get('SVTOOLBOX_PATCH_KEY', '').strip()
    if not text and os.path.isfile(KEY_FILE):
        with open(KEY_FILE, encoding='ascii') as fp:
            text = fp.read().strip()
    if not text:
        return None
    try:
        seed = bytes.fromhex(text)
        pub = patchsig.public_key(seed).hex()
    except ValueError:
        raise SystemExit('更新包的签名私钥格式不对：应该是 64 个十六进制字符') from None
    if pub not in patchsig.PATCH_KEYS:
        raise SystemExit('更新包的签名私钥和工具里的公钥（patchsig.PATCH_KEYS）对不上')
    return seed


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ''
    if cmd == 'new':
        if os.path.exists(KEY_FILE):
            raise SystemExit(f'{KEY_FILE} 已经有了，不覆盖')
        seed = secrets.token_bytes(32)
        os.makedirs(os.path.dirname(KEY_FILE), exist_ok=True)
        with open(KEY_FILE, 'x', encoding='ascii', newline='') as fp:
            fp.write(seed.hex())
        print(f'私钥存在 {KEY_FILE}\n公钥：{patchsig.public_key(seed).hex()}')
    elif cmd == 'check':
        if load() is None:
            raise SystemExit('没有更新包的签名私钥：要把它放进 GitHub 仓库的 Settings → Secrets and variables → Actions，'
                             '名字是 SVTOOLBOX_PATCH_KEY')
        print('签名私钥能用，和工具里的公钥对得上')
    else:
        raise SystemExit(__doc__)


if __name__ == '__main__':
    main()
