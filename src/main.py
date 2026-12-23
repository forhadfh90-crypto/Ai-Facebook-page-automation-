"""মূল পরিচালক: একটা স্লটের কাজ শেষ করে (ভিডিও/ছবি/ম্যানুয়াল ভিডিও পোস্ট)।

ব্যবহার:
  python -m src.main run --slot morning|evening|auto [--dry-run] [--force] [--kind video|image]
"""
from __future__ import annotations

import argparse
import datetime as dt
import pathlib
import re
import shutil
import sys

from . import post_facebook as fbpost
from . import caption_gen, script_gen, story_state, telegram_bot
from .common import DATA, OUT, ROOT, ascii_digits, die, is_paused, load_bible, load_config, log, now_local, read_json, write_json
from .render import render_image_post, render_video
from .scene_render import render_story

MANUAL = ROOT / "inbox" / "manual"
POSTS_LOG = DATA / "posts.json"
PHONE_RE = re.compile(r"(?:\+?88)?01[3-9]\d{8}|\b\d{9,}\b")


# ----------------------------------------------------------------- গেট ----
def gate_text(cfg: dict, *texts: str) -> str | None:
    g = cfg["gates"]
    blob = " ".join(t for t in texts if t)
    for w in g.get("blocked_words") or []:
        if w and w in blob:
            return f"নিষিদ্ধ শব্দ: {w}"
    if g.get("block_phone_like_numbers") and PHONE_RE.search(ascii_digits(blob).replace(" ", "")):
        return "ফোন নম্বরের মতো সংখ্যা"
    return None


def gate_video(cfg: dict, path: pathlib.Path, seconds: float) -> str | None:
    v = cfg["video"]
    if seconds < v["min_seconds"] - 3:
        return f"ভিডিও খুব ছোট ({seconds:.0f}s)"
    if seconds > v["max_seconds"] + 5:
        return f"ভিডিও খুব বড় ({seconds:.0f}s)"
    if path.stat().st_size > 900 * 1024 * 1024:
        return "ফাইল অতিরিক্ত বড়"
    return None


# --------------------------------------------------------------- রেকর্ড ----
def already_posted(slot_key: str) -> bool:
    return any(p.get("slot_key") == slot_key and p.get("ok") for p in read_json(POSTS_LOG, []))


def log_post(entry: dict) -> None:
    posts = read_json(POSTS_LOG, [])
    posts.append(entry)
    write_json(POSTS_LOG, posts[-400:])


def auto_slot(cfg: dict) -> str:
    now = now_local(cfg)
    best, gap = "morning", 10 ** 9
    for name, s in cfg["slots"].items():
        hh, mm = map(int, s["local_time"].split(":"))
        g = abs((now.hour * 60 + now.minute) - (hh * 60 + mm))
        if g < gap:
            best, gap = name, g
    return best


# ------------------------------------------------------------ ম্যানুয়াল ----
VIDEO_EXT = (".mp4", ".mov")
IMAGE_EXT = (".jpg", ".jpeg", ".png")


def next_manual() -> pathlib.Path | None:
    """inbox/manual/ এর সবচেয়ে পুরোনো ভিডিও বা ছবি। পাশে একই নামের .txt থাকলে সেটাই ক্যাপশন।"""
    if not MANUAL.exists():
        return None
    files = sorted(p for p in MANUAL.glob("*") if p.is_file() and p.suffix.lower() in VIDEO_EXT + IMAGE_EXT)
    return files[0] if files else None


