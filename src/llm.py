"""একাধিক AI লেখক, একটা ফেল করলে পরেরটা।

সমর্থিত: gemini, groq, openrouter। শেষে 'reserve' মানে আগে থেকে লেখা মজুদ এপিসোড (script_gen.py দেখে)।
কোনো প্রোভাইডারের key না থাকলে সেটা চুপচাপ বাদ যায়।
"""
from __future__ import annotations

import json
import re
import time
from typing import Callable

import requests

from .common import log, secret


class LLMError(Exception):
    pass


def extract_json(text: str):
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    a, b = text.find("{"), text.rfind("}")
    if a != -1 and b > a:
        return json.loads(text[a:b + 1])
    raise LLMError("উত্তরে বৈধ JSON পাওয়া যায়নি")


def _call_gemini(model: str, system: str, user: str, key: str, temperature: float) -> str:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        "generationConfig": {"temperature": temperature, "responseMimeType": "application/json"},
    }
    r = requests.post(url, headers={"x-goog-api-key": key, "Content-Type": "application/json"},
                      json=body, timeout=180)
    if r.status_code != 200:
        raise LLMError(f"gemini {model} HTTP {r.status_code}: {r.text[:300]}")
    try:
        return r.json()["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError) as e:
        raise LLMError(f"gemini উত্তরের গঠন অচেনা: {str(r.json())[:300]}") from e


def _call_openai_compat(base: str, model: str, system: str, user: str, key: str,
                        temperature: float, extra_headers: dict | None = None) -> str:
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    headers.update(extra_headers or {})
    body = {
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": temperature,
        "response_format": {"type": "json_object"},
    }
    r = requests.post(f"{base}/chat/completions", headers=headers, json=body, timeout=180)
    if r.status_code != 200:
        raise LLMError(f"{base} {model} HTTP {r.status_code}: {r.text[:300]}")
    try:
        return r.json()["choices"][0]["message"]["content"]
    except (KeyError, IndexError) as e:
        raise LLMError(f"{base} উত্তরের গঠন অচেনা: {str(r.json())[:300]}") from e


def _call(provider: str, model: str, system: str, user: str, key: str, temperature: float) -> str:
    if provider == "gemini":
        return _call_gemini(model, system, user, key, temperature)
    if provider == "groq":
        return _call_openai_compat("https://api.groq.com/openai/v1", model, system, user, key, temperature)
    if provider == "openrouter":
        return _call_openai_compat("https://openrouter.ai/api/v1", model, system, user, key, temperature,
                                   {"X-Title": "ai-page-automation"})
    raise LLMError(f"অজানা প্রোভাইডার: {provider}")


def generate_json(cfg: dict, system: str, user: str,
                  validator: Callable[[dict], None] | None = None):
    """(data, 'provider:model') অথবা (None, None) ফেরত দেয়। রিজার্ভ হ্যান্ডেল করে কলকারী।"""
    llm_cfg = cfg["llm"]
    temperature = float(llm_cfg.get("temperature", 0.9))
    attempts = int(llm_cfg.get("max_attempts_per_model", 2))
    for provider in cfg["llm_order"]:
        if provider == "reserve":
            break
        pcfg = llm_cfg.get(provider)
        if not pcfg:
            continue
        key = secret(pcfg["secret"])
        if not key:
            log(f"⏭  {provider}: key নেই ({pcfg['secret']}), বাদ")
            continue
        for model in pcfg["models"]:
            for attempt in range(1, attempts + 1):
                try:
                    log(f"🧠 {provider}:{model} (চেষ্টা {attempt})")
                    text = _call(provider, model, system, user, key, temperature)
                    data = extract_json(text)
                    if validator:
                        validator(data)
                    return data, f"{provider}:{model}"
                except Exception as e:  # noqa: BLE001 - সব ব্যর্থতাই পরের ধাপে যাবে
                    log(f"⚠  {provider}:{model} ব্যর্থ: {str(e)[:240]}")
                    msg = str(e)
                    if "429" in msg or "RESOURCE_EXHAUSTED" in msg:
                        break  # কোটা শেষ, একই মডেলে আবার নয়
                    time.sleep(2)
    return None, None
