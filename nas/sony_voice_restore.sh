#!/bin/bash
# 把电视的默认助手还给索尼（恢复原状）
# 用法：ADB=adb TV_DEVICE=192.168.1.50:5555 bash sony_voice_restore.sh
ADB="${ADB:-adb}"
D="${TV_DEVICE:-192.168.1.50:5555}"
SONY="com.sony.dtv.searchapp/com.sony.dtv.assist.MainInteractionService"

"$ADB" start-server >/dev/null 2>&1
sleep 3
"$ADB" -s "$D" shell "settings put secure assistant $SONY"
"$ADB" -s "$D" shell "settings put secure voice_interaction_service $SONY"
"$ADB" -s "$D" shell "settings put secure voice_recognition_service com.sony.dtv.searchapp/com.sony.dtv.speechrecog.VoiceRecognitionService"
echo "已恢复：$("$ADB" -s "$D" shell settings get secure assistant)"
