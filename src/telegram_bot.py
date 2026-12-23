"""Telegram বট: আপনার ফোন থেকে অটোমেশন নিয়ন্ত্রণ ও রিপোর্ট।

দুইভাবে মেসেজ আসে (দুটোই .github/workflows/telegram.yml এ):
  1) webhook (প্রস্তাবিত): Cloudflare Worker মেসেজ পেয়ে GitHub কে জানায় → `python -m src.telegram_bot handle`
  2) poll (বিকল্প): `python -m src.telegram_bot poll` নিজে Telegram থেকে নতুন মেসেজ তুলে আনে

অন্যান্য: `python -m src.telegram_bot notify "লেখা"` — আপনাকে মেসেজ পাঠায়।

নিরাপত্তা: শুধু TG_OWNER_ID এর মেসেজ মানা হয়। TG_OWNER_ID না থাকলে বট শুধু আপনার আইডি বলে দেয় (জোড়া লাগানোর জন্য)।
সীমা: Telegram বট ২০ MB এর বেশি ফাইল নামাতে পারে না।
⚠ আসল Telegram/GitHub দিয়ে এখনো পরীক্ষা করা হয়নি; mock দিয়ে যুক্তি পরীক্ষা হয়েছে।
"""
from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import re
import sys

import requests

from . import asset_label
from .common import CONTROL, DATA, ROOT, STORY, is_paused, load_bible, load_config, log, now_local, read_json, secret, set_paused, write_json

API = "https://api.telegram.org"
MANUAL = ROOT / "inbox" / "manual"
RAW = ROOT / "characters" / "_raw"
STATE = DATA / "tg_state.json"
POSTS = DATA / "posts.json"
VIDEO_EXT = {".mp4", ".mov"}
IMAGE_EXT = {".jpg", ".jpeg", ".png"}


class TgError(RuntimeError):
    pass


# ------------------------------------------------------------ Telegram API ----
def call(method: str, **params):
    tok = secret("TELEGRAM_BOT_TOKEN")
    if not tok:
        raise TgError("TELEGRAM_BOT_TOKEN নেই")
    r = requests.post(f"{API}/bot{tok}/{method}", json=params, timeout=60)
    try:
        j = r.json()
    except ValueError:
        raise TgError(f"Telegram HTTP {r.status_code}") from None
    if not j.get("ok"):
        raise TgError(str(j.get("description", j))[:200])
    return j["result"]


def send(chat_id, text: str) -> None:
    text = text or "(খালি)"
    for i in range(0, len(text), 3800):
        call("sendMessage", chat_id=chat_id, text=text[i:i + 3800], disable_web_page_preview=True)


def notify(text: str) -> bool:
    """মালিককে মেসেজ। key/আইডি না থাকলে বা ব্যর্থ হলে চুপচাপ false (মূল কাজ থামে না)।"""
    chat = secret("TG_OWNER_ID")
    if not (secret("TELEGRAM_BOT_TOKEN") and chat):
        return False
    try:
        send(chat, text)
        return True
    except Exception as e:  # noqa: BLE001
        log(f"Telegram নোটিফিকেশন ব্যর্থ: {str(e)[:150]}")
        return False


def send_video(path: pathlib.Path, caption: str = "") -> bool:
    """মালিককে ভিডিও পাঠায় (বট-সীমা ~৫০MB; বড় হলে ছোট করে)। ব্যর্থ হলে false।"""
    chat, tok = secret("TG_OWNER_ID"), secret("TELEGRAM_BOT_TOKEN")
    if not (chat and tok and path.exists()):
        return False
    import subprocess  # noqa: PLC0415
    send_path = path
    limit = 48 * 1024 * 1024
    if path.stat().st_size > limit:
        dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                                   capture_output=True, text=True).stdout.strip() or 180)
        kbps = int(limit * 8 / 1000 / max(dur, 1) * 0.85) - 96
        send_path = path.with_name(path.stem + "_tg.mp4")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(path), "-c:v", "libx264", "-b:v", f"{kbps}k",
                        "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", str(send_path)], check=True)
    try:
        with open(send_path, "rb") as f:
            r = requests.post(f"{API}/bot{tok}/sendVideo", data={"chat_id": chat, "caption": caption[:1000],
                              "supports_streaming": "true"}, files={"video": f}, timeout=600)
        ok = r.status_code == 200 and r.json().get("ok")
        if not ok:
            log(f"sendVideo ব্যর্থ: {r.text[:200]}")
        return bool(ok)
    except Exception as e:  # noqa: BLE001
        log(f"sendVideo ব্যর্থ: {str(e)[:150]}")
        return False


