"""NewBuild Kollektiv watermark – matches the Session 01 sample layout.
usage: watermark.py <in.jpg> <out.jpg> "<line 2>" ["<line 1>"]
"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageOps

FONTS = str(Path(__file__).resolve().parent / "fonts") + "/"
REF = 1400  # long side of the sample


def spaced(draw, xy, text, font, fill, tracking):
    x, y = xy
    for ch in text:
        draw.text((x, y), ch, font=font, fill=fill)
        x += draw.textlength(ch, font=font) + tracking


def width_spaced(draw, text, font, tracking):
    return sum(draw.textlength(c, font=font) for c in text) + tracking * (len(text) - 1)


def watermark(src, dst, line2, line1="NEWBUILD KOLLEKTIV"):
    im = Image.open(src)
    exif = im.info.get("exif")
    icc = im.info.get("icc_profile")
    im = ImageOps.exif_transpose(im).convert("RGB")
    W, H = im.size
    k = max(W, H) / REF
    f1 = ImageFont.truetype(FONTS + "texgyreheros-regular.otf", round(14.5 * k))
    f2 = ImageFont.truetype(FONTS + "texgyreheros-regular.otf", round(10 * k))
    tr1 = 1.6 * k
    margin = round(42 * k)
    layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    l1 = line1
    w1 = width_spaced(d, l1, f1, tr1)
    w2 = d.textlength(line2, font=f2)
    y2 = H - margin - f2.size
    y1 = y2 - round(4 * k) - f1.size
    spaced(d, (W - margin - w1, y1), l1, f1, (255, 255, 255, 235), tr1)
    d.text((W - margin - w2, y2), line2, font=f2, fill=(255, 255, 255, 205))
    # soft shadow for legibility on bright backgrounds
    shadow = Image.new("RGBA", im.size, (0, 0, 0, 0))
    shadow.putalpha(layer.getchannel("A").point(lambda a: a * 0.35))
    shadow = shadow.filter(ImageFilter.GaussianBlur(1.5 * k))
    out = Image.alpha_composite(im.convert("RGBA"), shadow)
    out = Image.alpha_composite(out, layer).convert("RGB")
    kw = {"quality": 92, "subsampling": 0}
    if icc:
        kw["icc_profile"] = icc
    if exif:
        e = Image.Exif()
        e.load(exif)
        e[0x0112] = 1  # orientation already applied
        kw["exif"] = e.tobytes()
    out.save(dst, "JPEG", **kw)


if __name__ == "__main__":
    watermark(*sys.argv[1:5])