def run_manual(cfg: dict, bible: dict, media: pathlib.Path, slot_key: str, dry: bool) -> dict:
    kind = "image" if media.suffix.lower() in IMAGE_EXT else "video"
    cap_file = media.with_suffix(".txt")
    title, how = media.stem.replace("_", " "), "filename"
    tags = list(cfg["facebook"].get("default_hashtags", []))
    if cap_file.exists() and cap_file.read_text(encoding="utf-8").strip():
        caption, how = cap_file.read_text(encoding="utf-8").strip(), "user"
    else:
        gen = caption_gen.caption_for(cfg, bible, media, kind)
        if gen:
            caption, title, how = gen["caption"], gen["title"] or title, "ai"
            tags = gen["hashtags"] or tags
        else:
            caption = title
    disc = cfg["facebook"].get("disclosure_line", "")
    text = "\n\n".join(x for x in (caption, " ".join(tags), disc) if x)
    why = gate_text(cfg, text)
    if why:
        raise RuntimeError(f"ম্যানুয়াল পোস্টের ক্যাপশন আটকে গেছে: {why}")
    entry = {"slot_key": slot_key, "kind": f"manual_{kind}", "title": title, "caption_by": how,
             "file": media.name, "dry": dry, "ok": False}
    if dry:
        log(f"🧪 dry-run: ম্যানুয়াল {kind} '{media.name}' পোস্ট হতো। ক্যাপশন ({how}):\n{text}")
        return entry
    res = fbpost.publish(cfg, kind, media, text, title[:80], f"manual_{media.stem}")
    entry.update(res)
    if res["ok"] or res["method"] == "park":
        # সফল বা 'park' (ফাইল out/ready_to_post এ গেছে) হলে ইনবক্স থেকে সরাই; রিপোর বড় না করতে মুছে দিই
        media.unlink(missing_ok=True)
        cap_file.unlink(missing_ok=True)
    return entry


# ----------------------------------------------------------------- ভিডিও ----
def run_video(cfg: dict, bible: dict, st: dict, slot_key: str, dry: bool) -> dict:
    script, why = None, None
    for attempt in range(1, int(cfg["gates"]["max_regenerate_attempts"]) + 1):
        script = script_gen.generate_episode(cfg, bible, st, dry)
        if not script:
            die("কোনো স্ক্রিপ্ট পাওয়া যায়নি: AI key নেই বা ব্যর্থ, আর মজুদ এপিসোডও শেষ। story/reserve/ এ নতুন ep_XXX.json যোগ করুন।")
        dialogue = " ".join(l["text"] for sc in script["scenes"] for l in sc["lines"])
        why = gate_text(cfg, dialogue, script["title"], script["caption"], script["hook"])
        if not why:
            break
        log(f"🚧 স্ক্রিপ্ট আটকালো ({why}), আবার লিখছি ({attempt})")
        script = None
    if not script:
        die(f"স্ক্রিপ্ট গেট পার হয়নি: {why}")

    OUT.mkdir(exist_ok=True)
    stem = f"{dt.date.today().isoformat()}_{slot_key.split('_')[-1]}_ep{script['episode_no']}"
    video = OUT / f"{stem}.mp4"
    info = render_video(cfg, bible, script, video, OUT / "work" / stem)
    why = gate_video(cfg, video, info["seconds"])
    if why:
        die(f"ভিডিও গেট পার হয়নি: {why}")
    text = fbpost.build_description(script, cfg)
    entry = {"slot_key": slot_key, "kind": "video", "title": script["title"], "episode_no": script["episode_no"],
             "source": script.get("source"), "voice": info["voice_providers"], "file": video.name, "dry": dry,
             "seconds": round(info["seconds"], 1), "ok": False}
    if dry:
        log(f"🧪 dry-run: '{script['title']}' পোস্ট হতো।\n--- ক্যাপশন ---\n{text}\n---------------")
        # ড্রাই-রানেও গল্পের ধারাবাহিকতা এগোয় না, যাতে পরীক্ষায় স্মৃতি নষ্ট না হয়
        return entry
    res = fbpost.publish(cfg, "video", video, text, script["title"], stem)
    entry.update(res)
    if res["ok"] or res["method"] == "park":
        script_gen.commit_episode(st, script, res["id"] if res["ok"] else None)
        story_state.save_state(st)
    return entry


