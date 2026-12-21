# Python-SoXR on Windows x64

## What is installed

Python-SoXR 1.2.0 and libsoxr 0.1.3-28-g88eeb1a are distributed under the GNU Lesser General Public License, version 2.1 or later. The extension module contains libsoxr and nanobind 3.1.0. The latter uses tsl::robin_map. These third-party terms remain in effect.

The installation includes the following texts.
  runtime/Lib/site-packages/soxr-1.2.0.dist-info/licenses/COPYING.LGPL
  runtime/Lib/site-packages/soxr-1.2.0.dist-info/licenses/LICENSE.txt
  runtime/Lib/site-packages/soxr-1.2.0.dist-info/licenses/LICENSE-libsoxr.txt
  runtime/Lib/site-packages/soxr-1.2.0.dist-info/licenses/LICENSE-PFFFT.txt

This directory includes nanobind-LICENSE.txt, nb_datetime-NOTICE.txt, robin-map-LICENSE.txt and Ooura-NOTICE.txt. The LGPL permits modifying the covered library. Nothing in this notice limits modification for the user's own use or reverse engineering for debugging those modifications.

## Sources and build inputs

The Python-SoXR source archive includes the Python wrapper, C++ bridge, libsoxr, PFFFT, CMake build files and tests. The nanobind archive includes its native and Python sources and the robin_map headers. Verify each downloaded archive against the SHA-256 digest below before using it.

Python-SoXR 1.2.0
https://files.pythonhosted.org/packages/e4/a7/cd99c520343c2e080704912d1cf3c94afcbc4ff1e7c6f3360b9a0d272641/soxr-1.2.0.tar.gz
e48aa895fe907029c83b0c3b3e711514d99fc70caf5cb30e85f932b797fefeef

nanobind 3.1.0
https://files.pythonhosted.org/packages/c7/1f/e28fae715401e8f57400e72aeaff4fde12046d31828164f34f61f0816da8/nanobind-3.1.0.tar.gz
6661e3dc1434d78781ccf7913442d90361dab395c3424efadb63bbb6ddea7ea3

Build workflow
https://github.com/dofuuz/python-soxr/blob/79bf70d5085be6085bd1559b226352da26655949/.github/workflows/build-dist.yml

Python-SoXR revision 79bf70d5085be6085bd1559b226352da26655949
libsoxr revision 88eeb1a20a1854b47af268e972b2a8122110a924
Upstream Windows wheel soxr-1.2.0-cp312-abi3-win_amd64.whl
a1e43e0fef9b87e58eddf4b760b0b3d5c23a58e29bf2a16b72f6b0b8880ec02c

## Rebuild or modify the library

Use a new, empty work directory with the two archives. The upstream Windows build used CPython 3.12.10 x64, Visual Studio 18 2026 with MSVC 19.52.37029, CMake 4.5.0, cibuildwheel 4.3.5 and delvewheel 1.13.2. The wheel targets the cp312 stable ABI. Use an x64 developer shell with Python 3.12, CMake and the C/C++ build tools available. Run each command individually and stop on errors. Package installation needs the normal build tools from PyPI or a suitable local mirror.

    py -3.12 -m venv .venv
    .\.venv\Scripts\python.exe -m pip install build==1.6.1 delvewheel==1.13.2 scikit-build-core==1.1.2 setuptools==84.2.1 setuptools-scm==10.3.4
    .\.venv\Scripts\python.exe -m pip install .\nanobind-3.1.0.tar.gz
    tar -xf .\soxr-1.2.0.tar.gz --exclude soxr-1.2.0/libsoxr/inst-check-soxr-lsr
    cd soxr-1.2.0

The excluded entry is a test-only symbolic link. The build does not use it. Omitting it avoids the Windows privilege requirement for creating symbolic links.

Edit the source here, if desired. To replace libsoxr code, modify the bundled libsoxr sources, preserve the expected interface and rebuild the extension. To replace nanobind, first build and install the changed copy of nanobind in this isolated environment.

    ..\.venv\Scripts\python.exe -m build --wheel --no-isolation
    ..\.venv\Scripts\python.exe -m delvewheel repair -v -w repaired .\dist\soxr-1.2.0-cp312-abi3-win_amd64.whl

Use a compatible, authorized Microsoft runtime when repairing the wheel. Test the replacement in a clean environment first. Install the resulting wheel there with NumPy and pytest and run the tests in the Python-SoXR source tree. For a modified version, adjust wheel names as needed.

    ..\.venv\Scripts\python.exe -m pip install numpy pytest .\repaired\soxr-1.2.0-cp312-abi3-win_amd64.whl
    ..\.venv\Scripts\python.exe -m pytest tests

For local testing, close the app and use a separate writable copy of the runtime. Preserve the original soxr, soxr.libs and soxr-1.2.0.dist-info directories outside that copy. Install the matching three directories from the replacement wheel under runtime/Lib/site-packages. Use libraries compatible with the interpreter, Windows architecture, and original API. Check import, sample-rate conversion and the application using the copy before adopting any changes. Keep the original runtime for recovery.

These steps describe a source rebuild. Build paths, tool versions and external runtime libraries can affect binary identity.