def download(file_id: str, dest: pathlib.Path) -> None:
    info = call("getFile", file_id=file_id)  # ২০ MB এর বেশি হলে এখানে "file is too big" আসে
    tok = secret("TELEGRAM_BOT_TOKEN")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with requests.get(f"{API}/file/bot{tok}/{info['file_path']}", stream=True, timeout=300) as r:
        if r.status_code != 200:
            raise TgError(f"ডাউনলোড ব্যর্থ (HTTP {r.status_code})")
        with open(dest, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)


# --------------------------------------------------------------- GitHub ----
def dispatch_story(script: str, post: bool) -> None:
    repo, tok = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_TOKEN")
    if not (repo and tok):
        raise TgError("এই কমান্ড শুধু GitHub Actions এর ভেতরে চলে")
    r = requests.post(
        f"https://api.github.com/repos/{repo}/actions/workflows/story.yml/dispatches",
        headers={"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json"},
        json={"ref": os.environ.get("GITHUB_REF_NAME") or "main",
              "inputs": {"script": script, "post": "true" if post else "false"}}, timeout=60)
    if r.status_code != 204:
        raise TgError(f"workflow চালু করা যায়নি: HTTP {r.status_code} {r.text[:150]}")


def kit_mode() -> bool:
    return bool(read_json(CONTROL, {}).get("kit_mode"))


def set_kit_mode(v: bool) -> None:
    c = read_json(CONTROL, {})
    c["kit_mode"] = bool(v)
    write_json(CONTROL, c)


def have_assets() -> str:
    from .asset_label import BG, CHAR, EMOTIONS, PROP  # noqa: PLC0415
    ex = lambda p: any(p.with_suffix(e).exists() for e in (".png", ".jpg", ".jpeg", ".webp"))  # noqa: E731
    bgs = [k for k in BG if ex(ROOT / "backgrounds" / k)]
    props = [k for k in PROP if (ROOT / "props" / f"{k}.png").exists() or ex(ROOT / "props" / "_raw" / k)]
    chars = [f"{c}/{e}" for c in CHAR for e in EMOTIONS
             if (ROOT / "characters" / c / f"{e}.png").exists() or ex(ROOT / "characters" / "_raw" / c / e)]
    return (f"🏞 ব্যাকগ্রাউন্ড {len(bgs)}/{len(BG)}: {', '.join(bgs) or '-'}\n"
            f"🧰 জিনিস {len(props)}/{len(PROP)}: {', '.join(props) or '-'}\n"
            f"🧍 চরিত্র {len(chars)}: {', '.join(chars) or '-'}")


def list_scripts() -> list[str]:
    return sorted(p.stem for p in (STORY / "scripts").glob("*.json"))


def dispatch_daily(mode: str, kind: str = "auto") -> None:
    repo, tok = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_TOKEN")
    if not (repo and tok):
        raise TgError("এই কমান্ড শুধু GitHub Actions এর ভেতরে চলে")
    r = requests.post(
        f"https://api.github.com/repos/{repo}/actions/workflows/daily.yml/dispatches",
        headers={"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json"},
        json={"ref": os.environ.get("GITHUB_REF_NAME") or "main",
              "inputs": {"slot": "auto", "mode": mode, "kind": kind, "force": "true"}}, timeout=60)
    if r.status_code != 204:
        raise TgError(f"workflow চালু করা যায়নি: HTTP {r.status_code} {r.text[:150]} "
                      "(workflow এ 'actions: write' অনুমতি আছে কিনা দেখুন)")


