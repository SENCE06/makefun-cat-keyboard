#!/usr/bin/env python3
"""Deny Everything: The Cat on the Keyboard.

A one-frame comedy picture, drawn entirely with code.  No image-generation
model, no stock imagery, and no third-party libraries: the rasterizer
(supersampled ellipses / polygons / rounded rectangles / thick strokes /
alpha blending), the stroke font and the PNG encoder (zlib + struct) are
all implemented here with the Python standard library only, so the file
runs in a bare python:3.13-slim environment.

Running this file writes the entry picture (1024x1024 PNG) to
/output/entry.png, as the bounty requires.  For local testing you may
pass an output path instead:

    python3 main.py /tmp/entry.png
"""

import math
import os
import struct
import sys
import zlib

OUT = 1024            # final picture size (gate requires exactly 1024x1024)
SS = 2                # supersampling factor for anti-aliasing
DEV = OUT * SS        # device pixels per side
SCENE = 1200.0        # scene coordinate space the picture is composed in
K = DEV / SCENE       # scene -> device scale


# ------------------------------------------------------------------ canvas

class Canvas:
    """RGB framebuffer with scanline-span rasterization.

    All drawing methods take scene coordinates (1200x1200) and colours as
    (r, g, b) or (r, g, b, a) tuples.
    """

    def __init__(self, bg=(20, 30, 50)):
        self.buf = bytearray(bytes(bg) * (DEV * DEV))
        self._tables = {}

    # -- low level span fill (device coordinates) --
    def _span(self, y, x0, x1, col):
        if y < 0 or y >= DEV:
            return
        x0 = max(0, int(math.ceil(x0)))
        x1 = min(DEV - 1, int(math.floor(x1)))
        if x1 < x0:
            return
        row = y * DEV * 3
        start = row + x0 * 3
        end = row + (x1 + 1) * 3
        if len(col) == 3 or col[3] >= 255:
            self.buf[start:end] = bytes(col[:3]) * (x1 - x0 + 1)
        elif col[3] > 0:
            key = col
            tables = self._tables.get(key)
            if tables is None:
                a = col[3] / 255.0
                tables = [bytes(int(v * (1.0 - a) + col[ch] * a)
                                for v in range(256)) for ch in range(3)]
                self._tables[key] = tables
            for ch in range(3):
                seg = bytes(self.buf[start + ch:end:3]).translate(tables[ch])
                self.buf[start + ch:end:3] = seg

    def _rows(self, y0, y1):
        return range(max(0, int(math.floor(y0))),
                     min(DEV, int(math.ceil(y1)) + 1))

    # -- shapes (scene coordinates) --
    def rect(self, box, fill=None, outline=None, width=1):
        x0, y0, x1, y1 = (v * K for v in box)
        if fill is not None:
            for y in self._rows(y0, y1):
                self._span(y, x0, x1, fill)
        if outline is not None:
            w = width * K
            for y in self._rows(y0, y1):
                if y < y0 + w or y > y1 - w:
                    self._span(y, x0, x1, outline)
                else:
                    self._span(y, x0, x0 + w, outline)
                    self._span(y, x1 - w, x1, outline)

    def _rrect_span(self, y, x0, y0, x1, y1, r):
        """Horizontal extent of a rounded rect on device row y, or None."""
        if y < y0 or y > y1:
            return None
        inset = 0.0
        if y < y0 + r:
            dy = (y0 + r) - y
            inset = r - math.sqrt(max(0.0, r * r - dy * dy))
        elif y > y1 - r:
            dy = y - (y1 - r)
            inset = r - math.sqrt(max(0.0, r * r - dy * dy))
        return (x0 + inset, x1 - inset)

    def rrect(self, box, radius, fill=None, outline=None, width=1):
        x0, y0, x1, y1 = (v * K for v in box)
        r = min(radius * K, (x1 - x0) / 2, (y1 - y0) / 2)
        if fill is not None:
            for y in self._rows(y0, y1):
                span = self._rrect_span(y, x0, y0, x1, y1, r)
                if span:
                    self._span(y, span[0], span[1], fill)
        if outline is not None:
            w = width * K
            ri = max(0.0, r - w)
            for y in self._rows(y0, y1):
                outer = self._rrect_span(y, x0, y0, x1, y1, r)
                if not outer:
                    continue
                inner = self._rrect_span(y, x0 + w, y0 + w, x1 - w, y1 - w, ri)
                if inner is None:
                    self._span(y, outer[0], outer[1], outline)
                else:
                    self._span(y, outer[0], inner[0], outline)
                    self._span(y, inner[1], outer[1], outline)

    def ellipse(self, box, fill=None, outline=None, width=1):
        x0, y0, x1, y1 = (v * K for v in box)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        rx, ry = (x1 - x0) / 2, (y1 - y0) / 2
        if fill is not None and rx > 0 and ry > 0:
            for y in self._rows(y0, y1):
                t = (y - cy) / ry
                if -1.0 <= t <= 1.0:
                    half = rx * math.sqrt(1.0 - t * t)
                    self._span(y, cx - half, cx + half, fill)
        if outline is not None:
            pts = []
            steps = 96
            for i in range(steps + 1):
                a = 2 * math.pi * i / steps
                pts.append(((cx + rx * math.cos(a)) / K,
                            (cy + ry * math.sin(a)) / K))
            self.line(pts, outline, width)

    def circle(self, cx, cy, r, **kw):
        self.ellipse([cx - r, cy - r, cx + r, cy + r], **kw)

    @staticmethod
    def _poly_row(pts, y):
        """X intersections of polygon edges with device row y."""
        xs = []
        n = len(pts)
        for i in range(n):
            ax, ay = pts[i]
            bx, by = pts[(i + 1) % n]
            if (ay <= y < by) or (by <= y < ay):
                xs.append(ax + (y - ay) * (bx - ax) / (by - ay))
        xs.sort()
        return xs

    def polygon(self, points, fill=None, outline=None, width=1):
        pts = [(x * K, y * K) for x, y in points]
        if fill is not None:
            ys = [p[1] for p in pts]
            for y in self._rows(min(ys), max(ys)):
                xs = self._poly_row(pts, y + 0.5)
                for i in range(0, len(xs) - 1, 2):
                    self._span(y, xs[i], xs[i + 1], fill)
        if outline is not None:
            self.line(list(points) + [points[0]], outline, width)

    def _thick_segment(self, ax, ay, bx, by, r, col):
        """Capsule (segment swept by a disc) in device coordinates."""
        dx, dy = bx - ax, by - ay
        length = math.hypot(dx, dy)
        if length < 1e-9:
            for y in self._rows(ay - r, ay + r):
                t = (y - ay) / r if r else 0
                if -1.0 <= t <= 1.0:
                    half = r * math.sqrt(1.0 - t * t)
                    self._span(y, ax - half, ax + half, col)
            return
        nx, ny = -dy / length * r, dx / length * r
        quad = [(ax + nx, ay + ny), (bx + nx, by + ny),
                (bx - nx, by - ny), (ax - nx, ay - ny)]
        for y in self._rows(min(ay, by) - r, max(ay, by) + r):
            intervals = []
            xs = self._poly_row(quad, y + 0.5)
            for i in range(0, len(xs) - 1, 2):
                intervals.append((xs[i], xs[i + 1]))
            for cx, cy in ((ax, ay), (bx, by)):
                d = y + 0.5 - cy
                if abs(d) <= r:
                    half = math.sqrt(r * r - d * d)
                    intervals.append((cx - half, cx + half))
            if not intervals:
                continue
            intervals.sort()
            lo, hi = intervals[0]
            for a, b in intervals[1:]:
                if a <= hi + 1:
                    hi = max(hi, b)
                else:
                    self._span(y, lo, hi, col)
                    lo, hi = a, b
            self._span(y, lo, hi, col)

    def line(self, points, fill, width=4):
        r = width * K / 2
        pts = [(x * K, y * K) for x, y in points]
        if len(pts) == 1:
            pts = pts * 2
        for (ax, ay), (bx, by) in zip(pts, pts[1:]):
            self._thick_segment(ax, ay, bx, by, r, fill)

    def arc(self, box, start, end, fill, width=4):
        x0, y0, x1, y1 = box
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        rx, ry = (x1 - x0) / 2, (y1 - y0) / 2
        steps = max(8, int(abs(end - start) / 4))
        pts = []
        for i in range(steps + 1):
            a = math.radians(start + (end - start) * i / steps)
            pts.append((cx + rx * math.cos(a), cy + ry * math.sin(a)))
        self.line(pts, fill, width)

    def thick_path(self, points, fill, width):
        """A smooth fat stroke with round caps (arms, tail)."""
        self.line(points, fill, width)

    def text(self, xy, s, size=32, fill=(0, 0, 0), bold=False, mono=False,
             anchor="mm", angle=0):
        draw_text(self, xy, s, size, fill, bold, mono, anchor, angle)

    # -- output --
    def downsample(self):
        """Box-average the supersampled buffer down to OUT x OUT RGB."""
        src = self.buf
        out = bytearray(OUT * OUT * 3)
        stride = DEV * 3
        for y in range(OUT):
            r0 = (2 * y) * stride
            r1 = r0 + stride
            o = y * OUT * 3
            for x in range(OUT):
                i = x * 6
                j = o + x * 3
                out[j] = (src[r0 + i] + src[r0 + i + 3] +
                          src[r1 + i] + src[r1 + i + 3] + 2) >> 2
                out[j + 1] = (src[r0 + i + 1] + src[r0 + i + 4] +
                              src[r1 + i + 1] + src[r1 + i + 4] + 2) >> 2
                out[j + 2] = (src[r0 + i + 2] + src[r0 + i + 5] +
                              src[r1 + i + 2] + src[r1 + i + 5] + 2) >> 2
        return bytes(out)


