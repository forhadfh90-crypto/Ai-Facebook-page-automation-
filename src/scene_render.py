"""দৃশ্য-ভিত্তিক ফ্ল্যাট-2D কার্টুন রেন্ডারার (৯:১৬ রিলস)।

আর্ট কিট (আপনি Nano Banana দিয়ে একবার বানাবেন; না থাকলে সরল আঁকা ছবি দিয়ে চলে):
  backgrounds/<নাম>.png|jpg        পেছনের দৃশ্য (লম্বা ৯:১৬ হলে সবচেয়ে ভালো)
  props/<নাম>.png                  স্বচ্ছ ব্যাকগ্রাউন্ডের জিনিস (বাস, সিন্দুক, লণ্ঠন...)
  characters/<চরিত্র>/<ইমোশন>.png  স্বচ্ছ ব্যাকগ্রাউন্ডের চরিত্র
  assets/logo.png                  (ঐচ্ছিক) পেজের লোগো; না থাকলে লেখা-ব্যাজ

স্ক্রিপ্ট (JSON) এর গঠন: story/scripts/*.json দেখুন। প্রতিটি দৃশ্যে:
  bg, tint(day|dusk|night), label, camera(push|pull|pan_l|pan_r),
  cast[{id,pos,emotion,flip}], props[{name,x,y,h,layer}], lines[{speaker,text,emotion,kind(say|narr)}]
"""
from __future__ import annotations

import math
import pathlib
import subprocess

import numpy as np
from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageEnhance

from .common import ROOT, log, media_duration, run_cmd
from .render import (BG_DIR, MUSIC_DIR, Fonts, Sprites, _hex, build_timeline, mix_voice, mouth_levels,
                     text_block)
from .tts import SR

PROP_DIR = ROOT / "props"
ASSET_DIR = ROOT / "assets"
IMG_EXT = (".png", ".webp", ".jpg", ".jpeg")
POS = {"left": 0.27, "center": 0.5, "right": 0.73, "far_left": 0.17, "far_right": 0.83}
TINTS = {"dusk": (255, 140, 60, 70), "night": (10, 20, 70, 120), "day": None, "none": None}


# ================================================================ ফাইল খোঁজা ====
def _find(d: pathlib.Path, name: str) -> pathlib.Path | None:
    for ext in IMG_EXT:
        p = d / f"{name}{ext}"
        if p.exists():
            return p
    return None


def cover(im: Image.Image, w: int, h: int) -> Image.Image:
    s = max(w / im.size[0], h / im.size[1])
    im = im.resize((max(w, int(im.size[0] * s + 0.5)), max(h, int(im.size[1] * s + 0.5))), Image.LANCZOS)
    x, y = (im.size[0] - w) // 2, (im.size[1] - h) // 2
    return im.crop((x, y, x + w, y + h))


def tint_img(im: Image.Image, tint: str) -> Image.Image:
    col = TINTS.get(tint)
    if not col:
        return im
    im = im.convert("RGBA")
    ov = Image.new("RGBA", im.size, col)
    ov.putalpha(ImageChops.multiply(ov.getchannel("A"), im.getchannel("A")))
    out = im.copy()
    out.alpha_composite(ov)
    return out