# ------------------------------------------------------------ রিপোর্ট ----
def _recent_posts(days: int = 7) -> list[dict]:
    cfg = load_config()
    cutoff = now_local(cfg) - dt.timedelta(days=days)
    out = []
    for p in read_json(POSTS, []):
        try:
            if dt.datetime.fromisoformat(p["at"]) >= cutoff:
                out.append(p)
        except (KeyError, ValueError):
            pass
    return out


def _queues() -> dict:
    mem = read_json(STORY / "memory.json", {})
    reserve_total = len(list((STORY / "reserve").glob("ep_*.json")))
    ideas = 0
    ip = STORY / "ideas.md"
    if ip.exists():
        ideas = sum(1 for ln in ip.read_text(encoding="utf-8").splitlines() if re.match(r"^\s*-\s*\[ \]", ln))
    extracted = sum(1 for it in read_json(STORY / "ideas_extracted.json", []) if not it.get("used"))
    manual = [p for p in MANUAL.glob("*") if p.suffix.lower() in VIDEO_EXT | IMAGE_EXT] if MANUAL.exists() else []
    return {"manual": len(manual), "ideas": ideas, "extracted": extracted,
            "reserve_left": max(0, reserve_total - len(mem.get("reserve_used", []))),
            "episodes": len(mem.get("episodes", []))}


def report_text() -> str:
    posts = _recent_posts(7)
    ok = [p for p in posts if p.get("ok")]
    parked = [p for p in posts if p.get("method") == "park"]
    bad = [p for p in posts if not p.get("ok") and p.get("method") != "park"]
    q = _queues()
    lines = [f"📊 গত ৭ দিন: পোস্ট সফল {len(ok)}, ফেসবুকে না গিয়ে জমা {len(parked)}, ব্যর্থ {len(bad)}",
             f"ভিডিও {sum(1 for p in ok if 'video' in p.get('kind', ''))}, ছবি {sum(1 for p in ok if 'image' in p.get('kind', ''))}"]
    for p in posts[-3:]:
        lines.append(f"• {p.get('at', '')[:16]} {p.get('kind', '')}: {p.get('title') or p.get('quote') or p.get('file', '')}")
    lines.append(f"\n📥 সারিতে: ম্যানুয়াল ফাইল {q['manual']}, আপনার আইডিয়া {q['ideas']}, "
                 f"রেফারেন্স থেকে আইডিয়া {q['extracted']}, মজুদ পর্ব {q['reserve_left']}")
    lines.append("⏸ বন্ধ আছে" if is_paused() else "▶ চালু আছে")
    learn = (STORY / "learnings.md")
    if learn.exists():
        t = learn.read_text(encoding="utf-8").strip()
        if t and not t.startswith("(এখনো"):
            lines.append("\n🧠 পেজ থেকে শেখা:\n" + t[:700])
    lines.append("\nরিচ/ভিউয়ের সংখ্যা Facebook insights থেকে আসে (insights workflow চালালে data/insights.csv এ জমে)।")
    return "\n".join(lines)


def check_text() -> str:
    cfg = load_config()
    def has(n): return "✅" if secret(n) else "❌"
    q = _queues()
    lines = ["🔎 সিস্টেম পরীক্ষা",
             f"GEMINI_API_KEY {has('GEMINI_API_KEY')} | GROQ {has('GROQ_API_KEY')} | FB_PAGE_ID {has('FB_PAGE_ID')} | "
             f"FB_PAGE_TOKEN {has('FB_PAGE_TOKEN')}",
             f"dry_run (config): {cfg.get('dry_run')}  → true মানে শিডিউলে সত্যিকারের পোস্ট হচ্ছে না",
             "বন্ধ (pause) আছে" if is_paused() else "pause নেই"]
    risks = []
    if cfg.get("dry_run"):
        risks.append("dry_run: true আছে, তাই পেজে কিছু যাচ্ছে না")
    if not secret("FB_PAGE_TOKEN"):
        risks.append("FB_PAGE_TOKEN নেই, ফাইল শুধু জমা হবে")
    if not any((ROOT / "characters").glob("*/neutral.png")):
        risks.append("চরিত্রের ছবি নেই, ভিডিওতে সাধারণ কার্টুন বসবে")
    if q["reserve_left"] == 0 and not secret("GEMINI_API_KEY"):
        risks.append("AI key নেই ও মজুদ পর্ব শেষ, স্ক্রিপ্ট বানানো যাবে না")
    risks.append("Facebook টোকেনের মেয়াদ শেষ হলে পোস্ট বন্ধ হবে (ব্যর্থ হলে আমি জানাব)")
    lines += ["", "⚠ ঝুঁকি:"] + [f"• {r}" for r in risks]
    return "\n".join(lines)


