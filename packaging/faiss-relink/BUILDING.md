# FAISS CPU 1.16.1 on Windows x64

Use the FAISS source companion Blackwhale-RVC-4.0-FAISS-sources.zip.
The relink.py file in this directory is also in the root of that kit.
Use a new working directory. The script requires Python 3.11+, tar.exe
with zstd support, and a MSYS2 UCRT64 GCC toolchain.

1. Extract the FAISS source companion. Use SHA256SUMS.txt to check the
   extracted files. inputs.json contains the exact names, URLs and SHA-256
   digests of the two runtime packages and the UCRT64 compiler packages.
   Place the two runtime packages, unchanged, in a packages directory.
   Use the compiler from a matching UCRT64 environment, or extract the
   pinned toolchain packages into a separate tools directory with
   tar.exe -xf for each verified package. Keep the compiler and package
   directories outside the payload.
2. From the extracted kit root in PowerShell, run the following with
   Python 3.11 or later, replacing the example paths as needed.

       python -I -B relink.py . .\packages .\tools\ucrt64\bin .\build

   The script creates build\faiss_cpu.libs with three DLLs. The original
   OpenBLAS link objects and .def are taken from the upstream x64 release.
   The DLL entry point uses exports/dllinit.c and a minimal Windows include.
   cprintf.def imports _cprintf from msvcrt.dll for the existing objects.
   GCC dynamically links libgfortran-5.dll, which loads libquadmath-0.dll.
   The Windows GCC support and winpthreads DLLs are reused from av.libs.
3. To prepare the locked application, start from unmodified faiss-cpu
   1.16.1 (cp314-cp314-win_amd64) and the pinned Blackwhale PyAV wheel.
   Close all users of the payload. Provide a fresh backup directory on
   the same volume as the runtime, outside the payload.

       python -I -B prepare_faiss_runtime.py --runtime .\payload\runtime --apply --inputs .\build\faiss_cpu.libs --backup .\faiss-original
       python -I -B prepare_faiss_runtime.py --runtime .\payload\runtime --check

   The preparation script is for the distributor. It checks the pinned
   inputs and output. A different compiler, runtime, library or source
   may change output hashes. Review the change and update the package
   hashes for a new distributor build. A recipient replacing a shared
   library can simply install the compatible replacement next to the
   original after moving the original to a backup location. The client
   does not invoke package hash verification at run time.
4. For a modified OpenBLAS link, adjust the files referenced by
   inputs.json, preserving the DLL interface. Update the corresponding
   digests in your working copy or run the GCC commands in relink.py
   directly. Edit libquadmath separately by unpacking the included MSYS2
   GCC .src.tar.zst. Apply the included patches as directed by PKGBUILD.
   In a UCRT64 development shell with the MSYS2 packaging prerequisites,
   use makepkg-mingw to build the matching package from that recipe.
   Replace libquadmath-0.dll with the modified DLL. Preserve the
   libquadmath ABI and the required Windows runtime dependencies.
   https://www.msys2.org/wiki/Creating-Packages/

No original OpenBLAS DLL or application executables are part of this kit.
The application sources and other dependencies are provided separately.
