# SoundFile and libsndfile

Blackwhale RVCv2 Client uses SoundFile and libsndfile.
Studio Blackwhale, Windows x64 build, 2026-12-22.

The SoundFile Python wrapper is based on 0.14.0 under BSD-3-Clause.
The version tag and wheel metadata were adjusted, an explanation was
added before the upstream notices and the native library was replaced.
See runtime/Lib/site-packages/soundfile-0.14.0+blackwhale.lgpl1.dist-info/LICENSE
and runtime/Lib/site-packages/licensing/license_notes.md.

The wrapper dynamically loads
runtime/Lib/site-packages/_soundfile_data/libsndfile_x64.dll.
This DLL was rebuilt from libsndfile 1.2.2 by Erik de Castro Lopo and
contributors, licensed under the GNU Lesser General Public License,
version 2.1 or later. The license texts are supplied at
runtime/Lib/site-packages/_soundfile_data/COPYING,
licenses/ffmpeg/COPYING.LGPLv3 and licenses/ffmpeg/COPYING.GPLv3.

The library incorporates the Xiph codecs Ogg 1.3.5, Vorbis 1.3.7,
FLAC 1.4.3 and Opus 1.5.2. The GSM 06.10, G72x and Apple Lossless
components of libsndfile are covered by their respective notices.
See the original texts in this folder.

We acknowledge the LAME project (https://lame.sourceforge.io/) and
its contributors. LAME 3.100 is used only for encoding, without mpglib.
MPEG decoding uses mpg123 1.32.9, copyright (c) 1995-2020 by Michael Hipp
and others, free software under the terms of the LGPL v2.1.
On 2026-12-22 Studio Blackwhale applied three Microsoft vcpkg patches
for mpg123 symbol exports, floating point detection and package metadata.
Their text and instructions are supplied with the source materials.
The five affected files are identified and dated in the rebuild process.
This folder contains the Microsoft vcpkg license and codec notices.

You may use interface-compatible modified builds of this library.
Reverse engineering to debug those modifications is permitted.
The source companion Blackwhale-RVC-4.0-SoundFile-sources.zip contains
the matching archives, patches and build instructions. To modify a
statically linked codec, rebuild that codec and relink libsndfile as
documented in the companion. Close the app, retain a backup and replace
the DLL named above with your ABI-compatible version. Replacement does
not require a new Python wheel. An app update can restore the packaged DLL.

Upstream projects and license information
https://pypi.org/project/soundfile/0.14.0/
https://github.com/libsndfile/libsndfile/tree/1.2.2
https://github.com/xiph/flac/tree/1.4.3
https://github.com/xiph/ogg/tree/v1.3.5
https://github.com/xiph/vorbis/tree/v1.3.7
https://github.com/xiph/opus/tree/v1.5.2
https://lame.sourceforge.io/
https://www.mpg123.de/
https://github.com/microsoft/vcpkg/tree/80d54ff62d528339c626a6fbc3489a7f25956ade/ports/mpg123