def encode_png(rgb, width, height):
    """Minimal PNG encoder: 8-bit RGB, filter-none rows, zlib IDAT."""
    raw = bytearray()
    stride = width * 3
    for y in range(height):
        raw.append(0)
        raw += rgb[y * stride:(y + 1) * stride]

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data +
                struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) +
            chunk(b"IDAT", zlib.compress(bytes(raw), 9)) +
            chunk(b"IEND", b""))


# -------------------------------------------------------------- stroke font
# Each glyph is a list of polylines on a grid: x 0..6, y 0 (cap top) ..
# 10 (baseline), descenders to 13.  Lowercase x-height starts at y=3.
# Encoding: strokes separated by ';', points "x,y" separated by spaces.

_GLYPHS = {
    "A": "0,10 3,0 6,10;1.2,6.5 4.8,6.5",
    "B": "0,0 0,10;0,0 3.5,0 5,1.5 5,3.5 3.5,5 0,5;3.5,5 5.5,6.5 5.5,8.5 3.5,10 0,10",
    "C": "5.5,2 4,0.3 2,0.3 0.5,2 0.5,8 2,9.7 4,9.7 5.5,8",
    "D": "0,0 0,10;0,0 3,0 5.5,2.5 5.5,7.5 3,10 0,10",
    "E": "5.5,0 0,0 0,10 5.5,10;0,5 4.5,5",
    "F": "5.5,0 0,0 0,10;0,5 4.5,5",
    "G": "5.5,2 4,0.3 2,0.3 0.5,2 0.5,8 2,9.7 4.5,9.7 6,8.5 6,5.5 3.5,5.5",
    "H": "0,0 0,10;6,0 6,10;0,5 6,5",
    "I": "3,0 3,10;1,0 5,0;1,10 5,10",
    "J": "6,0 6,8 4.5,10 2,10 0.5,8.5",
    "K": "0,0 0,10;5.5,0 0.5,5;1.5,4 5.5,10",
    "L": "0,0 0,10 5.5,10",
    "M": "0,10 0,0 3,5 6,0 6,10",
    "N": "0,10 0,0 6,10 6,0",
    "O": "2,0 4,0 6,2 6,8 4,10 2,10 0,8 0,2 2,0",
    "P": "0,10 0,0 4,0 6,2 6,4 4,6 0,6",
    "Q": "2,0 4,0 6,2 6,8 4,10 2,10 0,8 0,2 2,0;4,7 6.5,10.5",
    "R": "0,10 0,0 4,0 6,2 6,4 4,6 0,6;3.5,6 6,10",
    "S": "5.5,2 4,0.3 2,0.3 0.5,2 0.5,4 2,5 4.5,5.5 5.5,7 5.5,8.5 4,10 1.5,10 0.5,8.5",
    "T": "0,0 6,0;3,0 3,10",
    "U": "0,0 0,8 2,10 4,10 6,8 6,0",
    "V": "0,0 3,10 6,0",
    "W": "0,0 1.5,10 3,4 4.5,10 6,0",
    "X": "0,0 6,10;6,0 0,10",
    "Y": "0,0 3,4.5 6,0;3,4.5 3,10",
    "Z": "0,0 6,0 0,10 6,10",
    "a": "5,5 4,3.2 2,3.2 0.8,5 0.8,8.5 2,10 4,10 5,8.5 5,3;5,8.5 5,10",
    "b": "1,0 1,10;1,5 3,3.2 5,4.5 5,8.5 3,10 1,9",
    "c": "5,4.5 3.5,3.2 1.5,3.5 0.8,5.5 0.8,8 2,10 4,10 5.2,8.5",
    "d": "5,0 5,10;5,5 3,3.2 1,4.5 1,8.5 3,10 5,9",
    "e": "0.8,6.5 5.2,6.5 5,4.5 3.5,3.2 1.5,3.8 0.8,6 0.8,8.5 2,10 4.5,10 5.2,8.5",
    "f": "5,1.5 3.5,0.2 2,1 2,10;0.5,4.5 4,4.5",
    "g": "5,5 4,3.2 2,3.2 0.8,5 0.8,8.5 2,10 4,10 5,8.5 5,3;5,8.5 5,11 4,13 1.5,13 0.8,11.5",
    "h": "1,0 1,10;1,5.5 2.5,3.2 4.5,3.5 5.2,5.5 5.2,10",
    "i": "3,3.5 3,10;3,1 3,1",
    "j": "4,3.5 4,11 2.5,13 1,12;4,1 4,1",
    "k": "1,0 1,10;5,3.5 1.5,7;2.5,6 5.2,10",
    "l": "3,0 3,10",
    "m": "0.5,10 0.5,3.5;0.5,5.5 2,3.2 3.1,4.2 3.1,10;3.1,5.5 4.4,3.2 5.6,4.2 5.6,10",
    "n": "1,10 1,3.5;1,5.5 2.5,3.2 4.5,3.5 5.2,5.5 5.2,10",
    "o": "2,3 4,3 5.5,4.5 5.5,8.5 4,10 2,10 0.5,8.5 0.5,4.5 2,3",
    "p": "1,13 1,3.5;1,5 3,3.2 5,4.5 5,8.5 3,10 1,9",
    "q": "5,13 5,3.5;5,5 3,3.2 1,4.5 1,8.5 3,10 5,9",
    "r": "1,10 1,3.5;1,5.5 3,3.2 5,3.8",
    "s": "5.2,4.5 3.8,3.2 1.8,3.2 0.8,4.8 1,6.2 3,7 5,7.8 5.2,9 3.8,10 1.5,10 0.8,8.8",
    "t": "3,1 3,9 4.5,10;0.8,4 5.2,4",
    "u": "1,3.5 1,8.5 2.5,10 4.5,9.5 5.2,8 5.2,3.5;5.2,8 5.2,10",
    "v": "0.5,3.5 3,10 5.5,3.5",
    "w": "0,3.5 1.2,10 2.8,5 4.2,10 5.8,3.5",
    "x": "0.8,3.5 5.2,10;5.2,3.5 0.8,10",
    "y": "0.5,3.5 3,8 5.5,3.5;3,8 2,13",
    "z": "0.8,3.5 5.2,3.5 0.8,10 5.2,10",
    "0": "2,0 4,0 5.5,2 5.5,8 4,10 2,10 0.5,8 0.5,2 2,0",
    "1": "2,2 4,0 4,10;2,10 6,10",
    "2": "1,2 2.5,0.3 4.5,0.5 5.5,2.5 5,5 0.8,10 5.8,10",
    "3": "1,1.5 3,0.2 5,1.5 4.8,4 3,5 4.8,6 5,8.5 3,10 1,8.8",
    "4": "4.5,10 4.5,0 0.5,7 6,7",
    "5": "5.5,0 1,0 1,4.5 4,4 5.5,6 5,9 3,10 1,8.8",
    "6": "5,1.5 3,0.5 1,3 0.8,7.5 2,10 4.5,10 5.5,8 4.5,5.8 2,5.8 0.8,7.5",
    "7": "0.5,0 5.8,0 3,10",
    "8": "2,0.2 4,0.2 5,2 4.5,4.5 3,5 1.5,4.5 1,2 2,0.2;"
         "1.5,4.5 0.8,7 1.5,9.5 3,10 4.5,9.5 5.2,7 4.5,4.5",
    "9": "1,8.5 3,9.5 5,7 5.2,2.5 4,0.2 1.5,0.2 0.5,2 1.5,4.2 4,4.2 5.2,2.5",
    " ": "",
    ";": "3,5 3,5;3.5,8 3,10.5 2,11.5",
    ",": "3.5,8 3,10.5 2,11.5",
    ".": "3,9.5 3,9.5",
    "?": "1,2 2.5,0.3 4.5,0.5 5.5,2.5 5,4.5 3,6 3,7.5;3,9.8 3,9.8",
    "!": "3,0 3,7;3,9.8 3,9.8",
    "-": "1,5.5 5,5.5",
    "=": "1,4 5,4;1,7 5,7",
    "/": "5,0 1,10",
    "[": "4.5,0 2,0 2,10 4.5,10",
    "]": "1.5,0 4,0 4,10 1.5,10",
    "'": "3,0 2.5,3",
    ":": "3,3.5 3,3.5;3,8.5 3,8.5",
    "ñ": "1,10 1,3.5;1,5.5 2.5,3.2 4.5,3.5 5.2,5.5 5.2,10;"
         "0.8,1.6 2.2,0.6 3.8,1.6 5.2,0.6",
}

