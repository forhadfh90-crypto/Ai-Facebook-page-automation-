"""রেফারেন্স ভিডিও থেকে "গল্পের কাঠামো" শেখা, কপি নয়।

আপনি inbox/reference/ এ ভিডিও (mp4) দিলে এই টুল Gemini (ভিডিও বোঝার ক্ষমতা) দিয়ে সেটা দেখে লেখে:
  - ভিডিওর হুক কীভাবে কাজ করল, আবেগের ধাপ, গতি, দৈর্ঘ্য
  - তারপর আমাদের চরিত্রদের নিয়ে একদম নতুন, মৌলিক একটা প্রিমিস (গল্পের মূল ধারণা)
ফলাফল story/ideas_extracted.json এ জমা হয়; স্ক্রিপ্ট-লেখক পরে সেখান থেকে আইডিয়া নেয়।

⚠ কেন কপি নয়: অন্যের ভিডিও, সংলাপ বা চরিত্র হুবহু/অল্প বদলে পোস্ট করলে কপিরাইট ও ফেসবুকের
"অরিজিনাল কনটেন্ট" নীতিতে পেজ রিচ হারাতে বা মনিটাইজেশন বন্ধ হতে পারে। তাই প্রম্পটে স্পষ্ট বলা আছে:
শুধু কাঠামো/আবেগ শিখবে, সংলাপ-ঘটনা-চরিত্র নকল করবে না।

⚠ এই কোড Gemini Files API-র ডকুমেন্টেশন অনুযায়ী লেখা, তবে আসল key দিয়ে এখনো পরীক্ষা করা হয়নি।
"""
from __future__ import annotations

import json
import mimetypes
import pathlib
import sys
import time

import requests

from .common import ROOT, STORY, die, load_bible, load_config, log, read_json, secret, write_json
from .llm import extract_json

REF_DIR = ROOT / "inbox" / "reference"
DONE_DIR = REF_DIR / "done"
API = "https://generativelanguage.googleapis.com"


def _upload(key: str, path: pathlib.Path) -> dict:
    mime = mimetypes.guess_type(path.name)[0] or "video/mp4"
    size = path.stat().st_size
    r = requests.post(f"{API}/upload/v1beta/files", headers={
        "x-goog-api-key": key, "X-Goog-Upload-Protocol": "resumable", "X-Goog-Upload-Command": "start",
        "X-Goog-Upload-Header-Content-Length": str(size), "X-Goog-Upload-Header-Content-Type": mime,
        "Content-Type": "application/json"}, json={"file": {"display_name": path.name[:60]}}, timeout=60)
    if r.status_code != 200 or "x-goog-upload-url" not in r.headers:
        raise RuntimeError(f"আপলোড শুরু ব্যর্থ: HTTP {r.status_code} {r.text[:200]}")
    with open(path, "rb") as f:
        r2 = requests.post(r.headers["x-goog-upload-url"], headers={
            "Content-Length": str(size), "X-Goog-Upload-Offset": "0", "X-Goog-Upload-Command": "upload, finalize"},
            data=f, timeout=900)
    if r2.status_code != 200:
        raise RuntimeError(f"আপলোড ব্যর্থ: HTTP {r2.status_code} {r2.text[:200]}")
    info = r2.json()["file"]
    for _ in range(30):  # ভিডিও প্রসেস হওয়া পর্যন্ত অপেক্ষা
        if info.get("state") == "ACTIVE":
            return info
        if info.get("state") == "FAILED":
            raise RuntimeError("Gemini ভিডিও প্রসেস করতে পারেনি")
        time.sleep(6)
        info = requests.get(f"{API}/v1beta/{info['name']}", headers={"x-goog-api-key": key}, timeout=60).json()
    raise RuntimeError("ভিডিও প্রসেসিং সময়সীমা পেরিয়ে গেছে")


def _prompt(bible: dict) -> str:
    chars = ", ".join(f"{c['display_name']} ({c['role']})" for c in bible["characters"].values())
    return f"""Watch this short video. You are a story analyst for a Bengali family-story page.
Do NOT copy anything: never reuse its dialogue, specific events, characters, jokes or brand names.
Describe only abstract craft, then invent a brand-new original premise for OUR cast.
Our cast: {chars}.
Return ONLY JSON:
{{
  "duration_guess_seconds": 0,
  "hook_technique": "how the first 3 seconds grab attention (abstract)",
  "emotional_arc": "e.g. curiosity -> conflict -> warm resolution",
  "pacing": "cut speed, number of beats, ending type",
  "why_it_may_work": "1-2 sentences",
  "original_premise": "2-3 sentences in Bangla: a completely new everyday situation for our cast using the same emotional structure",
  "risk_notes": "anything in the source we must avoid copying (in Bangla, short)"
}}"""


def analyze_one(cfg: dict, bible: dict, path: pathlib.Path) -> dict:
    key = secret(cfg["llm"]["gemini"]["secret"])
    if not key:
        raise RuntimeError("GEMINI_API_KEY নেই")
    info = _upload(key, path)
    last_err = None
    for model in cfg["llm"]["gemini"]["models"]:
        body = {"contents": [{"role": "user", "parts": [
            {"file_data": {"mime_type": info.get("mimeType", "video/mp4"), "file_uri": info["uri"]}},
            {"text": _prompt(bible)}]}],
            "generationConfig": {"temperature": 0.7, "responseMimeType": "application/json"}}
        r = requests.post(f"{API}/v1beta/models/{model}:generateContent",
                          headers={"x-goog-api-key": key}, json=body, timeout=300)
        if r.status_code == 200:
            try:
                return extract_json(r.json()["candidates"][0]["content"]["parts"][0]["text"])
            except Exception as e:  # noqa: BLE001
                last_err = e
        else:
            last_err = RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
    # ফাইল মুছে দিই (Gemini সার্ভারে ৪৮ ঘণ্টার বেশি থাকে না, তবু পরিষ্কার রাখি)
    try:
        requests.delete(f"{API}/v1beta/{info['name']}", headers={"x-goog-api-key": key}, timeout=30)
    except requests.RequestException:
        pass
    raise RuntimeError(f"বিশ্লেষণ ব্যর্থ: {last_err}")


def main() -> None:
    cfg, bible = load_config(), load_bible()
    REF_DIR.mkdir(parents=True, exist_ok=True)
    vids = sorted(p for p in REF_DIR.glob("*") if p.suffix.lower() in (".mp4", ".mov", ".webm", ".mkv"))
    if not vids:
        log("inbox/reference/ এ কোনো ভিডিও নেই")
        return
    results = read_json(STORY / "ideas_extracted.json", [])
    DONE_DIR.mkdir(exist_ok=True)
    for v in vids:
        try:
            log(f"🔎 বিশ্লেষণ: {v.name}")
            res = analyze_one(cfg, bible, v)
            premise = (res.get("original_premise") or "").strip()
            if premise:
                results.append({"premise": premise, "from_file": v.name, "hook": res.get("hook_technique"),
                                "arc": res.get("emotional_arc"), "pacing": res.get("pacing"),
                                "risk_notes": res.get("risk_notes"), "used": False})
                v.rename(DONE_DIR / v.name)
                log(f"   ✔ নতুন আইডিয়া: {premise[:90]}")
        except Exception as e:  # noqa: BLE001
            log(f"⚠  {v.name} বাদ: {str(e)[:300]}")
    write_json(STORY / "ideas_extracted.json", results)


if __name__ == "__main__":
    main()