# ------------------------------------------------------- গল্প-ভিডিও (৩ মিনিট) ----
def run_story(cfg: dict, bible: dict, name: str, post: bool) -> dict:
    import json  # noqa: PLC0415
    f = ROOT / "story" / "scripts" / f"{name}.json"
    if not f.exists():
        die(f"গল্পের ফাইল নেই: {f}")
    script = json.loads(f.read_text(encoding="utf-8"))
    dialogue = " ".join(l["text"] for sc in script["scenes"] for l in sc["lines"])
    why = gate_text(cfg, dialogue, script.get("title", ""), script.get("caption", ""))
    if why:
        die(f"গল্প গেট পার হয়নি: {why}")
    OUT.mkdir(exist_ok=True)
    video = OUT / f"story_{name}.mp4"
    info = render_story(cfg, bible, script, video, OUT / "work" / f"story_{name}")
    sv = {**cfg["video"], **(cfg.get("story_video") or {})}
    note = ""
    if info["seconds"] < sv["min_seconds"] or info["seconds"] > sv["max_seconds"] + 5:
        note = f"⚠ দৈর্ঘ্য {info['seconds']:.0f}s (প্রত্যাশিত {sv['min_seconds']}–{sv['max_seconds']}s)"
        log(note)
    text = fbpost.build_description(script, cfg)
    tail = "পোস্ট হচ্ছে..." if post else f"এটা প্রিভিউ; ফেসবুকে যায়নি। ঠিক থাকলে /publish {name}"
    cap = (f"🎬 {script.get('title', name)} | {info['seconds']:.0f}s | {info['size_mb']:.1f}MB | ভয়েস: "
           f"{', '.join(info['voice_providers'])}\n{note}\n{tail}")
    sent = telegram_bot.send_video(video, cap.strip())
    entry = {"slot_key": f"story_{name}", "kind": "video", "title": script.get("title", name), "file": video.name,
             "seconds": round(info["seconds"], 1), "voice": info["voice_providers"], "dry": not post, "ok": False,
             "telegram_sent": sent}
    if post:
        res = fbpost.publish(cfg, "video", video, text, script.get("title", name), f"story_{name}")
        entry.update(res)
        entry["at"] = now_local(cfg).isoformat(timespec="seconds")
        log_post(entry)
        telegram_bot.notify(report_line(entry, False))
        if not entry.get("ok") and entry.get("method") != "park":
            sys.exit(2)
    elif not sent:
        telegram_bot.notify("🎬 প্রিভিউ তৈরি হয়েছে, কিন্তু Telegram এ পাঠানো যায়নি। GitHub → Actions → রান → Artifacts থেকে নামান।")
    return entry


# ------------------------------------------------------------------ ছবি ----
def run_image(cfg: dict, bible: dict, st: dict, slot_key: str, dry: bool) -> dict:
    spec = script_gen.generate_image_post(cfg, bible, st)
    if not spec:
        log("ছবির পোস্টের মজুদ/AI কিছুই নেই; ভিডিওতে ফিরে যাচ্ছি")
        return run_video(cfg, bible, st, slot_key, dry)
    why = gate_text(cfg, spec["quote"], spec["caption"])
    if why:
        log(f"🚧 ছবির লেখা আটকালো ({why}); ভিডিওতে ফিরছি")
        return run_video(cfg, bible, st, slot_key, dry)
    OUT.mkdir(exist_ok=True)
    stem = f"{dt.date.today().isoformat()}_{slot_key.split('_')[-1]}_image"
    img = OUT / f"{stem}.jpg"
    render_image_post(cfg, bible, spec, img)
    text = "\n\n".join(x for x in (spec["caption"], " ".join(spec["hashtags"]),
                                   cfg["facebook"].get("disclosure_line", "")) if x)
    entry = {"slot_key": slot_key, "kind": "image", "quote": spec["quote"], "source": spec.get("source"),
             "file": img.name, "dry": dry, "ok": False}
    if dry:
        log(f"🧪 dry-run: ছবির পোস্ট হতো।\n{text}")
        return entry
    res = fbpost.publish(cfg, "image", img, text, "", stem)
    entry.update(res)
    if res["ok"] or res["method"] == "park":
        script_gen.commit_image_post(st, spec)
        story_state.save_state(st)
    return entry