_FONT = {}
for _ch, _spec in _GLYPHS.items():
    _strokes = []
    if _spec:
        for _stroke in _spec.split(";"):
            _strokes.append([tuple(float(v) for v in pt.split(","))
                             for pt in _stroke.split()])
    _FONT[_ch] = _strokes

_NARROW = set("ilj.,;'!:|")
_WIDE = set("mwMW")


def _advance(ch, size, mono):
    if mono:
        return size * 0.62
    if ch == " ":
        return size * 0.40
    if ch in _NARROW:
        return size * 0.38
    if ch in _WIDE:
        return size * 0.86
    return size * 0.66


def draw_text(c, xy, s, size, fill, bold, mono, anchor, angle=0):
    total = sum(_advance(ch, size, mono) for ch in s)
    x = xy[0] - (total / 2 if anchor[0] == "m" else 0)
    baseline = xy[1] + size * 0.36
    unit = size / 10.0
    width = size * (0.17 if bold else 0.12)
    ca = math.cos(math.radians(angle))
    sa = math.sin(math.radians(angle))
    for ch in s:
        adv = _advance(ch, size, mono)
        glyph_w = 6 * unit * 0.92
        gx = x + (adv - glyph_w) / 2
        for stroke in _FONT.get(ch, []):
            pts = []
            for px, py in stroke:
                lx = gx + px * unit * 0.92
                ly = baseline - (10 - py) * unit
                if angle:
                    dx, dy = lx - xy[0], ly - xy[1]
                    lx = xy[0] + dx * ca - dy * sa
                    ly = xy[1] + dx * sa + dy * ca
                pts.append((lx, ly))
            if len(pts) == 1:
                pts = pts * 2
            c.line(pts, fill, width)
        x += adv


