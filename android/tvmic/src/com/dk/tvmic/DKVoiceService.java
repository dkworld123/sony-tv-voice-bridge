package com.dk.tvmic;

import android.os.Bundle;
import android.service.voice.VoiceInteractionService;
import android.util.Log;

/**
 * 接管语音键用的 VoiceInteractionService。
 * 设成系统默认助手后，按遥控器语音键会启动我们的会话，而不是索尼/百度的搜索页。
 */
public class DKVoiceService extends VoiceInteractionService {

    @Override
    public void onReady() {
        super.onReady();
        Log.i(Reco.TAG, "VoiceInteractionService ready（已是默认助手）");
    }

    @Override
    public void onShutdown() {
        Log.i(Reco.TAG, "VoiceInteractionService shutdown");
        super.onShutdown();
    }

    @Override
    public boolean onUnbind(android.content.Intent intent) {
        Log.i(Reco.TAG, "VoiceInteractionService unbind");
        return super.onUnbind(intent);
    }

    @Override
    public void onLaunchVoiceAssistFromKeyguard() {
        Log.i(Reco.TAG, "锁屏语音键");
    }
}
