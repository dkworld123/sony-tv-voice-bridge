package com.dk.tvmic;

import android.os.Bundle;
import android.service.voice.VoiceInteractionSession;
import android.service.voice.VoiceInteractionSessionService;
import android.util.Log;

public class DKVoiceSessionService extends VoiceInteractionSessionService {

    @Override
    public VoiceInteractionSession onNewSession(Bundle args) {
        Log.i(Reco.TAG, "新建语音会话");
        return new DKVoiceSession(this);
    }
}