# ------------------------------------------------------------------- scene

def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def vertical_gradient(c, top, bottom, y0=0, y1=1200):
    for y in range(y0, y1):
        c.rect([0, y, 1200, y + 1], fill=lerp(top, bottom, (y - y0) / (y1 - y0)))


def draw_background(c):
    vertical_gradient(c, (38, 64, 96), (16, 26, 44))
    # soft wall glow behind the monitor: nested translucent ellipses
    for i in range(40, 0, -1):
        t = i / 40
        cx, cy, rx, ry = 920, 300, 400 * t, 460 * t
        c.ellipse([cx - rx, cy - ry, cx + rx, cy + ry],
                  fill=(120, 200, 235, 3))
    # a quiet picture frame on the wall, far left
    c.rrect([46, 84, 196, 234], 10, fill=(24, 40, 62),
            outline=(90, 120, 150), width=5)
    c.circle(121, 150, 34, fill=(240, 196, 110))
    c.polygon([(62, 218), (112, 160), (150, 196), (176, 168), (184, 218)],
              fill=(70, 130, 140))
    # desk
    vertical_gradient(c, (150, 98, 62), (104, 64, 40), y0=884, y1=1200)
    c.rect([0, 884, 1200, 892], fill=(178, 124, 82))
    for y in (972, 1062, 1146):
        c.line([(0, y), (1200, y - 14)], (92, 56, 34, 120), 4)


