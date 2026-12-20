"""পেজের ইনসাইটস পড়া ও "কী চলছে" শেখা।

কমান্ড:
  python -m src.insights collect   → data/insights.csv তে প্রতিটি রিলের সংখ্যা জমায়
  python -m src.insights learn     → story/learnings.md লেখে (AI দিয়ে, না পারলে সাধারণ হিসাব দিয়ে)

Meta প্রায়ই মেট্রিক বদলায়/বাতিল করে (যেমন v26.0 এ বেশ কিছু রিচ/ইম্প্রেশন মেট্রিক বাতিল হচ্ছে)।
তাই config.yaml এ সম্ভাব্য মেট্রিকের তালিকা (candidates) থাকে; যে মেট্রিক এরর দেয় সেটা বাদ পড়ে,
আর যেগুলো কাজ করল সেগুলো data/metrics_available.json এ লেখা থাকে। কিছুই কাজ না করলে সিস্টেম থামে না।
"""
from __future__ import annotations

import csv
import datetime as dt
import sys

import requests

from . import story_state
from .common import DATA, STORY, die, load_bible, load_config, log, read_json, secret, write_json
from .llm import generate_json

CSV_PATH = DATA / "insights.csv"
AVAIL = DATA / "metrics_available.json"
BASE = "https://graph.facebook.com"


def _fb(cfg):
    fb = cfg["facebook"]
    page_id, token = secret(fb["page_id_secret"]), secret(fb["token_secret"])
    if not page_id or not token:
        die("FB_PAGE_ID / FB_PAGE_TOKEN সেট করা নেই")
    return fb["graph_version"], page_id, token


def _get(url: str, params: dict) -> dict:
    r = requests.get(url, params=params, timeout=90)
    try:
        return r.json()
    except ValueError:
        return {"error": {"message": r.text[:200]}}


def _metric_value(resp: dict):
    try:
        v = resp["data"][0]["values"][0]["value"]
        return v if isinstance(v, (int, float)) else str(v)[:80]
    except (KeyError, IndexError, TypeError):
        return None


def list_reels(ver: str, page_id: str, token: str, limit: int) -> list[dict]:
    j = _get(f"{BASE}/{ver}/{page_id}/video_reels",
             {"access_token": token, "limit": limit, "fields": "id,description,created_time,updated_time,length"})
    if "error" in j:
        log(f"⚠  রিল তালিকা পাওয়া গেল না: {str(j['error'])[:200]}")
        return []
    return j.get("data", [])


def collect() -> None:
    cfg = load_config()
    ver, page_id, token = _fb(cfg)
    n = int(cfg["insights"]["fetch_last_n_videos"])
    cands = cfg["insights"]["video_metric_candidates"]
    avail = read_json(AVAIL, {"video": {}, "checked": None})
    reels = list_reels(ver, page_id, token, n)
    if not reels:
        log("কোনো রিল পাওয়া যায়নি (বা পারমিশন নেই); ইনসাইটস বাদ")
        return
    rows, ok_metrics = [], set()
    today = dt.date.today().isoformat()
    for rl in reels:
        row = {"date": today, "video_id": rl["id"], "created": rl.get("created_time", ""),
               "length": rl.get("length", ""), "desc": (rl.get("description") or "").replace("\n", " ")[:80]}
        for m in cands:
            if avail["video"].get(m) is False and avail.get("checked") == today[:7]:
                continue  # এই মাসে ইতিমধ্যে অচল প্রমাণিত
            resp = _get(f"{BASE}/{ver}/{rl['id']}/video_insights", {"metric": m, "access_token": token})
            val = _metric_value(resp)
            if val is None:
                if "error" in resp and avail["video"].get(m) is None:
                    avail["video"][m] = False
                continue
            row[m] = val
            ok_metrics.add(m)
            avail["video"][m] = True
        rows.append(row)
    avail["checked"] = today[:7]
    write_json(AVAIL, avail)
    log(f"📊 চালু মেট্রিক: {sorted(ok_metrics) or 'কোনোটাই না'}")
    fields = ["date", "video_id", "created", "length", "desc"] + sorted(ok_metrics)
    exists = CSV_PATH.exists()
    CSV_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(CSV_PATH, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        if not exists:
            w.writeheader()
        w.writerows(rows)
    log(f"💾 {len(rows)} টি রিলের তথ্য data/insights.csv তে জমা হলো")


# --------------------------------------------------------------------------- শেখা ----
def _latest_rows() -> list[dict]:
    if not CSV_PATH.exists():
        return []
    with open(CSV_PATH, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    latest: dict[str, dict] = {}
    for r in rows:  # প্রতিটি ভিডিওর সবচেয়ে নতুন সারি
        latest[r["video_id"]] = r
    return list(latest.values())


def _primary_metric(rows: list[dict]) -> str | None:
    for m in ("total_video_views", "blue_reels_play_count", "fb_reels_total_plays", "post_video_view_time"):
        if rows and m in rows[0] and any((r.get(m) or "") != "" for r in rows):
            return m
    return None


def learn() -> None:
    cfg, bible = load_config(), load_bible()
    st = story_state.load_state()
    rows = _latest_rows()
    if len(rows) < 5:
        log("এখনো পর্যাপ্ত ডেটা নেই (কমপক্ষে ৫টি ভিডিও চাই); শেখা বাদ")
        return
    pm = _primary_metric(rows)
    if not pm:
        log("কোনো ভিউ-মেট্রিক চালু নেই; শেখা বাদ")
        return

    def val(r):
        try:
            return float(r.get(pm) or 0)
        except ValueError:
            return 0.0

    rows.sort(key=val, reverse=True)
    by_id = {e.get("post_id"): e for e in st["episodes"]}
    table = []
    for r in rows[:30]:
        ep = by_id.get(r["video_id"], {})
        table.append(f"- views({pm})={val(r):.0f} | ep: {ep.get('title', r['desc'])} | summary: {ep.get('summary', '')[:100]}")
    system = ("You are the analytics editor of a Bengali family-story Facebook page. Output ONLY JSON: "
              '{"learnings_markdown": "..."} written in Bangla, max 12 short bullet lines: what story types, '
              "hooks, moods or lengths performed best/worst, and 3 concrete instructions for the next scripts.")
    user = "Episodes ranked by views (best first):\n" + "\n".join(table)
    data, provider = generate_json(cfg, system, user, lambda d: d["learnings_markdown"])
    if data:
        text = data["learnings_markdown"] if isinstance(data["learnings_markdown"], str) else "\n".join(map(str, data["learnings_markdown"]))
        note = f"(AI বিশ্লেষণ: {provider})"
    else:
        top, bottom = rows[:3], rows[-3:]
        fmt = lambda r: f"- {by_id.get(r['video_id'], {}).get('title', r['desc'])} ({val(r):.0f})"  # noqa: E731
        text = "সবচেয়ে ভালো চলা পর্ব:\n" + "\n".join(map(fmt, top)) + "\n\nসবচেয়ে কম চলা পর্ব:\n" + "\n".join(map(fmt, bottom))
        note = "(সাধারণ হিসাব; AI পাওয়া যায়নি)"
    stamp = dt.date.today().isoformat()
    (STORY / "learnings.md").write_text(f"# শেখা তথ্য, {stamp} {note}\n\n{text.strip()}\n", encoding="utf-8")
    log("🧠 story/learnings.md হালনাগাদ হলো")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "collect":
        collect()
    elif cmd == "learn":
        learn()
    else:
        die("ব্যবহার: python -m src.insights [collect|learn]")
