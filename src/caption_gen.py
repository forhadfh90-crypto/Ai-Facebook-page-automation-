"""ম্যানুয়াল ভিডিও/ছবি দেখে (Gemini) টাইটেল, ক্যাপশন ও হ্যাশট্যাগ বানায়।

আপনি ক্যাপশন না দিলে এটা চলে। ব্যর্থ হলে None ফেরত দেয়; তখন main ফাইলের নাম থেকে সাধারণ ক্যাপশন নেয়।
⚠ আসল Gemini key দিয়ে এখনো পরীক্ষা করা হয়নি।
"""
from __future__ import annotations

import base64
import mimetypes
import pathlib

import requests

from .analyze_reference import API, _upload
from .common import log, secret
from .llm import extract_json


def _prompt(bible: dict, kind: str) -> str:
    chars = ", ".join(f"{c['display_name']} ({c['role']})" for c in bible["characters"].values())
    return f"""You write Facebook post text for a Bengali family-story page. Our recurring cast: {chars}.
Look at this {kind} and write the post text in natural, warm Bangla.
Rules: caption = 1-3 short lines starting with a hook; describe only what is actually visible/audible;
do NOT invent names, places, phone numbers or personal details; do not claim real events; no clickbait lies.
Return ONLY JSON: {{"title": "max 60 chars", "caption": "...", "hashtags": ["#...", "#..."]}} with 4-6 hashtags."""


def caption_for(cfg: dict, bible: dict, path: pathlib.Path, kind: str) -> dict | None:
    key = secret(cfg["llm"]["gemini"]["secret"])
    if not key:
        log("ক্যাপশন-AI: GEMINI_API_KEY নেই")
        return None
    try:
        if kind == "video":
            info = _upload(key, path)
            part = {"file_data": {"mime_type": info.get("mimeType", "video/mp4"), "file_uri": info["uri"]}}
        else:
            mime = mimetypes.guess_type(path.name)[0] or "image/jpeg"
            part = {"inline_data": {"mime_type": mime, "data": base64.b64encode(path.read_bytes()).decode()}}
    except Exception as e:  # noqa: BLE001
        log(f"ক্যাপশন-AI: ফাইল পাঠানো ব্যর্থ: {str(e)[:200]}")
        return None
    for model in cfg["llm"]["gemini"]["models"]:
        body = {"contents": [{"role": "user", "parts": [part, {"text": _prompt(bible, kind)}]}],
                "generationConfig": {"temperature": 0.8, "responseMimeType": "application/json"}}
        try:
            r = requests.post(f"{API}/v1beta/models/{model}:generateContent",
                              headers={"x-goog-api-key": key}, json=body, timeout=300)
            if r.status_code == 200:
                j = extract_json(r.json()["candidates"][0]["content"]["parts"][0]["text"])
                if j.get("caption"):
                    tags = [t if t.startswith("#") else "#" + t for t in (j.get("hashtags") or [])][:6]
                    return {"title": str(j.get("title", ""))[:80], "caption": str(j["caption"]).strip(), "hashtags": tags}
            else:
                log(f"ক্যাপশন-AI {model}: HTTP {r.status_code}")
        except Exception as e:  # noqa: BLE001
            log(f"ক্যাপশন-AI {model}: {str(e)[:200]}")
    return None