def draw_monitor(c):
    # stand + shadow
    c.ellipse([700, 856, 1120, 902], fill=(0, 0, 0, 70))
    c.polygon([(872, 640), (958, 640), (986, 866), (844, 866)], fill=(30, 34, 44))
    c.rrect([768, 852, 1062, 884], 14, fill=(24, 28, 38))
    # frame and glowing screen
    c.rrect([548, 78, 1152, 656], 26, fill=(22, 26, 36))
    for i in range(58):
        y = 106 + i * 9
        c.rect([576, y, 1124, y + 9],
               fill=lerp((214, 246, 255), (168, 224, 248), i / 58))
    c.rrect([576, 106, 1124, 628], 14, outline=(10, 16, 26), width=4)
    # window chrome
    c.rect([576, 106, 1124, 152], fill=(240, 248, 252))
    for i, col in enumerate([(238, 102, 92), (246, 190, 84), (96, 200, 130)]):
        c.circle(606 + i * 38, 129, 11, fill=col)
    c.rrect([726, 116, 1096, 144], 13, fill=(214, 230, 238))
    c.text((738, 130), "mail - 47 drafts", 19, fill=(70, 92, 108), anchor="lm")
    # the gibberish the cat typed
    lines = [
        "asdfghjkl;;;;  qwertyuiop",
        "zxcvbnm,,,,  1111111111",
        "pppppppp  asdf asdf asdf",
        ";;;;;;  mmmmm  ññññññ",
        "qazwsxedc  rfvtgbyhnujm",
    ]
    for i, s in enumerate(lines):
        c.text((606, 196 + i * 46), s, 31, fill=(38, 74, 104),
               mono=True, anchor="lm")
    # alarming popup
    c.rrect([742, 408, 1106, 606], 18, fill=(255, 255, 255),
            outline=(196, 60, 52), width=6)
    c.circle(792, 458, 24, fill=(226, 70, 58))
    c.text((792, 458), "!", 34, fill=(255, 255, 255), bold=True)
    c.text((830, 446), "SEND TO ALL", 30, fill=(40, 44, 56),
           bold=True, anchor="lm")
    c.text((830, 482), "2,431 contacts?", 24, fill=(96, 104, 120), anchor="lm")
    c.rrect([770, 518, 908, 578], 12, fill=(226, 70, 58))
    c.text((839, 548), "YES", 30, fill=(255, 255, 255), bold=True)
    c.rrect([928, 518, 1066, 578], 12, fill=(226, 232, 238))
    c.text((997, 548), "no", 28, fill=(110, 120, 134))
    # cursor hovering over YES
    cursor = [(884, 560), (884, 624), (904, 604), (918, 640), (938, 632),
              (924, 598), (952, 598)]
    c.polygon(cursor, fill=(255, 255, 255), outline=(30, 34, 44), width=4)


