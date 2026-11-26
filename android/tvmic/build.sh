#!/bin/bash
set -e
ROOT="/c/Users/Administrator/WorkBuddy/2026-11-26-16-01-56"
T="$ROOT/tools"
SDK="$T/android-sdk"
BT="$SDK/build-tools/30.0.3"
JAR="$SDK/platforms/android-28/android.jar"
export JAVA_HOME="$T/jdk-17.0.21.1+2"
export PATH="$JAVA_HOME/bin:$PATH"
P="$ROOT/tvmic"
OUT="$P/build"
rm -rf "$OUT"; mkdir -p "$OUT/classes" "$OUT/dex"

echo "== 1. 生成签名密钥 =="
if [ ! -f "$P/debug.keystore" ]; then
  "$JAVA_HOME/bin/keytool.exe" -genkeypair -keystore "$P/debug.keystore" \
    -storepass android -keypass android -alias androiddebugkey \
    -keyalg RSA -keysize 2048 -validity 10000 \
    -dname "CN=Android Debug,O=Android,C=US" >/dev/null 2>&1
  echo "   keystore created"
else
  echo "   keystore exists"
fi

echo "== 2. aapt2 编译资源 / 链接清单 =="
"$BT/aapt2.exe" compile --dir "$P/res" -o "$OUT/res.zip"
"$BT/aapt2.exe" link -o "$OUT/base.apk" \
  -I "$JAR" \
  --manifest "$P/AndroidManifest.xml" \
  "$OUT/res.zip" \
  --min-sdk-version 21 --target-sdk-version 28 \
  --version-code 2 --version-name 0.2
echo "   base.apk: $(stat -c%s "$OUT/base.apk") bytes"

echo "== 3. javac 编译 =="
"$JAVA_HOME/bin/javac.exe" -J-Duser.language=en -J-Duser.country=US \
  -source 8 -target 8 -nowarn -encoding UTF-8 \
  -bootclasspath "$JAR" -d "$OUT/classes" \
  $(find "$P/src" -name '*.java') 2>&1 | grep -v "^warning:" | grep -v "bootstrap class path" || true
echo "   classes:"; find "$OUT/classes" -name '*.class' | sed 's|.*/||'

echo "== 4. d8 转 dex =="
"$JAVA_HOME/bin/java.exe" -cp "$BT/lib/d8.jar" com.android.tools.r8.D8 \
  --min-api 21 --lib "$JAR" --output "$OUT/dex" \
  $(find "$OUT/classes" -name '*.class') 2>&1 | head -5
ls -la "$OUT/dex/"

echo "== 5. 打包 =="
cp "$OUT/base.apk" "$OUT/unsigned.apk"
python - "$OUT/unsigned.apk" "$OUT/dex/classes.dex" <<'PY'
import sys, zipfile, shutil
apk, dex = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(apk, 'a', zipfile.ZIP_DEFLATED) as z:
    z.write(dex, 'classes.dex')
print("   classes.dex added")
PY

echo "== 6. zipalign + 签名 =="
"$BT/zipalign.exe" -f 4 "$OUT/unsigned.apk" "$OUT/aligned.apk"
"$BT/apksigner.bat" sign --ks "$P/debug.keystore" --ks-pass pass:android \
  --key-pass pass:android --out "$P/tvmic-test.apk" "$OUT/aligned.apk" 2>&1 | tail -3

echo "== 完成 =="
ls -lh "$P/tvmic-test.apk"
"$BT/aapt.exe" dump badging "$P/tvmic-test.apk" 2>/dev/null | head -3
