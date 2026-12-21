# Praat through Parselmouth

PM pitch estimation uses praat-parselmouth 0.4.7 by Yannick Jadoul and contributors. Its source identifies GPL version 3 or later. The installed GPL text is in runtime/Lib/site-packages/praat_parselmouth-0.4.7.dist-info/licenses/LICENSE.

The extension includes Praat 6.1.38. The source archive also contains CMake build files and the third-party sources in praat/external, pybind11 and extern/fmt. Those directories include the licensing terms for third-party work, including GNU GSL, GLPK, eSpeak NG, libmad and their respective contributors. The accompanying files in this directory preserve notices for CLAPACK, fmt, pybind11, FLAC, Ogg, Vorbis, Opus, libopusfile and PortAudio. The PortAudio and FLAC code included in Praat is separate from the copies provided with the sounddevice and SoundFile packages.

Upstream project
https://github.com/YannickJadoul/Parselmouth

Upstream source archive
https://files.pythonhosted.org/packages/4f/28/2c1204fe3e7aeb6942051ff6776e31da52c7ab5b7df2ca438f371bd60d8a/praat_parselmouth-0.4.7.tar.gz
SHA-256 6dd81d246ce1eef5fd93d8cbdaf1bef61ca40ef1d2fc12aa23996a28071181e6

To build the extension on Windows, use a separate CPython 3.14 x64 development environment and a compatible Visual C++ compiler. The build system specified by pyproject.toml uses setuptools, wheel, CMake 3.18 or newer and Ninja. Run this command from the directory containing the source archive.

python -m pip wheel --no-deps --wheel-dir dist praat_parselmouth-0.4.7.tar.gz

## Standalone pitch measurement

infer/lib/pitch_cli.py is a standalone command-line utility by Studio Blackwhale
(2026) distributed under GNU GPL version 3 or later, without warranty. See
runtime/Lib/site-packages/praat_parselmouth-0.4.7.dist-info/licenses/LICENSE.
The utility's editable source is supplied directly. It requires Python,
NumPy and praat-parselmouth. No GPU or voice-conversion model is needed.

From the installation directory, run the following in a command prompt.

    runtime\python.exe -I -B infer\lib\pitch_cli.py --help
    runtime\python.exe -I -B infer\lib\pitch_cli.py "example.wav" > "pitch.json"

Input may also be piped in as mono RIFF/WAVE on standard input. Supported
stream formats include PCM 16 or 32 bits, and float 32 or 64 bits. With
--sequence, concatenate complete WAVE files on the same pipe. One JSON
object per line gives start_seconds, step_seconds and hz. A frequency of
zero denotes an unvoiced frame. Durations are in seconds. For example,
--step 0.01 gives a 10 ms contour interval.

The client selects this command only for PM. The command does not import
the client. A compatible tool can read the same WAVE data and produce
the same documented measurements. The process ends when its input closes.
