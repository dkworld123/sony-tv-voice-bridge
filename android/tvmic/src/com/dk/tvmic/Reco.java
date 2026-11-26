package com.dk.tvmic;

import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.speech.RecognitionListener;
import android.speech.RecognizerIntent;
import android.speech.SpeechRecognizer;
import android.util.Log;

import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.util.List;

/**
 * 遥控器语音 -> 文字 -> NAS 桥接。
 *
 * 关键点：国行索尼的遥控器麦克风走私有 B3DS 通道，AudioRecord 拿不到任何 PCM
 * （实测 5 种音源全部 INIT_FAIL），但索尼的 VoiceRecognitionService 允许第三方绑定，
 * 由它去要麦克风、交给百度识别，我们只取识别后的文字。
 */
public final class Reco {

    static final String TAG = "TVMIC";
    static final String SONY_PKG = "com.sony.dtv.searchapp";
    static final String SONY_SVC = "com.sony.dtv.speechrecog.VoiceRecognitionService";
    // 改成你跑 tv_voice_bridge.py 那台机器的地址和端口
    static final String BRIDGE = "http://192.168.1.100:8971/voice";

    public interface Done {
        void onResult(String text);
    }

    private Reco() {
    }

    public static void listen(final Context ctx, final Done cb) {
        listen(ctx, cb, 15000);
    }

    public static void listen(final Context ctx, final Done cb, final long timeoutMs) {
        final Handler h = new Handler(Looper.getMainLooper());
        SpeechRecognizer sr;
        try {
            sr = SpeechRecognizer.createSpeechRecognizer(ctx,
                    new ComponentName(SONY_PKG, SONY_SVC));
        } catch (Throwable t) {
            Log.w(TAG, "createSpeechRecognizer 失败: " + t);
            h.post(new Runnable() {
                public void run() { cb.onResult(null); }
            });
            return;
        }

        final SpeechRecognizer rec = sr;
        final boolean[] done = {false};

        final Runnable abort = new Runnable() {
            public void run() {
                if (done[0]) return;
                done[0] = true;
                Log.i(TAG, "识别超时/无语音输入，放弃");
                try { rec.cancel(); } catch (Throwable ignored) {}
                try { rec.destroy(); } catch (Throwable ignored) {}
                cb.onResult(null);
            }
        };

        rec.setRecognitionListener(new RecognitionListener() {
            public void onReadyForSpeech(Bundle b) { Log.i(TAG, "麦克风就绪"); }

            public void onBeginningOfSpeech() { Log.i(TAG, "开始说话"); }

            public void onRmsChanged(float rms) { }

            public void onBufferReceived(byte[] buf) { }

            public void onEndOfSpeech() { Log.i(TAG, "说话结束"); }

            public void onError(int e) {
                if (done[0]) return;
                done[0] = true;
                Log.i(TAG, "识别出错 code=" + e);
                h.removeCallbacks(abort);
                try { rec.destroy(); } catch (Throwable ignored) {}
                cb.onResult(null);
            }

            public void onResults(Bundle r) {
                if (done[0]) return;
                done[0] = true;
                h.removeCallbacks(abort);
                List<String> list = r == null ? null
                        : r.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
                String best = (list == null || list.isEmpty()) ? null : list.get(0);
                Log.i(TAG, "识别结果=" + best + " 候选=" + list);
                try { rec.destroy(); } catch (Throwable ignored) {}
                cb.onResult(best);
            }

            public void onPartialResults(Bundle r) {
                List<String> list = r == null ? null
                        : r.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
                if (list != null && !list.isEmpty()) Log.i(TAG, "中间结果=" + list.get(0));
            }

            public void onEvent(int type, Bundle b) { }
        });

        Intent i = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH);
        i.putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL,
                RecognizerIntent.LANGUAGE_MODEL_FREE_FORM);
        i.putExtra(RecognizerIntent.EXTRA_LANGUAGE, "zh-CN");
        i.putExtra(RecognizerIntent.EXTRA_LANGUAGE_PREFERENCE, "zh-CN");
        i.putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true);
        i.putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 3);
        i.putExtra(RecognizerIntent.EXTRA_CALLING_PACKAGE, ctx.getPackageName());
        try {
            rec.startListening(i);
            h.postDelayed(abort, timeoutMs);
        } catch (Throwable t) {
            Log.w(TAG, "startListening 失败: " + t);
            abort.run();
        }
    }

    /** 把识别文字发给 NAS 桥；桥负责曲库匹配和播放。
     *  没命中曲库时（fallback=true）把这句话转回索尼的搜索框，保留原来的搜片能力。 */
    public static void send(final Context ctx, final String text, final boolean fallback) {
        if (text == null || text.trim().isEmpty()) return;
        new Thread(new Runnable() {
            public void run() {
                HttpURLConnection c = null;
                boolean hit = false;
                try {
                    String url = BRIDGE + "?q=" + URLEncoder.encode(text, "UTF-8");
                    c = (HttpURLConnection) new URL(url).openConnection();
                    c.setConnectTimeout(4000);
                    c.setReadTimeout(9000);
                    c.setRequestMethod("GET");
                    int code = c.getResponseCode();
                    String body = "";
                    try {
                        InputStream in = c.getInputStream();
                        byte[] buf = new byte[1024];
                        int n = in.read(buf);
                        if (n > 0) body = new String(buf, 0, n, "UTF-8");
                        in.close();
                    } catch (Throwable ignored) {
                    }
                    hit = body.contains("\"hit\": true");
                    Log.i(TAG, "桥返回 " + code + " hit=" + hit + " " + body);
                } catch (Throwable t) {
                    Log.w(TAG, "连不上桥: " + t);
                } finally {
                    if (c != null) c.disconnect();
                }
                if (!hit && fallback) openSonySearch(ctx, text);
            }
        }).start();
    }

    /** 曲库没这首歌时，把文字塞回索尼的搜索页，保持原来的找片体验 */
    static void openSonySearch(Context ctx, String q) {
        try {
            Intent i = new Intent(Intent.ACTION_SEARCH);
            i.setComponent(new ComponentName("com.sony.dtv.searchapp",
                    "com.sony.dtv.search.app.TextSearchActivity"));
            i.putExtra(android.app.SearchManager.QUERY, q);
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            ctx.startActivity(i);
            Log.i(TAG, "转回电视搜索：" + q);
        } catch (Throwable t) {
            Log.w(TAG, "转搜索失败: " + t);
        }
    }
}
