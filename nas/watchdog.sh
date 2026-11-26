#!/bin/bash
# 电视语音桥看护：adb 连接 + 默认助手 + 桥进程
# 注意：必须清掉遗留的 adb logcat 孤儿进程，否则多个 logcat 客户端会互相抢
# adbd 的连接，导致当前实例收不到任何数据（这个坑踩过一次）。
export HOME="${ADBHOME:-$HOME/adbhome}"

A="$HOME/adb"
DEV="${TV_DEVICE:-192.168.1.50:5555}"
SONY_ASSIST="com.sony.dtv.searchapp/com.sony.dtv.assist.MainInteractionService"
LOG="$HOME/watchdog.log"

# --- 0. 确保 adb 连着 ---
if ! "$A" -s "$DEV" get-state 2>/dev/null | grep -q device; then
    "$A" connect "$DEV" >/dev/null 2>&1
    sleep 2
fi

# --- 1. 默认助手必须是索尼 ---
# 我们 APK 里那套 VoiceInteractionService 是空壳，一旦被设成默认助手，
# 物理语音键会被系统交给它，结果就是"按了完全没反应"（2026-11-27 踩过）。
if "$A" -s "$DEV" get-state 2>/dev/null | grep -q device; then
    cur=$("$A" -s "$DEV" shell settings get secure assistant 2>/dev/null | tr -d '\r\n')
    if [ "$cur" != "$SONY_ASSIST" ]; then
        "$A" -s "$DEV" shell settings put secure assistant "$SONY_ASSIST"
        "$A" -s "$DEV" shell settings put secure voice_interaction_service "$SONY_ASSIST"
        echo "$(date '+%F %T') 修正默认助手: ${cur:-空} -> $SONY_ASSIST" >> "$LOG"
    fi
fi

# --- 2. 桥进程看护 ---
n=$(pgrep -f 'python3 -u tv_voice_bridge.py' | wc -l)
if [ "$n" -gt 1 ]; then
    # 多实例会重复触发播放，只留最早的
    keep=$(pgrep -f 'python3 -u tv_voice_bridge.py' | head -1)
    for p in $(pgrep -f 'python3 -u tv_voice_bridge.py'); do
        [ "$p" = "$keep" ] && continue
        kill "$p" 2>/dev/null
    done
    sleep 1
    n=$(pgrep -f 'python3 -u tv_voice_bridge.py' | wc -l)
fi

if [ "$n" -eq 0 ]; then
    pkill -f 'adb -s .* logcat' 2>/dev/null
    sleep 1
    cd "$HOME" || exit 1
    setsid nohup python3 -u tv_voice_bridge.py >/dev/null 2>"$HOME/bridge.err" </dev/null &
fi
