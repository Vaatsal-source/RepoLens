"""Shared Gemini client factory and a retry helper (exponential backoff with jitter)."""
import os
import random
import time

from google import genai
from google.genai import types

from core import config


class QuotaExhausted(Exception):
    """Gemini kept answering 429 / RESOURCE_EXHAUSTED after all retries."""


class LLMUnavailable(Exception):
    """Gemini kept failing with a transient error (5xx, timeouts) after all retries."""


_TRANSIENT_CODES = {429, 500, 502, 503, 504}


def is_quota_error(exc: Exception) -> bool:
    return getattr(exc, "code", None) == 429 or "RESOURCE_EXHAUSTED" in str(exc) or " 429 " in f" {exc} "


def is_transient(exc: Exception) -> bool:
    code = getattr(exc, "code", None)
    if isinstance(code, int):
        return code in _TRANSIENT_CODES
    text = str(exc)
    if "RESOURCE_EXHAUSTED" in text or "UNAVAILABLE" in text or "DEADLINE_EXCEEDED" in text:
        return True
    return type(exc).__name__ in {"ConnectError", "ReadTimeout", "ConnectTimeout", "RemoteProtocolError", "TimeoutException"}


def make_client() -> genai.Client:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise ValueError("GEMINI_API_KEY is missing from your .env file!")
    options = types.HttpOptions(base_url=config.GEMINI_BASE_URL, timeout=45_000) if config.GEMINI_BASE_URL else types.HttpOptions(timeout=45_000)
    return genai.Client(api_key=api_key, http_options=options)


def with_backoff(fn, *, retries=3, base=1.0, cap=20.0, deadline=None, sleep=time.sleep):
    """Call fn(); on a transient error wait base*2^n (half fixed, half random jitter) and retry.

    deadline is a time.monotonic() value; we never sleep past it. Raises QuotaExhausted for persistent
    429s and LLMUnavailable for other persistent transient failures. Non-transient errors propagate.
    """
    attempt = 0
    while True:
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 - classified below
            if not is_transient(exc):
                raise
            attempt += 1
            delay = min(cap, base * 2 ** (attempt - 1))
            delay = delay / 2 + random.uniform(0, delay / 2)
            out_of_time = deadline is not None and time.monotonic() + delay > deadline
            if attempt > retries or out_of_time:
                error = QuotaExhausted if is_quota_error(exc) else LLMUnavailable
                raise error(str(exc)[:300]) from exc
            print(f"Transient Gemini error ({type(exc).__name__}); retry {attempt}/{retries} in {delay:.1f}s")
            sleep(delay)
