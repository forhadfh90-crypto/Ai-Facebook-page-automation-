"""এপিসোডের স্ক্রিপ্ট (JSON) তৈরি: AI দিয়ে, না পারলে আগে-লেখা মজুদ এপিসোড দিয়ে।"""
from __future__ import annotations

import json
import random

from . import story_state
from .common import STORY, log, read_json, ascii_digits
from .llm import generate_json
from .tts import list_clips_for_prompt

SCRIPT_SCHEMA = """{
  "title": "এপিসোডের ছোট নাম (বাংলায়)",
  "hook": "ভিডিওর প্রথম ৩ সেকেন্ডে পর্দার উপরে যে ছোট লেখা দেখাবে (বাংলায়, ৮ শব্দের মধ্যে)",
  "episode_summary": "এই পর্বে কী ঘটল, ২-৩ বাক্যে (পরের পর্ব লেখার কাজে লাগবে)",
  "next_hint": "পরের পর্বের জন্য ১ বাক্যের ইঙ্গিত",
  "caption": "ফেসবুক ক্যাপশন (বাংলায়, ২-৩ লাইন, শেষে একটা প্রশ্ন বা কমেন্টে ডাকা লাইন)",
  "hashtags": ["#..."],
  "scenes": [
    {
      "background": "ghor | kitchen | bedroom | street | auto (যেটা মানায়, না জানলে auto)",
      "on_stage": ["farha", "ammu"],
      "lines": [
        {"speaker": "farha", "text": "সংলাপ (বাংলায়)", "emotion": "neutral|happy|sad|angry|surprised", "clip": null}
      ]
    }
  ]
}"""


# ---------------------------------------------------------------- সহায়ক ----
def estimate_seconds(script: dict, cfg: dict) -> float:
    v = cfg["video"]
    wps = float(v["words_per_second"])
    pause = float(v["line_pause_seconds"])
    total = 0.0
    for sc in script["scenes"]:
        total += 0.3
        for ln in sc["lines"]:
            words = max(1, len(ln["text"].split()))
            total += max(1.0, words / wps) + pause
    return total


def normalize_script(script: dict, bible: dict, cfg: dict) -> dict:
    chars = set(bible["characters"].keys())
    exprs = set(bible.get("expressions", ["neutral"]))
    scenes = []
    for sc in script.get("scenes", []):
        lines = []
        for ln in sc.get("lines", []):
            sp = str(ln.get("speaker", "")).strip().lower()
            text = str(ln.get("text", "")).strip()
            if sp not in chars or not text:
                continue
            emo = str(ln.get("emotion", "neutral")).strip().lower()
            if emo not in exprs:
                emo = "neutral"
            clip = ln.get("clip") or None
            lines.append({"speaker": sp, "text": text, "emotion": emo, "clip": clip})
        if not lines:
            continue
        stage = [c for c in (sc.get("on_stage") or []) if c in chars]
        for ln in lines:  # বক্তা সবসময় মঞ্চে থাকবে
            if ln["speaker"] not in stage:
                stage.append(ln["speaker"])
        scenes.append({"background": sc.get("background") or "auto", "on_stage": stage[:3], "lines": lines})
    script["scenes"] = scenes
    tags = [t if t.startswith("#") else "#" + t for t in script.get("hashtags", []) if t]
    for t in cfg["facebook"].get("default_hashtags", []):
        if t not in tags:
            tags.append(t)
    script["hashtags"] = tags[:10]
    script["title"] = str(script.get("title", "নতুন পর্ব")).strip()
    script["hook"] = str(script.get("hook", "")).strip()
    script.setdefault("episode_summary", "")
    script.setdefault("next_hint", "")
    script.setdefault("caption", script["title"])
    return script


def make_validator(bible: dict, cfg: dict):
    v = cfg["video"]

    def validate(data: dict) -> None:
        tmp = normalize_script(json.loads(json.dumps(data)), bible, cfg)
        n_scenes = len(tmp["scenes"])
        if n_scenes < 3:
            raise ValueError(f"দৃশ্য মাত্র {n_scenes}টা, অন্তত ৩টা চাই")
        if not tmp["hook"]:
            raise ValueError("hook খালি")
        est = estimate_seconds(tmp, cfg)
        lo, hi = v["min_seconds"] * 0.85, v["max_seconds"] * 1.05
        if not (lo <= est <= hi):
            raise ValueError(f"আনুমানিক দৈর্ঘ্য {est:.0f}s, চাই {v['min_seconds']}-{v['max_seconds']}s এর কাছাকাছি")

    return validate


