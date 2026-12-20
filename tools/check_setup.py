"""সেটআপ ঠিক আছে কিনা এক নজরে দেখায়। ব্যবহার:  python -m tools.check_setup"""
from __future__ import annotations

import os
import pathlib

from src.common import ROOT, load_bible, load_config, secret

cfg, bible = load_config(), load_bible()
ok, warn = "✅", "⚠️ "
print("=== চরিত্রের ছবি ===")
for cid, c in bible["characters"].items():
    d = ROOT / "characters" / cid
    files = sorted(p.stem for p in d.glob("*.png")) if d.exists() else []
    print(f"{ok if 'neutral' in files else warn} {c['display_name']} ({cid}): {files or 'কোনো ছবি নেই → সাধারণ কার্টুন ব্যবহার হবে'}")
print("\n=== ভয়েস ব্যাংক ===")
for cid in bible["characters"]:
    d = ROOT / "voices" / cid
    n = len([p for p in d.glob("*") if p.suffix.lower() in (".wav", ".mp3", ".m4a", ".ogg")]) if d.exists() else 0
    print(f"{ok if n else warn} {cid}: {n} টি ক্লিপ")
print("\n=== Secrets (যেটা নেই সেটা বাদ যাবে) ===")
keys = {"GEMINI_API_KEY": "স্ক্রিপ্ট (প্রধান)", "GROQ_API_KEY": "স্ক্রিপ্ট (ফলব্যাক)", "OPENROUTER_API_KEY": "স্ক্রিপ্ট (ফলব্যাক)",
        "ELEVENLABS_API_KEY": "ভয়েস ক্লোন (ঐচ্ছিক)", "FB_PAGE_ID": "ফেসবুক পোস্ট", "FB_PAGE_TOKEN": "ফেসবুক পোস্ট"}
for k, why in keys.items():
    print(f"{ok if secret(k) else warn} {k:20s} {why}")
print("\n=== অন্যান্য ===")
print(f"{ok if list((ROOT/'music').glob('*.mp3')) else warn} music/ এ ব্যাকগ্রাউন্ড মিউজিক (ঐচ্ছিক)")
print(f"{ok if list((ROOT/'story'/'reserve').glob('ep_*.json')) else warn} story/reserve/ এ মজুদ এপিসোড")
print(f"dry_run = {cfg.get('dry_run')}  (true মানে পোস্ট হবে না, শুধু পরীক্ষা)")
