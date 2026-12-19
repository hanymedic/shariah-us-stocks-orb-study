#!/usr/bin/env python3
"""Crop the empty page below the footer off a headless screenshot, and report the size.

The screenshot is taken at a window tall enough for the whole page; the page itself is shorter,
so the tail is flat background. This trims it and prints the final size.
"""
import sys

from PIL import Image


def main(path, width):
    im = Image.open(path).convert("RGB")
    w, h = im.size
    bg = im.getpixel((2, h - 2))
    px = im.load()
    last = 0
    for y in range(h - 1, -1, -1):
        row_differs = False
        for x in range(0, w, 7):
            if px[x, y] != bg:
                row_differs = True
                break
        if row_differs:
            last = y
            break
    bottom = min(h, last + 26)
    out = im.crop((0, 0, w, bottom))
    out.save(path)
    print("%s %dx%d" % (path.rsplit("/", 1)[-1], out.size[0], out.size[1]))


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]))
