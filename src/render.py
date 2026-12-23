"""ভিডিও ও ছবি রেন্ডার: স্থির চরিত্র-ছবি + কথার সঙ্গে মুখ/শরীর নড়া + জুম + বাংলা ক্যাপশন + অডিও মিক্স।

শুধু CPU লাগে (GPU নয়)। চরিত্রের ছবি না থাকলে নিজে থেকে সাধারণ কার্টুন-ছবি এঁকে নেয়, তাই
আসল ছবি দেওয়ার আগেই পুরো সিস্টেম পরীক্ষা করা যায়।

চরিত্রের ছবির নিয়ম (characters/<চরিত্র>/):
  <emotion>.png            যেমন happy.png, sad.png (স্বচ্ছ ব্যাকগ্রাউন্ডের PNG সবচেয়ে ভালো)
  <emotion>_open.png       (ঐচ্ছিক) মুখ খোলা ছবি; থাকলে কথার সময় এটার সঙ্গে বদলাবে
  neutral.png              অন্তত এটা দিলে বাকি ইমোশনের জায়গায় এটাই চলবে
"""
from __future__ import annotations

import math
import pathlib
import subprocess
import wave

import numpy as np
from PIL import Image, ImageColor, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from .common import ROOT, log, media_duration, pick_font, run_cmd
from .tts import SR, synthesize_line

CHAR_DIR = ROOT / "characters"
BG_DIR = ROOT / "backgrounds"
MUSIC_DIR = ROOT / "music"
IMG_EXT = (".png", ".webp", ".jpg", ".jpeg")


# ============================================================== ফন্ট ও লেখা ====
LATIN_FONTS = [
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
]


def _has_bengali(text: str) -> bool:
    return any("\u0980" <= ch <= "\u09ff" for ch in text)


class Fonts:
    """বাংলা ফন্টে ইংরেজি অক্ষর না-ও থাকতে পারে (বাক্স দেখায়), তাই শুধু-ইংরেজি লেখায় আলাদা ফন্ট নিই।"""

    def __init__(self, cfg: dict):
        self.path = pick_font(cfg)
        self.latin = next((p for p in LATIN_FONTS if pathlib.Path(p).exists()), self.path)
        self._c: dict[tuple, ImageFont.FreeTypeFont] = {}

    def get(self, size: int, text: str = "") -> ImageFont.FreeTypeFont:
        path = self.path if (not text or _has_bengali(text)) else self.latin
        key = (path, size)
        if key not in self._c:
            try:
                self._c[key] = ImageFont.truetype(path, size, layout_engine=ImageFont.Layout.RAQM)
            except Exception:  # noqa: BLE001
                self._c[key] = ImageFont.truetype(path, size)
        return self._c[key]


def wrap_text(draw: ImageDraw.ImageDraw, text: str, font, max_w: int) -> list[str]:
    words, lines, cur = text.split(), [], ""
    for w in words:
        trial = (cur + " " + w).strip()
        if draw.textlength(trial, font=font) <= max_w or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def text_block(text: str, fonts: Fonts, size: int, max_w: int, fill=(255, 255, 255, 255),
               stroke=(0, 0, 0, 255), stroke_w: int = 4, align="center", line_gap=1.25) -> Image.Image:
    font = fonts.get(size, text)
    probe = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    lines = wrap_text(probe, text, font, max_w)
    lh = int(size * line_gap)
    pad = stroke_w + 6
    w = max(int(probe.textlength(l, font=font)) for l in lines) + pad * 2
    h = lh * len(lines) + pad * 2
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    y = pad
    for l in lines:
        lw = d.textlength(l, font=font)
        x = (w - lw) / 2 if align == "center" else pad
        d.text((x, y), l, font=font, fill=fill, stroke_width=stroke_w, stroke_fill=stroke)
        y += lh
    return im


# ============================================================ চরিত্রের ছবি ====
SKIN = (240, 200, 165, 255)


def _hex(c: str, a: int = 255):
    r, g, b = ImageColor.getrgb(c)
    return (r, g, b, a)


