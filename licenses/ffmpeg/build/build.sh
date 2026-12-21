#!/usr/bin/env bash
set -euo pipefail
root="$PWD"
export PATH="$root/tools/ucrt64/bin:$root/tools/usr/bin:/usr/bin:/c/Windows/System32:/c/Windows"
export TMPDIR="$root/tmp" TEMP="$root/tmp" TMP="$root/tmp" LC_ALL=C
export PKG_CONFIG_PATH="$(cygpath -m "$root/tools/ucrt64/lib/pkgconfig")"
export SOURCE_DATE_EPOCH=1763606371
mkdir -p build prefix tmp
for lib in opus ogg vorbis speex opencore-amrnb dav1d vpx libwebp vpl SvtAv1Enc ffnvcodec;do echo "$lib: $(pkg-config --modversion "$lib")";done
cd build
if [ ! -s ffbuild/config.mak ] || [ ! -f Makefile ]; then
 ../ffmpeg-8.0.1/configure --prefix="$root/prefix" --target-os=mingw32 --arch=x86_64 --cc=gcc --cxx=g++ --pkg-config=pkg-config --disable-static --enable-shared --disable-programs --disable-doc --disable-debug --disable-gpl --disable-nonfree --disable-libx264 --disable-libx265 --disable-libopenh264 --disable-libxml2 --disable-lzma --disable-libtheora --disable-libfreetype --disable-libfontconfig --disable-libbluray --disable-libopenjpeg --enable-mediafoundation --enable-version3 --disable-alsa --disable-gnutls --enable-libdav1d --enable-libmp3lame --enable-libopencore-amrnb --enable-libopencore-amrwb --enable-libopus --enable-libspeex --enable-libsvtav1 --enable-libvorbis --enable-libvpx --enable-libwebp --disable-libxcb --enable-zlib --enable-nvenc --enable-nvdec --enable-amf --enable-libvpl --disable-encoder=avui,dca,mlp,opus,s302m,sonic,sonic_ls,truehd,vorbis --disable-decoder=sonic --disable-libjack --disable-indev=jack --disable-bzlib --disable-libzvbi
fi
# Keep the absolute drive and username out of av*_configuration() strings.
sed -i 's|--prefix=[^ ]*/prefix |--prefix=../prefix |' config.h
for flag in GPL NONFREE LIBX264 LIBX265 LIBOPENH264; do grep -q "^#define CONFIG_$flag 0" config.h || { echo "unexpected $flag";exit 20; }; done
make -j"${JOBS:-14}" all
make -j6 install
echo FINISHED