# ============================================================ সরল বিকল্প ছবি ====
def placeholder_bg(name: str, W: int, H: int) -> Image.Image:
    """আর্ট কিটের ছবি না থাকলে নামের ইঙ্গিত দেখে সরল ব্যাকগ্রাউন্ড আঁকি।"""
    n = name.lower()
    night, dusk, inside = "night" in n, "dusk" in n, ("inside" in n or "room" in n or "kitchen" in n)
    im = Image.new("RGBA", (W, H))
    d = ImageDraw.Draw(im)
    if inside:
        wall = (70, 50, 45) if night else (222, 190, 150)
        floor = (45, 32, 30) if night else (150, 105, 70)
        d.rectangle([0, 0, W, H], fill=wall)
        d.rectangle([0, int(H * 0.62), W, H], fill=floor)
        for i in range(3):  # তাক ও ঝুড়ি/বয়াম
            y = int(H * (0.18 + 0.13 * i))
            d.rectangle([int(W * 0.58), y, int(W * 0.95), y + 10], fill=(110, 75, 45))
            for j in range(3):
                x = int(W * (0.62 + 0.11 * j))
                d.rounded_rectangle([x, y - 46, x + 40, y], radius=10, fill=(200, 120, 70) if not night else (110, 70, 45))
        d.rectangle([int(W * 0.06), int(H * 0.2), int(W * 0.3), int(H * 0.45)], fill=(30, 40, 70) if night else (170, 215, 240))
    else:
        top, bot = ((18, 28, 70), (45, 60, 110)) if night else ((255, 170, 110), (255, 220, 160)) if dusk else ((120, 190, 240), (215, 238, 250))
        for y in range(int(H * 0.62)):
            t = y / (H * 0.62)
            d.line([(0, y), (W, y)], fill=tuple(int(top[i] * (1 - t) + bot[i] * t) for i in range(3)))
        ground = (30, 70, 45) if night else (95, 160, 70)
        d.rectangle([0, int(H * 0.62), W, H], fill=ground)
        if "road" in n or "stop" in n:
            d.polygon([(int(W * 0.3), H), (int(W * 0.7), H), (int(W * 0.56), int(H * 0.62)), (int(W * 0.44), int(H * 0.62))],
                      fill=(110, 110, 115))
        sun = (240, 240, 210) if night else (255, 200, 90)
        d.ellipse([int(W * 0.72), int(H * 0.08), int(W * 0.72) + 110, int(H * 0.08) + 110], fill=sun)
        for k, x in enumerate((0.08, 0.86)):  # গাছ
            cx = int(W * x)
            d.rectangle([cx - 12, int(H * 0.5), cx + 12, int(H * 0.64)], fill=(90, 60, 40))
            d.ellipse([cx - 80, int(H * 0.36), cx + 80, int(H * 0.54)], fill=(30, 100, 50) if not night else (15, 55, 35))
        if "yard" in n or "pond" in n:
            d.polygon([(int(W * 0.22), int(H * 0.62)), (int(W * 0.78), int(H * 0.62)), (int(W * 0.7), int(H * 0.42)),
                       (int(W * 0.3), int(H * 0.42))], fill=(150, 110, 70) if not night else (70, 50, 35))
            d.polygon([(int(W * 0.18), int(H * 0.43)), (int(W * 0.5), int(H * 0.28)), (int(W * 0.82), int(H * 0.43))],
                      fill=(190, 150, 60) if not night else (90, 75, 35))
    return im