HELP = """🤖 কমান্ড
/status — শেষ পোস্ট ও অবস্থা
/report — ৭ দিনের রিপোর্ট ও সারি
/check — সিস্টেম ও ঝুঁকি পরীক্ষা
/idea আপনার আইডিয়া — গল্পের আইডিয়া জমা
/postnow — এখনই একটা পোস্ট (সত্যিকারের)
/postnow video বা /postnow image
/dryrun — পোস্ট না করে পরীক্ষা
/kit — আর্ট কিটের কোন ছবি জমা আছে; /kit on দিলে ক্যাপশন ছাড়াই ছবি পাঠানো যায়
/stories — গল্পের তালিকা
/preview [নাম] — ৩ মিনিটের গল্প-ভিডিও বানিয়ে শুধু আপনাকে পাঠাবে (পোস্ট হবে না)
/publish [নাম] — গল্প-ভিডিও বানিয়ে ফেসবুকে পোস্ট
/pause — অটো-পোস্ট বন্ধ
/resume — আবার চালু

📎 পাঠানো যায়:
• ভিডিও (≤২০MB): পরের স্লটে পোস্ট হবে। ক্যাপশন না দিলে AI লিখবে
• ছবি + ক্যাপশন: ছবির পোস্ট
• ছবি ফাইল হিসেবে (Attach → File) + ক্যাপশন "char farha happy": চরিত্রের ছবি
• ক্যাপশন "bg village_day": ব্যাকগ্রাউন্ড; "prop bus": জিনিস (সাদা/সমান ব্যাকগ্রাউন্ডে)
• ক্যাপশন "logo": পেজের লোগো
• লম্বা লেখা (৪০+ অক্ষর): গল্পের আইডিয়া হিসেবে জমা"""

ALIASES = {"স্ট্যাটাস": "status", "রিপোর্ট": "report", "থামাও": "pause", "চালু": "resume", "পরীক্ষা": "check"}


def status_text() -> str:
    posts = read_json(POSTS, [])
    last = posts[-1] if posts else None
    lines = ["⏸ বন্ধ আছে" if is_paused() else "▶ চালু আছে"]
    if last:
        res = "সফল" if last.get("ok") else ("জমা (park)" if last.get("method") == "park" else "ব্যর্থ")
        lines.append(f"শেষ পোস্ট: {last.get('at', '')[:16]} | {last.get('kind')} | {res}\n{last.get('title') or last.get('file', '')}")
    else:
        lines.append("এখনো কোনো সত্যিকারের পোস্ট হয়নি")
    return "\n".join(lines)


# ---------------------------------------------------------------- হ্যান্ডলার ----
def add_idea(text: str) -> None:
    p = STORY / "ideas.md"
    old = p.read_text(encoding="utf-8") if p.exists() else ""
    if old and not old.endswith("\n"):
        old += "\n"
    one_line = " ".join(text.split())
    p.write_text(old + f"- [ ] {one_line}\n", encoding="utf-8")


