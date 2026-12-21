Blackwhale RVCv2 Client
FFmpeg dependencies for Windows x64

This product uses the LAME MP3 encoder.
https://lame.sourceforge.io/

mpg123
Copyright (c) 1995-2020 by Michael Hipp and others,
free software under the terms of the LGPL v2.1
https://www.mpg123.de/

GNU libiconv
Copyright (C) 1999-2026 Free Software Foundation, Inc.
https://www.gnu.org/software/libiconv/

LAME, mpg123 and libiconv are separate shared libraries. See lame/COPYING,
mpg123/COPYING and libiconv/COPYING.LIB and the notices in those directories.
The libiconv command-line program is not included. The interface headers for
NVIDIA NVENC/NVDEC and AMD AMF are build inputs only. Their notices pertain
to those headers. The GPU drivers are supplied separately by their vendors.

The library licenses permit users to modify the covered libraries, replace
them with compatible versions and debug their changes, as provided in the
respective terms. See each license for details and applicable warranty
disclaimers. The GCC runtime libraries include their own terms and the GCC
Runtime Library Exception in COPYING.RUNTIME. The notices for supporting
components are preserved with each project. Some notices cover only parts of
an upstream source tree.

Source and build information

The DLLs listed below come from MSYS2 UCRT64 packages. The source URLs refer
to the matching MSYS2 source packages, including the build recipes. For each
component, components.json identifies its package, SHA-256 values, original
binary URL, source URL and license documents. When a source package digest
is unavailable, the hash of PKGBUILD identifies its recipe.

In an MSYS2 build environment, unpack the versioned source archive, change
to its PKGBUILD directory, review the recipe and run
    MINGW_ARCH=ucrt64 makepkg-mingw -sCLf
The build may need the development packages, signing keys and toolchain
appropriate for the original version. The DLLs are in ucrt64/bin in the
built package. The host program loads these libraries from the av.libs
folder beside the av Python package. Close the program before replacing
a library. Keep its filename, architecture and ABI compatible.
https://www.msys2.org/wiki/Creating-Packages/

Component index

lame 4.1-1  |  LGPL-2.0-or-later
    libmp3lame-0.dll
    https://repo.msys2.org/mingw/sources/mingw-w64-lame-4.1-1.src.tar.zst

mpg123 1.34.1-1  |  LGPL-2.1-only
    libmpg123-0.dll
    https://repo.msys2.org/mingw/sources/mingw-w64-mpg123-1.34.1-1.src.tar.zst

libiconv 1.19.1-1  |  LGPL-2.1-or-later (library only)
    libiconv-2.dll
    https://repo.msys2.org/mingw/sources/mingw-w64-libiconv-1.19.1-1.src.tar.zst

opencore-amr 0.1.6-1  |  Apache-2.0
    libopencore-amrnb-0.dll, libopencore-amrwb-0.dll
    https://repo.msys2.org/mingw/sources/mingw-w64-opencore-amr-0.1.6-1.src.tar.zst

libogg 1.3.6-1  |  BSD-3-Clause
    libogg-0.dll
    https://repo.msys2.org/mingw/sources/mingw-w64-libogg-1.3.6-1.src.tar.zst

libvorbis 1.3.7-3  |  BSD-3-Clause
    libvorbis-0.dll, libvorbisenc-2.dll
    https://repo.msys2.org/mingw/sources/mingw-w64-libvorbis-1.3.7-3.src.tar.zst

opus 1.6.1-2  |  BSD-3-Clause
    libopus-0.dll
    https://repo.msys2.org/mingw/sources/mingw-w64-opus-1.6.1-2.src.tar.zst

speex 1.2.1-1  |  BSD-3-Clause
    libspeex-1.dll
    https://repo.msys2.org/mingw/sources/mingw-w64-speex-1.2.1-1.src.tar.zst

dav1d 1.5.5-1  |  BSD-2-Clause
    libdav1d-7.dll
    https://repo.msys2.org/mingw/sources/mingw-w64-dav1d-1.5.5-1.src.tar.zst

libvpx 1.17.0-1  |  BSD-3-Clause
    libvpx-1.dll
    https://repo.msys2.org/mingw/sources/mingw-w64-libvpx-1.17.0-1.src.tar.zst

libwebp 1.6.0-1  |  BSD-3-Clause
    libsharpyuv-0.dll, libwebp-7.dll, libwebpmux-3.dll
    https://repo.msys2.org/mingw/sources/mingw-w64-libwebp-1.6.0-1.src.tar.zst

libvpl 2.17.0-1  |  MIT
    libvpl-2.dll
    https://repo.msys2.org/mingw/sources/mingw-w64-libvpl-2.17.0-1.src.tar.zst

svt-av1 4.3.1-1  |  BSD-3-Clause-Clear plus component notices
    libsvtav1enc-4.dll
    https://repo.msys2.org/mingw/sources/mingw-w64-svt-av1-4.3.1-1.src.tar.zst

zlib 1.4-3  |  Zlib
    libz-1.dll
    https://repo.msys2.org/mingw/sources/mingw-w64-zlib-1.4-3.src.tar.zst

libwinpthread 14.0.0.r777.g38da246f8-2  |  MIT and BSD-3-Clause
    libwinpthread-1.dll
    https://repo.msys2.org/mingw/sources/mingw-w64-winpthreads-14.0.0.r777.g38da246f8-2.src.tar.zst

libgcc 16.2.0-7  |  GPL-3.0-or-later WITH GCC-exception-3.1 (see included terms)
    libgcc_s_seh-1.dll
    https://repo.msys2.org/mingw/sources/mingw-w64-gcc-16.2.0-7.src.tar.zst

libstdc++ 16.2.0-7  |  GPL-3.0-or-later WITH GCC-exception-3.1 (see included terms)
    libstdc++-6.dll
    https://repo.msys2.org/mingw/sources/mingw-w64-gcc-16.2.0-7.src.tar.zst

ffnvcodec-headers 13.0.19.0-1  |  MIT (headers only)
    Build headers
    https://repo.msys2.org/mingw/sources/mingw-w64-ffnvcodec-headers-13.0.19.0-1.src.tar.zst

amf-headers 1.5.3-1  |  MIT (headers only)
    Build headers
    https://repo.msys2.org/mingw/sources/mingw-w64-amf-headers-1.5.3-1.src.tar.zst
