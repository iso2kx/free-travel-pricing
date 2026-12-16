#!/usr/bin/env python
"""_common.py — shared helpers for the free-travel-pricing scripts.

Provides:
  - PYTHONPATH defence (drop foreign venv paths that shadow this interpreter's packages)
  - a tiny on-disk cache (cache_get / cache_set) keyed by an arbitrary tuple, with TTL
  - currency helpers (normalize_currency, fx_note) so multi-source output never mixes currencies
"""
import os
import sys
import json
import time
import random
import hashlib
import tempfile
import re


# ---- rate-limit hardening ---------------------------------------------------
# Google's internal flight endpoint silently returns 0 results / price=None when
# you fire queries too fast (verified: 3/6 rapid one-offs came back empty Jun 2026).
# Two defences, both used by fares() and any batch loop (discover, hub sweep):
#   1. throttle()  — a process-wide minimum gap between live API hits, so even
#      independent calls in a tight loop self-pace without each caller sleeping.
#   2. backoff()   — jittered exponential sleep for the retry loop, so N parallel
#      workers don't retry in lockstep (thundering herd) and re-trip the limiter.

_MIN_GAP_S = float(os.environ.get("FTP_MIN_GAP_S", "3.5"))  # min seconds between live hits
_last_hit = [0.0]  # mutable cell: monotonic timestamp of the last live API call


def throttle(min_gap=None):
    """Block until at least `min_gap` seconds have passed since the last live API
    hit (process-wide). Call immediately BEFORE a live fetch, not on cache hits.
    Override the gap globally via the FTP_MIN_GAP_S env var."""
    gap = _MIN_GAP_S if min_gap is None else float(min_gap)
    now = time.monotonic()
    wait = gap - (now - _last_hit[0])
    if wait > 0:
        time.sleep(wait)
    _last_hit[0] = time.monotonic()


def backoff(attempt, *, base=4.0, cap=30.0, jitter=0.4):
    """Sleep for a jittered exponential interval before retry `attempt` (0-indexed).
    base*2**attempt capped at `cap`, then +/- `jitter` fraction of random spread so
    concurrent workers desync. Returns the seconds slept (for logging/tests)."""
    raw = min(cap, base * (2 ** max(0, attempt)))
    delta = raw * jitter
    secs = max(0.0, raw + random.uniform(-delta, delta))
    time.sleep(secs)
    return secs


# ---- Google HTTP-200 ErrorResponse envelope detection -----------------------
# Google's GetShoppingResults sometimes answers a VALID request with HTTP 200
# whose wrb.fr row carries no data payload but a typed gRPC error:
#     [["wrb.fr",null,null,null,null,[13,null,
#       [["type.googleapis.com/travel.frontend.flights.ErrorResponse", ...]]]]]
# Because the HTTP status is 200, fli's retry never fires and its wire parser
# drops the row (row[2] isn't a str) -> search() returns None -> "No fares".
# That makes a TRANSIENT Google fault indistinguishable from a genuinely empty
# route, which silently produces WRONG travel advice ("this route has no
# flights" when it does). Upstream fix exists (punitarani/fli PR #201) but has
# been unmerged since 2026-06-15 and PyPI is still on 0.9.0, so we detect it
# ourselves by wrapping fli's wire parser. Verified against installed 0.9.0.

_ERR_MARKER = "travel.frontend.flights.ErrorResponse"

# ---- fli version pin ---------------------------------------------------------
# The engine is PINNED to fli 0.9.0 (checked 2026-12-11 against 0.11.1):
#  * 0.11 replaced the GetShoppingResults RPC with the public results page:
#    one long-haul route returned 17 rows vs 166 on 0.9.0, another 12 vs 60+, so the deep
#    buried budget fares this skill exists for are gone;
#  * 0.11 refuses multi-city outright (SearchUnsupportedError), which would
#    break multicity_prices.py;
#  * parse_first_wrb_payload (our error-envelope hook below) is no longer used.
# Explore (fli 0.11) runs from its own venv via explore.py; per-flight links
# are ported in gflink.py. Never `pip install -U flights` into this python.
FLI_PINNED = "0.9.0"


def check_fli_version():
    """Warn (stderr, once) when the installed fli is not the pinned version."""
    try:
        from importlib.metadata import version
        v = version("flights")
    except Exception:
        return None
    if v != FLI_PINNED:
        print(f"WARNING: fli {v} installed, engine pinned to {FLI_PINNED}. 0.11+ reads Google's thin "
              f"results page (fewer, dearer rows) and drops multi-city. Restore with: "
              f"python3 -m pip install flights=={FLI_PINNED}  (README.md, Known limits)",
              file=sys.stderr)
    return v

