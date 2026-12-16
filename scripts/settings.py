#!/usr/bin/env python
"""settings.py - one place for the traveller's preferences (currency, country, party, filters).

Every script reads its defaults from here. Order of precedence:
    command-line flag  >  environment variable (FTP_<KEY>)  >  settings file  >  built-in default

Settings file: $FTP_SETTINGS, else ~/.config/free-travel-pricing/settings.json

First run: when no settings file exists and the script runs in an interactive
terminal, a short questionnaire runs once and saves the answers. When it is not
interactive (an AI agent, a cron job), nothing blocks: built-in defaults apply
and ONE notice line on stderr says how to set them.

CLI:
    python settings.py init                 # questionnaire (re-run any time)
    python settings.py show                 # current values and where each came from
    python settings.py set currency EUR     # change one value
    python settings.py set country DE
    python settings.py set home_airport FRA
    python settings.py reset                # delete the file (back to defaults)
"""
import json
import os
import sys

DEFAULTS = {
    # money and market
    "currency": "USD",          # ISO 4217 code for every price shown
    "country": "US",            # your OWN country (ISO 3166 alpha-2): picks the market prices
                                # and booking sites (Wego siteCode, Trivago country)
    "home_airport": "",         # IATA code used when a script needs an origin and none is given
    # party
    "adults": 1,
    "children": 0,
    "children_ages": [],        # needed by hotel searches when children > 0
    "rooms": 1,
    # flight preferences
    "cabin": "economy",         # economy | premium | business | first
    "max_stops": None,          # None = any
    "no_self_transfer": False,  # True = never show separate-ticket combos
    "direct_only": True,        # True = airline-direct fares only; False adds travel agencies (--agencies)
    "checked_bags": 0,          # >0 adds the bag fee per flight (Kiwi)
    # hotel preferences
    "min_review": 0.0,          # 0-10 guest score floor
    "min_stars": 0,
    "private_rooms": False,     # True = skip dorm beds, capsules and pods
    # sources (turn off any you do not want to call)
    "sources": {"google": True, "skiplagged": True, "wego": True, "kiwi": True, "trivago": True},
}

CHOICES = {"cabin": ("economy", "premium", "business", "first")}
_cache = {}


def path():
    return os.environ.get("FTP_SETTINGS") or os.path.join(
        os.path.expanduser("~"), ".config", "free-travel-pricing", "settings.json")


