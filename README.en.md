# Sony TV Voice Bridge

**English** | [中文](README.md)

Say *"put on some Jay Chou"* into your Sony BRAVIA remote and the living-room speakers start playing.

This project is for **China-region Sony BRAVIA (Android TV)**. It intercepts the text that the TV's built-in
speech recognizer produces, matches artist/track against **your own** music library (Music Assistant), and tells
a chosen player (FiiO SR11 in the reference setup) to play it.
**No extra remote, no control panel, no voice assistant installed on the TV.**

---

## Why the detour

The BRAVIA remote's microphone goes through Sony's proprietary **B3DS** channel; the audio **never enters the
Android audio stack**. On the test unit all five `AudioRecord` sources (MIC / VOICE_RECOGNITION /
VOICE_COMMUNICATION / DEFAULT / CAMCORDER) fail with `INIT_FAIL state=0`, and
`dumpsys media.audio_policy` lists no capture device at all.

So the "feed PCM to your own recognizer" approaches — HA Wyoming/Whisper, Web Speech API, an on-TV recording
app — are **physically impossible** on this hardware.

What *is* available: the built-in Baidu recognizer prints the **recognized text** to logcat:

```
BaiduService0: Duer result :{"payload":{"song":"将进酒","query":"我要听将进酒"},"se_query":"我要听将进酒"}
```

The bridge reads the text from there. We cannot touch the audio, but we can read the words.

---

## Two ways to get the text

| Channel | How | TV-side change | Latency | UI |
|---|---|---|---|---|
| **A. logcat sniffing** (default) | Bridge polls `adb logcat` every 1.5 s, regex on `se_query` | none | ~0.3 s after recognition | Sony/Baidu voice UI shows for a few seconds |
| **B. On-TV APK** | Transparent activity hijacks the voice entry, posts to the bridge over HTTP | install APK | faster | zero UI in theory (see limitations) |

**Start with A**; only look at B once A works end-to-end.

---

## Requirements

### Hardware

| Item | Requirement | Tested with |
|---|---|---|
| TV | Sony BRAVIA Android TV, ADB network debugging available | `BRAVIA_ATV3_4K_CN`, Android 9 (Pie) |
| Remote | The original Sony voice remote paired over Bluetooth | `SONY TV RC MIC 001` (BLE + Sony `B3dsService`) |
| Host | An always-on Linux box on the same LAN (NAS, mini PC, NUC…) | fnOS / Debian 12, Python 3.9+ |
| Player | Any player Music Assistant can drive | FiiO SR11 over DLNA |

> **The TV must expose a microphone-capable voice remote.** Models without voice input, or whose remote has no
> mic, cannot produce `se_query` at all. There is no software workaround.

### Software

| Component | Version / note |
|---|---|
| Home Assistant | 2021.x or newer. HA 2026.11 changed the login API — the bridge handles it (see `docs/TROUBLESHOOTING.md`) |
| Music Assistant | Any version with a populated `library.db` (the bridge reads it read-only) |
| `adb` | Linux platform-tools, placed at `~/adbhome/adb`, with an authorized `adbkey` |
| `python3` | 3.9+; standard library only |
| `pypinyin` *(optional)* | Enables homophone/accent matching. Without it, exact and substring matching still works |
| `curl` | Used by `watchdog.sh` for health checks |

### Network

- Host and TV on the same L2 network; TV reachable at `IP:5555`.
- The bridge listens on `:8971`. If the optional APK is used, the TV must be able to reach that port
  (plain HTTP — the APK sets `usesCleartextTraffic="true"`).
- No internet access is required at runtime. Baidu's cloud does the recognition; the bridge only reads logcat.

---

## Caveats — read before you start

1. **ADB network debugging must stay enabled.** After a TV firmware update or a factory reset it is usually
   turned off again. `watchdog.sh` can only reconnect to an *advertising* device; it cannot re-enable the
   setting. Consider USB-ethernet (`adb tcpip 5555`) if wireless debugging keeps dropping.

2. **Never point the default assistant at a half-finished APK.** Once `settings secure assistant` targets a
   `VoiceInteractionService` whose session is not fully implemented, the physical voice key becomes
   **completely dead** — no UI, no error, nothing. The only clue is Sony's service spamming logcat with
   `MainInteractionService: Default assistant:com.your.pkg/.YourVoiceService`.
   `watchdog.sh` self-heals this every minute; `nas/sony_voice_restore.sh` reverts it manually.