# Canonical gRPC status codes. Transient -> worth retrying; the rest are
# request errors that will fail identically forever, so fail fast instead of
# hammering Google with a request it will always reject.
_GRPC_TRANSIENT = {1: "CANCELLED", 2: "UNKNOWN", 4: "DEADLINE_EXCEEDED",
                   8: "RESOURCE_EXHAUSTED", 10: "ABORTED", 13: "INTERNAL",
                   14: "UNAVAILABLE"}
_GRPC_NAMES = {3: "INVALID_ARGUMENT", 5: "NOT_FOUND", 7: "PERMISSION_DENIED",
               16: "UNAUTHENTICATED", **_GRPC_TRANSIENT}


class SearchBackendError(RuntimeError):
    """Google returned a gRPC error envelope behind HTTP 200.

    `code` is the canonical gRPC status; `retryable` says whether backing off
    and retrying is worthwhile. Distinct from an empty result, which means the
    route genuinely has no flights.
    """

    def __init__(self, code, body_len=0):
        self.code = code
        self.name = _GRPC_NAMES.get(code, "UNKNOWN_%s" % code)
        self.retryable = code in _GRPC_TRANSIENT
        super().__init__(
            "Google returned gRPC %s (%s) behind HTTP 200 [%d bytes] — "
            "transient backend error, NOT an empty route."
            % (code, self.name, body_len))


def _wrb_error_code(body):
    """Return the gRPC status code if `body` is an error envelope, else None.

    Google emits at least TWO shapes for the same fault (both HTTP 200):
      1. verbose - carries a typed ErrorResponse payload (documented in fli PR #201):
         [["wrb.fr",null,null,null,null,[13,null,[["...ErrorResponse",...]]]]]
      2. bare    - just the status array, no marker (observed live 2026-07-28, 94 bytes):
         [["wrb.fr",null,null,null,null,[13]],["di",43],["af.httprm",...]]
    Detection therefore keys on the STRUCTURE (a wrb.fr row whose data slot is
    null and which carries a trailing status array), not on the marker string -
    matching only the marker misses shape 2 entirely.
    """
    if isinstance(body, bytes):
        try:
            body = body.decode("utf-8", "replace")
        except Exception:
            return None
    if not isinstance(body, str) or "wrb.fr" not in body:
        return None
    # Both shapes: "wrb.fr" followed by exactly 4 nulls then [<code>...
    m = re.search(r'"wrb\.fr"\s*(?:,\s*null){4}\s*,\s*\[\s*(\d+)', body)
    if m:
        return int(m.group(1))
    if _ERR_MARKER in body:
        return -1  # marker present but code unparsed - still an error, not empty
    return None


def install_fli_error_detection():
    """Wrap fli's wire parser so the HTTP-200 error envelope raises instead of
    silently decoding to None. Idempotent; safe if fli isn't importable."""
    check_fli_version()
    try:
        from fli.search import flights as _f
    except Exception:
        return False
    if getattr(_f, "_ftp_error_detection", False):
        return True
    _orig = _f.parse_first_wrb_payload

    def _wrapped(body):
        code = _wrb_error_code(body)
        if code is not None:
            raise SearchBackendError(code, len(body) if body else 0)
        return _orig(body)

    _f.parse_first_wrb_payload = _wrapped
    _f._ftp_error_detection = True
    return True


# ---- PYTHONPATH defence (import this FIRST in every script) -----------------
# PYTHONPATH entries containing one of these markers are dropped unless they belong to the running
# interpreter. Override with FTP_FOREIGN_PATH_MARKERS=a,b (empty = drop nothing).
_FOREIGN_DEFAULT = ""  # e.g. "some-agent/venv" to drop a parent process's venv from PYTHONPATH