def handle_command(cmd: str, arg: str) -> str:
    if cmd in ("start", "help"):
        return HELP
    if cmd == "status":
        return status_text()
    if cmd == "report":
        return report_text()
    if cmd == "check":
        return check_text()
    if cmd == "pause":
        set_paused(True)
        return "⏸ অটো-পোস্ট বন্ধ করলাম। /resume দিলে আবার চালু হবে।"
    if cmd == "resume":
        set_paused(False)
        return "▶ অটো-পোস্ট চালু।"
    if cmd == "idea":
        if not arg.strip():
            return "লিখুন: /idea ফারহা ও আম্মুর বৃষ্টির দিনের গল্প"
        add_idea(arg)
        return "💡 আইডিয়া জমা হয়েছে; পরের উপযুক্ত পর্বে ব্যবহার হবে।"
    if cmd in ("preview", "publish"):
        names = list_scripts()
        name = arg.strip() or (names[-1] if names else "")
        if name not in names:
            return f"গল্প '{name}' নেই। আছে: {', '.join(names) or 'কিছু নেই'}"
        dispatch_story(name, cmd == "publish")
        return (f"🎬 '{name}' বানানো শুরু করেছি। ৫-১০ মিনিটে ভিডিও এই চ্যাটে আসবে; ফেসবুকে যাবে না।" if cmd == "preview"
                else f"🚀 '{name}' বানিয়ে ফেসবুকে পোস্ট করছি। শেষ হলে জানাব।")
    if cmd == "kit":
        a = arg.strip().lower()
        if a in ("on", "off"):
            set_kit_mode(a == "on")
            return ("🎨 কিট-মোড চালু। এখন ক্যাপশন ছাড়া ছবি (একসাথে অনেকগুলোও চলবে) পাঠান; "
                    "আমি দেখে নিজেই চিনে নেবো। শেষ হলে /kit off।" if a == "on"
                    else "🎨 কিট-মোড বন্ধ। এখন ছবি আগের নিয়মে (পোস্টের জন্য) যাবে।")
        return ("কিট-মোড: " + ("চালু" if kit_mode() else "বন্ধ") + "\n" + have_assets()
                + "\n\n/kit on বা /kit off লিখুন।")
    if cmd == "stories":
        return "গল্পের তালিকা:\n" + "\n".join(f"• {n}" for n in list_scripts())
    if cmd in ("postnow", "dryrun"):
        kind = arg.strip().lower() if arg.strip().lower() in ("video", "image") else "auto"
        dispatch_daily("live" if cmd == "postnow" else "dry-run", kind)
        return ("🚀 পোস্টের কাজ চালু করেছি (সত্যিকারের)। শেষ হলে ফলাফল জানাব।" if cmd == "postnow"
                else "🧪 ড্রাই-রান চালু করেছি। শেষ হলে জানাব।")
    return "এই কমান্ড চিনি না। /help দেখুন।"