def _bible_brief(bible: dict) -> str:
    out = [f"Page tone: {bible['page']['tone']}", f"Language style: {bible['page']['language']}", "NEVER include:"]
    out += [f"  - {x}" for x in bible["page"]["never"]]
    out.append("Characters:")
    for cid, c in bible["characters"].items():
        out.append(f"  - id={cid} | name={c['display_name']} | role: {c['role']} | speech: {c['speech']}")
    return "\n".join(out)


def _system_prompt(bible: dict, cfg: dict, series: dict) -> str:
    v = cfg["video"]
    lo, hi = v["target_seconds"]
    wps = float(v["words_per_second"])
    min_w, max_w = int(lo * wps * 0.85), int(hi * wps)
    rules = "\n".join(f"  - {r}" for r in series.get("episode_rules", []))
    return f"""You are the head writer of a Bengali (Bangla) short-video story page on Facebook Reels.
You write ORIGINAL scripts for a recurring cast. Output ONLY one JSON object, nothing else.

{_bible_brief(bible)}

Series: {series['title']}
Premise: {series['premise']}
Episode rules:
{rules}

Hard constraints:
- All dialogue, title, hook and caption must be in natural spoken Bangla (Bengali script). No English sentences.
- Total dialogue length: between {min_w} and {max_w} words (about {lo}-{hi} seconds when spoken). Each line at most 14 words.
- 4 to 8 scenes, 1 to 3 lines per scene, max 3 characters on stage per scene.
- Allowed emotions: {', '.join(bible.get('expressions', ['neutral']))}.
- speaker must be one of: {', '.join(bible['characters'].keys())}.
- Keep continuity with previous episodes, but make every episode understandable alone.
- Never copy dialogue, jokes or plots from existing videos, films or books; invent your own.
- Do not include phone numbers, addresses, real school/workplace names or any private details.

Return JSON in exactly this shape:
{SCRIPT_SCHEMA}"""


def _user_prompt(cfg: dict, series: dict, ep_no: int, recent: list[dict], learnings: str,
                 idea: str | None, clips: str) -> str:
    parts = [f"Write episode number {ep_no} of series '{series['title']}'."]
    if recent:
        parts.append("Previous episodes (oldest to newest):")
        for e in recent:
            parts.append(f"  Ep {e.get('n')}: {e.get('title')} - {e.get('summary')} | hint: {e.get('next_hint')}")
    else:
        parts.append("This is the very first episode: introduce the relationships clearly in the first scene.")
    if learnings.strip():
        parts.append("What worked / did not work on this page recently (follow it):\n" + learnings.strip()[:2500])
    if idea:
        parts.append(f"The owner's idea for this episode (use it as the core): {idea}")
    else:
        parts.append("No owner idea this time: choose a fresh everyday family situation with a clear mini-conflict.")
    if clips.strip():
        parts.append("Real recorded voice clips are available. Use the 'clip' field with the id ONLY where it fits "
                     "(laugh, cry, gasp...); otherwise null:\n" + clips)
    return "\n\n".join(parts)


# ------------------------------------------------------------ মজুদ (ফলব্যাক) ----
def _reserve_episode(st: dict, cfg: dict, bible: dict):
    files = sorted((STORY / "reserve").glob("ep_*.json"))
    for f in files:
        if f.name in st["reserve_used"]:
            continue
        data = json.loads(f.read_text(encoding="utf-8"))
        return normalize_script(data, bible, cfg), f.name
    return None, None


