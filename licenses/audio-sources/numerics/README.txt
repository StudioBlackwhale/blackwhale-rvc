Numerical libraries shipped with Blackwhale RVCv2 Client 4.0
=============================================================

FAISS CPU 1.16.1
----------------
Studio Blackwhale, 2026-12-22. The Windows x64 package was adapted to use
a relinked OpenBLAS 0.3.30 LP64 shared library and the GCC 16.2.0 runtime.
The FAISS extension and faiss.dll are unchanged. The package initializer
uses temporary Windows DLL search directories when loading faiss.dll.
The distribution RECORD reflects the changes. The original package
license and third-party notices are in its dist-info/licenses directory.

Relative to runtime/Lib/site-packages, faiss_cpu.libs contains:
  libopenblas.dll      OpenBLAS 0.3.30, LAPACK and LAPACKE
  libgfortran-5.dll    GNU Fortran runtime from MSYS2 GCC 16.2.0-7
  libquadmath-0.dll    GNU quad-precision math from MSYS2 GCC 16.2.0-7

The GNU libraries also use libgcc_s_seh-1.dll and libwinpthread-1.dll
already supplied under av.libs. See licenses/ffmpeg-deps/libgcc and
licenses/ffmpeg-deps/libwinpthread. The system msvcrt.dll provides
the _cprintf symbol referenced by the original OpenBLAS objects.

OpenBLAS, LAPACK, LAPACKE and MinGW-w64 license texts accompany this file.
The GCC Runtime Library Exception applies only where expressly granted.
See gcc16/README.txt for the compiler runtime notices, source package,
checksums and build documentation. Retained files with earlier source
credits supplement the current notices where portions are shared.
The application permits replacing the shared libraries with compatible
modified versions and reverse engineering for debugging those changes.
Close the application and back up the original files before replacement.

Sources and link inputs
-----------------------
Source companion: Blackwhale-RVC-4.0-FAISS-sources.zip
Includes editable build and integration scripts, the separate OpenBLAS
archive and export definition, OpenBLAS source, GCC source with MSYS2
patches and recipe, and instructions for replacing the shared libraries.
See its README.txt, inputs.json and SHA256SUMS.txt.

OpenBLAS objects and export definition from the upstream x64 archive
https://github.com/OpenMathLib/OpenBLAS/releases/download/v0.3.30/OpenBLAS-0.3.30-x64.zip
SHA-256  8b04387766efc05c627e26d24797ec0d4ed4c105ec14fa7400aa84a02db22b66

OpenBLAS source including exports/dllinit.c
https://github.com/OpenMathLib/OpenBLAS/releases/download/v0.3.30/OpenBLAS-0.3.30.tar.gz
SHA-256  27342cff518646afb4c2b976d809102e368957974c250a25ccc965e53063c95d

Studio Blackwhale libopenblas.dll
SHA-256  138e45ab8e3b92a845236fa68ef53dd2efb15c97a76804472b14fd79f90a130b

NumPy 2.5.5 and SciPy 1.18.1
----------------------------
The OpenBLAS builds used by these packages are separate. Refer to
their bundled notices for the respective libraries and GCC runtime
terms. Paths below are relative to runtime/Lib/site-packages.
numpy-2.5.5.dist-info/licenses/LICENSE.txt
scipy-1.18.1.dist-info/LICENSE.txt
faiss_cpu-1.16.1.dist-info/licenses/THIRD_PARTY_NOTICES
