#!/usr/bin/env bash
# Recompile from a completed FFmpeg configure directory in an empty object tree.
# Run from the same MSYS working root as the upstream Blackwhale build.sh.
set -euo pipefail
root="$PWD"
export PATH="$root/tools/ucrt64/bin:$root/tools/usr/bin:/usr/bin:/c/Windows/System32:/c/Windows"
export SOURCE_DATE_EPOCH=1763606371 LC_ALL=C
src="$root/ffmpeg-8.0.1"
tools="$root/tools"
work="$root/pyav"
export TMPDIR="$work/tmp" TEMP="$work/tmp" TMP="$work/tmp"
export PKG_CONFIG_PATH="$(cygpath -m "$tools/ucrt64/lib/pkgconfig")"
target="$work/clean-build"
dest="$work/clean-prefix/bin"
[[ -f "$root/build/ffbuild/config.mak" && -f "$root/build/config.h" ]]
[[ ! -e "$target" && ! -e "$dest" ]]
grep -q 'param->aq_mode = 0;' "$src/libavcodec/libsvtav1.c"
grep -q -- '--prefix=../prefix ' "$root/build/config.h"
mkdir -p "$target" "$dest" "$TMPDIR"
cd "$root/build"
# Copy only generated configuration and source lists. Keep the original tree intact.
find . -type d -print0 | (cd "$target"; xargs -0 mkdir -p)
cp --parents Makefile config.asm config.h config_components.h ffbuild/.config \
    ffbuild/config.mak ffbuild/config.sh ffbuild/config.fate \
    libavcodec/*_list.c libavdevice/*_list.c libavfilter/*_list.c \
    libavformat/*_list.c libavutil/avconfig.h "$target/"
cd "$target"
# Keep source path mappings in the generated makefile, out of *_configuration().
win_src="$(cygpath -m "$src")"
win_build="$(cygpath -m "$target")"
win_tools="$(cygpath -m "$tools")"
map="-ffile-prefix-map=$win_src=ffmpeg-8.0.1 -ffile-prefix-map=$win_build=build -ffile-prefix-map=$win_tools=toolchain"
printf '\nCFLAGS += %s\nCXXFLAGS += %s\n' "$map" "$map" >> ffbuild/config.mak
sed -i 's|_DATADIR "[^"]*/prefix/share/ffmpeg"|_DATADIR "../prefix/share/ffmpeg"|' config.h
for flag in GPL NONFREE LIBX264 LIBX265 LIBOPENH264; do
    grep -q "^#define CONFIG_$flag 0" config.h
done
grep -q '^#define CONFIG_VERSION3 1' config.h
make -j15 all
for dll in avcodec-62 avdevice-62 avfilter-11 avformat-62 avutil-60 swresample-6 swscale-9; do
    install -m 755 "lib${dll%-*}/$dll.dll" "$dest/$dll.dll"
    strip "$dest/$dll.dll"
done
echo FINISHED
