"""Blackwhale 2026-12-22: adjust the FFmpeg 8.0.1 SVT-AV1 wrapper for the pinned 4.3.1 API."""
import sys
from pathlib import Path
f=Path(sys.argv[1])/'ffmpeg-8.0.1/libavcodec/libsvtav1.c'
b=f.read_bytes()
old=b'        param->enable_adaptive_quantization = 0;'
new=(b'        /* Modified by Studio Blackwhale on 2026-12-22 for SVT-AV1 4.3.1. */\n'
     b'        param->aq_mode = 0;')
if b.count(new)==1 and old not in b:sys.exit(0)
if b.count(old)!=1:raise ValueError('Expected FFmpeg 8.0.1 libsvtav1.c')
f.write_bytes(b.replace(old,new))
