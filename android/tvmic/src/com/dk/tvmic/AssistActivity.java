package com.dk.tvmic;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;
import android.util.Log;

/**
 * 透明 Activity：语音键/手动触发时的入口。
 * 不画任何界面（透明主题 + 不 setContentView），只做识别和转发。
 *
 * 调试用：am start -n com.dk.tvmic/.AssistActivity --es q "我要听周杰伦的歌"
 * 会跳过识别直接把文字发给桥，用来验证电视->NAS 的链路。
 */
public class AssistActivity extends Activity {

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        Intent it = getIntent();
        String direct = it == null ? null : it.getStringExtra("q");
        if (direct != null && !direct.isEmpty()) {
            Log.i(Reco.TAG, "调试直发：" + direct);
            Reco.send(this, direct, true);
            finish();
            return;
        }
        Log.i(Reco.TAG, "AssistActivity 启动");
        listen();
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        String direct = intent == null ? null : intent.getStringExtra("q");
        if (direct != null && !direct.isEmpty()) {
            Reco.send(this, direct, true);
            finish();
            return;
        }
        listen();
    }

    private void listen() {
        final AssistActivity self = this;
        Reco.listen(this, new Reco.Done() {
            public void onResult(String text) {
                if (text != null) {
                    Log.i(Reco.TAG, "转发到桥：" + text);
                    Reco.send(self, text, true);
                }
                finish();
                overridePendingTransition(0, 0);
            }
        }, 15000);
    }

    @Override
    public void onBackPressed() {
        finish();
    }
}
