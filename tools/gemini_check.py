"""Gemini key পরীক্ষা: কোন মডেলগুলো এই key দিয়ে পাওয়া যায় এবং কোনটা সত্যিই উত্তর দেয় (key ছাপে না)।"""
import os
import requests

key = os.environ.get("GEMINI_API_KEY", "")
print("key আছে:", bool(key), "| দৈর্ঘ্য:", len(key))
H = {"x-goog-api-key": key}
r = requests.get("https://generativelanguage.googleapis.com/v1beta/models?pageSize=200", headers=H, timeout=60)
print("models list HTTP", r.status_code)
names = []
if r.status_code == 200:
    for m in r.json().get("models", []):
        n = m["name"].split("/")[-1]
        if "generateContent" in m.get("supportedGenerationMethods", []):
            names.append(n)
    print("generateContent মডেল:", ", ".join(n for n in names if "image" not in n and "tts" not in n)[:1500])
else:
    print(r.text[:300])
for n in ["gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.6-flash", "gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]:
    try:
        rr = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{n}:generateContent", headers=H, timeout=60,
                           json={"contents": [{"parts": [{"text": "Say OK"}]}]})
        extra = ""
        if rr.status_code != 200:
            extra = rr.text[:160].replace("\n", " ")
        print(f"{n}: HTTP {rr.status_code} {extra}")
    except Exception as e:  # noqa: BLE001
        print(n, "ত্রুটি", str(e)[:100])