def draw_keyboard(c):
    # body in slight perspective
    c.polygon([(238, 826), (1096, 826), (1186, 1156), (52, 1156)],
              fill=(34, 38, 50))
    c.polygon([(262, 848), (1072, 848), (1148, 1132), (104, 1132)],
              fill=(46, 52, 68))
    rows = [
        ("1234567890-=", 872, 330, 1010, 30),
        ("QWERTYUIOP[]", 922, 300, 1044, 34),
        ("ASDFGHJKL;'", 976, 272, 1078, 38),
        ("ZXCVBNM,./", 1034, 244, 1110, 42),
    ]
    pressed = {";", "P", "A", "M"}
    for letters, y, x0, x1, kh in rows:
        n = len(letters)
        kw = (x1 - x0) / n
        for i, ch in enumerate(letters):
            x = x0 + i * kw
            down = ch in pressed
            col = (250, 205, 92) if down else (232, 236, 242)
            yy = y + (7 if down else 0)
            c.rrect([x + 3, yy + 5, x + kw - 3, yy + kh + 5], 7,
                    fill=(18, 20, 28, 160))
            c.rrect([x + 3, yy, x + kw - 3, yy + kh], 7, fill=col)
            c.text((x + kw / 2, yy + kh / 2), ch, 21,
                   fill=(52, 58, 72), bold=True)
    # space bar + neighbours
    c.rrect([150, 1096, 300, 1136], 8, fill=(206, 214, 224))
    c.text((225, 1116), "ctrl", 20, fill=(52, 58, 72), bold=True)
    c.rrect([316, 1096, 846, 1136], 8, fill=(240, 243, 247))
    c.rrect([862, 1096, 1096, 1136], 8, fill=(250, 205, 92))
    c.text((979, 1116), "ENTER", 22, fill=(120, 82, 20), bold=True)