def placeholder_sprite(color: str, emotion: str, mouth: int, glasses: bool, female: bool = True) -> Image.Image:
    """সাধারণ কার্টুন-চরিত্র (আসল ছবি না থাকলে)। মুখ: 0 বন্ধ, 1 আধা, 2 খোলা।"""
    W, H = 500, 700
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    body = _hex(color)
    d.rounded_rectangle([90, 400, 410, 700], radius=90, fill=body)
    d.ellipse([105, 85, 395, 385], fill=SKIN)
    hair = (45, 30, 30, 255)
    d.pieslice([95, 65, 405, 335], 180, 360, fill=hair)
    if female:
        d.ellipse([75, 200, 135, 330], fill=hair)
        d.ellipse([365, 200, 425, 330], fill=hair)
    ex_l, ex_r, ey = 200, 300, 250
    er = 24
    if emotion == "happy":
        for cx in (ex_l, ex_r):
            d.arc([cx - er, ey - er, cx + er, ey + er], 200, 340, fill=(40, 30, 30, 255), width=7)
    elif emotion == "surprised":
        for cx in (ex_l, ex_r):
            d.ellipse([cx - 30, ey - 30, cx + 30, ey + 30], fill=(255, 255, 255, 255), outline=(40, 30, 30, 255), width=4)
            d.ellipse([cx - 11, ey - 11, cx + 11, ey + 11], fill=(30, 20, 20, 255))
    else:
        for cx in (ex_l, ex_r):
            d.ellipse([cx - er, ey - er, cx + er, ey + er], fill=(255, 255, 255, 255), outline=(40, 30, 30, 255), width=4)
            d.ellipse([cx - 11, ey - 9, cx + 11, ey + 13], fill=(30, 20, 20, 255))
    brow = (50, 35, 35, 255)
    if emotion == "angry":
        d.line([ex_l - 30, ey - 50, ex_l + 25, ey - 32], fill=brow, width=9)
        d.line([ex_r + 30, ey - 50, ex_r - 25, ey - 32], fill=brow, width=9)
    elif emotion == "sad":
        d.line([ex_l - 30, ey - 32, ex_l + 25, ey - 50], fill=brow, width=8)
        d.line([ex_r + 30, ey - 32, ex_r - 25, ey - 50], fill=brow, width=8)
        d.ellipse([ex_l - 8, ey + 28, ex_l + 6, ey + 58], fill=(120, 190, 255, 255))
    else:
        d.line([ex_l - 28, ey - 44, ex_l + 26, ey - 44], fill=brow, width=7)
        d.line([ex_r - 26, ey - 44, ex_r + 28, ey - 44], fill=brow, width=7)
    if glasses:
        for cx in (ex_l, ex_r):
            d.ellipse([cx - 44, ey - 44, cx + 44, ey + 44], outline=(40, 40, 60, 255), width=7)
        d.line([ex_l + 44, ey, ex_r - 44, ey], fill=(40, 40, 60, 255), width=6)
    mx, my = 250, 332
    mc = (150, 40, 50, 255)
    if mouth >= 2:
        h = 46 if emotion != "surprised" else 62
        d.ellipse([mx - 38, my - 12, mx + 38, my - 12 + h], fill=mc)
        d.ellipse([mx - 20, my + h - 34, mx + 20, my + h - 8], fill=(230, 110, 120, 255))
    elif mouth == 1:
        d.ellipse([mx - 32, my - 6, mx + 32, my + 24], fill=mc)
    else:
        if emotion in ("happy", "neutral"):
            d.arc([mx - 40, my - 30, mx + 40, my + 20], 20, 160, fill=mc, width=7)
        elif emotion == "sad":
            d.arc([mx - 36, my + 6, mx + 36, my + 56], 200, 340, fill=mc, width=7)
        elif emotion == "angry":
            d.line([mx - 34, my + 16, mx + 34, my + 16], fill=mc, width=8)
        else:
            d.ellipse([mx - 16, my - 4, mx + 16, my + 28], fill=mc)
    return im


