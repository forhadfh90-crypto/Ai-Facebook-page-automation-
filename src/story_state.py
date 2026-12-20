"""গল্পের ধারাবাহিকতার স্মৃতি: কোন সিরিজে কত পর্ব হলো, আগের পর্বের সারাংশ, আইডিয়ার সারি।"""
from __future__ import annotations

import re

from .common import STORY, read_json, write_json

MEMORY = STORY / "memory.json"
IDEAS = STORY / "ideas.md"
EXTRACTED = STORY / "ideas_extracted.json"

_IDEA_RE = re.compile(r"^\s*-\s*\[ \]\s*(.+?)\s*$")


def load_state() -> dict:
    st = read_json(MEMORY, {})
    st.setdefault("counters", {})
    st.setdefault("episodes", [])
    st.setdefault("reserve_used", [])
    st.setdefault("image_reserve_used", [])
    return st


def save_state(st: dict) -> None:
    write_json(MEMORY, st)


def recent_summaries(st: dict, series_id: str, n: int = 6) -> list[dict]:
    eps = [e for e in st["episodes"] if e.get("series_id") == series_id]
    return eps[-n:]


def pending_manual_idea() -> str | None:
    """story/ideas.md থেকে প্রথম '- [ ] ...' লাইন।"""
    if not IDEAS.exists():
        return None
    for line in IDEAS.read_text(encoding="utf-8").splitlines():
        m = _IDEA_RE.match(line)
        if m:
            return m.group(1)
    return None


def mark_manual_idea_done(idea: str) -> None:
    if not IDEAS.exists():
        return
    lines = IDEAS.read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        m = _IDEA_RE.match(line)
        if m and m.group(1) == idea:
            lines[i] = line.replace("[ ]", "[x]", 1)
            break
    IDEAS.write_text("\n".join(lines) + "\n", encoding="utf-8")


def pending_extracted_idea() -> dict | None:
    items = read_json(EXTRACTED, [])
    for it in items:
        if not it.get("used"):
            return it
    return None


def mark_extracted_done(premise: str) -> None:
    items = read_json(EXTRACTED, [])
    for it in items:
        if it.get("premise") == premise:
            it["used"] = True
    write_json(EXTRACTED, items)
