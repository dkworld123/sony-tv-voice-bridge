# 索尼电视语音点歌桥 · Sony TV Voice Bridge

**中文** | [English](README.en.md)

对着电视遥控器说一句「我要听周杰伦的歌」，客厅的音响就开始放。

这个项目是给 **国行索尼 BRAVIA（Android TV）** 用的：把遥控器语音键识别出来的文字劫下来，
在你自己的音乐库（Music Assistant）里检索歌手/歌名，再让指定播放器（本文以飞傲 FiiO SR11 为例）播放。
**不需要再买遥控器，不需要中控屏，不需要在电视上装语音助手。**

---

## 为什么需要这么绕

国行 BRAVIA 的遥控器麦克风走索尼私有 **B3DS** 通道，音频**不进 Android 音频栈**。
实测 5 种 `AudioRecord` 音源（MIC / VOICE_RECOGNITION / VOICE_COMMUNICATION / DEFAULT / CAMCORDER）
全部 `INIT_FAIL state=0`，`dumpsys media.audio_policy` 里根本没有任何麦克风输入设备。

所以 HA 的 Wyoming / Whisper、Web Speech API、电视端录音 App 这些「自己拿 PCM 喂识别引擎」的路子，
在这台机器上**物理不可能**。

但是：电视自带的百度语音识别，会把**识别后的文字**打到 logcat：

```
BaiduService0: Duer result :{"payload":{"song":"将进酒","query":"我要听将进酒"},"se_query":"我要听将进酒"}
```

这个桥就是从这里取文字 —— 音频我们碰不到，文字可以。

---

## 两条取字通道

| 通道 | 做法 | 改动电视 | 速度 | 界面 |
|---|---|---|---|---|
| **A. logcat 旁听**（默认） | 桥每 1.5 秒轮询 `adb logcat`，正则抓 `se_query` | 无 | 识别完成后 ~0.3s | 索尼/百度语音界面会出现几秒 |
| **B. 电视端 APK** | 装一个透明 Activity 接管语音入口，直接 HTTP 发给桥 | 需安装 APK | 更快 | 理论零界面（见「已知限制」） |

**A 通道开箱即用，建议先用 A 跑通再考虑 B。**

---

## 三个必须知道的坑（都是踩出来的）

### 1. 物理语音键走的是 assist，不是 WEB_SEARCH

很多人（包括本项目最初）会用 `adb shell input keyevent 231` 验证语音键，看到日志里出现
`START u0 {act=android.speech.action.WEB_SEARCH}`，就以为物理键也走这条。

**不成立。** 真实按键的链路是：

```
MainInteractionService.onStartCommand
  → MainInteractionSession: onHandleAssist
  → BaiduService: Duer result {"se_query":"..."}
```

`WEB_SEARCH` 只在你用 adb 注入按键时才出现。**通过注入得到的行为不能代表物理按键。**

### 2. 千万别把默认助手改成半成品 APK

一旦 `settings secure assistant` 指向一个没实现好 session 的 `VoiceInteractionService`，
物理语音键会**完全没反应** —— 不弹界面、不报错、什么都不会发生。
唯一线索是 logcat 里索尼服务在反复刷：

```
MainInteractionService: Default assistant:com.your.pkg/.YourVoiceService
```

本项目的 `nas/watchdog.sh` 带了自愈：每分钟检查一次，发现默认助手不是索尼就改回去。

恢复命令：

```bash
SONY=com.sony.dtv.searchapp/com.sony.dtv.assist.MainInteractionService
adb shell settings put secure assistant "$SONY"
adb shell settings put secure voice_interaction_service "$SONY"
adb shell settings put secure voice_recognition_service \
  com.sony.dtv.searchapp/com.sony.dtv.speechrecog.VoiceRecognitionService
```

### 3. 读 Music Assistant 的 SQLite 库

MA 的 `library.db` 是 WAL 模式，而且 MA 一直在写：

- `mode=ro` 打开**必然** `database is locked`（即使 timeout 设 10 秒）
- 用 `sqlite3` 的 `backup()` API 做快照会**永久挂死**（进程卡在 `hrtimer_nanosleep`）
- 正解：`file:library.db?immutable=1`，跳过加锁与 WAL 协商，实测 3ms 返回

