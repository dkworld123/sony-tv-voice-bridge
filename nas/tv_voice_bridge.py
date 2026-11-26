#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
电视语音桥：电视端的语音指令 -> 在 Music Assistant 曲库里找 -> 让飞傲播放

两条输入通道：
  1. /voice?q=...  HTTP 入口（电视端 App 接管语音键后直接 POST 过来，最快最准）
  2. adb logcat 旁听百度识别结果（兜底：没接管语音键时也能用）

检索能力：
  - 方言口语归一（四川话/湖北话/东北话等的动词、语气词）
  - 普通话 + 拼音双路匹配，拼音按南方口音折叠（zh/z、ch/c、sh/s、n/l、ing/in、eng/en），
    所以「周杰轮」「情花瓷」这类同音字也能命中
  - 歌手+歌名联合匹配（「周杰伦的晴天」「晴天 周杰伦」都只出周杰伦那一版）
"""
try:
    import fcntl
except ImportError:      # Windows 上没有 fcntl（只影响单实例锁，Linux 正常）
    fcntl = None
import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from difflib import SequenceMatcher
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "libs"))
try:
    from pypinyin import lazy_pinyin
except Exception:                                    # 没装拼音库也能跑，只是少了同音字能力
    lazy_pinyin = None

# ---------------- 配置 ----------------
# 优先级：环境变量 > 同目录 config.json > 这里的默认值
# 复制 config.example.json 成 config.json 再改成你自己的即可。
_DEFAULT_CFG = {
    "device": "192.168.31.38:5555",                          # 电视无线调试地址
    "ha_url": "http://127.0.0.1:8123",                       # Home Assistant
    "ha_user": "YOUR_HA_USER",
    "ha_password": "YOUR_HA_PASSWORD",
    "music_db": "/vol1/docker/music-assistant/library.db",   # Music Assistant 曲库
    "player": "media_player.fiio_sr11_2",                    # 目标播放器实体
    "http_port": 8971,
}

_ENV_MAP = (
    ("device", "TV_DEVICE"),
    ("ha_url", "HA_URL"),
    ("ha_user", "HA_USER"),
    ("ha_password", "HA_PASSWORD"),
    ("music_db", "MA_DB"),
    ("player", "MA_PLAYER"),
    ("http_port", "BRIDGE_PORT"),
)


def _load_cfg():
    cfg = dict(_DEFAULT_CFG)
    try:
        with open(os.path.join(HERE, "config.json"), encoding="utf-8") as f:
            cfg.update(json.load(f))
    except (OSError, ValueError):
        pass
    for key, env in _ENV_MAP:
        v = os.environ.get(env)
        if v:
            cfg[key] = int(v) if key == "http_port" else v
    return cfg


CFG = _load_cfg()

ADB = os.path.join(HERE, "adb")
ADBHOME = HERE
DEVICE = CFG["device"]
HA = CFG["ha_url"].rstrip("/")
HA_USER = CFG["ha_user"]
HA_PWD = CFG["ha_password"]
TOKEN_FILE = os.path.join(ADBHOME, "ha_refresh.json")
LOG_FILE = os.path.join(ADBHOME, "tv_voice_bridge.log")

MUSIC_DB = CFG["music_db"]
PLAYER = CFG["player"]
HTTP_PORT = CFG["http_port"]
LOCK_FILE = os.path.join(ADBHOME, "bridge.lock")

DEDUP_SEC = 8.0          # 同一句话去重窗口（两条通道会重复上报）
ANY_DEDUP_SEC = 3.0      # 任何指令的最小间隔，防两路各触发一次
CTRL_DEDUP_SEC = 1.2     # 切歌的防抖窗口（要允许用户连说两次"下一首"）
LIB_TTL = 90.0           # 曲库索引缓存时间
# --------------------------------------

os.environ["HOME"] = ADBHOME


def log(msg):
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + msg
    print(line, flush=True)
    try:
        if os.path.getsize(LOG_FILE) > 2 * 1024 * 1024:
            os.replace(LOG_FILE, LOG_FILE + ".1")
    except OSError:
        pass
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


# ---------------- HA 认证 ----------------
class HAClient:
    def __init__(self):
        self.access = None
        self.refresh = None
        self.expire = 0
        self._lock = threading.Lock()
        self._load()

    def _load(self):
        try:
            with open(TOKEN_FILE, encoding="utf-8") as f:
                self.refresh = json.load(f).get("refresh_token")
        except (OSError, ValueError):
            pass

    def _save(self):
        tmp = TOKEN_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"refresh_token": self.refresh}, f)
        os.replace(tmp, TOKEN_FILE)
        os.chmod(TOKEN_FILE, 0o600)

    def _token_request(self, payload):
        body = urllib.parse.urlencode(payload).encode()
        req = urllib.request.Request(
            HA + "/auth/token", data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST")
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode())

    def _store(self, tok):
        self.access = tok["access_token"]
        self.refresh = tok.get("refresh_token", self.refresh)
        self.expire = time.time() + int(tok.get("expires_in", 1800)) - 120
        self._save()

    def _login(self):
        client_id = HA + "/"
        payload = {"client_id": client_id, "handler": ["homeassistant", None],
                   "redirect_uri": client_id, "type": "authorize"}
        req = urllib.request.Request(
            HA + "/auth/login_flow", data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=20) as r:
            flow_id = json.loads(r.read().decode())["flow_id"]

        payload = {"client_id": client_id, "username": HA_USER, "password": HA_PWD}
        req = urllib.request.Request(
            HA + f"/auth/login_flow/{flow_id}", data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=20) as r:
            code = json.loads(r.read().decode())["result"]

        self._store(self._token_request({
            "client_id": client_id, "grant_type": "authorization_code", "code": code}))
        log("HA 登录成功，refresh_token 已保存")

    def ensure(self, force=False):
        with self._lock:
            if self.access and not force and time.time() < self.expire:
                return self.access
            if self.refresh:
                try:
                    self._store(self._token_request({
                        "client_id": HA + "/", "grant_type": "refresh_token",
                        "refresh_token": self.refresh}))
                    return self.access
                except urllib.error.HTTPError as e:
                    log(f"refresh 失败 {e.code}，改用账号密码登录")
                except (urllib.error.URLError, OSError, ValueError) as e:
                    log(f"refresh 异常 {e}，改用账号密码登录")
            self._login()
            return self.access

    def call(self, method, path, payload=None, retry=True):
        data = json.dumps(payload).encode() if payload is not None else None
        hdr = {"Authorization": "Bearer " + self.ensure()}
        if data:
            hdr["Content-Type"] = "application/json"
        req = urllib.request.Request(HA + path, data=data, headers=hdr, method=method)
        try:
            with urllib.request.urlopen(req, timeout=25) as r:
                raw = r.read().decode()
                return r.status, (json.loads(raw) if raw.strip() else None)
        except urllib.error.HTTPError as e:
            if e.code == 401 and retry:
                self.ensure(force=True)
                return self.call(method, path, payload, retry=False)
            return e.code, e.read().decode()[:300]


ha = HAClient()


# ---------------- 拼音工具 ----------------
_LEAD_PAIRS = (("zh", "z"), ("ch", "c"), ("sh", "s"))


def _fold_syllable(sy):
    """把单音节按南方口音折叠，用于同音字/方言口音匹配"""
    s = sy.lower()
    for a, b in _LEAD_PAIRS:
        if s.startswith(a):
            s = b + s[len(a):]
            break
    if s.startswith("n"):
        s = "l" + s[1:]
    s = s.replace("ing", "in").replace("eng", "en")
    return s


def pyfold(text):
    """中文 -> 折叠后的无调拼音串；没有拼音库时返回空串"""
    if not lazy_pinyin or not text:
        return ""
    try:
        syl = lazy_pinyin(text)
    except Exception:
        return ""
    return "".join(_fold_syllable(x) for x in syl if x).replace(" ", "")


# ---------------- 曲库索引 ----------------
class Library:
    def __init__(self, path, ttl=LIB_TTL):
        self.path = path
        self.ttl = ttl
        self.loaded = 0.0
        self.artists = []      # [{id,name,py}]
        self.albums = []
        self.tracks = []       # [{id,name,py,artists:set}]
        self.artist_name = {}  # id -> name
        self._lock = threading.Lock()

    def ensure(self, force=False):
        with self._lock:
            if not force and self.tracks and time.time() - self.loaded < self.ttl:
                return True
            return self._load()

    def _load(self):
        """曲库读法（踩过的坑，别改）：
        - 不能用 sqlite3 backup API：MA 一直在写库，永远等不到读窗口，进程会挂死。
        - 不能用 mode=ro：WAL 库只读打开拿不到 -shm 写权限，必然 database is locked。
        - 正解 immutable=1：跳过加锁协商，实测 3ms 返回。代价是可能读到稍旧的数据。
        """
        t0 = time.time()
        try:
            con = sqlite3.connect(f"file:{self.path}?immutable=1", uri=True, timeout=5)
        except sqlite3.Error as e:
            log(f"打开曲库失败：{e}")
            return False
        try:
            cur = con.cursor()
            artist_name = {}
            artists = []
            for i, n in cur.execute("SELECT item_id, name FROM artists").fetchall():
                if not n:
                    continue
                artist_name[i] = n
                artists.append({"id": i, "name": n, "variants": _variants(n)})
            albums = [{"id": i, "name": n, "variants": _variants(n)}
                      for i, n in cur.execute("SELECT item_id, name FROM albums").fetchall() if n]
            tmap = {}
            for tid, aid in cur.execute("SELECT track_id, artist_id FROM track_artists").fetchall():
                tmap.setdefault(tid, set()).add(aid)
            tracks = []
            for i, n in cur.execute("SELECT item_id, name FROM tracks").fetchall():
                if not n:
                    continue
                tracks.append({"id": i, "name": n, "variants": _variants(n),
                               "artists": tmap.get(i, set())})
            self.artists = artists
            self.albums = albums
            self.tracks = tracks
            self.artist_name = artist_name
            self.loaded = time.time()
            log(f"曲库索引已加载：{len(tracks)} 首歌 / {len(artists)} 位歌手 / "
                f"{len(albums)} 张专辑（{int((time.time()-t0)*1000)}ms）")
            return True
        except sqlite3.Error as e:
            log(f"读取曲库出错：{e}")
            return bool(self.tracks)
        finally:
            con.close()

    def artist_tracks(self, artist_id):
        return [t for t in self.tracks if artist_id in t["artists"]]


lib = Library(MUSIC_DB)


# ---------------- 文本归一 ----------------
# 方言口头语：四川/重庆「整一首」「放一哈」，湖北「搞一首」「听哈子」，东北「整一个」「放一个」
LEAD_RE = re.compile(
    r"^(?:麻烦|帮我|帮忙|请你?|给我|跟我|再)?"
    r"(?:我要听|我想听|我要放|我想放|我要看|给我听|给我放|我来听|来听|"
    r"播放一首|播放一下|播放|放一首|放一下|放一个|放一哈|放哈子|放哈|放起|放起来|放个|放两首|"
    r"来一首|来一点|来点|来一个|来一哈|来一下|来一段|来段|来两首|来个|"
    r"听一首|听一下|听一哈|听哈子|听哈|听个|听点|听盘|听两首|"
    r"整一首|整一个|整一下|整点|整首|整段|整两首|整一哈|整个|整|"
    r"搞一首|搞一个|搞一下|搞点|搞哈子|搞哈|搞一哈|搞个|搞|"
    r"唱一首|唱一个|唱一下|唱段|唱个|唱|"
    r"开整|我要|我想|要|点)\s*")

TAIL_RE = re.compile(
    r"(?:这首歌|那首歌|的歌曲|的歌|歌曲|的音乐|音乐|的专辑|专辑|"
    r"呗|吧|嘛|噻|撒|哦|咯|咧|嘞|勒|啰|喔|噢|哒|哈子|哈儿|哈|一盘|"
    r"呀|啊|吖|喂|哦豁|一下|听听|听|儿)$")

# 句子里夹的口语/量词，做名字匹配前先剔掉
NOISE_RE = re.compile(
    r"(?:那首|这首|那个|这个|一首|一个|一张|一下|一点|那啥子|啥子|么事|么斯|"
    r"好听|经典|老歌|新歌|全部|所有|随便|的歌|歌曲)")

VIDEO_WORDS = ("电影", "电视剧", "视频", "动画", "综艺", "剧集", "直播",
               "频道", "新闻", "纪录片", "片源", "看点", "节目", "看看",
               "播放器", "音量", "声音", "字幕", "投屏")
MUSIC_WORDS = ("听", "歌", "音乐", "播放", "放", "来点", "唱", "曲", "专辑")

# ---- 播放控制（遥控器上那几个键能干的事）----
# 严格词：句子以它开头就算控制指令，后面跟什么都不管（"下一首周杰伦的" 也切）
# 软词：只有整句只剩语气词时才算，避免「换一首周杰伦的晴天」被当成切歌
CTRL_RULES = (
    # 动作, 严格前缀, 软词
    ("next", ("下一首", "下一曲", "下一首歌", "下一曲儿", "下一手", "下一只",
              "切歌", "跳过这首", "跳过这", "跳下一首", "放下一首", "来下一首",
              "next", "nextsong"),
             ("换一首", "换首歌", "换首", "换一个", "再来一首", "再来一个",
              "再来首", "下一个", "换一哈", "换一哈儿", "切一首")),
    ("prev", ("上一首", "上一曲", "上一首歌", "上一曲儿", "上一手", "上一只",
              "前一首", "回上一首", "返回上一首", "放上一首", "previous", "prev"),
             ("上一个", "往回切")),
    ("pause", ("暂停", "暂停播放", "停一下", "先停", "停一停", "别放了", "别唱了",
               "先歇会", "歇会儿"),
              ("停", "别放", "别唱")),
    ("resume", ("继续播放", "继续放", "继续播", "继续唱", "接着放", "接着播",
                "接着唱", "恢复播放", "往下放", "往下播"),
               ("继续", "接着", "恢复")),
    ("playpause", ("播放暂停", "暂停播放", "暂停和播放", "切换播放", "切换暂停"), ()),
    ("stop", ("停止播放", "停止", "关掉音乐", "关闭音乐", "关了音乐", "关音乐",
              "退出播放", "不听了", "别听了", "不想听了"), ()),
    ("restart", ("从头播放", "从头开始", "从头放", "从头来", "重播", "重新播放",
                 "重新放", "再来一遍", "再放一遍", "再唱一遍"),
                ("从头", "重来")),
    ("shuffle_on", ("随机播放", "随机模式", "打开随机", "开启随机"), ("随机",)),
    ("shuffle_off", ("关闭随机", "取消随机", "不要随机", "顺序播放"), ("不随机",)),
    ("repeat_on", ("单曲循环", "循环播放", "列表循环", "打开循环", "开启循环"), ("循环",)),
    ("repeat_off", ("关闭循环", "取消循环", "不要循环"), ()),
)
CTRL_TAILS = set("嘛噻撒吧呀啊哈呗咯咧嘞勒喔噢哦了呢的儿好么宝宝噻")

# 动作 -> HA 服务
CTRL_SERVICE = {
    "next": "media_next_track",
    "prev": "media_previous_track",
    "pause": "media_pause",
    "resume": "media_play",
    "playpause": "media_play_pause",
    "stop": "media_stop",
}
CTRL_CN = {
    "next": "下一首", "prev": "上一首", "pause": "暂停", "resume": "继续播放",
    "playpause": "播放/暂停切换", "stop": "停止", "restart": "从头播放",
    "shuffle_on": "随机播放", "shuffle_off": "关闭随机",
    "repeat_on": "循环播放", "repeat_off": "关闭循环",
}

TYPE_PRI = {"track": 3, "artist": 2, "album": 1}
TYPE_CN = {"track": "歌曲", "artist": "歌手", "album": "专辑"}

_PUNCT = "。，、！？!?,.;；:：\"'“”‘’（）()【】[]《》<>~·…—-－_/\\|@#￥$%^&*+="

# 名字里的括号后缀（"青花瓷 (Piano Ver.)" -> "青花瓷"），用于核心名匹配
RE_BRACKET = re.compile(r"[\(（\[【].*?[\)）\]】]")
RE_CJK = re.compile(r"[\u4e00-\u9fff]")


def normalize(raw):
    q = (raw or "").strip()
    for ch in _PUNCT:
        q = q.replace(ch, " ")
    q = re.sub(r"\s+", "", q)
    return q.strip()


def core_name(name):
    c = RE_BRACKET.sub("", name or "")
    c = re.sub(r"\s+", " ", c).strip(" -_·.")
    return c if c and c != name else ""


# 常见昵称/别名（方言口语里很常见），只在该目标歌手确实存在时才替换
ALIAS = {
    "周董": "周杰伦", "杰伦": "周杰伦", "周杰伦": "周杰伦",
    "JJ": "林俊杰", "俊杰": "林俊杰",
    "Eason": "陈奕迅", "奕迅": "陈奕迅",
    "GEM": "邓紫棋", "紫棋": "邓紫棋",
    "歌神": "张学友", "校长": "谭咏麟",
}


def strip_verbs(q):
    prev = None
    k = q
    for _ in range(3):
        prev = k
        k = LEAD_RE.sub("", k)
        k = TAIL_RE.sub("", k)
        if k == prev:
            break
    k = cleanup_edges(k)
    return k.strip()


def cleanup_edges(k):
    """剥掉残留的单字前缀/后缀（"放个七里香" -> "七里香"，"来一哈儿晴天" -> "晴天"）"""
    for _ in range(2):
        for pre in ("儿", "个", "的", "啊", "呀", "得"):
            if k.startswith(pre) and len(k) > len(pre) + 1:
                k = k[len(pre):]
        for suf in ("儿", "的", "个"):
            if k.endswith(suf) and len(k) > len(suf) + 1:
                k = k[:-len(suf)]
    return k


def _variants(name):
    """名字的可匹配形态：原名 + 去括号核心名（歌手的 "/" 组合名也拆开）"""
    out = [(name, pyfold(name))]
    c = core_name(name)
    if c:
        out.append((c, pyfold(c)))
    for part in re.split(r"[/、,&，]", name):
        part = part.strip()
        if len(part) >= 2 and part != name:
            out.append((part, pyfold(part)))
    return out


def score_name(variants, q, q_py):
    """名字与查询的匹配得分，0 表示不匹配。
    variants = [(原名或核心名, 折叠拼音), ...]"""
    if not q:
        return 0
    qq = q.lower()
    best = 0
    for nm, npy in variants:
        n = nm.lower()
        s = 0
        if n == qq:
            s = 100 if nm == variants[0][0] else 99      # 核心名算略低，原名优先
        elif n.startswith(qq):
            s = 88 if nm == variants[0][0] else 86
        elif qq in n:
            s = 74 if nm == variants[0][0] else 70
        elif npy and q_py:
            if npy == q_py:
                s = 90                                  # 同音字：周杰轮 / 情花瓷
            elif npy.startswith(q_py):
                s = 70
            elif q_py in npy:
                s = 60
            else:
                r = SequenceMatcher(None, npy, q_py).ratio()
                if r >= 0.86:
                    s = int(56 * r)                     # 方言口音的小偏差
        if not s:
            r = SequenceMatcher(None, n, qq).ratio()
            if r >= 0.8:
                s = int(50 * r)
        if s > best:
            best = s
    return best


def best_of(key, min_score):
    """在 曲目/歌手/专辑 里找最像 key 的条目"""
    q_py = pyfold(key)
    # 纯英文/数字的查询只认精确或前缀，否则 "来点music" 会撞上 "6th-Music"
    ascii_only = not RE_CJK.search(key)
    if ascii_only:
        min_score = max(min_score, 96)
    best = None
    for kind, items in (("track", lib.tracks), ("artist", lib.artists), ("album", lib.albums)):
        for it in items:
            s = score_name(it["variants"], key, q_py)
            if s < min_score or s <= 0:
                continue
            # 同分时：曲目优先、名字短的优先（更像精确命中）
            rank = (s, TYPE_PRI[kind], -len(it["name"]))
            if best is None or rank > best[0]:
                best = (rank, kind, it)
    return best


def find_artists(key, q_py, min_score=70):
    out = []
    for a in lib.artists:
        s = score_name(a["variants"], key, q_py)
        if s >= min_score:
            out.append((s, a))
    out.sort(key=lambda x: -(x[0] + (100 - len(x[1]["name"])) * 0.001))
    return out


def track_by_artist_title(artist_key, title_key):
    """歌手 + 歌名 联合匹配，返回 (uri, type, name) 或 None"""
    a_q = pyfold(artist_key)
    cands = find_artists(artist_key, a_q, 70)
    if not cands:
        return None
    if not title_key:
        s, a = cands[0]
        if s >= 84:
            return f"library://artist/{a['id']}", "artist", a["name"]
        return None

    t_q = pyfold(title_key)
    best = None
    for a_s, a in cands:
        for t in lib.artist_tracks(a["id"]):
            t_s = score_name(t["variants"], title_key, t_q)
            if t_s < 80:                       # 歌名必须真的对上，不硬凑
                continue
            rank = (t_s, a_s)
            if best is None or rank > best[0]:
                best = (rank, t["id"], t["name"])
    if best:
        return f"library://track/{best[1]}", "track", best[2]
    return None


JOINT_SEPS = ("的", " ", "《", "-", "—", "，", ",", ".", "：", ":")


def joint_match(key):
    """先按 歌手+歌名 拆开匹配"""
    if not key:
        return None
    # 1) 显式分隔符（"周杰伦的晴天" / "周杰伦 晴天"）
    for sep in JOINT_SEPS:
        if sep not in key:
            continue
        parts = [p for p in key.split(sep) if p]
        if len(parts) < 2:
            continue
        for a, b in ((parts[0], "".join(parts[1:])),
                     ("".join(parts[:-1]), parts[-1])):
            a, b = a.strip(), b.strip()
            if len(a) >= 2 and b:
                r = track_by_artist_title(a, b)
                if r:
                    return r
    # 2) 歌手名直接出现在句子里（"给我来首周杰伦晴天"）
    q_py = pyfold(key)
    for a in lib.artists:
        nm = a["name"]
        if len(nm) < 2 or nm not in key:
            continue
        rest = key.replace(nm, "", 1).strip()
        if rest in ("", "的"):
            return f"library://artist/{a['id']}", "artist", nm
        r = track_by_artist_title(nm, rest)
        if r:
            return r
    # 3) 同音字歌手名（"周杰轮"）
    if q_py:
        for a in lib.artists:
            if len(a["name"]) < 2:
                continue
            if a["variants"][0][1] and a["variants"][0][1] == q_py:
                return f"library://artist/{a['id']}", "artist", a["name"]
    return None


def apply_alias(key):
    """把昵称换成曲库里的正式名（"周董" -> "周杰伦"），避免和已有全名重复替换"""
    if not key or not lib.artist_name:
        return key
    names = set(lib.artist_name.values())
    for alias, target in ALIAS.items():
        if alias == target:
            continue
        if alias in key and target not in key and target in names:
            key = key.replace(alias, target)
    return key


def control_intent(q):
    """是不是播放控制指令（暂停/切歌/继续…）。返回动作名，不是控制指令返回 None

    「下一首」「暂停」这类不含歌名的短句，如果不先拦下来，会被当成歌名丢进曲库检索，
    结果永远是"无匹配"，表现就是"说了没反应"。
    """
    if any(w in q for w in VIDEO_WORDS):
        return None
    s = q
    for pre in ("麻烦你", "麻烦", "帮我", "帮忙", "请你", "请", "给我", "跟我"):
        if s.startswith(pre) and len(s) > len(pre) + 1:
            s = s[len(pre):]
    for action, strict, soft in CTRL_RULES:
        for w in strict:
            if s.startswith(w):
                return action
        for w in soft:
            if s.startswith(w):
                rest = s[len(w):]
                if not rest or all(c in CTRL_TAILS for c in rest):
                    return action
    if s in ("再放一个", "再来个", "换别的", "换别的歌", "不要这首", "这首不好听", "切"):
        return "next"
    return None


def resolve(query):
    """把一句话解析成可播放条目；解析不出来返回 None（交给电视自己处理）"""
    q = normalize(query)
    if len(q) < 2:
        return None
    if any(w in q for w in VIDEO_WORDS):
        return None

    want_music = any(w in q for w in MUSIC_WORDS)
    key = strip_verbs(q)
    key = NOISE_RE.sub("", key).strip()
    if len(key) < 2:
        return None

    if not lib.ensure():
        return None
    key = apply_alias(key)

    # 1) 歌手+歌名
    hit = joint_match(key)
    if hit:
        return hit

    # 2) 整体匹配。没有音乐意图词时要求更严，避免把闲聊听成歌名
    min_score = 58 if want_music else 84
    b = best_of(key, min_score)
    if b:
        _, kind, it = b
        return f"library://{kind}/{it['id']}", kind, it["name"]

    # 3) 整句里含歌手名（"周杰伦"出现在句中但没拆开）
    q_py = pyfold(key)
    arts = find_artists(key, q_py, 84)
    if arts:
        s, a = arts[0]
        return f"library://artist/{a['id']}", "artist", a["name"]
    return None


# ---------------- 播放 ----------------
def adb(*args, timeout=15):
    return subprocess.run([ADB] + list(args), capture_output=True,
                          text=True, timeout=timeout, env=os.environ.copy())


def close_baidu_ui(delay=0.8):
    """兜底通道下索尼/百度会把搜索页拉前台。只在前台确实是 searchapp 时才发 HOME，
    避免误伤正在看片的情况。接管语音键后前台是我们自己，这里会自然不动作。"""
    try:
        time.sleep(delay)
        r = adb("-s", DEVICE, "shell",
                "dumpsys activity activities | grep mResumedActivity", timeout=15)
        if "com.sony.dtv.searchapp" in (r.stdout or ""):
            adb("-s", DEVICE, "shell", "input keyevent KEYCODE_HOME", timeout=15)
            log("已收起百度搜索界面")
    except Exception as e:
        log(f"收起界面失败：{e}")


def play(uri, mtype, name):
    code, res = ha.call("POST", "/api/services/media_player/play_media", {
        "entity_id": PLAYER,
        "media_content_id": uri,
        "media_content_type": mtype,
    })
    if code == 200:
        log(f"已下发播放：{name} ({uri})")
    else:
        log(f"播放失败 {code} {str(res)[:150]}")
    return code == 200


def do_control(action):
    """播放控制：直接调 HA 的 media_player 服务，不经过曲库检索"""
    cn = CTRL_CN.get(action, action)
    entity = {"entity_id": PLAYER}
    if action == "restart":
        svc, extra = "media_seek", {"seek_position": 0}
    elif action == "shuffle_on":
        svc, extra = "shuffle_set", {"shuffle": True}
    elif action == "shuffle_off":
        svc, extra = "shuffle_set", {"shuffle": False}
    elif action == "repeat_on":
        svc, extra = "repeat_set", {"repeat": "all"}
    elif action == "repeat_off":
        svc, extra = "repeat_set", {"repeat": "off"}
    else:
        svc = CTRL_SERVICE.get(action)
        if not svc:
            log(f"未知控制动作：{action}")
            return False
        extra = {}
    payload = dict(entity, **extra)
    code, res = ha.call("POST", f"/api/services/media_player/{svc}", payload)
    if code == 200:
        log(f"已下发{cn}（{PLAYER}）")
    else:
        log(f"{cn}失败 {code} {str(res)[:150]}")
    return code == 200


# ---------------- 指令处理 ----------------
_seen = {}
_last_any = 0.0
_hlock = threading.Lock()


def handle(query, source="logcat"):
    """处理一条语音指令，返回是否命中曲库（App 用它决定要不要把文字转回电视搜索）"""
    global _last_any
    q = normalize(query)
    if not q:
        return False
    ctl = control_intent(q)
    now = time.time()
    with _hlock:
        if ctl:
            # 切歌允许连按（"下一首""下一首"），只做极短防抖，挡掉两路通道的重复上报
            if now - _seen.get(q, 0) < CTRL_DEDUP_SEC:
                log(f"（切歌重复，忽略）「{q}」 来自 {source}")
                return True
            _seen[q] = now
            _last_any = now
        else:
            if now - _seen.get(q, 0) < DEDUP_SEC:
                log(f"（重复，忽略）「{q}」 来自 {source}")
                return True
            if now - _last_any < ANY_DEDUP_SEC:
                log(f"（{ANY_DEDUP_SEC:.0f}秒内已处理过指令，忽略）「{q}」 来自 {source}")
                return True
            _seen[q] = now
            _last_any = now
            if len(_seen) > 200:
                for k in [k for k, v in _seen.items() if now - v > 600]:
                    _seen.pop(k, None)

    try:
        if ctl:
            log(f"控制指令「{q}」（{source}）-> {CTRL_CN.get(ctl, ctl)}")
            ok = do_control(ctl)
            if ok:
                threading.Thread(target=close_baidu_ui, daemon=True).start()
            return True
        hit = resolve(q)
        if hit:
            uri, mtype, name = hit
            log(f"识别到「{q}」（{source}）-> 命中{TYPE_CN.get(mtype, mtype)}「{name}」")
            ok = play(uri, mtype, name)
            if ok:
                threading.Thread(target=close_baidu_ui, daemon=True).start()
            return True
        log(f"识别到「{q}」（{source}）-> 曲库无匹配，忽略")
        return False
    except Exception as e:
        log(f"处理「{q}」出错：{type(e).__name__}: {e}")
        return False


# ---------------- HTTP 入口（电视 App 调用） ----------------
class BridgeHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _reply(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(u.query)
        if u.path == "/ping":
            return self._reply({"ok": True, "tracks": len(lib.tracks)})
        if u.path == "/resolve":
            q = (qs.get("q") or [""])[0]
            hit = resolve(q)
            return self._reply({"q": q, "hit": bool(hit),
                                "name": hit[2] if hit else None,
                                "uri": hit[0] if hit else None})
        q = (qs.get("q") or [""])[0]
        if not q:
            return self._reply({"ok": False, "err": "empty"}, 400)
        log(f"收到语音（App）：{q}")
        # 同步处理：App 需要拿到 hit 才能决定"没命中就把文字转回电视搜索"
        hit = handle(q, "app")
        return self._reply({"ok": True, "q": q, "hit": bool(hit)})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n).decode("utf-8", "replace") if n else ""
        q = ""
        try:
            q = (json.loads(raw or "{}") or {}).get("q", "")
        except ValueError:
            qs = urllib.parse.parse_qs(raw)
            q = (qs.get("q") or [""])[0]
        if not q:
            u = urllib.parse.urlparse(self.path)
            q = (urllib.parse.parse_qs(u.query).get("q") or [""])[0]
        if not q:
            return self._reply({"ok": False, "err": "empty"}, 400)
        log(f"收到语音（App）：{q}")
        hit = handle(q, "app")
        return self._reply({"ok": True, "q": q, "hit": bool(hit)})

    def log_message(self, *a):
        pass


def start_http():
    try:
        srv = ThreadingHTTPServer(("0.0.0.0", HTTP_PORT), BridgeHandler)
    except OSError as e:
        log(f"HTTP 端口 {HTTP_PORT} 启动失败：{e}")
        return
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log(f"HTTP 入口已监听 :{HTTP_PORT}（GET/POST /voice?q=…，/ping，/resolve）")


# ---------------- logcat 兜底通道 ----------------
# 百度不同版本/固件打出来的 JSON 偶有差异（有的带引号有的是裸字），两种都收
RE_QUERY = re.compile(r'se_query"?\s*:\s*"?([^",}\]]+)"?')
RE_LINE_TS = re.compile(r"^(\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3})")

_last_ts = ""
POLL_SEC = 1.2
POLL_LINES = 150


def ensure_device():
    try:
        r = adb("devices")
        if DEVICE in r.stdout and "\tdevice" in r.stdout:
            return True
        adb("connect", DEVICE)
        time.sleep(2)
        r = adb("devices")
        return DEVICE in r.stdout and "\tdevice" in r.stdout
    except Exception:
        return False


def baseline_ts():
    """基准时间戳，之前的一律不处理。优先用缓冲区最后一条日志时间，
    取不到就用电视自己的当前时间（两端时钟实测一致到秒）。"""
    try:
        r = adb("-s", DEVICE, "logcat", "-d", "-t", "1",
                "-s", "BaiduService:I", "BaiduService0:I", timeout=20)
        ts = ""
        for line in (r.stdout or "").splitlines():
            m = RE_LINE_TS.match(line)
            if m:
                ts = m.group(1)
        if ts:
            return ts
        d = adb("-s", DEVICE, "shell", "date '+%m-%d %H:%M:%S'", timeout=15)
        dev = (d.stdout or "").strip()
        if re.match(r"^\d{2}-\d{2} \d{2}:\d{2}:\d{2}$", dev):
            return dev + ".000"
    except Exception as e:
        log(f"取基准时间戳失败：{e}")
    return ""


def poll_once():
    global _last_ts
    r = adb("-s", DEVICE, "logcat", "-d", "-t", str(POLL_LINES),
            "-s", "BaiduService:I", "BaiduService0:I", timeout=20)
    if r.returncode != 0:
        return False
    for line in (r.stdout or "").splitlines():
        mq = RE_QUERY.search(line)
        if not mq:
            continue
        mts = RE_LINE_TS.match(line)
        ts = mts.group(1) if mts else ""
        if ts and ts <= _last_ts:
            continue
        if ts:
            _last_ts = ts
        handle(mq.group(1).strip(), "logcat")
    return True


def acquire_single_instance():
    """单实例锁：两个实例会各自跑一份 logcat 轮询，同一条指令就会播两遍"""
    if fcntl is None:                    # Windows 上只跑测试，不需要锁
        return open(os.devnull, "w")
    try:
        fh = open(LOCK_FILE, "w")
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fh.write(str(os.getpid()))
        fh.flush()
        return fh
    except OSError:
        return None


def main():
    global _last_ts
    _lock = acquire_single_instance()
    if _lock is None:
        log("已有桥接实例在运行，本次直接退出")
        return
    log("=== 电视语音桥启动（v3：方言+拼音模糊+歌手歌名联合）===")
    if lazy_pinyin is None:
        log("警告：拼音库未加载，同音字/口音匹配不可用")
    try:
        ha.ensure()
        log("HA 令牌就绪")
    except Exception as e:
        log(f"HA 登录失败：{e}")
    lib.ensure()
    start_http()

    if not ensure_device():
        log("电视未连接，先把 HTTP 通道跑起来，稍后重试 adb")
    _last_ts = baseline_ts()
    log(f"logcat 基准时间戳 = {_last_ts or '（空）'}")
    fails = 0
    while True:
        try:
            ok = poll_once()
            if ok:
                fails = 0
            else:
                fails += 1
                if fails % 20 == 1:
                    log("轮询失败，尝试重连 adb")
                    ensure_device()
            time.sleep(POLL_SEC)
        except Exception as e:
            log(f"异常：{type(e).__name__}: {e}")
            time.sleep(3)


if __name__ == "__main__":
    main()
