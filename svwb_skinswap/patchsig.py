"""更新包的作者签名：认得出更新包是不是作者打的（Ed25519，RFC 8032）。

更新包里每个文件的 SHA-256 写在 patch.json 里，只能查出文件损坏：别人改了代码，顺手把 SHA-256 重算一遍就对上了。
所以打包时再用作者的私钥给 patch.json 签名（sign 这一项），工具里只有公钥，能核对、不能冒充。

私钥不在仓库里：发版时从环境变量 SVTOOLBOX_PATCH_KEY 读（GitHub 仓库的 Secrets），见 tools/patch_key.py。
只用标准库：更新包装在旧的 exe / App 里时，外壳没有新的第三方库可用。运算不防时间侧信道，所以只在打包的电脑上签名。
"""
import hashlib
import json

# 认可的公钥（十六进制）。换密钥时先发一版同时写着新旧两把的（这一版仍用旧私钥签），等大家都升级了再去掉旧的
PATCH_KEYS = ('91af8dfaf30f7925eafb6c9a5684580a939c8277e1df9ea699f1ff691e4846e4',)

_P = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493
_D = -121665 * pow(121666, -1, _P) % _P
_I = pow(2, (_P - 1) // 4, _P)
_ZERO = (0, 1, 1, 0)


def _add(p, q):
    a, b = (p[1] - p[0]) * (q[1] - q[0]) % _P, (p[1] + p[0]) * (q[1] + q[0]) % _P
    c, d = 2 * p[3] * q[3] * _D % _P, 2 * p[2] * q[2] % _P
    e, f, g, h = b - a, d - c, d + c, b + a
    return e * f % _P, g * h % _P, f * g % _P, e * h % _P


def _mul(n, p):
    q = _ZERO
    while n:
        if n & 1:
            q = _add(q, p)
        p, n = _add(p, p), n >> 1
    return q


def _same(p, q):
    return (p[0] * q[2] - q[0] * p[2]) % _P == 0 and (p[1] * q[2] - q[1] * p[2]) % _P == 0


def _x(y, sign):
    if y >= _P:
        return None
    x2 = (y * y - 1) * pow(_D * y * y + 1, -1, _P) % _P
    if not x2:
        return None if sign else 0
    x = pow(x2, (_P + 3) // 8, _P)
    if (x * x - x2) % _P:
        x = x * _I % _P
    if (x * x - x2) % _P:
        return None
    return _P - x if x & 1 != sign else x


def _pack(p):
    z = pow(p[2], -1, _P)
    return (p[1] * z % _P | (p[0] * z % _P & 1) << 255).to_bytes(32, 'little')


def _unpack(b):
    n = int.from_bytes(b, 'little')
    y = n & (1 << 255) - 1
    x = _x(y, n >> 255)
    return None if x is None else (x, y, 1, x * y % _P)


_BY = 4 * pow(5, -1, _P) % _P
_BX = _x(_BY, 0)
_B = (_BX, _BY, 1, _BX * _BY % _P)


def _hash(*parts):
    return int.from_bytes(hashlib.sha512(b''.join(parts)).digest(), 'little') % _L


def _secret(seed):
    if len(seed) != 32:
        raise ValueError('私钥应该是 32 字节')
    h = hashlib.sha512(seed).digest()
    return int.from_bytes(h[:32], 'little') & (1 << 254) - 8 | 1 << 254, h[32:]


def public_key(seed):
    return _pack(_mul(_secret(seed)[0], _B))


def sign(seed, msg):
    a, prefix = _secret(seed)
    pub = _pack(_mul(a, _B))
    r = _hash(prefix, msg)
    rb = _pack(_mul(r, _B))
    return rb + ((r + _hash(rb, pub, msg) * a) % _L).to_bytes(32, 'little')


def verify(pub, msg, sig):
    if len(pub) != 32 or len(sig) != 64:
        return False
    a, r, s = _unpack(pub), _unpack(sig[:32]), int.from_bytes(sig[32:], 'little')
    if a is None or r is None or s >= _L:
        return False
    return _same(_mul(s, _B), _add(r, _mul(_hash(sig[:32], pub, msg), a)))


# ------------------------------------------------------------ patch.json
def message(man):
    """签名的内容：patch.json 除 sign 以外的全部（版本、构建号、平台、每个文件的 SHA-256）。"""
    body = {k: v for k, v in man.items() if k != 'sign'}
    return b'svtoolbox-patch-1\n' + json.dumps(body, sort_keys=True, separators=(',', ':')).encode()


def sign_manifest(man, seed):
    man['sign'] = sign(seed, message(man)).hex()


def check_manifest(man, keys=None):
    """'ok' 作者签的 / 'none' 没有签名 / 'bad' 签名对不上（被改过，或者是别人签的）。"""
    if not man.get('sign'):
        return 'none'
    try:
        sig = bytes.fromhex(str(man['sign']))
    except ValueError:
        return 'bad'
    msg = message(man)
    return 'ok' if any(verify(bytes.fromhex(k), msg, sig) for k in (PATCH_KEYS if keys is None else keys)) else 'bad'
