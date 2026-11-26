# 排障手册

按症状查。所有 `adb` 命令假设你已经 `adb connect <TV_IP>:5555`。

---

## 1. 按语音键，电视完全没反应（连界面都不弹）

这是最容易踩的坑。按顺序查：

### 1.1 默认助手是不是被改坏了

```bash
adb shell settings get secure assistant
adb shell settings get secure voice_interaction_service
```

两条都应该是：

```
com.sony.dtv.searchapp/com.sony.dtv.assist.MainInteractionService
```

**只要不是这个，立刻改回来：**

```bash
SONY=com.sony.dtv.searchapp/com.sony.dtv.assist.MainInteractionService
adb shell settings put secure assistant "$SONY"
adb shell settings put secure voice_interaction_service "$SONY"
adb shell settings put secure voice_recognition_service \
  com.sony.dtv.searchapp/com.sony.dtv.speechrecog.VoiceRecognitionService
```

改完不用重启，直接再按一次语音键。

排查线索：如果 logcat 里索尼服务在**高频反复**打印

```
MainInteractionService: Default assistant:com.xxx/.YourService
```

每 200~300ms 一条，基本就是这个问题。

### 1.2 遥控器蓝牙是不是断的

```bash
adb shell dumpsys bluetooth_manager | grep -iE "70:91|CONNECTED|DISCONNECTED" | tail -20
```

索尼遥控器（`SONY TV RC MIC 001`）是 BLE，**空闲几分钟就会自动断连省电**
（`reason=19` = 远端主动断开），按任意键会重连。

如果你在断连的瞬间按语音键，第一次按可能只完成了重连、没有触发语音。
**先按一下音量键，再按语音键。**

### 1.3 电视上有没有能响应语音键的处理器

```bash
adb shell cmd package resolve-activity -a android.speech.action.WEB_SEARCH
```

用来确认有没有 App 抢注了 WEB_SEARCH。正常应该指到你装的接管 App，或者直接 No activity found
（那就纯靠 logcat 旁听，没影响）。

### 1.4 注入测试（判断链路，不代表物理键行为）

```bash
adb shell input keyevent 231
adb logcat -d | grep -iE "MainInteraction|VoiceRecognize|BaiduService"
```

**注意：注入走的路径和物理键不同。** 注入可能触发 `WEB_SEARCH`，
而物理键走 `MainInteractionSession.onHandleAssist`。注入成功≠物理键成功。

---

## 2. 语音界面弹出来了、也说话了，但不播放

### 2.1 先看百度有没有识别出文字

```bash
adb logcat -d | grep "se_query" | tail -5
```

- **有 `se_query`** → 文字拿到了，问题在桥那边 → 看 2.2
- **没有 `se_query`** → 百度没识别成功（网络/账号/说话太短）→ 换一句、说慢一点再试

### 2.2 桥收到了吗

```bash
tail -30 ~/adbhome/tv_voice_bridge.log
curl -s http://127.0.0.1:8971/ping
```

正常链路日志：

```
识别到「我要听将进酒」（logcat）-> 命中歌曲「将进酒」
已下发播放：将进酒 (library://track/235)
```

- `曲库无匹配，忽略` → 曲库里真没有，或名字被识别错了。用 `/resolve?q=` 手工验证。
- 完全没有「识别到」这行 → logcat 游标卡住了，重启桥：

  ```bash
  pkill -f tv_voice_bridge.py
  pkill -f 'adb -s .* logcat'
  ~/adbhome/watchdog.sh
  ```

### 2.3 播放器收到了吗

```bash
curl -s -X POST http://127.0.0.1:8123/api/services/media_player/media_play_media \
  -H "Authorization: Bearer <TOKEN>" -H "Content-Type: application/json" \
  -d '{"entity_id":"media_player.your_player","media_content_id":"library://track/235","media_content_type":"music"}'
```

直接调 HA 能播 → 桥的问题；也播不了 → 播放器/网络问题。

---

## 3. 显示 playing 但没声音

- **DLNA renderer 的软件音量写不进去**（飞傲 SR11 就是）。`volume_set` 返回 200 但值不变，属于正常现象。用遥控器/旋钮调硬件音量。
- 检查播放器本身是不是被切到了别的输入源。
- `media_player` 的 `state` 是 `playing` 但 `media_position` 不走 → 源文件有问题。

---

## 4. 桥进程反复重启 / 日志不更新

### 4.1 孤儿 logcat 抢 adbd

多次重启会留下多个 `adb logcat` 进程，**互相抢 adbd 连接**，导致新实例一条数据都收不到。

```bash
ps -ef | grep "adb -s .* logcat" | grep -v grep
```

`watchdog.sh` 启动前会 `pkill` 掉它们。手工清：

```bash
pkill -f 'adb -s .* logcat'
```

### 4.2 多实例重复播放

```bash
pgrep -af tv_voice_bridge.py
```

超过一个就会重复触发。`watchdog.sh` 只保留最早的那个。

### 4.3 日志去哪了

- `~/adbhome/tv_voice_bridge.log`（超过 2MB 自动滚成 `.log.1`）
- `~/adbhome/bridge.err`（Python 异常栈）
- `~/adbhome/watchdog.log`（默认助手被修正的记录）

---

## 5. adb 连不上 / 电视重启后失效

```bash
adb connect <TV_IP>:5555
adb devices
```

- `unauthorized` → 电视上重新点「允许 USB 调试」
- `connection refused` → 电视的「网络调试」被关了，进开发者选项重新开
- Android 11+ 的无线调试是配对制的，但**Android TV 9 是老的固定端口 5555 模式**，不需要配对

电视重启后网络调试有可能被重置，这是系统行为，只能在设置里重新打开。
`watchdog.sh` 里带了自动 `adb connect`，但设置项被关掉就没辙。

---

## 6. 想完全回滚（恢复电视原状）

```bash
bash ~/adbhome/sony_voice_restore.sh      # 默认助手还给索尼
adb uninstall com.dk.tvmic                # 卸载接管 APK（如果装了）
crontab -e                                # 删掉 watchdog 那两行
pkill -f tv_voice_bridge.py
```

电视本身不需要恢复任何东西 —— logcat 旁听方案**没有修改电视的任何设置**。

---

## 调试小技巧

### 不用说话，直接注入一条假识别结果

```bash
adb shell log -t BaiduService -p i \
  'Duer result :{"payload":{"song":"晴天"},"se_query":"我要听晴天"}'
```

桥会当成真人说话处理，用来端到端验证「桥 → HA → 播放器」这一段，不用反复对着遥控器喊。

### 直接调桥（跳过电视）

```bash
curl -s 'http://127.0.0.1:8971/voice?q=我要听周杰伦的歌'
curl -s 'http://127.0.0.1:8971/resolve?q=周杰轮'
```

### 看当前前台是什么 App

```bash
adb shell dumpsys activity activities | grep mResumedActivity
```

播放成功后如果还停在 `com.sony.dtv.searchapp`，说明语音界面没收起 ——
桥里的 `close_baidu_ui()` 会发 `KEYCODE_HOME`（仅当前台确实是 searchapp 时才发，避免误伤看片）。
