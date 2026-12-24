"""Checks on the ENCODED mp4: safe margins, zero letter movement at the font switch, one-frame flashes, still second half."""
import subprocess, json, numpy as np
from pathlib import Path
MP4 = Path(__file__).resolve().parents[1] / "dist/PoetryKitab-demo.mp4"
W, H, FPS = 1920, 1080, 60
p = subprocess.Popen(["ffmpeg", "-v", "error", "-i", str(MP4), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
full = {}; small = []; edge = (9999, None)
KEEP = {80, 86, 87, 95, 104, 200, 311, 312, 330, 440}
while (b := p.stdout.read(W * H * 3)):
    f = np.frombuffer(b, np.uint8).reshape(H, W, 3); i = len(small); g = f.astype(np.int16)
    # text pixels: far from the frame's own background; the two full-screen wipes are not text
    bg = g[4, 4]; bg2 = g[4, -5]
    wipe = any(a <= i / FPS <= a + .7 for a in (19.9, 23.35))
    if not wipe and np.abs(bg - bg2).sum() < 12:
        on = np.abs(g - bg).sum(2) > 330; ys, xs = np.where(on)
        if len(xs):
            d = min(xs.min(), ys.min(), W - 1 - xs.max(), H - 1 - ys.max())
            if d < edge[0]: edge = (int(d), round(i / FPS, 2))
    if i in KEEP: full[i] = f.copy()
    small.append(f[::4, ::4].copy())
n = len(small); print("frames", n, "| duration %.2fs" % (n / FPS), "| closest text to any edge: %dpx at t=%s" % edge)
ink = lambda f: f.max(2) < 80
a, b = full[80][170:840], full[104][170:840]
print("font switch: ink px %d, still ink after %.3f%%, new ink px %d" % (ink(a).sum(), 100 * (ink(a) & ink(b)).sum() / ink(a).sum(), (ink(b) & ~ink(a)).sum()))
a, b = full[311][540:780], full[330][540:780]
print("second half while the first breaks: %d px differ by more than 12" % (np.abs(a.astype(int) - b).max(2) > 12).sum())
d = [np.abs(small[i].astype(np.int16) - small[i - 1]).mean() for i in range(1, n)]
gl = [round(i / FPS, 2) for i in range(1, n - 1) if d[i - 1] > .15 and d[i] > .15 and np.abs(small[i + 1].astype(np.int16) - small[i - 1]).mean() < .25 * min(d[i - 1], d[i])]
print("one-frame flashes:", gl or "none")