def fix_path():
    """Remove foreign venv paths that shadow the running interpreter's own
    packages — but ONLY when they don't belong to the interpreter in use.

    Why: a parent process (an agent runtime, an IDE) can export a PYTHONPATH that points at its
    own venv. Packages compiled for that venv's Python then shadow this interpreter's packages
    (e.g. "No module named 'pydantic_core._pydantic_core'"). A path is kept when it belongs to
    the running interpreter (checked via sysconfig), so running FROM that venv still works.
    """
    if not os.environ.get("PYTHONPATH"):
        return

    def _norm(p):
        return os.path.normcase(os.path.abspath(p)).replace("\\", "/")

    # Every directory that legitimately belongs to THIS interpreter.
    own = set()
    try:
        import sysconfig
        for key in ("purelib", "platlib", "scripts", "data"):
            try:
                own.add(_norm(sysconfig.get_path(key)))
            except Exception:
                pass
    except Exception:
        pass
    own.add(_norm(os.path.dirname(os.path.dirname(sys.executable))))

    markers = [m for m in os.environ.get("FTP_FOREIGN_PATH_MARKERS", _FOREIGN_DEFAULT).split(",") if m]
    if not markers:
        return
    for p in list(sys.path):
        if not any(m in p.replace("\\", "/") for m in markers):
            continue
        np = _norm(p)
        # Keep it if the running interpreter actually lives there.
        if any(np == o or np.startswith(o + "/") or o.startswith(np + "/") for o in own):
            continue
        try:
            sys.path.remove(p)
        except ValueError:
            pass


# ---- tiny on-disk cache ----------------------------------------------------
CACHE_DIR = os.path.join(tempfile.gettempdir(), "ftp_cache")
DEFAULT_TTL = 3600  # 1 hour — fares/rates drift, but iterative planning is bursty


def _key_path(key):
    h = hashlib.sha1(json.dumps(key, sort_keys=True, default=str).encode()).hexdigest()[:20]
    return os.path.join(CACHE_DIR, h + ".json")


def cache_get(key, ttl=DEFAULT_TTL):
    """Return cached value for `key` if present and younger than `ttl` seconds, else None.
    Set ttl=0 to bypass (always miss)."""
    if ttl <= 0:
        return None
    path = _key_path(key)
    try:
        with open(path, "r", encoding="utf-8") as f:
            blob = json.load(f)
        if time.time() - blob["ts"] <= ttl:
            return blob["val"]
    except (OSError, ValueError, KeyError):
        pass
    return None


def cache_set(key, val):
    """Store `val` under `key`. Best-effort; failures are silent."""
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(_key_path(key), "w", encoding="utf-8") as f:
            json.dump({"ts": time.time(), "val": val}, f, ensure_ascii=False, default=str)
    except OSError:
        pass


def cache_clear():
    """Wipe the whole cache dir. Returns count removed."""
    n = 0
    try:
        for fn in os.listdir(CACHE_DIR):
            if fn.endswith(".json"):
                os.remove(os.path.join(CACHE_DIR, fn))
                n += 1
    except OSError:
        pass
    return n


# ---- currency helpers ------------------------------------------------------
# Approximate static rates (per 1 unit -> USD), only for the *note* when live FX is unavailable.
# Real prices always come back in the requested currency from each provider.
_FALLBACK_TO_USD = {
    "USD": 1.0, "EUR": 1.08, "GBP": 1.27, "SGD": 0.74,
    "AUD": 0.66, "JPY": 0.0067, "HKD": 0.13, "MYR": 0.22,
}


# fli 0.9.0's Airline enum carries stale or wrong display names for some passenger carriers
# (LH is "Lufthansa Cargo", AZ is the defunct "Alitalia"). Codes stay as they are; only labels change.
_AIRLINE_NAME_FIX = {"LH": "Lufthansa", "AZ": "ITA Airways"}


def airline_name(airline):
    """Display name for a fli Airline enum member (or a bare IATA code)."""
    code = getattr(airline, "name", str(airline)).lstrip("_")
    return _AIRLINE_NAME_FIX.get(code) or getattr(airline, "value", code)


def normalize_currency(code, default=None):
    """Uppercase + validate a 3-letter currency code. Empty -> the default, else the user's
    settings currency (settings.py), else USD."""
    if not code:
        if default:
            return default
        try:
            import settings as _s
            return _s.get("currency") or "USD"
        except Exception:
            return "USD"
    code = code.strip().upper()
    return code if len(code) == 3 and code.isalpha() else (default or normalize_currency(None))


def fx_note(currency):
    """One-line note naming the currency in play (rough USD anchor), so multi-source
    summaries never silently mix units."""
    currency = normalize_currency(currency)
    rate = _FALLBACK_TO_USD.get(currency)
    if rate and currency != "USD":
        return f"All prices in {currency} (~US${rate:.2f} per {currency}, approx)."
    return f"All prices in {currency}."
