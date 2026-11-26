package com.dk.tvmic;

import android.content.Context;
import android.os.Bundle;
import android.service.voice.VoiceInteractionSession;
import android.util.Log;

/**
 * 零界面的语音会话：不 setContentView，用户按语音键后画面上什么都不出现，
 * 只在后台完成"要麦克风 -> 百度识别 -> 转发给 NAS"。
 */
public class DKVoiceSession extends VoiceInteractionSession {

    public DKVoiceSession(Context context) {
        super(context);
    }

    @Override
    public void onShow(Bundle args, int showFlags) {
        super.onShow(args, showFlags);
        Log.i(Reco.TAG, "语音会话开始（showFlags=" + showFlags + "）");
        // 关掉系统的助手 UI（默认的语音提示动画），保持画面不变
        try {
            setUiEnabled(false);
        } catch (Throwable t) {
            Log.w(Reco.TAG, "setUiEnabled 失败: " + t);
        }
        final android.content.Context ctx = getContext();
        Reco.listen(ctx, new Reco.Done() {
            public void onResult(String text) {
                if (text != null) {
                    Log.i(Reco.TAG, "转发到桥：" + text);
                    Reco.send(ctx, text, true);
                }
                finish();
            }
        }, 15000);
    }

    @Override
    public void onHide() {
        Log.i(Reco.TAG, "语音会话结束");
        super.onHide();
    }
}
