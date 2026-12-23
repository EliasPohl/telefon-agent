#!/bin/bash
# Baut die pjsua2-Bindung der Gateway-App in Linux (offizielle Quellen: Debian, Google NDK, GitHub, openssl.org)
set -euo pipefail
apt-get update -qq && apt-get install -y -qq --no-install-recommends swig make perl curl unzip ca-certificates file patch pkg-config >/dev/null
mkdir -p /work && cd /work
if [ ! -d android-ndk-r28c ]; then
  curl -fsSL -o ndk.zip https://dl.google.com/android/repository/android-ndk-r28c-linux.zip
  unzip -q ndk.zip && rm ndk.zip
fi
grep -q 28.2.13676358 android-ndk-r28c/source.properties
swig -version | grep Version
rm -rf /work/mod && cp -r /repo/sip-pjsua2 /work/mod && rm -rf /work/mod/src/generated /work/mod/build && find /work/mod/native -type f -exec sed -i "s/\r$//" {} +
ANDROID_HOME=/work ANDROID_NDK_ROOT=/work/android-ndk-r28c PJ_WORK=/work/pj bash /work/mod/native/build-pjsua2.sh
rm -rf /repo/sip-pjsua2/src/generated && cp -r /work/mod/src/generated /repo/sip-pjsua2/src/generated
ls -l /repo/sip-pjsua2/src/generated/jniLibs/*/