3. **`adb` injected keys are not the physical key.** `input keyevent 231` produces
   `START u0 {act=android.speech.action.WEB_SEARCH}`, which the real remote does **not** send. The real path is
   `MainInteractionService.onStartCommand → onHandleAssist → BaiduService se_query`. Never validate a voice
   feature with injected keys alone.

4. **The bridge holds ADB credentials.** `adbkey` grants shell access to the TV. Keep `~/adbhome` at `chmod 700`
   and do not expose `:8971` to the internet — it has no authentication.

5. **Privacy.** Recognized speech text passes through Baidu's cloud (that is the TV's own pipeline, not this
   project). The bridge logs every recognized sentence to `tv_voice_bridge.log` locally.

6. **Volume is not controllable for DLNA renderers.** `volume_set` returns HTTP 200 and changes nothing —
   hardware volume only.

7. **Same-name tracks.** Without an artist, a query like "晴天" may randomly pick one of several versions.

---

## Layout

```
nas/
  tv_voice_bridge.py      # main: logcat sniffing + library search + HA playback + HTTP endpoint
  watchdog.sh             # keep-alive: adb reconnect + assistant self-heal + process respawn
  sony_voice_restore.sh   # hand the default assistant back to Sony (one-shot rollback)
  config.example.json     # config template
android/tvmic/            # optional on-TV APK (Java, no Gradle; aapt2 + d8)
  src/com/dk/tvmic/Reco.java             # binds Sony's RecognitionService, forwards text over HTTP
  src/com/dk/tvmic/AssistActivity.java   # transparent activity
  build.sh                               # one-shot build script
docs/TROUBLESHOOTING.md   # troubleshooting handbook
```

---

## Quick start

### 1. Enable network debugging on the TV

Settings → About → tap *Build* seven times → Developer options → enable **USB debugging** and
**Network debugging**.

```bash
adb connect 192.168.1.50:5555
# accept the prompt on the TV, tick "Always allow"
adb devices        # expect: 192.168.1.50:5555  device
```

### 2. Prepare adb on the host

```bash
mkdir -p ~/adbhome/.android
# reuse keys already authorized on your PC, so you don't have to accept again on the TV
scp ~/.android/adbkey ~/.android/adbkey.pub nas:~/adbhome/.android/

# drop the Linux platform-tools adb at ~/adbhome/adb
chmod +x ~/adbhome/adb
HOME=~/adbhome ~/adbhome/adb connect 192.168.1.50:5555
```

### 3. Install pypinyin (optional, recommended)

Homophone and southern-accent matching relies on pypinyin. If pip is PEP 668 managed, unpack the wheel:

```bash
mkdir -p ~/adbhome/libs
pip download pypinyin -d /tmp/py --no-deps
cd ~/adbhome/libs && unzip -o /tmp/py/pypinyin*.whl
```

Without it the bridge still runs; "周杰轮" / "情花瓷" style typos simply won't match.

### 4. Configure

```bash
cp config.example.json ~/adbhome/config.json
vi ~/adbhome/config.json
```

```json
{
  "device": "192.168.1.50:5555",
  "ha_url": "http://127.0.0.1:8123",
  "ha_user": "your-ha-user",
  "ha_password": "your-ha-password",
  "music_db": "/path/to/music-assistant/library.db",
  "player": "media_player.your_player",
  "http_port": 8971
}
```

Environment overrides are supported: `TV_DEVICE` `HA_URL` `HA_USER` `HA_PASSWORD` `MA_DB` `MA_PLAYER` `BRIDGE_PORT`.

### 5. Run it

```bash
cd ~/adbhome && python3 -u tv_voice_bridge.py
```

Press the voice key and say *"我要听周杰伦的歌"*. The log should show:

```
识别到「我要听周杰伦的歌」（logcat）-> 命中歌手「周杰伦」
已下发播放：周杰伦 (library://artist/260)
```

### 6. Autostart + supervision

```bash
( crontab -l 2>/dev/null; \
  echo '* * * * * /home/USER/adbhome/watchdog.sh >/dev/null 2>&1'; \
  echo '@reboot sleep 40; /home/USER/adbhome/watchdog.sh' ) | crontab -
```

`watchdog.sh` does three things: reconnect adb, restore the default assistant to Sony if it was tampered
with, respawn the bridge if it died.

---

## What it understands

### Playing music

Pipeline: colloquial normalization → verb stripping → joint artist/track match → pinyin fallback.