def handle_media(msg: dict, caption: str) -> str:
    mid = msg["message_id"]
    vid = msg.get("video") or msg.get("animation")
    doc = msg.get("document")
    photo = msg.get("photo")
    file_id, ext, kind, is_photo = None, "", None, False
    if vid:
        file_id, ext, kind = vid["file_id"], ".mp4", "video"
    elif doc:
        mime = (doc.get("mime_type") or "").lower()
        name_ext = pathlib.Path(doc.get("file_name") or "").suffix.lower()
        if mime.startswith("video/") or name_ext in VIDEO_EXT:
            file_id, ext, kind = doc["file_id"], (name_ext if name_ext in VIDEO_EXT else ".mp4"), "video"
        elif mime.startswith("image/") or name_ext in IMAGE_EXT:
            file_id, ext, kind = doc["file_id"], (name_ext if name_ext in IMAGE_EXT else ".jpg"), "image"
    elif photo:
        file_id, ext, kind, is_photo = photo[-1]["file_id"], ".jpg", "image", True
    if not file_id:
        return "এই ধরনের ফাইল এখনো নিতে পারি না (ভিডিও ও ছবি নিতে পারি)।"

    bible = load_bible()
    m = re.match(r"^\s*(?:char|character|চরিত্র)\s+([A-Za-z_]+)\s+([A-Za-z_]+)\s*$", caption or "", re.I)
    if kind == "image" and m:
        who, emo = m.group(1).lower(), m.group(2).lower()
        base_emo = emo[:-5] if emo.endswith("_open") else emo
        if who not in bible["characters"]:
            return f"চরিত্র '{who}' নেই। আছে: {', '.join(bible['characters'])}"
        if base_emo not in bible.get("expressions", []):
            return f"ইমোশন '{emo}' নেই। আছে: {', '.join(bible.get('expressions', []))} (মুখ-খোলা হলে _open যোগ)"
        dest = RAW / who / f"{emo}{ext}"
        download(file_id, dest)
        warn = "\n⚠ এটা ছবি হিসেবে এসেছে, Telegram মান কমিয়েছে। ভালো মানের জন্য File হিসেবে পাঠান।" if is_photo else ""
        return f"🧍 {who}/{emo} জমা হয়েছে; স্বচ্ছ ব্যাকগ্রাউন্ডের ছবি এখনই বানানো হচ্ছে।{warn}"

    is_label = bool(re.match(r"^\s*(char|character|চরিত্র|bg|background|ব্যাকগ্রাউন্ড|prop|জিনিস|logo|লোগো)\b", caption or "", re.I))
    # অ্যালবাম (একসাথে অনেক ছবি) কখনো পোস্টের জন্য নয়, তাই কিট-মোডের সংরক্ষণ দেরিতে পৌঁছালেও এগুলো আর্ট কিট হিসেবেই ধরি
    if kind == "image" and (kit_mode() or msg.get("media_group_id")) and not is_label:
        tmp = ROOT / "inbox" / "_kit_tmp" / f"kit_{mid}{ext}"
        download(file_id, tmp)
        try:
            res = asset_label.label_image(load_config(), tmp)
            if not res:
                return ("❓ ছবিটা চিনতে পারিনি (বা AI ব্যস্ত)। ক্যাপশনসহ আবার পাঠান, যেমন: char dadi happy")
            k, nm, emo = res
            if k == "bg":
                dest = ROOT / "backgrounds" / f"{nm}{ext}"
            elif k == "prop":
                dest = ROOT / "props" / "_raw" / f"{nm}{ext}"
            else:
                dest = RAW / nm / f"{emo}{ext}"
            dest.parent.mkdir(parents=True, exist_ok=True)
            replaced = dest.exists()
            tmp.replace(dest)
            label = f"bg {nm}" if k == "bg" else f"prop {nm}" if k == "prop" else f"char {nm} {emo}"
            return f"✅ {label}" + (" (আগেরটা বদলালো)" if replaced else "") + "\nভুল হলে ক্যাপশনসহ আবার পাঠান।"
        finally:
            tmp.unlink(missing_ok=True)
    if kind == "image" and msg.get("media_group_id") and not (caption or "").strip():
        return ("⚠ অ্যালবাম হিসেবে অনেকগুলো ছবি এলে প্রতিটির ক্যাপশন থাকে না, তাই নিইনি। "
                "একটা একটা করে File হিসেবে ক্যাপশনসহ পাঠান।")
    km = re.match(r"^\s*(bg|background|ব্যাকগ্রাউন্ড|prop|জিনিস|logo|লোগো)\s*([A-Za-z0-9_]*)\s*$", caption or "", re.I)
    if kind == "image" and km:
        what, nm = km.group(1).lower(), km.group(2).lower()
        warn = "\n⚠ ছবি হিসেবে এসেছে, মান কমেছে। File হিসেবে পাঠান।" if is_photo else ""
        if what in ("logo", "লোগো"):
            download(file_id, ROOT / "assets" / "_raw_logo" / f"logo{ext}")
            return f"🏷 লোগো জমা হয়েছে।{warn}"
        if not nm:
            return "নাম দিন, যেমন: bg village_road_day বা prop bus"
        if what in ("bg", "background", "ব্যাকগ্রাউন্ড"):
            download(file_id, ROOT / "backgrounds" / f"{nm}{ext}")
            return f"🏞 ব্যাকগ্রাউন্ড '{nm}' জমা হয়েছে।{warn}"
        download(file_id, ROOT / "props" / "_raw" / f"{nm}{ext}")
        return f"🧰 জিনিস '{nm}' জমা হয়েছে; স্বচ্ছ ব্যাকগ্রাউন্ড বানানো হচ্ছে।{warn}"

    MANUAL.mkdir(parents=True, exist_ok=True)
    dest = MANUAL / f"tg_{dt.datetime.now():%Y%m%d_%H%M%S}_{mid}{ext}"
    download(file_id, dest)
    if caption.strip():
        dest.with_suffix(".txt").write_text(caption.strip() + "\n", encoding="utf-8")
        cap_note = "আপনার ক্যাপশনই যাবে (সঙ্গে হ্যাশট্যাগ)।"
    else:
        cap_note = "ক্যাপশন দেননি, AI দেখে ক্যাপশন ও হ্যাশট্যাগ লিখবে।"
    label = "ভিডিও" if kind == "video" else "ছবি"
    return f"📥 {label} জমা হয়েছে। পরের স্লটে পোস্ট হবে (এখনই চাইলে /postnow)। {cap_note}"