代价是可能读到 checkpoint 之前的旧数据 —— 找歌场景无所谓。

---

## 目录

```
nas/
  tv_voice_bridge.py      # 主程序：logcat 旁听 + 曲库检索 + HA 播放 + HTTP 入口
  watchdog.sh             # 看护：adb 重连 + 默认助手自愈 + 进程保活
  sony_voice_restore.sh   # 把默认助手还给索尼（一键回滚）
  config.example.json     # 配置模板
android/tvmic/            # 可选：电视端接管 APK（Java，无 Gradle，aapt2+d8 直编）
  src/com/dk/tvmic/Reco.java              # 绑索尼 RecognitionService 取文字 + HTTP 转发
  src/com/dk/tvmic/AssistActivity.java    # 透明 Activity
  build.sh                                # 一键编译脚本
docs/TROUBLESHOOTING.md   # 排障手册
```

---

## 设备要求

### 硬件

| 项目 | 要求 | 本项目实测 |
|---|---|---|
| 电视 | 索尼 BRAVIA Android TV，且能打开 ADB 网络调试 | `BRAVIA_ATV3_4K_CN`，Android 9 (Pie) |
| 遥控器 | 索尼原装**带麦克风**的语音遥控器，蓝牙配对 | `SONY TV RC MIC 001`（BLE + 索尼私有 `B3dsService`） |
| 主机 | 一台常年开机的 Linux 机器，与电视同网段 | fnOS / Debian 12，Python 3.9+ |
| 播放器 | Music Assistant 能驱动的任意播放器 | 飞傲 FiiO SR11（DLNA） |

> **电视必须配带麦克风的语音遥控器。** 没有语音输入的机型、或遥控器本身无麦克风，logcat 里永远不会有
> `se_query`，软件层面无解。

### 软件

| 组件 | 版本 / 说明 |
|---|---|
| Home Assistant | 2021.x 以上。HA 2026.11 改了登录接口，桥里已适配（详见 `docs/TROUBLESHOOTING.md`） |
| Music Assistant | 任意版本，只要 `library.db` 里已有曲库（桥只读该文件） |
| `adb` | Linux 版 platform-tools，放在 `~/adbhome/adb`，且已授权过 `adbkey` |
| `python3` | 3.9 以上，只用标准库 |
| `pypinyin`（可选） | 提供同音字/口音匹配。不装也能跑，只是错别字匹配不到 |
| `curl` | `watchdog.sh` 做健康检查用 |

### 网络

- 主机与电视同一二层网络，电视可用 `IP:5555` 访问。
- 桥监听 `:8971`。若使用可选的电视端 APK，电视需要能访问该端口（明文 HTTP，APK 已开
  `usesCleartextTraffic`）。
- 运行期**不需要外网**：识别在百度云（电视自己的链路），桥只读 logcat。

---

## 注意事项（动手前务必读完）

1. **无线调试必须常开。** 电视固件更新或恢复出厂后会重新关闭，`watchdog.sh` 只能对**正在广播**的设备重连，
   无法替你打开这个开关。无线老是掉就改用 `adb tcpip 5555` + 有线。
2. **绝对不要把默认助手指向半成品 APK。** 一旦 `settings secure assistant` 指向一个 session 没实现的
   `VoiceInteractionService`，物理语音键会**彻底没反应** —— 不弹窗、不报错、什么都不发生。详见「坑 2」，
   自愈由 `watchdog.sh` 每分钟兜底。
3. **adb 注入的按键 ≠ 物理按键。** `input keyevent 231` 走的是 `WEB_SEARCH`，真遥控器走 assist。
   只用注入键验证语音功能，会得出错误结论。详见「坑 1」。
4. **桥持有电视的 ADB 凭据。** `adbkey` 等于电视的 shell 权限：`~/adbhome` 请 `chmod 700`；
   `:8971` **没有任何鉴权**，不要暴露到公网或做端口映射。
5. **隐私。** 识别出的语音文字会经百度云（这是电视自带链路，不是本项目行为）；桥会把每一句识别结果
   写进本地 `tv_voice_bridge.log`，介意的话定期清理。