# ------------------------------------------------------------------ মূল ----
def generate_episode(cfg: dict, bible: dict, st: dict, dry: bool = False) -> dict | None:
    series = bible["series"][0]
    sid = series["id"]
    ep_no = st["counters"].get(sid, 0) + 1
    recent = story_state.recent_summaries(st, sid)
    learnings_path = STORY / "learnings.md"
    learnings = learnings_path.read_text(encoding="utf-8") if learnings_path.exists() else ""
    if learnings.startswith("(এখনো"):
        learnings = ""

    idea = story_state.pending_manual_idea()
    idea_kind = "manual" if idea else None
    if not idea:
        ex = story_state.pending_extracted_idea()
        if ex:
            idea, idea_kind = ex["premise"], "extracted"

    system = _system_prompt(bible, cfg, series)
    user = _user_prompt(cfg, series, ep_no, recent, learnings, idea, list_clips_for_prompt(bible))
    data, provider = generate_json(cfg, system, user, make_validator(bible, cfg))

    script = None
    if data:
        script = normalize_script(data, bible, cfg)
        script["source"] = provider
        if idea:
            script["idea_used"] = {"kind": idea_kind, "text": idea}
    else:
        log("📦 সব AI ব্যর্থ বা key নেই, মজুদ এপিসোড ব্যবহার করছি")
        script, fname = _reserve_episode(st, cfg, bible)
        if script:
            script["source"] = f"reserve:{fname}"
            script["reserve_file"] = fname
    if not script:
        return None
    script["series_id"] = sid
    script["episode_no"] = ep_no
    script["estimated_seconds"] = round(estimate_seconds(script, cfg), 1)
    return script


def commit_episode(st: dict, script: dict, post_id: str | None) -> None:
    """পোস্ট সফল হলে (বা ড্রাই-রান বন্ধ থাকলে) স্মৃতিতে যোগ করে।"""
    sid = script["series_id"]
    st["counters"][sid] = script["episode_no"]
    st["episodes"].append({
        "series_id": sid, "n": script["episode_no"], "title": script["title"],
        "summary": script.get("episode_summary", ""), "next_hint": script.get("next_hint", ""),
        "post_id": post_id, "source": script.get("source"),
    })
    st["episodes"] = st["episodes"][-60:]
    if script.get("reserve_file"):
        st["reserve_used"].append(script["reserve_file"])
    used = script.get("idea_used")
    if used:
        if used["kind"] == "manual":
            story_state.mark_manual_idea_done(used["text"])
        else:
            story_state.mark_extracted_done(used["text"])


# -------------------------------------------------------------- ছবির পোস্ট ----
IMAGE_SCHEMA = """{
  "character": "farha | ammu | babu",
  "emotion": "neutral|happy|sad|angry|surprised",
  "quote": "ছবির উপরে বড় করে লেখা ১-২ লাইনের মজার বা মন-ছোঁয়া উক্তি (বাংলায়, ১৮ শব্দের মধ্যে)",
  "caption": "ফেসবুক ক্যাপশন (বাংলায়, ১-২ লাইন + একটা প্রশ্ন)",
  "hashtags": ["#..."],
  "background": "auto"
}"""


def generate_image_post(cfg: dict, bible: dict, st: dict) -> dict | None:
    system = (f"You write single-image posts for a Bengali family-story Facebook page.\n{_bible_brief(bible)}\n"
              f"Output ONLY one JSON object shaped like:\n{IMAGE_SCHEMA}\nOriginal text only; natural spoken Bangla.")
    recent = story_state.recent_summaries(st, bible["series"][0]["id"], 3)
    ctx = "\n".join(f"- {e['title']}: {e['summary']}" for e in recent) or "(কোনো পর্ব এখনো নেই)"
    user = f"Recent episodes for context:\n{ctx}\n\nWrite one fresh image post (a relatable quote from one character)."

    def validate(d):
        if d.get("character") not in bible["characters"]:
            raise ValueError("character ভুল")
        if not str(d.get("quote", "")).strip():
            raise ValueError("quote খালি")

    data, provider = generate_json(cfg, system, user, validate)
    if data:
        data["source"] = provider
    else:
        pool = read_json(STORY / "reserve" / "image_quotes.json", [])
        used = set(st["image_reserve_used"])
        choices = [(i, q) for i, q in enumerate(pool) if str(i) not in used]
        if not choices:
            return None
        i, data = random.choice(choices)
        data = dict(data)
        data["source"] = f"reserve:image_quotes#{i}"
        data["reserve_index"] = str(i)
    data["emotion"] = data.get("emotion") if data.get("emotion") in bible.get("expressions", []) else "neutral"
    tags = [t if t.startswith("#") else "#" + t for t in data.get("hashtags", [])]
    for t in cfg["facebook"].get("default_hashtags", []):
        if t not in tags:
            tags.append(t)
    data["hashtags"] = tags[:8]
    data.setdefault("background", "auto")
    data.setdefault("caption", data["quote"])
    return data


def commit_image_post(st: dict, spec: dict) -> None:
    if spec.get("reserve_index") is not None:
        st["image_reserve_used"].append(spec["reserve_index"])
