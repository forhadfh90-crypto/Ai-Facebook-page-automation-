"""characters/_raw/<চরিত্র>/ এর ছবি থেকে ব্যাকগ্রাউন্ড মুছে স্বচ্ছ PNG বানিয়ে characters/<চরিত্র>/ এ রাখে।

কীভাবে কাজ করে: ছবির চার কোণ থেকে "একই রঙের" এলাকা ছড়িয়ে ব্যাকগ্রাউন্ড ধরে মুছে ফেলে (flood fill)।
তাই Nano Banana কে বলুন: "plain solid light-gray (or green) background, no shadows on the background".
ব্যাকগ্রাউন্ড জটিল হলে ফল ভালো হবে না; তখন নিজে স্বচ্ছ PNG বানিয়ে সরাসরি characters/<চরিত্র>/ এ দিন।

ফাইলের নাম = ইমোশন: neutral.png, happy.png, sad.png, angry.png, surprised.png
মুখ-খোলা সংস্করণ (ঐচ্ছিক): happy_open.png ইত্যাদি
ব্যবহার:  python -m tools.prepare_characters [--tol 38]
"""
from __future__ import annotations

import argparse
import pathlib

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

ROOT = pathlib.Path(__file__).resolve().parent.parent
RAW = ROOT / "characters" / "_raw"
OUT = ROOT / "characters"
MARK = (255, 0, 255)


def cutout(im: Image.Image, tol: int) -> Image.Image:
    rgb = im.convert("RGB")
    w, h = rgb.size
    work = rgb.copy()
    for xy in [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]:
        if work.getpixel(xy) != MARK:
            ImageDraw.floodfill(work, xy, MARK, thresh=tol)
    arr = np.array(work)
    bg = np.all(arr == np.array(MARK), axis=-1)
    alpha = Image.fromarray(np.where(bg, 0, 255).astype(np.uint8), "L")
    alpha = alpha.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.GaussianBlur(1.0))  # কিনারা নরম
    out = rgb.convert("RGBA")
    out.putalpha(alpha)
    bbox = alpha.point(lambda v: 255 if v > 20 else 0).getbbox()
    return out.crop(bbox) if bbox else out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tol", type=int, default=38, help="ব্যাকগ্রাউন্ড রঙের সহনসীমা (বাড়ালে বেশি মোছে)")
    args = ap.parse_args()
    n = 0
    for cdir in sorted(p for p in RAW.glob("*") if p.is_dir()):
        for f in sorted(cdir.glob("*")):
            if f.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
                continue
            dst = OUT / cdir.name / (f.stem + ".png")
            dst.parent.mkdir(parents=True, exist_ok=True)
            cutout(Image.open(f), args.tol).save(dst)
            print(f"✔ {cdir.name}/{f.name} → {dst.relative_to(ROOT)}")
            n += 1
    # জিনিসপত্র: props/_raw/<নাম>.png → props/<নাম>.png (স্বচ্ছ)
    praw = ROOT / "props" / "_raw"
    for f in sorted(praw.glob("*")) if praw.exists() else []:
        if f.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
            dst = ROOT / "props" / (f.stem + ".png")
            cutout(Image.open(f), args.tol).save(dst)
            print(f"✔ props/{f.name} → {dst.relative_to(ROOT)}")
            n += 1
    # লোগো: গোল/স্বচ্ছ না হলেও ব্যাকগ্রাউন্ড ছেঁটে assets/logo.png
    for f in sorted((ROOT / "assets" / "_raw_logo").glob("logo.*")) if (ROOT / "assets" / "_raw_logo").exists() else []:
        im = Image.open(f)
        im = im.convert("RGBA") if im.mode == "RGBA" and im.getextrema()[3][0] < 255 else cutout(im, args.tol)
        (ROOT / "assets").mkdir(exist_ok=True)
        im.save(ROOT / "assets" / "logo.png")
        print("✔ assets/logo.png")
        n += 1
    print(f"মোট {n} টি ছবি প্রস্তুত" if n else "characters/_raw/<চরিত্র>/ এ কোনো ছবি নেই")


if __name__ == "__main__":
    main()