def process(upd: dict) -> None:
    msg = upd.get("message") or upd.get("edited_message")
    if not msg:
        return
    chat_id, uid = msg["chat"]["id"], (msg.get("from") or {}).get("id")
    owner = secret("TG_OWNER_ID")
    if not owner:
        send(chat_id, f"আপনার Telegram আইডি: {uid}\nএটা GitHub → Settings → Secrets এ TG_OWNER_ID নামে বসান। তারপর বট আপনার কমান্ড মানবে।")
        return
    if str(uid) != owner:
        log(f"অচেনা ব্যবহারকারী ({uid}) এর মেসেজ উপেক্ষা করা হলো")
        return
    text = (msg.get("text") or "").strip()
    caption = (msg.get("caption") or "").strip()
    try:
        if any(k in msg for k in ("video", "animation", "photo", "document")):
            reply = handle_media(msg, caption)
        elif any(k in msg for k in ("voice", "audio", "video_note")):
            reply = "ভয়েস/অডিও এখনো সমর্থিত নয় (পরের ধাপে চরিত্রের কণ্ঠ যোগ হবে)।"
        elif text.startswith("/"):
            head, _, arg = text.partition(" ")
            reply = handle_command(head[1:].split("@")[0].lower(), arg)
        elif text in ALIASES:
            reply = handle_command(ALIASES[text], "")
        elif len(text) >= 40:
            add_idea(text)
            reply = "💡 লেখাটা গল্পের আইডিয়া হিসেবে জমা করেছি।"
        else:
            reply = HELP
    except Exception as e:  # noqa: BLE001
        reply = f"❌ কাজটা হয়নি: {str(e)[:300]}"
    send(chat_id, reply)


def _seen(uid: int) -> bool:
    st = read_json(STATE, {})
    seen = st.get("seen", [])
    if uid in seen:
        return True
    st["seen"] = (seen + [uid])[-100:]
    write_json(STATE, st)
    return False


def handle_env() -> None:
    raw = os.environ.get("TG_UPDATE", "").strip()
    if not raw:
        log("TG_UPDATE খালি")
        return
    upd = json.loads(raw)
    # webhook এ প্রতি আপডেট আলাদা রানে আসে; একসাথে অনেক রানে একই ফাইল বদলালে git সংঘর্ষ হয়, তাই এখানে ভাগ করা স্টেট লিখি না
    process(upd)


def poll() -> None:
    st = read_json(STATE, {})
    try:
        updates = call("getUpdates", offset=st.get("offset"), timeout=0, allowed_updates=["message"])
    except TgError as e:
        log(f"getUpdates ব্যর্থ: {e} (webhook চালু থাকলে এটা হবে; তখন webhook-ই ব্যবহার করুন)")
        return
    for u in updates:
        process(u)
        st["offset"] = u["update_id"] + 1
    write_json(STATE, {**read_json(STATE, {}), "offset": st.get("offset")})
    log(f"{len(updates)}টি মেসেজ সামলানো হলো")


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "handle":
        handle_env()
    elif cmd == "poll":
        poll()
    elif cmd == "notify":
        ok = notify(" ".join(sys.argv[2:]))
        log("পাঠানো হয়েছে" if ok else "পাঠানো যায়নি (TELEGRAM_BOT_TOKEN/TG_OWNER_ID আছে?)")
    else:
        print("ব্যবহার: python -m src.telegram_bot handle|poll|notify <লেখা>")


if __name__ == "__main__":
    main()