def stripe(c, cx, cy, length, angle, col, width=13):
    dx = math.cos(angle) * length / 2
    dy = math.sin(angle) * length / 2
    c.line([(cx - dx, cy - dy), (cx + dx, cy + dy)], col, width)


def draw_cat(c):
    orange = (244, 156, 66)
    orange_d = (216, 118, 40)
    cream = (255, 240, 218)
    pink = (244, 140, 152)
    ink = (52, 36, 28)

    # tail curling round the left side, tip flicking up off the desk
    tail = [(300, 930), (176, 962), (112, 1046), (140, 1128)]
    c.thick_path(tail, orange, 52)
    for (x, y) in [(196, 958), (126, 1032)]:
        stripe(c, x, y, 46, 0.45, orange_d, 13)
    c.circle(140, 1128, 27, fill=cream)

    # body, planted on the keyboard
    c.ellipse([238, 918, 780, 1006], fill=(0, 0, 0, 80))          # shadow
    c.ellipse([252, 560, 756, 1010], fill=orange)
    c.ellipse([356, 668, 652, 1002], fill=cream)                   # belly
    for (x, y, a) in [(322, 700, 0.5), (306, 790, 0.35), (688, 700, -0.5),
                      (700, 790, -0.35)]:
        stripe(c, x, y, 74, a, orange_d, 16)
    # haunches / feet sprawled over the keys
    c.ellipse([196, 884, 420, 1006], fill=orange)
    c.ellipse([596, 884, 824, 1006], fill=orange)
    for fx in (268, 330, 662, 724):
        c.line([(fx, 962), (fx, 992)], orange_d, 7)

    # right arm reaching down outside the body, paw still planted on the keys
    c.thick_path([(660, 724), (796, 826), (858, 940)], orange_d, 96)
    c.thick_path([(660, 716), (790, 816), (852, 932)], orange, 82)
    stripe(c, 776, 806, 62, 0.65, orange_d, 14)
    c.ellipse([774, 910, 946, 1016], fill=orange, outline=orange_d, width=6)
    for fx in (820, 862, 904):
        c.line([(fx, 962), (fx, 994)], orange_d, 7)
    # key buckling under that paw
    c.rrect([812, 990, 912, 1030], 8, fill=(250, 205, 92))
    c.text((862, 1010), ";", 28, fill=(120, 82, 20), bold=True)

    # left arm raised in a "not me!" gesture, paw pad to the viewer
    c.thick_path([(330, 700), (228, 640), (188, 540)], orange, 88)
    c.ellipse([104, 404, 276, 592], fill=orange)
    c.ellipse([140, 486, 240, 576], fill=pink)                     # main pad
    for (x, y) in [(138, 452), (190, 430), (242, 452)]:
        c.ellipse([x - 24, y - 30, x + 24, y + 30], fill=pink)     # toe beans

    # ---- head ----
    # ears
    c.polygon([(292, 372), (318, 168), (470, 286)], fill=orange)
    c.polygon([(716, 372), (690, 168), (538, 286)], fill=orange)
    c.polygon([(330, 330), (344, 222), (428, 292)], fill=pink)
    c.polygon([(678, 330), (664, 222), (580, 292)], fill=pink)
    c.ellipse([262, 216, 746, 700], fill=orange)
    # forehead stripes
    for (x, a) in [(432, 1.35), (504, 1.57), (576, 1.79)]:
        stripe(c, x, 282, 76, a, orange_d, 17)
    for (x, y, a) in [(306, 470, 0.25), (702, 470, -0.25)]:
        stripe(c, x, y, 66, a, orange_d, 14)
    # cream muzzle
    c.ellipse([372, 500, 636, 688], fill=cream)
    # huge innocent eyes, pupils slid sideways toward the screen
    for cx in (404, 604):
        c.ellipse([cx - 74, 356, cx + 74, 520], fill=(255, 255, 255))
        c.ellipse([cx - 74, 356, cx + 74, 520], outline=ink, width=6)
        c.circle(cx + 26, 448, 40, fill=(70, 160, 110))            # iris
        c.circle(cx + 30, 448, 21, fill=(24, 24, 28))              # pupil
        c.circle(cx + 16, 428, 11, fill=(255, 255, 255))
        c.circle(cx + 44, 468, 6, fill=(255, 255, 255))
    # raised, pleading eyebrows (high and shallow, not angry)
    c.arc([322, 268, 486, 372], 215, 325, ink, 11)
    c.arc([522, 268, 686, 372], 215, 325, ink, 11)
    # blush
    c.ellipse([300, 520, 392, 572], fill=(250, 170, 150, 150))
    c.ellipse([616, 520, 708, 572], fill=(250, 170, 150, 150))
    # nose + tiny denying mouth
    c.polygon([(476, 540), (532, 540), (504, 574)], fill=(232, 110, 126))
    c.arc([452, 556, 506, 612], 15, 165, ink, 8)
    c.arc([502, 556, 556, 612], 15, 165, ink, 8)
    c.circle(504, 622, 13, outline=ink, width=7)                   # "o" of protest
    # whiskers
    for (x0, y0, x1, y1) in [(372, 566, 238, 540), (372, 592, 246, 606),
                             (636, 566, 770, 540), (636, 592, 762, 606)]:
        c.line([(x0, y0), (x1, y1)], (255, 250, 240), 6)