| You say (Chinese) | Result |
|---|---|
| 我要听周杰伦的歌 / 放周杰伦 / 来点周杰伦 | artist hit, random track by that artist |
| 周杰伦的晴天 / 晴天 周杰伦 | joint match, only Jay Chou's version |
| 周杰轮 / 情花瓷 | homophones (pinyin folded: zh→z, ch→c, sh→s, n→l, ing→in, eng→en) |
| 给我整一首青花瓷 / 放一哈稻香 / 听哈子将进酒 | Sichuan / Hubei / NE-China colloquial verbs and particles |
| 周董的稻香 | nickname mapping (周董 / 杰伦 → 周杰伦) |
| 我想看电影 / 打开直播 | video intent word detected → not intercepted, handed back to the TV |

Scoring: exact 100 / prefix 88 / contains 84 / pinyin exact 74 / pinyin prefix 68 / similarity 58 / artist fallback 50.

### Playback control

| Action | Say (Chinese) | HA service |
|---|---|---|
| Next | 下一首 / 下一曲 / 切歌 / 换一首 / 换一个 / 下一个 / 跳过这首 / 再来一首 | `media_next_track` |
| Previous | 上一首 / 上一曲 / 前一首 / 往回切 / 上一个 | `media_previous_track` |
| Pause | 暂停 / 停一下 / 停 / 别放了 / 别唱了 | `media_pause` |
| Resume | 继续 / 接着放 / 继续播放 / 恢复播放 / 往下放 | `media_play` |
| Toggle | 播放暂停 / 切换播放 | `media_play_pause` |
| Stop | 停止播放 / 关掉音乐 / 不听了 / 别听了 | `media_stop` |
| Restart | 重播 / 从头播放 / 再放一遍 / 再来一遍 | `media_seek` (0) |
| Shuffle on | 随机 / 随机播放 | `shuffle_set` true |
| Shuffle off | 关闭随机 / 顺序播放 | `shuffle_set` false |
| Repeat | 单曲循环 / 循环播放 / 列表循环 | `repeat_set` all |
| Repeat off | 关闭循环 / 取消循环 | `repeat_set` off |

Two rules keep commands from colliding with song titles:

- **Strict words** — if the sentence *starts* with 下一首 / 暂停, it executes immediately regardless of what
  follows ("下一首周杰伦的" still skips).
- **Soft words** — 换一首 could mean either; it only counts as a skip when nothing but filler particles remain,
  so "换一首周杰伦的晴天" is still a song request.
- Any sentence containing a video intent word (电影 / 直播 / 频道 …) is handed back to the TV untouched.

Skip debounce is 1.2 s (song requests use 8 s), so you can say "下一首" repeatedly to jump through an intro.

---

## HTTP API

The bridge listens on `:8971`:

| Method | Path | Description |
|---|---|---|
| GET | `/ping` | `{"ok":true,"tracks":531}` health check |
| GET/POST | `/voice?q=我要听晴天` | resolve and play, **synchronously** returns `{"ok":true,"q":"晴天","hit":true}` |
| GET | `/resolve?q=晴天` | resolve only, returns the library URI and score |

When `hit=false`, the optional TV app forwards the original text back into Sony's search box, preserving the
built-in "search for a movie" behaviour.

---

## Known limitations

- **FiiO SR11 is a DLNA renderer** — volume is hardware-only; HA `volume_set` returns 200 and does nothing.
- **Same-name tracks** resolve randomly when no artist is given (e.g. four versions of 晴天 in the test library).
- **The physical key still shows a few seconds of Sony/Baidu voice UI.** True zero-UI requires hijacking the
  assist path inside a `VoiceInteractionSession` with `setUiEnabled(false)` — and that is exactly how you end
  up with a dead key (caveat 2). Only attempt it with a rollback ready.
- **After a TV restart** network debugging may be off again; re-enable it in developer options.
- The on-TV APK (`android/tvmic`) currently only fires for *adb-injected* voice keys; the physical key goes
  through assist and bypasses it. It is kept as groundwork for the assistant-takeover approach.

---

## Verification

```
00:20:39 MainInteractionService.onStartCommand
00:20:39 MainInteractionSession: onHandleAssist  foregroundPackageName:app.orchard.tv
00:20:43 BaiduService0: Duer result {"payload":{"song":"将进酒"},"se_query":"我要听将进酒"}
00:20:44 桥 识别到「我要听将进酒」（logcat）-> 命中歌曲「将进酒」
00:20:45 已下发播放：将进酒 (library://track/235)
```

Roughly 2 seconds from speech to sound.

---

## License

MIT
