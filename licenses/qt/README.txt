Qt and Qt for Python 6.12.1 | Windows x86-64

Blackwhale RVCv2 Client uses the shared Qt, PySide6 Essentials and Shiboken6
libraries under the GNU Lesser General Public License, version 3 (LGPLv3).
Copyright (C) The Qt Company Ltd. and other contributors. Copyright notices
for individual files are preserved in the sources and the shipped modules.
Third-party components retain their own terms.

LGPL-3.0-only.txt and GPL-3.0-only.txt contain the full terms.
Qt-GPL-exception-1.0.txt applies only where the corresponding upstream source
explicitly invokes it. THIRD-PARTY-NOTICES.txt records upstream credits and
license texts. See mesa/README.txt for the optional software renderer.

What is included

* Qt Base provides Core, Gui, Network, OpenGL, Test, Widgets, Windows platform
  support, styles, network, TLS and other runtime plugins.
* Qt SVG and Qt Image Formats supply SVG and image format support.
* Qt Translations supplies the Qt Base translation catalogs.
* Qt for Python supplies the PySide6 bindings and the Shiboken6 runtime.

This distribution selects files from the upstream Windows wheels. Unused
modules, QML components, development tools and their launch entries are
omitted. The installation file indexes (RECORD) are adjusted accordingly.
No Blackwhale source patches were applied to the Qt, PySide6 or Shiboken6
libraries. The supplier's software bill of materials describes the original
wheels and can include components omitted here.

Source and license access

SOURCES.json identifies each source archive by URL, byte count and SHA-256.
The following links provide free access to the upstream source archives,
including build scripts. The source for the Public Suffix List as bundled
by Qt is in qtbase/src/3rdparty/libpsl. The native Windows runtime libraries
supplied by Microsoft are separate components.

https://download.qt.io/official_releases/qt/6.12/6.12.1/submodules/qtbase-everywhere-src-6.12.1.zip
SHA-256 b6e3d1eeff882e75cd81b95bf73af33a1209e4f829bc3e3d4b15d938e39bf2af

https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.1-src/pyside-setup-everywhere-src-6.12.1.zip
SHA-256 caf0ce32dc884bd9da97b1d66a2a98a33b2d5dea0dfaf5fc8994e2719db79d9e

https://download.qt.io/official_releases/qt/6.12/6.12.1/submodules/qtimageformats-everywhere-src-6.12.1.zip
SHA-256 8f61ad3ba4e4f849d98ed76033db67078b49fcbe8ac10af0e81c9357777c698a

https://download.qt.io/official_releases/qt/6.12/6.12.1/submodules/qttranslations-everywhere-src-6.12.1.zip
SHA-256 de90ad5524c10a05690d43824e325f8dcd5aedcec84196d68ee4a4912f95e5f3

https://download.qt.io/official_releases/qt/6.12/6.12.1/submodules/qtsvg-everywhere-src-6.12.1.zip
SHA-256 384c9d4c237929be99baec19480cdf4f92554b0d489180659a1886d4ec1c1d83

Building and replacing the libraries

Use the Windows x64 MSVC 2022 build environment with CMake and Ninja.
Qt6Core reports a shared release build. The Qt for Python package metadata
reports MSVC 19.44, CMake 4.3.2, Ninja 1.10.2 and CPython 3.14.3 as upstream
build tools. These versions describe the supplier build environment.

1. Use Qt Base's configure.bat in a separate build directory to configure
   an open-source shared release build. Build and install it with CMake.
   Configure Qt SVG and Qt Image Formats against that Qt installation.
   For translations, use the supplied .ts source files with a matching Qt
   Linguist lrelease tool to produce the qtbase_*.qm catalogs.
2. Follow README.md in pyside-setup, including its compiler and libclang
   prerequisites. Its setup.py supports --qtpaths, --ignore-git and
   --module-subset=Core,Gui,Widgets,Network,Test,OpenGL,Svg. The source
   archive includes both PySide6 and Shiboken6.
3. Close the client and its tray process. Back up the two module folders
   under runtime/Lib/site-packages. Replace the relevant DLLs, .pyd modules
   or plugins in PySide6 and shiboken6 with your compatible build. Preserve
   file names, plugin paths and compatible interfaces, then restart.
   Use an installation directory where you have write access. Updates can
   replace a local modification.

You may modify and replace the LGPL libraries with interface-compatible
versions. You may reverse engineer the application to debug modifications
to those libraries. No application term restricts these rights.

Upstream documentation
https://doc.qt.io/qt-6/windows-building.html
https://doc.qt.io/qtforpython-6/building_from_source/windows.html
https://www.qt.io/development/open-source-lgpl-obligations
