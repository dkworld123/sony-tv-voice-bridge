#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""意图识别自测：不需要电视、不需要 HA、不需要曲库。

    python3 tests/test_intent.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "nas"))
import tv_voice_bridge as b  # noqa: E402


CTRL_CASES = [
    # ---- 下一首 ----
    ("下一首", "next"),
    ("下一曲", "next"),
    ("下一首歌", "next"),
    ("下一手", "next"),
    ("切歌", "next"),
    ("跳过这首", "next"),
    ("下一首嘛", "next"),
    ("帮我下一首", "next"),
    ("给我切歌噻", "next"),
    ("换一首", "next"),
    ("换一个", "next"),
    ("换首歌吧", "next"),
    ("再来一首", "next"),
    ("下一个", "next"),
    # ---- 上一首 ----
    ("上一首", "prev"),
    ("上一曲", "prev"),
    ("前一首", "prev"),
    ("往回切", "prev"),
    # ---- 暂停 ----
    ("暂停", "pause"),
    ("暂停一下", "pause"),
    ("停一下", "pause"),
    ("停", "pause"),
    ("别放了", "pause"),
    # ---- 继续 ----
    ("继续", "resume"),
    ("继续播放", "resume"),
    ("接着放", "resume"),
    ("恢复播放", "resume"),
    # ---- 播放/暂停切换 ----
    ("播放暂停", "playpause"),
    ("切换播放", "playpause"),
    # ---- 停止 ----
    ("停止播放", "stop"),
    ("关掉音乐", "stop"),
    ("不听了", "stop"),
    # ---- 重播 ----
    ("重播", "restart"),
    ("从头播放", "restart"),
    ("再放一遍", "restart"),
    ("再来一遍", "restart"),
    # ---- 随机 / 循环 ----
    ("随机播放", "shuffle_on"),
    ("随机", "shuffle_on"),
    ("关闭随机", "shuffle_off"),
    ("单曲循环", "repeat_on"),
    ("关闭循环", "repeat_off"),
    # ---- 带歌名的不能误判成控制指令 ----
    ("换一首周杰伦的晴天", None),
    ("我要听周杰伦的歌", None),
    ("晴天", None),
    ("我要听暂停", None),
    ("我想看电影 下一集", None),
    # 严格词开头仍然算切歌
    ("下一首周杰伦的稻香", "next"),
]


def main():
    bad = 0
    for text, want in CTRL_CASES:
        got = b.control_intent(b.normalize(text))
        flag = "ok " if got == want else "FAIL"
        if got != want:
            bad += 1
        print(f"[{flag}] {text:20s} -> {got}  (期望 {want})")
    print()
    print("全部通过" if bad == 0 else f"{bad} 条不符合预期")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
