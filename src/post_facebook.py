"""ফেসবুক পেজে পোস্ট (Graph API)। ফলব্যাক: Reel → সাধারণ ভিডিও → ম্যানুয়াল-পোস্টের-জন্য-রেডি ফোল্ডার।

⚠ এই ফাইলের এন্ডপয়েন্ট ও প্যারামিটার Meta এর অফিসিয়াল ডকুমেন্টেশন (Reels Publishing API) থেকে নেওয়া,
কিন্তু আসল পেজে এখনো পরীক্ষা করা হয়নি। প্রথম রান অবশ্যই dry_run: false করার আগে হাতে দেখে নিন।
"""
from __future__ import annotations

import pathlib
import shutil
import time

import requests

from .common import OUT, log, read_json, secret, write_json


class FBError(Exception):
    pass


def _cfg(cfg: dict):
    fb = cfg["facebook"]
    page_id, token = secret(fb["page_id_secret"]), secret(fb["token_secret"])
    if not page_id or not token:
        raise FBError(f"{fb['page_id_secret']} বা {fb['token_secret']} সেট করা নেই")
    return fb, page_id, token


def _check(r: requests.Response, what: str) -> dict:
    try:
        j = r.json()
    except ValueError:
        j = {"raw": r.text[:300]}
    if r.status_code >= 400 or "error" in j:
        err = j.get("error", j)
        code = err.get("code") if isinstance(err, dict) else None
        hint = ""
        if code == 190:
            hint = " → টোকেনের মেয়াদ শেষ/অবৈধ। নতুন Page Access Token নিয়ে FB_PAGE_TOKEN secret বদলান।"
        elif code == 613 or code == 4:
            hint = " → API সীমা ছাড়িয়েছে। পরে আবার চেষ্টা হবে।"
        elif code == 200:
            hint = " → পারমিশন নেই (pages_manage_posts ইত্যাদি)।"
        raise FBError(f"{what} ব্যর্থ: {str(err)[:400]}{hint}")
    return j


def verify_token(cfg: dict) -> str:
    fb, page_id, token = _cfg(cfg)
    r = requests.get(f"https://graph.facebook.com/{fb['graph_version']}/{page_id}",
                     params={"fields": "name,id", "access_token": token}, timeout=60)
    j = _check(r, "পেজ যাচাই")
    return j.get("name", page_id)


def build_description(script: dict, cfg: dict) -> str:
    parts = [script.get("caption", "").strip()]
    disc = cfg["facebook"].get("disclosure_line", "").strip()
    if disc:
        parts.append(disc)
    parts.append(" ".join(script.get("hashtags", [])))
    return "\n\n".join(p for p in parts if p)


# ------------------------------------------------------------------ Reel ----
def post_reel(cfg: dict, video: pathlib.Path, description: str, title: str = "") -> str:
    fb, page_id, token = _cfg(cfg)
    ver = fb["graph_version"]
    base = f"https://graph.facebook.com/{ver}/{page_id}/video_reels"
    r = requests.post(base, json={"upload_phase": "start", "access_token": token}, timeout=90)
    j = _check(r, "Reel সেশন শুরু")
    video_id, upload_url = j["video_id"], j["upload_url"]
    size = video.stat().st_size
    with open(video, "rb") as f:
        r = requests.post(upload_url, headers={"Authorization": f"OAuth {token}", "offset": "0",
                                               "file_size": str(size)}, data=f, timeout=600)
    _check(r, "Reel ফাইল আপলোড")
    params = {"access_token": token, "video_id": video_id, "upload_phase": "finish",
              "video_state": "PUBLISHED", "description": description}
    if title:
        params["title"] = title
    r = requests.post(base, params=params, timeout=120)
    _check(r, "Reel পাবলিশ")
    # প্রক্রিয়াকরণের অবস্থা দেখি (সর্বোচ্চ ~৩ মিনিট)
    for _ in range(18):
        time.sleep(10)
        try:
            s = requests.get(f"https://graph.facebook.com/{ver}/{video_id}",
                             params={"fields": "status", "access_token": token}, timeout=60).json()
            st = s.get("status", {})
            vs = st.get("video_status")
            log(f"   Reel অবস্থা: {vs}")
            if vs == "ready" or st.get("publishing_phase", {}).get("status") == "complete":
                break
            if vs == "error" or st.get("publishing_phase", {}).get("status") == "error":
                raise FBError(f"Reel প্রক্রিয়াকরণে ত্রুটি: {str(st)[:300]}")
        except requests.RequestException:
            pass
    return str(video_id)


# ------------------------------------------------------------ সাধারণ ভিডিও ----
def post_video(cfg: dict, video: pathlib.Path, description: str, title: str = "") -> str:
    fb, page_id, token = _cfg(cfg)
    with open(video, "rb") as f:
        r = requests.post(f"https://graph-video.facebook.com/{fb['graph_version']}/{page_id}/videos",
                          data={"access_token": token, "description": description, "title": title},
                          files={"source": (video.name, f, "video/mp4")}, timeout=900)
    return str(_check(r, "ভিডিও আপলোড").get("id"))


# ------------------------------------------------------------------ ছবি ----
def post_photo(cfg: dict, image: pathlib.Path, caption: str) -> str:
    fb, page_id, token = _cfg(cfg)
    with open(image, "rb") as f:
        r = requests.post(f"https://graph.facebook.com/{fb['graph_version']}/{page_id}/photos",
                          data={"access_token": token, "caption": caption, "published": "true"},
                          files={"source": (image.name, f, "image/jpeg")}, timeout=300)
    j = _check(r, "ছবি আপলোড")
    return str(j.get("post_id") or j.get("id"))


# --------------------------------------------------------------- ফলব্যাক ----
def park(media: pathlib.Path, text: str, label: str) -> str:
    """ফেসবুক ব্যর্থ হলে: ফাইল + ক্যাপশন ready_to_post/ এ রাখে (workflow এটা আর্টিফ্যাক্ট করে পাঠায়)।"""
    d = OUT / "ready_to_post"
    d.mkdir(parents=True, exist_ok=True)
    dst = d / f"{label}{media.suffix}"
    shutil.copy2(media, dst)
    (d / f"{label}.txt").write_text(text, encoding="utf-8")
    return str(dst)


def publish(cfg: dict, kind: str, media: pathlib.Path, text: str, title: str, label: str) -> dict:
    """kind = 'video' | 'image'। ফেরত: {'ok': bool, 'method': str, 'id': str|None, 'errors': [...]}"""
    errors = []
    order = cfg["facebook"]["post_order"]
    for method in order:
        try:
            if kind == "video" and method == "reel":
                return {"ok": True, "method": "reel", "id": post_reel(cfg, media, text, title), "errors": errors}
            if kind == "video" and method == "video":
                return {"ok": True, "method": "video", "id": post_video(cfg, media, text, title), "errors": errors}
            if kind == "image" and method in ("reel", "video", "photo"):
                return {"ok": True, "method": "photo", "id": post_photo(cfg, media, text), "errors": errors}
            if method == "park":
                return {"ok": False, "method": "park", "id": park(media, text, label), "errors": errors}
        except Exception as e:  # noqa: BLE001
            msg = f"{method}: {str(e)[:400]}"
            log(f"⚠  পোস্ট ব্যর্থ ({msg})")
            errors.append(msg)
    return {"ok": False, "method": "none", "id": None, "errors": errors}
