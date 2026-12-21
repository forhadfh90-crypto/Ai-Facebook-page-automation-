"""সব মডিউলের সাধারণ সরঞ্জাম: কনফিগ, লগ, ফাইল, ffprobe।"""
from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import re
import subprocess
import sys
import zoneinfo

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "out"
DATA = ROOT / "data"
STORY = ROOT / "story"


def log(msg: str) -> None:
    ts = dt.datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)


def load_yaml(path: pathlib.Path):
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_config() -> dict:
    return load_yaml(ROOT / "config" / "config.yaml")


def load_bible() -> dict:
    return load_yaml(STORY / "bible.yaml")


def secret(name: str) -> str:
    """GitHub Secrets এনভায়রনমেন্ট ভ্যারিয়েবল হয়ে আসে। না থাকলে খালি স্ট্রিং।"""
    return (os.environ.get(name) or "").strip()


def now_local(cfg: dict) -> dt.datetime:
    return dt.datetime.now(zoneinfo.ZoneInfo(cfg.get("timezone", "Asia/Dhaka")))


def read_json(path: pathlib.Path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_json(path: pathlib.Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    tmp.replace(path)


def run_cmd(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=True, capture_output=True, text=True, **kw)


def ffprobe(path: pathlib.Path | str) -> dict:
    out = run_cmd([
        "ffprobe", "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", str(path),
    ]).stdout
    return json.loads(out)


def media_duration(path: pathlib.Path | str) -> float:
    try:
        return float(ffprobe(path)["format"]["duration"])
    except Exception:
        return 0.0


def pick_font(cfg: dict) -> str:
    for p in cfg.get("fonts", []):
        if os.path.exists(p):
            return p
    raise FileNotFoundError(
        "কোনো বাংলা ফন্ট পাওয়া যায়নি। workflow তে 'sudo apt-get install -y fonts-noto-core' আছে কিনা দেখুন।"
    )


_BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")


def ascii_digits(s: str) -> str:
    return s.translate(_BN_DIGITS)


def slugify(s: str) -> str:
    s = re.sub(r"[^\w\-]+", "-", s, flags=re.UNICODE).strip("-")
    return s[:40] or "item"


def die(msg: str, code: int = 1):
    log("❌ " + msg)
    sys.exit(code)


# ------------------------------------------------------- নিয়ন্ত্রণ (pause) ----
CONTROL = DATA / "control.json"


def is_paused() -> bool:
    return bool(read_json(CONTROL, {}).get("paused"))


def set_paused(v: bool) -> None:
    c = read_json(CONTROL, {})
    c["paused"] = bool(v)
    write_json(CONTROL, c)