6. **DLNA 播放器音量不可软件控制。** `volume_set` 返回 200 但不生效，只能硬件旋钮/遥控器。
7. **同名歌**在没给歌手时会随机命中（例如库里 4 首《晴天》）。
8. **国行之外**的机型语音服务是 Google，不会产生 `se_query`，本项目不适用。

---

## 快速开始

### 0. 你需要

上面「设备要求」里的东西全部就位：电视已开网络调试、主机已能 `adb connect`、HA 与 MA 已跑通、
MA 里已注册好播放器。

### 1. 电视开无线调试

设置 → 关于 → 版本号连点 → 开发者选项 → 打开「USB 调试」和「网络调试」。

```bash
adb connect 192.168.1.50:5555
# 电视上会弹授权框，勾选「一律允许」
adb devices        # 应该看到 192.168.1.50:5555  device
```

### 2. 在 NAS 上准备 adb

```bash
mkdir -p ~/adbhome/.android
# 从你电脑上复制已经授权过的密钥，免去在电视上再点一次
scp ~/.android/adbkey ~/.android/adbkey.pub nas:~/adbhome/.android/

# 下载 Linux 版 platform-tools 的 adb 放到 ~/adbhome/adb
chmod +x ~/adbhome/adb
HOME=~/adbhome ~/adbhome/adb connect 192.168.1.50:5555
```

### 3. 装拼音库（可选，但强烈建议）

同音字/南方口音匹配靠 pypinyin。系统 pip 若受 PEP668 管理，直接解包到 `libs/`：

```bash
mkdir -p ~/adbhome/libs
pip download pypinyin -d /tmp/py --no-deps
cd ~/adbhome/libs && unzip -o /tmp/py/pypinyin*.whl
```

没有它也能跑，只是「周杰轮」「情花瓷」这类会匹配不到。

### 4. 配置

```bash
cp config.example.json ~/adbhome/config.json
vi ~/adbhome/config.json
```

```json
{
  "device": "192.168.1.50:5555",
  "ha_url": "http://127.0.0.1:8123",
  "ha_user": "你的 HA 用户名",
  "ha_password": "你的 HA 密码",
  "music_db": "/path/to/music-assistant/library.db",
  "player": "media_player.your_player",
  "http_port": 8971
}
```

也可以用环境变量覆盖：`TV_DEVICE` `HA_URL` `HA_USER` `HA_PASSWORD` `MA_DB` `MA_PLAYER` `BRIDGE_PORT`。

### 5. 跑起来

```bash
cd ~/adbhome && python3 -u tv_voice_bridge.py
```

对着遥控器按语音键说「我要听周杰伦的歌」，日志里应该出现：

```
识别到「我要听周杰伦的歌」（logcat）-> 命中歌手「周杰伦」
已下发播放：周杰伦 (library://artist/260)
```

### 6. 开机自启 + 看护

```bash
( crontab -l 2>/dev/null; \
  echo '* * * * * /home/USER/adbhome/watchdog.sh >/dev/null 2>&1'; \
  echo '@reboot sleep 40; /home/USER/adbhome/watchdog.sh' ) | crontab -
```

`watchdog.sh` 会做三件事：adb 断了自动重连、默认助手被改坏自动修回索尼、桥进程挂了自动拉起。

---

## 语音能听懂什么

### 点歌

检索流程：口语归一 → 分词 → 歌手/歌名联合匹配 → 拼音兜底。

| 你说 | 结果 |
|---|---|
| 我要听周杰伦的歌 / 放周杰伦 / 来点周杰伦 | 命中歌手，随机播该歌手一首 |
| 周杰伦的晴天 / 晴天 周杰伦 | 歌手+歌名联合，只出周杰伦那一版 |
| 周杰轮 / 情花瓷 | 同音字（拼音按 zh→z、ch→c、sh→s、n→l、ing→in、eng→en 折叠） |
| 给我整一首青花瓷 / 放一哈稻香 / 听哈子将进酒 | 四川话、湖北话、东北话的口语动词和语气词 |
| 周董的稻香 | 昵称映射（周董/杰伦 → 周杰伦） |
| 我想看电影 / 打开直播 | 有视频意图词 → 不拦，交给电视自己搜片 |

