"""导出日志和体检报告时遮掉个人信息：报告会发给作者，也可能贴到公开的 Issue 上。

只处理导出的那一份，电脑上的日志原样保留。遮掉：Windows 用户名、电脑名、玩家编号、昵称、登录凭证、邮箱。
游戏每次登录会在自己的日志里写一行「SetUserInfo - …uid:…,userName:…」；先从里面学到编号和昵称，再把别处出现的也遮掉。
保留游戏目录、皮肤和卡牌编号、版本号：查问题要用。
"""
import os
import re

_PUBLIC = r'(?:Public|Default|All Users)(?=[\\/"\'\s]|$)'
_FIELD = r'\\*["\']?[ \t]*[:=][ \t]*\\*["\']?'            # 引号前可能有反斜杠：JSON 里再套一层 JSON
_ID = re.compile(r'(?i)(?<![a-z0-9])((?:uid|user_?id|viewer_?id|role_?id|player_?id|account_?id|open_?id|udid|device_?id|oaid|imei)'
                 + _FIELD + r')([\w-]{5,})')
_NAME = re.compile(r'(?i)(?<![a-z0-9])((?:user|nick|player|role|viewer)_?name' + _FIELD + r')([^,"\'\r\n}&\\]+)')
_USER = re.compile(r'(SetUserInfo[^\r\n]{0,400}?userName:)([^\r\n]+)')       # 登录那一行：昵称在最后，里面可能有 , & 引号
_ROLE = re.compile(r'(?m)^([ \t-]*(?:RoleName|OnCreateRole)[ \t]+)(\S[^\r\n]*)')         # 游戏日志里的「------ RoleName 昵称」，没有冒号
_SECRET = re.compile(r'(?i)((?:token|passw(?:or)?d|session_?(?:id|key)|cookie|ticket|secret)' + _FIELD + r'(?:bearer[ \t]+)?)([^\s,"\'&;<\\]{6,})')
# 只从一串字符的开头起算、长度封顶：不然遇到很长的一行（没换行的 JSON、base64）时，每个字符都要往后找一遍 @，
# 10 万字要半分钟
_MAIL = re.compile(r'(?<![A-Za-z0-9_.+%-])[A-Za-z0-9_.+%-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63}){0,6}'
                   r'\.[A-Za-z]{2,24}(?![A-Za-z0-9-])')         # 不用 \w：它包含汉字，邮箱后面直接跟中文就认不出


class Scrubber:
    """用法：先对每份文字 learn，再逐份 clean。"""

    def __init__(self, home=None, host=None):
        home = home or (os.path.expanduser('~') if os.name == 'nt' else '')      # 手机上没有用户名这回事
        parts = [re.escape(x) for x in re.split(r'[\\/]+', home) if x]
        # 这台电脑的用户目录整个认（用户名里可能有空格，也可能不在 Users 下面）；别的按 Users\名字\ 认
        self._home = re.compile(r'(?i)(' + r'[\\/]+'.join(parts[:-1]) + r'[\\/]+)' + parts[-1] + r'(?![^\\/\s"\'<>|:*?,;)\]])') \
            if len(parts) > 1 else None
        self._users = re.compile(r'(?i)((?<![\\/])[\\/]+Users[\\/]+)(?!' + _PUBLIC + r')[^\\/\s"\'<>|:*?,;)\]]+')
        host = os.environ.get('COMPUTERNAME', '') if host is None else host
        self._host = re.compile(r'(?i)(?<![\w-])' + re.escape(host) + r'(?![\w-])') if len(host) >= 4 else None
        self._known = {}

    def learn(self, text):
        for _k, v in _ID.findall(text):
            if re.fullmatch(r'\d{6,}', v):
                self._known[v] = '<玩家编号>'
        for _k, v in _USER.findall(text) + _NAME.findall(_USER.sub('', text)) + _ROLE.findall(text):
            v = v.strip()
            if v.isdigit() and len(v) < 6:
                continue            # 昵称是「12」这种短数字：到处替换会把时间、皮肤编号也改掉，写着昵称的那几行另有规则遮
            if len(v) >= 2 and not v.startswith('<') and v.lower() not in ('null', 'none', 'true', 'false'):
                self._known[v] = '<昵称>'

    def clean(self, text):
        if self._home:
            text = self._home.sub(r'\1<用户名>', text)
        text = self._users.sub(r'\1<用户名>', text)
        text = _ID.sub(r'\1<玩家编号>', text)
        text = _SECRET.sub(r'\1<已遮掉>', text)
        text = _MAIL.sub('<邮箱>', text)
        text = _USER.sub(r'\1<昵称>', text)
        text = _ROLE.sub(r'\1<昵称>', text)
        for v in sorted(self._known, key=len, reverse=True):
            # 数字和英文昵称要整个对上，不然昵称叫 Bat 会把 Battle 也改掉
            if v.isascii():
                text = re.sub(r'(?<![A-Za-z0-9_])' + re.escape(v) + r'(?![A-Za-z0-9_])', self._known[v], text)
            else:
                text = text.replace(v, self._known[v])
        text = _NAME.sub(r'\1<昵称>', text)          # 放在整个昵称换完之后：昵称里有 & 或引号时这条只认得到前半截
        if self._host:
            text = self._host.sub('<电脑名>', text)
        return text


def scrub(text):
    s = Scrubber()
    s.learn(text)
    return s.clean(text)
