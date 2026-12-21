#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Studio Blackwhale
"""Extract a fundamental frequency contour from audio with Praat.

Usage: python pitch_cli.py sample.wav > pitch.json
       python pitch_cli.py --sequence < concatenated.wav > pitches.jsonl

No warranty. You may redistribute or modify this program under the terms
of the GNU General Public License, version 3 or any later version.
See https://www.gnu.org/licenses/gpl-3.0.html for the full terms.
"""
import argparse
import json
import math
import struct
import sys


def read_wave(stream):
    """Read one ordinary mono PCM or IEEE float RIFF/WAVE from a pipe."""
    import numpy as np

    header = stream.read(12)
    if not header:
        return None
    if len(header) != 12 or header[:4] != b"RIFF" or header[8:] != b"WAVE":
        raise ValueError("Expected a RIFF/WAVE header")
    remaining = struct.unpack_from("<I", header, 4)[0] - 4
    encoding = None
    result = None
    while remaining >= 8:
        kind, size = struct.unpack("<4sI", stream.read(8))
        padded = size + size % 2
        if padded > remaining - 8:
            raise ValueError("Invalid WAVE chunk length")
        if kind == b"fmt ":
            if size < 16 or size > 65536 or encoding is not None:
                raise ValueError("Invalid WAVE format")
            tag, channels, rate, _, align, bits = struct.unpack_from("<HHIIHH", stream.read(size))
            encoding = {(3, 32): "<f4", (3, 64): "<f8", (1, 16): "<i2", (1, 32): "<i4"}.get((tag, bits))
            if channels != 1 or rate <= 0 or not encoding or align * 8 != bits:
                raise ValueError("Expected mono PCM 16/32 or IEEE float 32/64")
        elif kind == b"data":
            if not encoding or result is not None or not size or size % align:
                raise ValueError("Invalid WAVE data")
            # Grow in chunks rather than reserving a size from an untrusted header.
            samples = np.empty(min(size, 1 << 20) // align, dtype=encoding)
            received = 0
            while received < size:
                limit = min(size, received + (1 << 20))
                if limit > samples.nbytes:
                    samples.resize(min(size, samples.nbytes * 2) // align, refcheck=False)
                count = stream.readinto(memoryview(samples).cast("B")[received:limit])
                if not count:
                    raise EOFError("Truncated WAVE data")
                received += count
            if tag == 1:
                samples = samples.astype(np.float64) / (1 << (bits - 1))
            result = samples, rate
        else:
            left = size
            while left:
                block = stream.read(min(left, 65536))
                if not block:
                    raise EOFError("Missing WAVE chunk")
                left -= len(block)
        if size % 2 and not stream.read(1):
            raise EOFError("Missing WAVE padding")
        remaining -= 8 + padded
    if result is None or remaining:
        raise ValueError("Missing or invalid WAVE payload")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audio", nargs="?", default="-", help="Audio file, or - for mono WAV on stdin")
    parser.add_argument("--sequence", action="store_true", help="Read successive WAVE files on stdin")
    parser.add_argument("--step", type=float, default=0.01, help="Seconds between estimates")
    parser.add_argument("--floor", type=float, default=50, help="Lower frequency in Hz")
    parser.add_argument("--ceiling", type=float, default=1100, help="Upper frequency in Hz")
    parser.add_argument("--threshold", type=float, default=0.6, help="Voicing threshold")
    args = parser.parse_args()
    if args.sequence and args.audio != "-":
        parser.error("--sequence requires standard input")
    if not (all(math.isfinite(v) for v in (args.step, args.floor, args.ceiling, args.threshold))
            and args.step > 0 and 0 < args.floor < args.ceiling and 0 <= args.threshold <= 1):
        parser.error("Invalid frequency, time or voicing range")

    import parselmouth

    def write_pitch(sound):
        pitch = sound.to_pitch_ac(time_step=args.step, pitch_floor=args.floor,
                                  pitch_ceiling=args.ceiling, voicing_threshold=args.threshold)
        result = dict(start_seconds=pitch.t1, step_seconds=pitch.dx,
                      hz=pitch.selected_array["frequency"].tolist())
        print(json.dumps(result, allow_nan=False, separators=(",", ":")), flush=True)

    if args.audio != "-":
        write_pitch(parselmouth.Sound(args.audio))
        return
    while True:
        wave = read_wave(sys.stdin.buffer)
        if wave is None:
            if not args.sequence:
                parser.error("Expected audio on stdin")
            return
        write_pitch(parselmouth.Sound(*wave))
        del wave
        if not args.sequence:
            return


if __name__ == "__main__":
    main()
