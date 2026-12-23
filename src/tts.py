"""প্রতিটি সংলাপের অডিও: আসল ভয়েস ব্যাংক → ElevenLabs ক্লোন → edge-tts → নীরব (শেষ ভরসা)।

ভয়েস ব্যাংকের নিয়ম:
  voices/<চরিত্র>/<ক্লিপ-আইডি>.wav (বা mp3/m4a/ogg)      যেমন voices/farha/laugh_1.wav
  voices/<চরিত্র>/clips.json  (ঐচ্ছিক)   {"laugh_1": "হাসি", "cry_1": "কান্না"}  ← AI কে বুঝতে সাহায্য করে
  voices/<চরিত্র>/lines.json  (ঐচ্ছিক)   {"উফ্‌ আরে বাবা!": "uff_arebaba.wav"}  ← হুবহু এই লাইন এলে এই ক্লিপই বাজবে
"""
from __future__ import annotations

import asyncio
import os
import pathlib

import requests

from .common import ROOT, log, media_duration, read_json, run_cmd, secret

VOICES = ROOT / "voices"
AUDIO_EXT = (".wav", ".mp3", ".m4a", ".ogg", ".opus", ".aac", ".flac")
SR = 44100


# ---------------------------------------------------------------- ভয়েস ব্যাংক ----
def _bank_dir(speaker: str) -> pathlib.Path:
    return VOICES / speaker


def _find_clip(speaker: str, clip_id: str) -> pathlib.Path | None:
    d = _bank_dir(speaker)
    if not d.exists() or not clip_id:
        return None
    for ext in AUDIO_EXT:
        p = d / f"{clip_id}{ext}"
        if p.exists():
            return p
    # ফাইলের পুরো নাম দিলেও চলবে
    p = d / clip_id
    return p if p.exists() else None


def list_clips_for_prompt(bible: dict) -> str:
    rows = []
    for cid in bible["characters"]:
        d = _bank_dir(cid)
        if not d.exists():
            continue
        notes = read_json(d / "clips.json", {})
        for f in sorted(d.iterdir()):
            if f.suffix.lower() in AUDIO_EXT:
                rows.append(f"  - speaker={cid} clip={f.stem} ({notes.get(f.stem, 'বর্ণনা নেই')})")
    return "\n".join(rows)


def _bank_exact_line(speaker: str, text: str) -> pathlib.Path | None:
    lines = read_json(_bank_dir(speaker) / "lines.json", {})
    fname = lines.get(text.strip())
    if not fname:
        return None
    p = _bank_dir(speaker) / fname
    return p if p.exists() else None


# -------------------------------------------------------------------- রূপান্তর ----
def to_wav(src: pathlib.Path, dst: pathlib.Path) -> pathlib.Path:
    """যেকোনো ফরম্যাট → 44.1kHz মনো WAV, শুরু-শেষের নীরবতা ছাঁটা, ভলিউম সমান।"""
    af = (
        "silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.05,"
        "areverse,silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.05,areverse,"
        "loudnorm=I=-18:TP=-1.5:LRA=11"
    )
    run_cmd(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-ac", "1", "-ar", str(SR), "-af", af, str(dst)])
    return dst


def make_silence(dst: pathlib.Path, seconds: float) -> pathlib.Path:
    run_cmd(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
             f"anullsrc=r={SR}:cl=mono", "-t", f"{seconds:.2f}", str(dst)])
    return dst


# ---------------------------------------------------------------- প্রোভাইডার ----
def _elevenlabs(cfg: dict, bible: dict, speaker: str, text: str, raw: pathlib.Path) -> bool:
    key = secret(cfg["tts"]["elevenlabs"]["secret"])
    voice_id = bible["characters"][speaker].get("voice_provider_hint", {}).get("elevenlabs_voice_id", "")
    if not key or not voice_id:
        return False
    url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}?output_format=mp3_44100_128"
    r = requests.post(url, headers={"xi-api-key": key, "Content-Type": "application/json"},
                      json={"text": text, "model_id": cfg["tts"]["elevenlabs"]["model"]}, timeout=120)
    if r.status_code != 200:
        raise RuntimeError(f"elevenlabs HTTP {r.status_code}: {r.text[:200]}")
    raw.write_bytes(r.content)
    return True


def _edge_tts(cfg: dict, bible: dict, speaker: str, text: str, raw: pathlib.Path) -> bool:
    try:
        import edge_tts  # noqa: PLC0415
    except ImportError:
        return False
    hint = bible["characters"][speaker].get("voice_provider_hint", {})
    voice = hint.get("edge_tts") or cfg["tts"]["edge_tts"]["default_voice"]
    kw = {}
    if hint.get("edge_rate"):
        kw["rate"] = str(hint["edge_rate"])     # যেমন "+10%" বা "-12%"
    if hint.get("edge_pitch"):
        kw["pitch"] = str(hint["edge_pitch"])   # যেমন "+25Hz" বা "-15Hz"

    async def go():
        await edge_tts.Communicate(text, voice, **kw).save(str(raw))

    asyncio.run(go())
    return raw.exists() and raw.stat().st_size > 500


# -------------------------------------------------------------------- মূল ফাংশন ----
def synthesize_line(cfg: dict, bible: dict, speaker: str, text: str, clip_id: str | None,
                    work: pathlib.Path, idx: int, silent_seconds: float) -> dict:
    """ফেরত: {'wav': path, 'provider': str, 'seconds': float}"""
    work.mkdir(parents=True, exist_ok=True)
    dst = work / f"line_{idx:03d}.wav"
    raw = work / f"line_{idx:03d}.raw"

    if os.environ.get("TTS_FAKE"):  # শুধু পরীক্ষার জন্য: কথার মতো ওঠানামা করা শব্দ
        secs = max(1.0, silent_seconds)
        run_cmd(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                 f"sine=frequency=200:sample_rate={SR}:duration={secs:.2f},tremolo=f=4.5:d=0.95",
                 "-ac", "1", str(dst)])
        return {"wav": dst, "provider": "fake", "seconds": media_duration(dst)}

    for provider in cfg["tts_order"]:
        try:
            if provider == "voice_bank":
                src = _find_clip(speaker, clip_id) if clip_id else None
                src = src or _bank_exact_line(speaker, text)
                if not src:
                    continue
                to_wav(src, dst)
            elif provider == "elevenlabs":
                if not _elevenlabs(cfg, bible, speaker, text, raw):
                    continue
                to_wav(raw, dst)
            elif provider == "edge_tts":
                if not _edge_tts(cfg, bible, speaker, text, raw):
                    continue
                to_wav(raw, dst)
            elif provider == "silent":
                make_silence(dst, silent_seconds)
            else:
                continue
            secs = media_duration(dst)
            if secs < 0.2:
                raise RuntimeError("অডিও প্রায় খালি")
            log(f"🔊 [{speaker}] {provider} → {secs:.1f}s")
            return {"wav": dst, "provider": provider, "seconds": secs}
        except Exception as e:  # noqa: BLE001
            log(f"⚠  tts {provider} ব্যর্থ ({speaker}): {str(e)[:200]}")
    make_silence(dst, silent_seconds)
    return {"wav": dst, "provider": "silent", "seconds": silent_seconds}
