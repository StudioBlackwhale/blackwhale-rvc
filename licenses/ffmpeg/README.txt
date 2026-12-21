Blackwhale RVCv2 Client
FFmpeg 8.0.1 and Python bindings

This software uses code of FFmpeg licensed under the GNU Lesser General
Public License version 3 or later. Copyright the FFmpeg contributors.
https://ffmpeg.org/
https://ffmpeg.org/releases/ffmpeg-8.0.1.tar.xz
SHA-256 05ee0b03119b45c0bdb4df654b96802e909e0a752f72e4fe3794f487229e5a41

Studio Blackwhale, 2026-12-22
The Windows shared libraries were built from that release. In
libavcodec/libsvtav1.c the SVT-AV1 quantization field was updated from
enable_adaptive_quantization to aq_mode for compatibility with 4.3.1.
GPL and nonfree features, libx264, libx265 and OpenH264 were disabled.

The PyAV 17.0.1 Python extension modules use the BSD 3-Clause License.
The package version, dependency metadata and Windows import names were
adjusted to use these shared libraries. The original PyAV license is in
runtime/Lib/site-packages/av-17.0.1+blackwhale.lgpl1.dist-info/licenses/.
https://github.com/PyAV-Org/PyAV/tree/v17.0.1

See COPYING.LGPLv3 and COPYING.GPLv3 for the terms. FFmpeg libraries in
runtime/Lib/site-packages/av.libs can be replaced with interface-compatible
modified versions. You may debug changes to those libraries, including by
reverse engineering for that purpose. Close the program before replacement.
See ../ffmpeg-deps/README.txt for the third-party libraries.
Build instructions, the configuration script and the compatibility change
are in this directory under build/.