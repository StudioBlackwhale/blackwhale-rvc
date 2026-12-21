GCC 16.2.0 shared runtimes for the FAISS OpenBLAS build on Windows
==================================================================

The two DLLs below are the unmodified MSYS2 UCRT64 16.2.0-7 builds.
The package metadata includes documentation terms. The runtime files
selected here are just the two DLLs. The GCC manual, static and import
libraries and the other contents of these binary packages are omitted.

libgfortran-5.dll
DLL SHA-256 36083c92d429c4e1c0a71de5cf85ca0857100bda61b17071a80097986e8657b3
https://packages.msys2.org/packages/mingw-w64-ucrt-x86_64-libgfortran
https://repo.msys2.org/mingw/ucrt64/mingw-w64-ucrt-x86_64-libgfortran-16.2.0-7-any.pkg.tar.zst
Binary package SHA-256 0546991e54fbcb42e2da8183d2929517f4b24f6e2f8c8f29dba4bc38bc91fbac
Package license expression GPL-3.0-or-later WITH GCC-exception-3.1 AND GFDL-1.3-or-later
COPYING.RUNTIME is reproduced in ../GCC-Runtime-Exception-3.1.txt
COPYING3 is reproduced in ../GCC-GPL-3.0.txt

libquadmath-0.dll
DLL SHA-256 a7acad982c59a2de887554190767e6a88a54cf8edb0dbcc2da77c7eb20fe52b5
https://packages.msys2.org/packages/mingw-w64-ucrt-x86_64-libquadmath
https://repo.msys2.org/mingw/ucrt64/mingw-w64-ucrt-x86_64-libquadmath-16.2.0-7-any.pkg.tar.zst
Binary package SHA-256 3ad7b841a0579da5462a6f82c773a2fe9ef4b7cfb5ba98474ad9a32365b5a508
Package license expression LGPL-2.1-or-later AND GFDL-1.2-or-later
COPYING.LIB is reproduced in ../libquadmath-LGPL-2.1.txt

Runtime and source materials
----------------------------
The libgfortran sources grant the GCC Runtime Library Exception 3.1
where indicated. The exception has conditions on the compilation process.
It does not extend automatically to other libraries.
https://spdx.org/licenses/GCC-exception-3.1.html

The libquadmath package supplies the GNU Lesser General Public License
version 2.1. Individual files include terms allowing version 2 or later
of the GNU Library General Public License, terms allowing version 2.1
or later and third-party notices. See libquadmath-notices.txt.
https://spdx.org/licenses/LGPL-2.1-or-later.html

You may modify and replace the library with an interface-compatible build
and reverse engineer the application to debug those modifications. Close
the application before replacing the matching DLL in
runtime/Lib/site-packages/faiss_cpu.libs. Keep a copy of the original.
See libgfortran-notices.txt and libquadmath-notices.txt for source credits.

MSYS2 source package with PKGBUILD, upstream source and patches
https://repo.msys2.org/mingw/sources/mingw-w64-gcc-16.2.0-7.src.tar.zst
Source package SHA-256 bdd1b2cd820cd67d38b42a174180bdd589b80b97af1a8b042d6c4da9176bac93
gcc-16.2.0.tar.xz SHA-256 e6738e29597f733270731aa90600f37ffdc045079dfc27ec7e8192cc81085c3e
The packaging recipe includes the two libgfortran locale fixes in
0024-libgfortran-Guard-locale-restoration-for-formatted-I0.patch
and 0025-libgfortran-Copy-LC_NUMERIC-string-for-formatted-IO.patch.
Source and package build guide
https://www.msys2.org/wiki/Creating-Packages/