class Sprites:
    def __init__(self, bible: dict):
        self.bible = bible
        self._raw: dict[tuple, Image.Image] = {}
        self._scaled: dict[tuple, Image.Image] = {}

    def _file(self, cid: str, name: str) -> pathlib.Path | None:
        d = CHAR_DIR / cid
        for ext in IMG_EXT:
            p = d / f"{name}{ext}"
            if p.exists():
                return p
        return None

    def _load_raw(self, cid: str, emotion: str, mouth: int) -> Image.Image:
        key = (cid, emotion, mouth)
        if key in self._raw:
            return self._raw[key]
        im = None
        names = []
        if mouth >= 1:
            names += [f"{emotion}_open", "neutral_open"]
        names += [emotion, "neutral"]
        for n in names:
            p = self._file(cid, n)
            if p:
                im = Image.open(p).convert("RGBA")
                if im.getextrema()[3][0] == 255:  # অস্বচ্ছ ছবি: গোল-কোণা কার্ড বানাই
                    mask = Image.new("L", im.size, 0)
                    ImageDraw.Draw(mask).rounded_rectangle([0, 0, im.size[0] - 1, im.size[1] - 1],
                                                           radius=max(20, im.size[0] // 12), fill=255)
                    im.putalpha(mask)
                break
        if im is None:
            c = self.bible["characters"][cid]
            im = placeholder_sprite(c.get("color", "#888888"), emotion, mouth, bool(c.get("glasses")),
                                    female=(c.get("gender", "m" if cid == "babu" else "f") != "m"))
        self._raw[key] = im
        return im

    def get(self, cid: str, emotion: str, mouth: int, height: int, dim: bool = False) -> Image.Image:
        key = (cid, emotion, mouth, height, dim)
        if key in self._scaled:
            return self._scaled[key]
        raw = self._load_raw(cid, emotion, mouth)
        w = max(1, int(raw.size[0] * height / raw.size[1]))
        im = raw.resize((w, height), Image.LANCZOS)
        if dim:
            a = im.getchannel("A")
            im = ImageEnhance.Brightness(im.convert("RGB")).enhance(0.86).convert("RGBA")
            im.putalpha(a)
        self._scaled[key] = im
        return im


# ============================================================ ব্যাকগ্রাউন্ড ====
def _gradient_bg(w: int, h: int, c1: str, c2: str) -> Image.Image:
    a, b = np.array(ImageColor.getrgb(c1), float), np.array(ImageColor.getrgb(c2), float)
    t = np.linspace(0, 1, h)[:, None, None]
    arr = (a * (1 - t) + b * t).astype(np.uint8)
    arr = np.repeat(arr, w, axis=1)
    return Image.fromarray(arr, "RGB")


_AUTO_BG = [("#FFD6E0", "#FFF1E6"), ("#D6EBFF", "#F4F9FF"), ("#E3F5D8", "#FBFFF2"), ("#FFE9C7", "#FFF7E8"),
            ("#E7DDFB", "#F7F3FF")]


def load_background(name: str, w: int, h: int, scene_idx: int) -> Image.Image:
    for ext in IMG_EXT:
        p = BG_DIR / f"{name}{ext}"
        if name and name != "auto" and p.exists():
            im = Image.open(p).convert("RGB")
            scale = max(w / im.size[0], h / im.size[1])
            im = im.resize((int(im.size[0] * scale) + 1, int(im.size[1] * scale) + 1), Image.LANCZOS)
            return im.crop((0, 0, w, h))
    c1, c2 = _AUTO_BG[scene_idx % len(_AUTO_BG)]
    bg = _gradient_bg(w, h, c1, c2)
    d = ImageDraw.Draw(bg, "RGBA")  # হালকা ভাসমান বৃত্ত, যাতে সমতল না লাগে
    rng = np.random.default_rng(scene_idx + 7)
    for _ in range(9):
        r = int(rng.integers(60, 220))
        x, y = int(rng.integers(0, w)), int(rng.integers(0, int(h * 0.7)))
        d.ellipse([x - r, y - r, x + r, y + r], fill=(255, 255, 255, 60))
    return bg.filter(ImageFilter.GaussianBlur(2))


# ================================================================ অডিও/টাইমলাইন ====
def _read_wav(path: pathlib.Path) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        n, ch, sw = w.getnframes(), w.getnchannels(), w.getsampwidth()
        raw = w.readframes(n)
    if sw != 2:
        raise ValueError("শুধু 16-bit WAV সমর্থিত")
    a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    return a.reshape(-1, ch).mean(axis=1) if ch > 1 else a


def _write_wav(path: pathlib.Path, a: np.ndarray) -> None:
    pcm = (np.clip(a, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())


def build_timeline(cfg: dict, bible: dict, script: dict, work: pathlib.Path) -> dict:
    v = cfg["video"]
    wps, pause = float(v["words_per_second"]), float(v["line_pause_seconds"])
    max_s = float(v["max_seconds"])
    entries, idx, t = [], 0, 0.0
    scene_bounds = []
    providers = set()
    for si, sc in enumerate(script["scenes"]):
        s0 = t
        t += 0.35
        for ln in sc["lines"]:
            est = max(1.0, len(ln["text"].split()) / wps)
            res = synthesize_line(cfg, bible, ln["speaker"], ln["text"], ln.get("clip"), work, idx, est)
            providers.add(res["provider"])
            entries.append({"scene": si, "line": ln, "start": t, "end": t + res["seconds"], "wav": res["wav"]})
            t += res["seconds"] + pause
            idx += 1
        t += 0.25
        scene_bounds.append((s0, t))
        if t > max_s and si >= 2:  # সীমা ছাড়ালে বাকি দৃশ্য বাদ (অন্তত ৩টা রেখে)
            log(f"✂  দৈর্ঘ্য {t:.0f}s > {max_s:.0f}s: বাকি দৃশ্য বাদ দেওয়া হলো")
            script["scenes"] = script["scenes"][: si + 1]
            break
    keep = len(script["scenes"])
    entries = [e for e in entries if e["scene"] < keep]
    total = scene_bounds[keep - 1][1] + 0.4
    return {"entries": entries, "scene_bounds": scene_bounds[:keep], "total": total, "providers": providers}


def mix_voice(entries: list[dict], total: float, dst: pathlib.Path) -> np.ndarray:
    n = int(total * SR) + SR
    track = np.zeros(n, np.float32)
    for e in entries:
        a = _read_wav(e["wav"])
        s = int(e["start"] * SR)
        track[s:s + len(a)] += a[: max(0, n - s)]
    _write_wav(dst, track)
    return track


def mouth_levels(track: np.ndarray, fps: int, n_frames: int) -> np.ndarray:
    win = SR // fps
    env = np.zeros(n_frames, np.float32)
    for f in range(n_frames):
        seg = track[f * win:(f + 1) * win]
        env[f] = float(np.sqrt(np.mean(seg ** 2))) if len(seg) else 0.0
    ref = np.percentile(env[env > 1e-4], 90) if (env > 1e-4).any() else 1.0
    rel = env / max(ref, 1e-6)
    lv = np.zeros(n_frames, np.int8)
    lv[rel > 0.18] = 1
    lv[rel > 0.55] = 2
    # ঝিলমিল কমাতে: একটা ফ্রেমের ফাঁক ভরাট
    for i in range(1, n_frames - 1):
        if lv[i] == 0 and lv[i - 1] > 0 and lv[i + 1] > 0:
            lv[i] = min(lv[i - 1], lv[i + 1])
    return lv


# ================================================================ ভিডিও রেন্ডার ====
def _stage_positions(n: int) -> list[float]:
    return {1: [0.5], 2: [0.30, 0.70], 3: [0.20, 0.50, 0.80]}[min(n, 3)]


def render_video(cfg: dict, bible: dict, script: dict, out_path: pathlib.Path, work: pathlib.Path) -> dict:
    v = cfg["video"]
    W, H, fps = int(v["width"]), int(v["height"]), int(v["fps"])
    fonts = Fonts(cfg)
    sprites = Sprites(bible)
    work.mkdir(parents=True, exist_ok=True)

    tl = build_timeline(cfg, bible, script, work)
    total = tl["total"]
    n_frames = int(total * fps)
    voice_wav = work / "voice.wav"
    track = mix_voice(tl["entries"], total, voice_wav)
    mouth = mouth_levels(track, fps, n_frames)
    log(f"🎞  {len(script['scenes'])} দৃশ্য, {total:.1f}s, {n_frames} ফ্রেম, ভয়েস: {sorted(tl['providers'])}")

    # ---- আগে থেকে তৈরি ওভারলে
    chars = bible["characters"]
    cap_imgs, tag_imgs = [], []
    for e in tl["entries"]:
        cap_imgs.append(text_block(e["line"]["text"], fonts, 50, int(W * 0.86)))
        name = chars[e["line"]["speaker"]]["display_name"]
        tag = text_block(name, fonts, 36, int(W * 0.5), stroke_w=0)
        pill = Image.new("RGBA", (tag.size[0] + 40, tag.size[1] + 8), (0, 0, 0, 0))
        ImageDraw.Draw(pill).rounded_rectangle([0, 0, pill.size[0] - 1, pill.size[1] - 1], radius=26,
                                               fill=_hex(chars[e["line"]["speaker"]].get("color", "#444444"), 235))
        pill.alpha_composite(tag, (20, 4))
        tag_imgs.append(pill)
    hook_img = None
    if script.get("hook"):
        hk = text_block(script["hook"], fonts, 62, int(W * 0.84), fill=(255, 255, 255, 255), stroke_w=6)
        hook_img = Image.new("RGBA", (hk.size[0] + 60, hk.size[1] + 36), (0, 0, 0, 0))
        ImageDraw.Draw(hook_img).rounded_rectangle([0, 0, hook_img.size[0] - 1, hook_img.size[1] - 1],
                                                   radius=36, fill=(20, 20, 30, 170))
        hook_img.alpha_composite(hk, (30, 18))

    bgs = []
    zoom_max = 1.18
    for si, sc in enumerate(script["scenes"]):
        bgs.append(load_background(sc.get("background", "auto"), int(W * zoom_max) + 2, int(H * zoom_max) + 2, si))

    # ---- ফ্রেম লুপ → ffmpeg
    silent = work / "silent.mp4"
    enc = subprocess.Popen([
        "ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
        "-r", str(fps), "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(silent),
    ], stdin=subprocess.PIPE)

    bounds = tl["scene_bounds"]
    fade = float(v["scene_fade_seconds"])
    ent = tl["entries"]
    last_emotion: dict[tuple, str] = {}
    try:
        for f in range(n_frames):
            t = f / fps
            si = next((i for i, (a, b) in enumerate(bounds) if a <= t < b), len(bounds) - 1)
            s0, s1 = bounds[si]
            p = (t - s0) / max(0.01, s1 - s0)

            # पृष्ठভূমি: ধীর জুম + হালকা সরণ
            z = 1.0 + (zoom_max - 1.0) * (0.15 + 0.85 * p)
            bg = bgs[si]
            cw, ch = bg.size[0] / zoom_max * (zoom_max / z) , bg.size[1] / zoom_max * (zoom_max / z)
            cw, ch = min(cw, bg.size[0]), min(ch, bg.size[1])
            drift = (p - 0.5) * (bg.size[0] - cw) * (0.6 if si % 2 == 0 else -0.6)
            x0 = (bg.size[0] - cw) / 2 + drift
            y0 = (bg.size[1] - ch) / 2
            frame = bg.crop((int(x0), int(y0), int(x0 + cw), int(y0 + ch))).resize((W, H), Image.BILINEAR).convert("RGBA")

            # সক্রিয় সংলাপ
            act = next((k for k, e in enumerate(ent) if e["scene"] == si and e["start"] - 0.02 <= t < e["end"]), None)
            speaker = ent[act]["line"]["speaker"] if act is not None else None
            if act is not None:
                last_emotion[(si, speaker)] = ent[act]["line"]["emotion"]
            stage = script["scenes"][si]["on_stage"]
            n_on = len(stage)
            hc = int(H * (0.44 if n_on == 1 else 0.40 if n_on == 2 else 0.34))
            base_y = int(H * 0.72)
            for cid, cx in zip(stage, _stage_positions(n_on)):
                is_sp = cid == speaker
                emo = last_emotion.get((si, cid), "neutral")
                lvl = int(mouth[f]) if is_sp else 0
                bob = int(-10 * (lvl / 2.0) + 3 * math.sin(t * 2.2 + hash(cid) % 7)) if is_sp else int(3 * math.sin(t * 1.6 + hash(cid) % 5))
                h_eff = int(hc * (1.05 if is_sp else 1.0))
                spr = sprites.get(cid, emo, lvl, h_eff, dim=(speaker is not None and not is_sp))
                frame.alpha_composite(spr, (int(cx * W - spr.size[0] / 2), base_y - spr.size[1] + bob))

            # হুক (প্রথম ৩ সেকেন্ড)
            if hook_img is not None and t < 3.0:
                a = min(1.0, t / 0.25, (3.0 - t) / 0.3)
                ov = hook_img.copy()
                ov.putalpha(ov.getchannel("A").point(lambda x, a=a: int(x * max(0.0, a))))
                frame.alpha_composite(ov, ((W - ov.size[0]) // 2, int(H * 0.07)))

            # ক্যাপশন
            if act is not None:
                cap, tag = cap_imgs[act], tag_imgs[act]
                cy = int(H * 0.80)
                frame.alpha_composite(tag, ((W - tag.size[0]) // 2, cy - tag.size[1] - 6))
                frame.alpha_composite(cap, ((W - cap.size[0]) // 2, cy))

            rgb = frame.convert("RGB")
            mult = 1.0  # শুরু/শেষে ফেড; দৃশ্য বদলের সময় হালকা ঝলক
            if t < fade:
                mult = t / fade
            elif t > total - fade:
                mult = (total - t) / fade
            elif si > 0 and (t - s0) < fade:
                mult = 0.55 + 0.45 * (t - s0) / fade
            if mult < 0.999:
                rgb = ImageEnhance.Brightness(rgb).enhance(max(0.0, mult))
            enc.stdin.write(rgb.tobytes())
    finally:
        enc.stdin.close()
        rc = enc.wait()
    if rc != 0:
        raise RuntimeError(f"ffmpeg এনকোড ব্যর্থ (কোড {rc})")

    # ---- অডিও মিক্স + লাউডনেস ঠিক করা
    music = sorted([p for p in MUSIC_DIR.glob("*") if p.suffix.lower() in (".mp3", ".wav", ".m4a", ".ogg")]) if MUSIC_DIR.exists() else []
    lufs = v["target_loudness_lufs"]
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(silent), "-i", str(voice_wav)]
    if music:
        pick = music[int(script.get("episode_no", 0)) % len(music)]
        cmd += ["-stream_loop", "-1", "-i", str(pick)]
        fc = (f"[1:a]aresample={SR}[v];[2:a]volume={v['music_volume']},aresample={SR}[m];"
              f"[v][m]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
              f"loudnorm=I={lufs}:TP=-1.5:LRA=11[a]")
    else:
        fc = f"[1:a]aresample={SR},loudnorm=I={lufs}:TP=-1.5:LRA=11[a]"
    cmd += ["-filter_complex", fc, "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
            "-t", f"{total:.2f}", "-movflags", "+faststart", str(out_path)]
    run_cmd(cmd)
    dur = media_duration(out_path)
    log(f"✅ ভিডিও তৈরি: {out_path.name} ({dur:.1f}s, {out_path.stat().st_size / 1e6:.1f} MB)")
    return {"seconds": dur, "voice_providers": sorted(tl["providers"]), "music": bool(music)}


# ================================================================== ছবির পোস্ট ====
def render_image_post(cfg: dict, bible: dict, spec: dict, out_path: pathlib.Path) -> None:
    W, H = 1080, 1350
    fonts = Fonts(cfg)
    sprites = Sprites(bible)
    bg = load_background(spec.get("background", "auto"), W, H, len(spec.get("quote", "")) % 5)
    frame = bg.convert("RGBA")
    cid = spec["character"]
    spr = sprites.get(cid, spec.get("emotion", "neutral"), 0, int(H * 0.52))
    frame.alpha_composite(spr, ((W - spr.size[0]) // 2, int(H * 0.60) - spr.size[1] + int(H * 0.30)))
    q = text_block(spec["quote"], fonts, 72, int(W * 0.82), fill=(35, 25, 40, 255), stroke=(255, 255, 255, 255), stroke_w=3)
    box = Image.new("RGBA", (q.size[0] + 90, q.size[1] + 70), (0, 0, 0, 0))
    ImageDraw.Draw(box).rounded_rectangle([0, 0, box.size[0] - 1, box.size[1] - 1], radius=50, fill=(255, 255, 255, 225))
    box.alpha_composite(q, (45, 35))
    frame.alpha_composite(box, ((W - box.size[0]) // 2, int(H * 0.06)))
    name = bible["characters"][cid]["display_name"]
    tag = text_block("— " + name, fonts, 46, int(W * 0.6), fill=(255, 255, 255, 255), stroke=(60, 30, 60, 255), stroke_w=4)
    frame.alpha_composite(tag, ((W - tag.size[0]) // 2, H - tag.size[1] - 50))
    frame.convert("RGB").save(out_path, quality=92)
    log(f"🖼  ছবি তৈরি: {out_path.name}")