def placeholder_prop(name: str, fonts: Fonts, hpx: int) -> Image.Image:
    w = int(hpx * 1.3)
    im = Image.new("RGBA", (w, hpx), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([2, 2, w - 3, hpx - 3], radius=18, fill=(190, 130, 70, 255), outline=(90, 55, 30, 255), width=5)
    t = text_block(name, fonts, max(18, hpx // 6), w - 20, fill=(255, 255, 255, 255), stroke=(60, 35, 20, 255), stroke_w=2)
    im.alpha_composite(t, ((w - t.size[0]) // 2, (hpx - t.size[1]) // 2))
    return im


# ================================================================== ওভারলে ====
def pill(text: str, fonts: Fonts, size: int, fill=(255, 255, 255, 255), bg=(20, 20, 30, 190), max_w=560, pad=(22, 10)) -> Image.Image:
    t = text_block(text, fonts, size, max_w, fill=fill, stroke_w=0)
    im = Image.new("RGBA", (t.size[0] + pad[0] * 2, t.size[1] + pad[1] * 2), (0, 0, 0, 0))
    ImageDraw.Draw(im).rounded_rectangle([0, 0, im.size[0] - 1, im.size[1] - 1], radius=min(34, im.size[1] // 2), fill=bg)
    im.alpha_composite(t, (pad[0], pad[1]))
    return im


def speech_bubble(text: str, fonts: Fonts, W: int, tail_x: int, size: int = 40) -> tuple[Image.Image, int]:
    """সাদা স্পিচ বাবল (লেজসহ)। ফেরত: (ছবি, বাবলের বাম প্রান্তের x)।"""
    t = text_block(text, fonts, size, int(W * 0.72), fill=(25, 20, 20, 255), stroke_w=0, line_gap=1.3)
    bw, bh, tail = t.size[0] + 56, t.size[1] + 36, 34
    left = int(min(max(tail_x - bw // 2, 14), W - bw - 14))
    im = Image.new("RGBA", (bw, bh + tail), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([0, 0, bw - 1, bh - 1], radius=34, fill=(255, 255, 255, 250), outline=(40, 30, 30, 255), width=4)
    tx = int(min(max(tail_x - left, 44), bw - 44))
    d.polygon([(tx - 20, bh - 3), (tx + 20, bh - 3), (tx, bh + tail)], fill=(255, 255, 255, 250))
    d.line([(tx - 20, bh - 2), (tx, bh + tail), (tx + 20, bh - 2)], fill=(40, 30, 30, 255), width=4)
    d.line([(tx - 17, bh - 3), (tx + 17, bh - 3)], fill=(255, 255, 255, 250), width=6)
    im.alpha_composite(t, (28, 18))
    return im, left


def badge(cfg: dict, fonts: Fonts) -> Image.Image:
    logo = ASSET_DIR / "logo.png"
    if logo.exists():
        im = Image.open(logo).convert("RGBA")
        h = 92
        return im.resize((int(im.size[0] * h / im.size[1]), h), Image.LANCZOS)
    txt = (cfg.get("brand") or {}).get("badge_text", "")
    return pill(txt, fonts, 28, bg=(20, 20, 30, 150), pad=(18, 8), max_w=420) if txt else Image.new("RGBA", (1, 1))


def end_card(W: int, H: int, text: str, fonts: Fonts, bdg: Image.Image) -> Image.Image:
    im = Image.new("RGBA", (W, H), (22, 20, 34, 255))
    d = ImageDraw.Draw(im)
    for i in range(H):
        d.line([(0, i), (W, i)], fill=(int(28 + 30 * i / H), int(22 + 14 * i / H), int(44 + 20 * i / H), 255))
    t = text_block(text, fonts, 110, int(W * 0.84), fill=(255, 236, 170, 255), stroke=(80, 40, 20, 255), stroke_w=6)
    im.alpha_composite(t, ((W - t.size[0]) // 2, int(H * 0.40)))
    if bdg.size[0] > 1:
        b = bdg.resize((int(bdg.size[0] * 1.6), int(bdg.size[1] * 1.6)), Image.LANCZOS)
        im.alpha_composite(b, ((W - b.size[0]) // 2, int(H * 0.58)))
    return im


# ================================================================ মূল রেন্ডার ====
def render_story(cfg: dict, bible: dict, script: dict, out_path: pathlib.Path, work: pathlib.Path) -> dict:
    v = dict(cfg["video"])
    v.update(cfg.get("story_video") or {})
    cfg = {**cfg, "video": v}
    W, H, fps = int(v["width"]), int(v["height"]), int(v["fps"])
    fonts, sprites = Fonts(cfg), Sprites(bible)
    chars = bible["characters"]
    work.mkdir(parents=True, exist_ok=True)

    tl = build_timeline(cfg, bible, script, work)
    scenes = script["scenes"]
    end_sec = float(v.get("end_card_seconds", 3.0))
    story_total = tl["total"]
    total = story_total + end_sec
    n_frames = int(total * fps)
    voice_wav = work / "voice.wav"
    track = mix_voice(tl["entries"], total, voice_wav)
    mouth = mouth_levels(track, fps, n_frames)
    ent, bounds = tl["entries"], tl["scene_bounds"]
    log(f"🎞  {len(scenes)} দৃশ্য, {total:.1f}s, {n_frames} ফ্রেম, ভয়েস: {sorted(tl['providers'])}")

    bdg = badge(cfg, fonts)
    ecard = end_card(W, H, script.get("end_text") or v.get("end_text", "সমাপ্ত"), fonts, bdg)

    # ---- প্রতি দৃশ্যের স্থির স্তর
    scene_data = []
    for si, sc in enumerate(scenes):
        tint = sc.get("tint", "day")
        p = _find(BG_DIR, sc.get("bg", ""))
        bg = cover(Image.open(p).convert("RGBA"), W, H) if p else placeholder_bg(sc.get("bg", ""), W, H)
        bg = tint_img(bg, tint)
        back, front = bg.copy(), Image.new("RGBA", (W, H), (0, 0, 0, 0))
        for pr in sc.get("props", []):
            hpx = int(H * float(pr.get("h", 0.25)))
            pp = _find(PROP_DIR, pr["name"])
            im = Image.open(pp).convert("RGBA") if pp else placeholder_prop(pr["name"], fonts, hpx)
            im = im.resize((max(1, int(im.size[0] * hpx / im.size[1])), hpx), Image.LANCZOS)
            if pr.get("flip"):
                im = im.transpose(Image.FLIP_LEFT_RIGHT)
            im = tint_img(im, tint)
            xy = (int(float(pr.get("x", 0.5)) * W - im.size[0] / 2), int(float(pr.get("y", 0.7)) * H - im.size[1]))
            (front if pr.get("layer") == "front" else back).alpha_composite(im, (max(xy[0], 0), xy[1])) \
                if xy[0] >= 0 else (front if pr.get("layer") == "front" else back).paste(im, xy, im)
        cast = sc.get("cast", [])
        n = max(1, len(cast))
        hc = int(H * (0.44 if n == 1 else 0.40 if n == 2 else 0.34))
        for k, c in enumerate(cast):
            pos = c.get("pos") or (["left", "right"] if n == 2 else ["left", "center", "right"])[min(k, 2)]
            c["_x"] = float(pos) if isinstance(pos, (int, float)) else POS.get(pos, 0.5)
            c["_h"] = int(hc * float(chars.get(c["id"], {}).get("scale", 1.0)) * float(c.get("size", 1.0)))
        scene_data.append({"back": back, "front": front, "cast": cast, "tint": tint})

    # ---- প্রতি সংলাপের ওভারলে
    base_y = int(H * 0.70)
    pre = []
    for e in ent:
        ln, sc = e["line"], scenes[e["scene"]]
        if ln.get("kind", "say") == "narr" or ln["speaker"] == "narrator":
            im = pill(ln["text"], fonts, 38, bg=(15, 15, 25, 205), max_w=int(W * 0.80), pad=(26, 16))
            pre.append({"narr": True, "img": im, "xy": ((W - im.size[0]) // 2, int(H * 0.76) - im.size[1] // 2)})
        else:
            c = next((c for c in sc.get("cast", []) if c["id"] == ln["speaker"]), None)
            tail_x = int(c["_x"] * W) if c else W // 2
            im, left = speech_bubble(ln["text"], fonts, W, tail_x)
            head = base_y - (c["_h"] if c else int(H * 0.4))
            pre.append({"narr": False, "img": im, "xy": (left, max(int(H * 0.15), head - im.size[1] - 6))})
    label_imgs = [pill(sc["label"], fonts, 32, bg=(20, 20, 30, 175), max_w=int(W * 0.8)) if sc.get("label") else None for sc in scenes]

    silent = work / "silent.mp4"
    enc = subprocess.Popen([
        "ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
        "-r", str(fps), "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "24",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(silent)], stdin=subprocess.PIPE)
    fade = float(v.get("scene_fade_seconds", 0.25))
    last_emo: dict[tuple, str] = {}
    try:
        for f in range(n_frames):
            t = f / fps
            if t >= story_total:  # শেষ কার্ড
                card = ecard
                a = min(1.0, (t - story_total) / 0.5)
                rgb = Image.blend(Image.new("RGB", (W, H), (0, 0, 0)), card.convert("RGB"), a) if a < 1 else card.convert("RGB")
                if t > total - 0.3:
                    rgb = ImageEnhance.Brightness(rgb).enhance(max(0.0, (total - t) / 0.3))
                enc.stdin.write(rgb.tobytes())
                continue
            si = next((i for i, (a, b) in enumerate(bounds) if a <= t < b), len(bounds) - 1)
            s0, s1 = bounds[si]
            p = min(1.0, max(0.0, (t - s0) / max(0.01, s1 - s0)))
            sd, sc = scene_data[si], scenes[si]

            act = next((k for k, e in enumerate(ent) if e["scene"] == si and e["start"] - 0.02 <= t < e["end"]), None)
            speaker = None
            if act is not None:
                ln = ent[act]["line"]
                if not pre[act]["narr"]:
                    speaker = ln["speaker"]
                    if ln.get("emotion"):
                        last_emo[(si, speaker)] = ln["emotion"]

            world = sd["back"].copy()
            for c in sd["cast"]:
                emo = last_emo.get((si, c["id"]), c.get("emotion", "neutral"))
                is_sp = c["id"] == speaker
                lvl = int(mouth[f]) if is_sp else 0
                spr = sprites.get(c["id"], emo, lvl, int(c["_h"] * (1.04 if is_sp else 1.0)),
                                  dim=(speaker is not None and not is_sp))
                if c.get("flip"):
                    spr = spr.transpose(Image.FLIP_LEFT_RIGHT)
                if sd["tint"] in TINTS and TINTS[sd["tint"]]:
                    spr = tint_img(spr, sd["tint"])
                seed = sum(map(ord, c["id"])) % 7
                bob = int(-9 * (lvl / 2.0) + 3 * math.sin(t * 2.0 + seed)) if is_sp else int(2.5 * math.sin(t * 1.5 + seed))
                world.alpha_composite(spr, (int(c["_x"] * W - spr.size[0] / 2), base_y - spr.size[1] + bob))
            if sd["front"].getbbox():
                world.alpha_composite(sd["front"])

            cam = sc.get("camera", "push")
            z = {"push": 1.0 + 0.08 * p, "pull": 1.08 - 0.08 * p, "pan_l": 1.07, "pan_r": 1.07}.get(cam, 1.0)
            cw, ch = W / z, H / z
            dx = {"pan_l": (0.5 - p) * (W - cw), "pan_r": (p - 0.5) * (W - cw)}.get(cam, 0.0)
            x0 = min(max((W - cw) / 2 + dx, 0.0), W - cw)
            y0 = min(max((H - ch) * 0.6, 0.0), H - ch)
            frame = world.resize((W, H), Image.BILINEAR, box=(x0, y0, x0 + cw, y0 + ch))

            if label_imgs[si] is not None and (t - s0) < 4.0:
                lab = label_imgs[si]
                frame.alpha_composite(lab, ((W - lab.size[0]) // 2, int(H * 0.115)))
            if act is not None:
                frame.alpha_composite(pre[act]["img"], pre[act]["xy"])
            if bdg.size[0] > 1:
                frame.alpha_composite(bdg, (20, 22))

            rgb = frame.convert("RGB")
            mult = 1.0
            if t < fade:
                mult = t / fade
            elif si > 0 and (t - s0) < fade:
                mult = 0.55 + 0.45 * (t - s0) / fade
            elif si == len(scenes) - 1 and t > story_total - fade:
                mult = max(0.0, (story_total - t) / fade)
            if mult < 0.999:
                rgb = ImageEnhance.Brightness(rgb).enhance(max(0.0, mult))
            enc.stdin.write(rgb.tobytes())
    finally:
        enc.stdin.close()
        rc = enc.wait()
    if rc != 0:
        raise RuntimeError(f"ffmpeg এনকোড ব্যর্থ (কোড {rc})")

    music = sorted(p for p in MUSIC_DIR.glob("*") if p.suffix.lower() in (".mp3", ".wav", ".m4a", ".ogg")) if MUSIC_DIR.exists() else []
    lufs = v["target_loudness_lufs"]
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(silent), "-i", str(voice_wav)]
    if music:
        cmd += ["-stream_loop", "-1", "-i", str(music[0])]
        fc = (f"[1:a]aresample={SR}[v];[2:a]volume={v['music_volume']},aresample={SR}[m];"
              f"[v][m]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,loudnorm=I={lufs}:TP=-1.5:LRA=11[a]")
    else:
        fc = f"[1:a]aresample={SR},loudnorm=I={lufs}:TP=-1.5:LRA=11[a]"
    cmd += ["-filter_complex", fc, "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
            "-t", f"{total:.2f}", "-movflags", "+faststart", str(out_path)]
    run_cmd(cmd)
    dur = media_duration(out_path)
    log(f"✅ ভিডিও তৈরি: {out_path.name} ({dur:.1f}s, {out_path.stat().st_size / 1e6:.1f} MB)")
    return {"seconds": dur, "voice_providers": sorted(tl["providers"]), "size_mb": out_path.stat().st_size / 1e6}
