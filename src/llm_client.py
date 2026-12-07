"""OpenAI-compatible non-streaming HTTP call; no SDK-internal retries."""
import json
import os
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import requests
from dotenv import load_dotenv

from config import PROJECT_DIR


def settings(previous, temperature, max_tokens):
    path = PROJECT_DIR / ".env"
    path = path / ".env" if path.is_dir() else path
    if path.is_file():
        load_dotenv(path, override=False, interpolate=False)
    base = os.getenv("LLM_BASE_URL", previous.get("base_url", "https://api.deepseek.com")).rstrip("/")
    model = os.getenv("LLM_MODEL", previous.get("model", "deepseek-chat"))
    parsed = urlsplit(base)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("LLM_BASE_URL 必须为不含凭据或查询串的 HTTPS 服务地址")
    params = dict(base_url=base, model=model, temperature=previous.get("temperature", 0.0)
                  if temperature is None else temperature, max_tokens=previous.get("max_tokens", 3000)
                  if max_tokens is None else max_tokens, response_format={"type":"json_object"})
    if not model.strip() or not 0 <= params["temperature"] <= 2 or params["max_tokens"] <= 0:
        raise ValueError("请检查模型名、temperature 和 max_tokens")
    return params


def retry_after(value):
    if not value:
        return 0
    try:
        return max(0, float(value))
    except ValueError:
        try:
            return max(0, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            return 0


def complete(session, params, messages, key):
    payload = {k:v for k,v in params.items() if k != "base_url"}
    start = time.monotonic()
    record = dict(raw_response=None, usage={}, retry_after=0, retryable=False)
    try:
        response = session.post(params["base_url"] + "/chat/completions",
                                headers={"Authorization": "Bearer " + key},
                                json=dict(payload, messages=messages), timeout=(15, 120),
                                allow_redirects=False)
        code = response.status_code
        record.update(http_status=code, retryable=code in (408, 409, 425, 429) or code >= 500,
                      retry_after=retry_after(response.headers.get("Retry-After")))
        raw = response.text.replace(key, "[REDACTED]")
        if code != 200:
            record.update(error=f"HTTP {code}", raw_response=raw)
        else:
            try:
                body = json.loads(raw)
                record["raw_response"] = body
                record["usage"] = body.get("usage") or {}
                choice = body["choices"][0]
                record["content"] = choice["message"]["content"]
                record["finish_reason"] = choice.get("finish_reason")
            except (ValueError, TypeError, IndexError, KeyError, AttributeError):
                record.update(error="invalid response envelope", raw_response=raw, retryable=True)
    except requests.RequestException as e:
        record.update(error=type(e).__name__, retryable=True)
    record["elapsed_s"] = round(time.monotonic() - start, 4)
    return record


