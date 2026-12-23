"""আর্ট কিটের ছবি দেখে Gemini নিজে ঠিক করে সেটা কোন ব্যাকগ্রাউন্ড/জিনিস/চরিত্র+অভিব্যক্তি।

Telegram এ /kit on দিলে ক্যাপশন ছাড়া ছবি এলে এটা চলে। ভুল হলে ক্যাপশনসহ আবার পাঠালে ক্যাপশনই জেতে।
⚠ ছবি চেনার নির্ভুলতা যাচাই হয়নি; বট প্রতিটির ফল জানায় যাতে আপনি মিলিয়ে নিতে পারেন।
"""
from __future__ import annotations

import base64
import mimetypes
import pathlib
import random
import time

import requests

from .analyze_reference import API
from .common import log, secret
from .llm import extract_json

BG = {
    "village_road_day": "village road and bus stop in daytime, tea stall, trees, no people",
    "yard_day": "village courtyard in daytime with a mud house with thatched roof, no people",
    "house_inside_day": "interior of a village mud house in daytime, window, shelves with clay jars, bed, no people",
    "house_inside_night": "interior of the village house at night, dark blue room, lantern glow, no people",
    "pond_dusk": "village pond ghat (steps to water) at sunset, orange sky, palms, no people",
}
PROP = {
    "bus": "old colorful passenger bus, side view",
    "trunk": "old closed black metal trunk with a padlock",
    "trunk_open": "the metal trunk with lid open, cash bundles and a notebook inside",
    "lantern": "kerosene lantern glowing",
    "hen": "a brown hen",
    "notebook": "a small school exercise notebook",
    "shop": "small village grocery shop front with a blank signboard",
}
CHAR = {
    "dadi": "elderly village woman, gray hair bun, white sari, glasses",
    "rahim": "man about 35, checked shirt, dark trousers, tired",
    "minu": "8-year-old girl, two ponytails with red ribbons, yellow frock",
    "jorina": "middle-aged village woman in a bright green sari",
}
EMOTIONS = ["neutral", "happy", "sad", "angry", "surprised"]


def _prompt() -> str:
    return (
        "This image is an asset for a 2D cartoon story video. Decide which ONE asset it is.\n"
        "Backgrounds (kind=bg, no characters, scenery only):\n"
        + "\n".join(f"- {k}: {v}" for k, v in BG.items())
        + "\nProps (kind=prop, a single object on plain background):\n"
        + "\n".join(f"- {k}: {v}" for k, v in PROP.items())
        + "\nCharacters (kind=char, one full-body person; also give the facial emotion):\n"
        + "\n".join(f"- {k}: {v}" for k, v in CHAR.items())
        + f"\nEmotion must be one of: {', '.join(EMOTIONS)} (neutral = calm closed-mouth face; happy = smiling; "
          "sad = downcast/tear; angry = frowning; surprised = wide eyes/open mouth).\n"
          'Return ONLY JSON: {"kind":"bg|prop|char|unknown","name":"...","emotion":"... or empty"}. '
          'Use "unknown" if it matches none.'
    )


def label_image(cfg: dict, path: pathlib.Path) -> tuple[str, str, str] | None:
    """ফেরত: ('bg'|'prop'|'char', নাম, ইমোশন) বা None।"""
    key = secret(cfg["llm"]["gemini"]["secret"])
    if not key:
        log("ছবি-চেনা: GEMINI_API_KEY নেই")
        return None
    mime = mimetypes.guess_type(path.name)[0] or "image/png"
    part = {"inline_data": {"mime_type": mime, "data": base64.b64encode(path.read_bytes()).decode()}}
    time.sleep(random.uniform(0, 12))  # অনেকগুলো একসাথে এলে হার-সীমা এড়াতে
    for attempt in range(4):
        for model in cfg["llm"]["gemini"]["models"]:
            body = {"contents": [{"role": "user", "parts": [part, {"text": _prompt()}]}],
                    "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"}}
            try:
                r = requests.post(f"{API}/v1beta/models/{model}:generateContent",
                                  headers={"x-goog-api-key": key}, json=body, timeout=120)
                if r.status_code == 200:
                    j = extract_json(r.json()["candidates"][0]["content"]["parts"][0]["text"])
                    kind, name, emo = str(j.get("kind", "")), str(j.get("name", "")), str(j.get("emotion", "") or "")
                    if kind == "bg" and name in BG:
                        return "bg", name, ""
                    if kind == "prop" and name in PROP:
                        return "prop", name, ""
                    if kind == "char" and name in CHAR:
                        return "char", name, emo if emo in EMOTIONS else "neutral"
                    return None
                log(f"ছবি-চেনা {model}: HTTP {r.status_code}")
            except Exception as e:  # noqa: BLE001
                log(f"ছবি-চেনা {model}: {str(e)[:150]}")
        time.sleep(10 + 10 * attempt + random.uniform(0, 5))
    return None