# ----------------------------------------------------------------- মূল ----
def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--slot", default="auto")
    r.add_argument("--dry-run", action="store_true", help="config এর মান উপেক্ষা করে ড্রাই-রান")
    r.add_argument("--live", action="store_true", help="config এ dry_run: true থাকলেও এবার সত্যিই পোস্ট")
    r.add_argument("--force", action="store_true", help="আজকের এই স্লট আগেই পোস্ট হয়ে থাকলেও চালাও")
    r.add_argument("--kind", choices=["video", "image"], default=None)
    st_ = sub.add_parser("story")
    st_.add_argument("--name", required=True, help="story/scripts/<নাম>.json")
    st_.add_argument("--post", action="store_true", help="ফেসবুকে পোস্ট করো (না দিলে শুধু প্রিভিউ)")
    args = ap.parse_args()

    cfg, bible = load_config(), load_bible()
    if args.cmd == "story":
        run_story(cfg, bible, args.name, args.post)
        return
    dry = True if args.dry_run else (False if args.live else bool(cfg.get("dry_run", True)))
    slot = auto_slot(cfg) if args.slot == "auto" else args.slot
    if slot not in cfg["slots"]:
        die(f"অজানা স্লট '{slot}'; আছে: {list(cfg['slots'])}")
    now = now_local(cfg)
    slot_key = f"{now.date().isoformat()}_{slot}"
    log(f"▶ স্লট: {slot_key} | dry_run={dry} | সময়: {now:%Y-%m-%d %H:%M}")

    if is_paused() and not args.force and not args.dry_run:
        log("⏸  অটো-পোস্ট বন্ধ (data/control.json: paused). Telegram এ /resume দিন, অথবা --force")
        return
    if not dry and not args.force and already_posted(slot_key):
        log("⏭  এই স্লটে আজ আগেই পোস্ট হয়েছে; বাদ (জোর করতে --force)")
        return
    if not dry:
        try:
            log(f"✔ ফেসবুক পেজ পাওয়া গেছে: {fbpost.verify_token(cfg)}")
        except Exception as e:  # noqa: BLE001
            log(f"⚠  ফেসবুক যাচাই ব্যর্থ ({str(e)[:300]}); ভিডিও বানিয়ে 'ready_to_post' এ রাখা হবে")

    st = story_state.load_state()
    manual = None if args.kind else next_manual()
    if manual:
        entry = run_manual(cfg, bible, manual, slot_key, dry)
    else:
        kind = args.kind
        if not kind:
            kind = "video"
            if slot_prefers_image(cfg, slot, now):
                kind = "image"
        entry = (run_image if kind == "image" else run_video)(cfg, bible, st, slot_key, dry)

    entry["at"] = now.isoformat(timespec="seconds")
    if not dry:
        log_post(entry)
    write_json(OUT / "last_run.json", entry)
    log(f"🏁 শেষ: {entry}")
    telegram_bot.notify(report_line(entry, dry))
    if not dry and not entry.get("ok") and entry.get("method") != "park":
        sys.exit(2)  # ব্যর্থ হলে workflow লাল হবে ⇒ GitHub আপনাকে ইমেইলে জানাবে


def report_line(entry: dict, dry: bool) -> str:
    kind = {"video": "ভিডিও", "image": "ছবি", "manual_video": "ম্যানুয়াল ভিডিও", "manual_image": "ম্যানুয়াল ছবি"}.get(
        entry.get("kind"), entry.get("kind", ""))
    name = entry.get("title") or entry.get("quote") or entry.get("file", "")
    if dry:
        return f"🧪 ড্রাই-রান ঠিক আছে ({kind}): {name}\nপোস্ট হয়নি।"
    if entry.get("ok"):
        return f"✅ পোস্ট হয়েছে ({kind}, {entry.get('method', '')}): {name}\nid: {entry.get('id', '')}"
    if entry.get("method") == "park":
        return (f"📦 ফেসবুকে পোস্ট যায়নি, ফাইল 'ready_to_post' এ রাখা হয়েছে ({kind}): {name}\n"
                f"কারণ: {'; '.join(entry.get('errors') or [])[:300]}")
    return f"❌ ব্যর্থ ({kind}): {name}\n{'; '.join(entry.get('errors') or [])[:300]}"


def slot_prefers_image(cfg: dict, slot: str, now: dt.datetime) -> bool:
    return slot == "evening" and now.weekday() in cfg.get("image_post_weekdays", [])


if __name__ == "__main__":
    main()
