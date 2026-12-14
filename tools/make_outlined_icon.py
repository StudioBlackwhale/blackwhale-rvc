"""Rebuild app_icon_outlined.(ico|png) from app_icon.png: fill the canvas, thin crisp outline at small sizes."""
# Usage: python tools/make_outlined_icon.py rvc_ui_layout_prototype/app_icon.png <output dir>
import sys
from pathlib import Path
import numpy as np
from PIL import Image
from scipy.ndimage import distance_transform_edt

SRC = Path(sys.argv[1]); OUT = Path(sys.argv[2]); OUT.mkdir(parents=True, exist_ok=True)
RATIO = 0.032                      # outline / character height, same as the current outlined icon
SMALL = {16: 1.0, 24: 1.0, 32: 1.0, 48: 1.5, 64: 2.0}   # px, fixed thin outline for small sizes
SS = 8                             # supersampling factor

src = Image.open(SRC).convert('RGBA')
src = src.crop(src.getchannel('A').point(lambda v: 255 if v > 8 else 0).getbbox())
cw, ch = src.size

def render(size, t=None, ss=SS):
    """Return a size x size RGBA icon. t = outline thickness in output pixels."""
    if t is None:
        t = RATIO * size / (1 + 2 * RATIO)
    S = size * ss; T = t * ss
    scale = min((S - 2 * T) / ch, (S - 2 * T) / cw)
    char = src.resize((max(1, round(cw * scale)), max(1, round(ch * scale))), Image.LANCZOS)
    canvas = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    ox, oy = (S - char.width) // 2, (S - char.height) // 2
    layer = Image.new('RGBA', (S, S), (0, 0, 0, 0)); layer.alpha_composite(char, (ox, oy))
    mask = np.array(layer.getchannel('A')) > 40
    dist = distance_transform_edt(~mask)
    ring = np.clip(T + 0.5 - dist, 0, 1)            # 1px soft edge at supersampled scale
    white = Image.new('RGBA', (S, S), (255, 255, 255, 0))
    white.putalpha(Image.fromarray((ring * 255).astype(np.uint8)))
    canvas.alpha_composite(white); canvas.alpha_composite(layer)
    return canvas.resize((size, size), Image.LANCZOS) if ss > 1 else canvas

frames = {s: render(s, SMALL.get(s)) for s in (16, 24, 32, 48, 64, 128, 256)}
frames[256].save(OUT / 'app_icon_outlined.ico', sizes=[(s, s) for s in frames],
                 append_images=[frames[s] for s in frames if s != 256])
render(1254, ss=1).save(OUT / 'app_icon_outlined.png', optimize=True)
for s, im in frames.items():
    im.save(OUT / f'preview_{s}.png')
print('ok')
