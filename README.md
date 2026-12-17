![make.fun](https://make.fun/badge/u-jackxyz72-deny-everything-the-cat-on-the-keyboard-ffa826e7.svg) ![rank](https://make.fun/badge/u-jackxyz72-deny-everything-the-cat-on-the-keyboard-ffa826e7/sence06/makefun-cat-keyboard/rank.svg) ![reward](https://make.fun/badge/u-jackxyz72-deny-everything-the-cat-on-the-keyboard-ffa826e7/sence06/makefun-cat-keyboard/reward.svg)

Entry for [make.fun](https://make.fun/bounty/u-jackxyz72-deny-everything-the-cat-on-the-keyboard-ffa826e7).

# Deny Everything: The Cat on the Keyboard

A one-frame comedy picture for the make.fun bounty of the same name:
a cat caught sitting on a computer keyboard, one paw raised in denial
("me??"), the other still planted on the keys, while the screen glows
with the gibberish it just typed — and a "SEND TO ALL" popup hovers
over the YES button.

The picture is drawn entirely with code. No image-generation model and
no stock imagery is used, and there are no third-party dependencies:
`main.py` implements its own supersampled rasterizer (ellipses,
polygons, rounded rectangles, thick strokes, alpha blending), a vector
stroke font, and a PNG encoder (zlib + struct) using only the Python
standard library, so it runs in a bare `python:3.13-slim` environment.

## Run

```sh
python3 main.py
```

This writes the picture to `/output/entry.png` (1024x1024 px), creating
the directory if needed. To write somewhere else for local testing:

```sh
python3 main.py /tmp/entry.png
```

## Requirements

- Python 3 (standard library only)

## License

MIT — see [LICENSE](LICENSE).
