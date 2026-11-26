package com.dk.tvmic;

import android.app.Activity;
import android.content.ComponentName;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.speech.RecognitionListener;
import android.speech.RecognizerIntent;
import android.speech.SpeechRecognizer;
import android.util.Log;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.util.ArrayList;
import java.util.List;

public class MainActivity extends Activity {

    static final String TAG = "TVMIC";
    static final int SR = 16000;

    TextView tv;
    final StringBuilder sb = new StringBuilder();
    final Handler ui = new Handler(Looper.getMainLooper());
    SpeechRecognizer recognizer;
    boolean loopMode = false;
    int attempts = 0;

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(0xFF101010);

        tv = new TextView(this);
        tv.setTextColor(0xFF00FF88);
        tv.setTextSize(14);
        tv.setPadding(24, 24, 24, 24);

        ScrollView sv = new ScrollView(this);
        sv.addView(tv);
        root.addView(sv, new LinearLayout.LayoutParams(-1, 0, 1f));

        Button btn = new Button(this);
        btn.setText("重新开始语音识别");
        btn.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) { startSpeech(null); }
        });
        root.addView(btn, new LinearLayout.LayoutParams(-1, -2));

        setContentView(root);

        if (checkSelfPermission(android.Manifest.permission.RECORD_AUDIO)
                != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{android.Manifest.permission.RECORD_AUDIO}, 1);
        }

        String mode = getIntent() == null ? null : getIntent().getStringExtra("mode");
        Log.i(TAG, "=== boot, mode=" + mode + " ===");
        if (mode == null) mode = "audio";

        if ("audio".equals(mode)) {
            log("== AudioRecord 探测（本机有没有可用麦克风输入）==");
            new Thread(new Runnable() { public void run() { runAudioTests(); } }).start();
        } else if ("speech".equals(mode)) {
            log("== SpeechRecognizer（系统默认服务）==");
            startSpeech(null);
        } else if ("sony".equals(mode)) {
            log("== SpeechRecognizer（索尼 VoiceRecognitionService）==");
            startSpeech(new ComponentName("com.sony.dtv.searchapp",
                    "com.sony.dtv.speechrecog.VoiceRecognitionService"));
        } else if ("loop".equals(mode)) {
            loopMode = true;
            log("== 循环监听模式：请按住遥控器语音键说话 ==");
            startSpeech(new ComponentName("com.sony.dtv.searchapp",
                    "com.sony.dtv.speechrecog.VoiceRecognitionService"));
        } else if ("duer".equals(mode)) {
            log("== SpeechRecognizer（百度 DuerSpeechService）==");
            startSpeech(new ComponentName("com.sony.dtv.searchapp",
                    "com.baidu.duer.services.tvservice.DuerSpeechService"));
        } else if ("all".equals(mode)) {
            new Thread(new Runnable() { public void run() { runAudioTests(); } }).start();
        }
    }

    void log(final String s) {
        Log.i(TAG, s);
        ui.post(new Runnable() {
            public void run() {
                sb.append(s).append("\n");
                if (sb.length() > 12000) sb.delete(0, sb.length() - 12000);
                tv.setText(sb.toString());
            }
        });
    }

    void runAudioTests() {
        int[] codes = {1, 6, 7, 0, 5};
        String[] names = {"MIC", "VOICE_RECOGNITION", "VOICE_COMMUNICATION", "DEFAULT", "CAMCORDER"};
        for (int i = 0; i < codes.length; i++) {
            testOne(codes[i], names[i]);
        }
        log("== AudioRecord 探测结束 ==");
    }

    void testOne(int source, String name) {
        AudioRecord rec = null;
        try {
            int minBuf = AudioRecord.getMinBufferSize(SR,
                    AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
            if (minBuf <= 0) minBuf = SR; // 1s fallback
            int bufSize = Math.max(minBuf, SR);

            rec = new AudioRecord(source, SR, AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT, bufSize * 2);
            if (rec.getState() != AudioRecord.STATE_INITIALIZED) {
                log("RESULT source=" + name + " INIT_FAIL state=" + rec.getState());
                return;
            }
            rec.startRecording();
            Thread.sleep(200);

            short[] buf = new short[bufSize / 2];
            int total = 0;
            int peak = 0;
            long t0 = System.currentTimeMillis();
            while (System.currentTimeMillis() - t0 < 2500) {
                int n = rec.read(buf, 0, buf.length);
                if (n > 0) {
                    total += n;
                    for (int i = 0; i < n; i++) {
                        int v = Math.abs(buf[i]);
                        if (v > peak) peak = v;
                    }
                } else if (n < 0) {
                    log("RESULT source=" + name + " READ_ERR n=" + n);
                    return;
                }
            }
            log("RESULT source=" + name + " OK samples=" + total + " peakAmp=" + peak
                    + (peak == 0 ? " (静音/无数据)" : " (有声音!)"));
        } catch (Throwable t) {
            log("RESULT source=" + name + " EX " + t.getClass().getSimpleName()
                    + ": " + t.getMessage());
        } finally {
            if (rec != null) {
                try { rec.stop(); } catch (Throwable ignored) {}
                try { rec.release(); } catch (Throwable ignored) {}
            }
        }
    }

    void nextRound() {
        if (!loopMode) return;
        if (attempts >= 200) {
            log("== 循环结束（200 轮）==");
            return;
        }
        log("--- 1.2 秒后开始第 " + (attempts + 1) + " 轮 ---");
        ui.postDelayed(new Runnable() {
            public void run() {
                startSpeech(new ComponentName("com.sony.dtv.searchapp",
                        "com.sony.dtv.speechrecog.VoiceRecognitionService"));
            }
        }, 1200);
    }

    void startSpeech(ComponentName comp) {
        attempts++;
        log("--- startSpeech #" + attempts + " " + (comp == null ? "default" : comp.flattenToShortString()));
        log("isRecognitionAvailable=" + SpeechRecognizer.isRecognitionAvailable(this));

        if (recognizer != null) {
            try { recognizer.destroy(); } catch (Throwable ignored) {}
            recognizer = null;
        }
        try {
            recognizer = (comp == null)
                    ? SpeechRecognizer.createSpeechRecognizer(this)
                    : SpeechRecognizer.createSpeechRecognizer(this, comp);
        } catch (Throwable t) {
            log("createSpeechRecognizer FAILED " + t);
            return;
        }

        recognizer.setRecognitionListener(new RecognitionListener() {
            public void onReadyForSpeech(Bundle p) { log("[cb] onReadyForSpeech"); }
            public void onBeginningOfSpeech() { log("[cb] onBeginningOfSpeech 说话中..."); }
            public void onRmsChanged(float rms) {
                if (rms > 0) log("[cb] rms=" + rms);
            }
            public void onBufferReceived(byte[] buffer) {
                log("[cb] onBufferReceived bytes=" + (buffer == null ? 0 : buffer.length));
            }
            public void onEndOfSpeech() { log("[cb] onEndOfSpeech"); }
            public void onError(int e) {
                log("[cb] onError code=" + e + " (" + errName(e) + ")");
                nextRound();
            }
            public void onResults(Bundle r) {
                List<String> list = r == null ? null
                        : r.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
                log("[cb] onResults: " + (list == null ? "null" : list.toString()));
                nextRound();
            }
            public void onPartialResults(Bundle r) {
                List<String> list = r == null ? null
                        : r.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
                log("[cb] onPartial: " + (list == null ? "null" : list.toString()));
            }
            public void onEvent(int type, Bundle p) { log("[cb] onEvent type=" + type); }
        });

        Intent i = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH);
        i.putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL,
                RecognizerIntent.LANGUAGE_MODEL_FREE_FORM);
        i.putExtra(RecognizerIntent.EXTRA_LANGUAGE, "zh-CN");
        i.putExtra(RecognizerIntent.EXTRA_LANGUAGE_PREFERENCE, "zh-CN");
        i.putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true);
        i.putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 5);
        i.putExtra(RecognizerIntent.EXTRA_CALLING_PACKAGE, getPackageName());
        try {
            recognizer.startListening(i);
            log("startListening 已发出，请按住遥控器语音键说话");
        } catch (Throwable t) {
            log("startListening FAILED " + t);
        }
    }

    static String errName(int e) {
        switch (e) {
            case SpeechRecognizer.ERROR_AUDIO: return "AUDIO";
            case SpeechRecognizer.ERROR_CLIENT: return "CLIENT";
            case SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS: return "NO_PERMISSION";
            case SpeechRecognizer.ERROR_NETWORK: return "NETWORK";
            case SpeechRecognizer.ERROR_NETWORK_TIMEOUT: return "NET_TIMEOUT";
            case SpeechRecognizer.ERROR_NO_MATCH: return "NO_MATCH";
            case SpeechRecognizer.ERROR_RECOGNIZER_BUSY: return "BUSY";
            case SpeechRecognizer.ERROR_SERVER: return "SERVER";
            case SpeechRecognizer.ERROR_SPEECH_TIMEOUT: return "SPEECH_TIMEOUT";
            default: return "?";
        }
    }

    @Override
    protected void onDestroy() {
        if (recognizer != null) {
            try { recognizer.destroy(); } catch (Throwable ignored) {}
        }
        super.onDestroy();
    }
}