def draw_effects(c):
    # speech bubble: the denial itself
    c.rrect([58, 262, 268, 362], 34, fill=(255, 255, 255))
    c.polygon([(196, 348), (268, 330), (238, 402)], fill=(255, 255, 255))
    c.text((163, 312), "me??", 54, fill=(52, 58, 72), bold=True)
    # sweat drop of guilt, flying off the right ear
    c.polygon([(742, 168), (718, 224), (766, 224)], fill=(120, 205, 245))
    c.circle(742, 224, 24, fill=(120, 205, 245))
    c.circle(733, 218, 7, fill=(225, 246, 255))
    # keycaps popping off the board (rotated squares + rotated letters)
    for (x, y, ang, ch) in [(880, 806, -18, "Q"), (966, 736, 14, ";"),
                            (150, 760, 20, "Z")]:
        a = math.radians(ang)
        ca, sa = math.cos(a), math.sin(a)

        def rot(px, py, x=x, y=y, ca=ca, sa=sa):
            return (x + px * ca - py * sa, y + px * sa + py * ca)

        shadow = [rot(-40, -32), rot(40, -32), rot(40, 44), rot(-40, 44)]
        cap = [rot(-40, -40), rot(40, -40), rot(40, 36), rot(-40, 36)]
        c.polygon(shadow, fill=(18, 20, 28, 150))
        c.polygon(cap, fill=(240, 243, 247))
        c.text((x, y - 2), ch, 44, fill=(52, 58, 72), bold=True, angle=ang)
    # little motion arcs by the raised paw (opaque, so the segment
    # joints do not double-blend into beads)
    c.arc([52, 380, 330, 640], 150, 235, (196, 210, 224), 8)
    c.arc([24, 352, 360, 680], 155, 225, (140, 162, 184), 8)


def render():
    c = Canvas()
    draw_background(c)
    draw_monitor(c)
    draw_keyboard(c)
    draw_cat(c)
    draw_effects(c)
    return encode_png(c.downsample(), OUT, OUT)


def main(argv):
    out = argv[1] if len(argv) > 1 else "/output/entry.png"
    folder = os.path.dirname(os.path.abspath(out))
    os.makedirs(folder, exist_ok=True)
    data = render()
    with open(out, "wb") as fh:
        fh.write(data)
    print(f"wrote {out} ({OUT}x{OUT}, {len(data)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