def _load_file():
    try:
        with open(path(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _coerce(key, raw):
    base = DEFAULTS.get(key)
    if raw is None or raw == "":
        return base if key not in ("max_stops",) else None
    if isinstance(raw, str):
        r = raw.strip()
        if key in ("currency", "country", "home_airport"):
            n = {"currency": 3, "country": 2, "home_airport": 3}[key]
            if not (len(r) == n and r.isalpha()):
                raise ValueError(f"{key} must be {n} letters (e.g. {'EUR' if n == 3 and key == 'currency' else 'DE' if n == 2 else 'FRA'})")
            return r.upper()
        if key == "max_stops":
            return None if r.lower() in ("", "any", "none") else int(r)
        if isinstance(base, bool):
            return r.lower() in ("1", "true", "yes", "y", "on")
        if isinstance(base, int):
            return int(r)
        if isinstance(base, float):
            return float(r)
        if isinstance(base, list):
            return [int(x) for x in r.replace(" ", "").split(",") if x]
        if key == "cabin" and r.lower() not in CHOICES["cabin"]:
            raise ValueError(f"cabin must be one of {CHOICES['cabin']}")
        return r.lower() if key == "cabin" else r
    return raw


class _Abort(Exception):
    """Input ended before the questionnaire finished: save nothing."""


def interactive():
    """True only for a real terminal on both stdin and stdout.

    isatty() alone is not enough on Windows: the NUL device reports True, so `script > NUL`
    (a common scheduler pattern) would start the questionnaire. Check for a real console handle.
    CI / FTP_NO_SETUP always count as non-interactive."""
    if os.environ.get("FTP_NO_SETUP") or os.environ.get("CI"):
        return False
    for stream in (sys.stdin, sys.stdout):
        try:
            if not stream or not stream.isatty():
                return False
            if os.name == "nt":
                import ctypes
                import msvcrt
                mode = ctypes.c_uint32()
                handle = msvcrt.get_osfhandle(stream.fileno())
                if not ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                    return False
        except (AttributeError, OSError, ValueError):
            return False
    return True


def load(quiet=False):
    """Merged settings dict. Runs the first-run questionnaire once if interactive."""
    if "s" in _cache:
        return _cache["s"]
    data = _load_file()
    warn = False
    if data is None and not os.environ.get("FTP_NO_SETUP"):
        if interactive():
            try:
                data = wizard()
            except (_Abort, KeyboardInterrupt):
                print("\nsetup cancelled; nothing saved (using defaults this run)", file=sys.stderr)
                data, warn = None, not quiet
        elif not quiet:
            warn = True
    if data and "trusted_only" in data and "direct_only" not in data:  # older settings file
        data = {**data, "direct_only": data["trusted_only"]}
    s = json.loads(json.dumps(DEFAULTS))
    src = {k: "default" for k in DEFAULTS}
    for k, v in (data or {}).items():
        if k in s:
            s[k] = {**s[k], **v} if isinstance(s[k], dict) and isinstance(v, dict) else v
            src[k] = "file"
    for k in DEFAULTS:
        env = os.environ.get("FTP_" + k.upper())
        if env is not None and not isinstance(DEFAULTS[k], dict):
            s[k] = _coerce(k, env)
            src[k] = "env"
    # FTP_SITE: older alias for FTP_COUNTRY
    if os.environ.get("FTP_SITE") and src["country"] != "env":
        s["country"], src["country"] = os.environ["FTP_SITE"].upper(), "env"
    s["_source"] = src
    if warn:
        print(f"free-travel-pricing: no settings file; using {s['currency']}, country {s['country']}, "
              f"{s['adults']} adult(s), {s['cabin']}. Save yours once: python3 scripts/settings.py init "
              "(or settings.py set currency EUR).", file=sys.stderr)
    _cache["s"] = s
    return s


def get(key, default=None):
    v = load().get(key)
    return default if v is None and default is not None else v


def cur(currency=None):
    """The currency to use: the one given, else the user's setting, else USD. Always upper-case."""
    c = (currency or "").strip().upper()
    if len(c) == 3 and c.isalpha():
        return c
    return (load(quiet=True).get("currency") or "USD").upper()


def fill_party(a):
    """Fill an argparse namespace's adults / children / cabin that were left as None from the settings,
    so every script prices the same party as best_fares.py. Returns the namespace."""
    s = None
    for key in ("adults", "children", "cabin"):
        if hasattr(a, key) and getattr(a, key) is None:
            s = s or load()
            setattr(a, key, s.get(key, DEFAULTS[key]))
    return a


def source_on(name):
    return bool(load()["sources"].get(name, True))


def save(data):
    p = path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    clean = {k: v for k, v in data.items() if k in DEFAULTS}
    with open(p, "w", encoding="utf-8") as f:
        json.dump(clean, f, indent=2)
    _cache.pop("s", None)
    return p


def _ask(prompt, key, current):
    if current is None:
        shown = "any"
    elif isinstance(current, bool):
        shown = "yes" if current else "no"
    elif isinstance(current, list):
        shown = ",".join(map(str, current))
    else:
        shown = current
    while True:
        try:
            raw = input(f"  {prompt} [{shown}]: ").strip()
        except EOFError:
            raise _Abort() from None
        if not raw:
            return current
        try:
            return _coerce(key, raw)
        except ValueError as e:
            print(f"    {e}")


def wizard():
    """Interactive first-run setup. Returns the saved dict."""
    cur = _load_file() or {}
    s = {**json.loads(json.dumps(DEFAULTS)), **cur}
    print("free-travel-pricing setup (Enter keeps the value in brackets; change later with settings.py)")
    s["currency"] = _ask("Currency for prices (e.g. USD, EUR, GBP, SGD, INR)", "currency", s["currency"])
    s["country"] = _ask("Your own country code - sets the market and booking sites (e.g. US, GB, DE, SG, IN)",
                        "country", s["country"])
    s["home_airport"] = _ask("Home airport IATA code (optional, e.g. JFK, LHR)", "home_airport", s["home_airport"])
    s["adults"] = _ask("Adults who usually travel", "adults", s["adults"])
    s["children"] = _ask("Children (2-17) who usually travel", "children", s["children"])
    if s["children"]:
        s["children_ages"] = _ask("Children's ages, comma-separated (hotels need them)", "children_ages",
                                  s["children_ages"])
    s["cabin"] = _ask("Cabin: economy, premium, business or first", "cabin", s["cabin"])
    s["no_self_transfer"] = _ask("Hide separate-ticket (self-transfer) combos? yes/no", "no_self_transfer",
                                 s["no_self_transfer"])
    s["direct_only"] = _ask("Show only fares sold by the airline itself (recommended; no = add travel agencies)? yes/no",
                            "direct_only", s["direct_only"])
    s["checked_bags"] = _ask("Checked bags per adult to price in (0 = none)", "checked_bags", s["checked_bags"])
    s["min_review"] = _ask("Hotels: lowest guest score to show, 0-10", "min_review", s["min_review"])
    s["private_rooms"] = _ask("Hotels: skip dorm beds and capsules? yes/no", "private_rooms", s["private_rooms"])
    p = save(s)
    print(f"Saved to {p}")
    return s


def _main(argv):
    cmd = argv[0] if argv else "show"
    if cmd == "init":
        if not interactive():
            print("init needs an interactive terminal. Use: settings.py set <key> <value>"); return 2
        try:
            wizard()
        except (_Abort, KeyboardInterrupt):
            print("\nsetup cancelled; nothing saved"); return 1
        return 0
    if cmd == "set" and len(argv) >= 3:
        key, val = argv[1], " ".join(argv[2:])
        data = _load_file() or {}
        if key.startswith("sources."):
            data.setdefault("sources", dict(DEFAULTS["sources"]))[key.split(".", 1)[1]] = _coerce("no_self_transfer", val)
        elif key in DEFAULTS:
            data[key] = _coerce(key, val)
        else:
            print(f"unknown key {key!r}; keys: {', '.join(DEFAULTS)}"); return 2
        print(f"{key} = {data.get(key, data.get('sources'))}  ->  {save(data)}"); return 0
    if cmd == "reset":
        try:
            os.remove(path()); print(f"removed {path()}")
        except OSError:
            print("no settings file")
        return 0
    if cmd == "show":
        os.environ["FTP_NO_SETUP"] = "1"
        s = load(quiet=True)
        print(f"settings file: {path()} ({'exists' if os.path.exists(path()) else 'not created yet'})")
        for k in DEFAULTS:
            print(f"  {k:17} = {json.dumps(s[k]):40} ({s['_source'][k]})")
        return 0
    print(__doc__); return 2


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