匹配打分：精确 100 / 前缀 88 / 包含 84 / 拼音精确 74 / 拼音前缀 68 / 相似度 58 / 歌手兜底 50。

### 播放控制

遥控器上那几个键能干的事，说一句就行：

| 动作 | 说法 | HA 服务 |
|---|---|---|
| 下一首 | 下一首 / 下一曲 / 切歌 / 换一首 / 换一个 / 下一个 / 跳过这首 / 再来一首 | `media_next_track` |
| 上一首 | 上一首 / 上一曲 / 前一首 / 往回切 / 上一个 | `media_previous_track` |
| 暂停 | 暂停 / 停一下 / 停 / 别放了 / 别唱了 | `media_pause` |
| 继续 | 继续 / 接着放 / 继续播放 / 恢复播放 / 往下放 | `media_play` |
| 播放暂停切换 | 播放暂停 / 切换播放 | `media_play_pause` |
| 停止 | 停止播放 / 关掉音乐 / 不听了 / 别听了 | `media_stop` |
| 从头播 | 重播 / 从头播放 / 再放一遍 / 再来一遍 | `media_seek` (0) |
| 随机 | 随机 / 随机播放 | `shuffle_set` true |
| 关随机 | 关闭随机 / 顺序播放 | `shuffle_set` false |
| 循环 | 单曲循环 / 循环播放 / 列表循环 | `repeat_set` all |
| 关循环 | 关闭循环 / 取消循环 | `repeat_set` off |

设计上有两条规则，避免点歌被误判成控制：

- **严格词**：句子以「下一首」「暂停」这类开头就直接执行，后面跟什么都不管（「下一首周杰伦的」也切歌）。
- **软词**：像「换一首」这种既可能是切歌也可能是点歌的，只有整句只剩语气词才算切歌 ——
  所以「换一首周杰伦的晴天」仍然会去搜歌，不会被当作切歌。
- 带视频意图词（电影/直播/频道…）的整句一律交给电视，不拦。

切歌的防抖窗口只有 1.2 秒（点歌是 8 秒），这样你可以连着说「下一首」「下一首」「下一首」快速跳过前奏。

---

## HTTP 接口

桥监听 `:8971`，App 或脚本可以直接调用：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/ping` | `{"ok":true,"tracks":531}` 健康检查 |
| GET/POST | `/voice?q=我要听晴天` | 检索并播放，**同步**返回 `{"ok":true,"q":"晴天","hit":true}` |
| GET | `/resolve?q=晴天` | 只查不播，返回命中的库 URI 和分数 |

`hit=false` 时电视端 App 会把原话转回索尼的搜索框，保住原来「搜片」的能力。

---

## 已知限制

- **飞傲 SR11 是 DLNA renderer**，音量是硬件音量，HA 的 `volume_set` 返回 200 但值不变。要调音量只能用遥控器/旋钮。
- **同名歌**在没有歌手时会随机命中（比如库里 4 首《晴天》）。
- **物理按键仍会有几秒索尼/百度语音界面**。要真正零界面，得让电视端的 `VoiceInteractionSession` 接管 assist 并 `setUiEnabled(false)`，但这条路很容易变成「按了完全没反应」，务必先在可回滚的前提下试（见坑 2）。
- **电视重启后**无线调试可能被关掉，需要在开发者选项里手动再开（或改用 USB 常连）。
- 电视端 APK（`android/tvmic`）目前只对 **adb 注入** 的语音键有效，物理按键走 assist 不经过它 —— 保留它主要是给「接管成默认助手」的方案做铺垫。

---

## 验证记录

```
00:20:39 MainInteractionService.onStartCommand
00:20:39 MainInteractionSession: onHandleAssist  foregroundPackageName:app.orchard.tv
00:20:43 BaiduService0: Duer result {"payload":{"song":"将进酒"},"se_query":"我要听将进酒"}
00:20:44 桥 识别到「我要听将进酒」（logcat）-> 命中歌曲「将进酒」
00:20:45 已下发播放：将进酒 (library://track/235)
```

从开口到出声约 2 秒。

---

## License

MIT
