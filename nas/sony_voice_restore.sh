#!/bin/bash
# 把电视的默认助手还给索尼（恢复原状）
# 用法：bash sony_voice_restore.sh
ADB="${ADB:-C:/Users/Administrator/WorkBuddy/2026-10-14-09-39-39/tools/platform-tools/adb.exe}"
D="192.168.31.38:5555"
SONY="com.sony.dtv.searchapp/com.sony.dtv.assist.MainInteractionService"

export MSYS_NO_PATHCONV=1
"$ADB" start-server >/dev/null 2>&1
sleep 5
"$ADB" -s "$D" shell "settings put secure assistant $SONY"
"$ADB" -s "$D" shell "settings put secure voice_interaction_service $SONY"
"$ADB" -s "$D" shell "settings put secure voice_recognition_service com.sony.dtv.searchapp/com.sony.dtv.speechrecog.VoiceRecognitionService"
echo "已恢复：$("$ADB" -s "$D" shell settings get secure assistant)"
