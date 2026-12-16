"""Unit tests for the HTTP-200 gRPC ErrorResponse detection (fli PR #201 issue).

Uses synthetic payloads shaped like Google's real responses - no live API.
Run: python scripts/test_error_envelope.py
"""
import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import _wrb_error_code, SearchBackendError, install_fli_error_detection

FAILED = []

def check(name, cond, detail=""):
    print(("  PASS  " if cond else "  FAIL  ") + name + (("  -> " + detail) if detail and not cond else ""))
    if not cond:
        FAILED.append(name)

# --- the real error envelope shape from PR #201 ---
ERR = (')]}\'\n\n360\n[["wrb.fr",null,null,null,null,[13,null,'
       '[["type.googleapis.com/travel.frontend.flights.ErrorResponse",'
       '"CAESBwgBEgNhYmM="]]]]]')

# --- a normal success chunk: inner JSON as a STRING in row[2] ---
inner = json.dumps([None, None, [[["fake-flight-data"]]], None])
OK = ')]}\'\n\n120\n' + json.dumps([["wrb.fr", None, inner]])

# --- a genuine empty result: valid success shape, no flights ---
EMPTY_INNER = json.dumps([None, None, [[]], None])
EMPTY = ')]}\'\n\n80\n' + json.dumps([["wrb.fr", None, EMPTY_INNER]])

print("\n_wrb_error_code detection:")
check("error envelope -> code 13", _wrb_error_code(ERR) == 13, repr(_wrb_error_code(ERR)))
check("success chunk -> None", _wrb_error_code(OK) is None, repr(_wrb_error_code(OK)))
check("genuine empty -> None", _wrb_error_code(EMPTY) is None, repr(_wrb_error_code(EMPTY)))
check("bytes input handled", _wrb_error_code(ERR.encode()) == 13)
check("empty string -> None", _wrb_error_code("") is None)
check("None input -> None", _wrb_error_code(None) is None)

# --- REGRESSION: the BARE envelope shape captured live 2026-07-28 (94 bytes).
# No ErrorResponse marker at all. Marker-based detection MISSED this and
# reported a busy route as "no flights" while it had live fares.
BARE = (')]}\'\n\n[["wrb.fr",null,null,null,null,[13]],["di",43],'
        '["af.httprm",42,"1234567890123456789",7]]')
print("\nBare envelope (live regression, no marker):")
check("bare envelope -> code 13", _wrb_error_code(BARE) == 13, repr(_wrb_error_code(BARE)))
check("bare envelope has no marker", "ErrorResponse" not in BARE)
BARE14 = BARE.replace("[13]", "[14]")
check("bare envelope code 14", _wrb_error_code(BARE14) == 14, repr(_wrb_error_code(BARE14)))

print("\nOther gRPC codes:")
for code, retry in [(14, True), (8, True), (3, False), (5, False), (16, False)]:
    body = ERR.replace("[13,null,", "[%d,null," % code)
    got = _wrb_error_code(body)
    check("code %d parsed" % code, got == code, repr(got))
    e = SearchBackendError(code)
    check("code %d retryable=%s" % (code, retry), e.retryable == retry, str(e.retryable))

print("\nSearchBackendError semantics:")
e = SearchBackendError(13, 360)
check("code 13 is INTERNAL", e.name == "INTERNAL", e.name)
check("code 13 retryable", e.retryable is True)
check("message says NOT empty route", "NOT an empty route" in str(e), str(e))
check("is an Exception", isinstance(e, Exception))

print("\nMonkeypatch installation:")
ok = install_fli_error_detection()
check("install returns True", ok is True)
check("install is idempotent", install_fli_error_detection() is True)

from fli.search import flights as _f
check("parser is wrapped", getattr(_f, "_ftp_error_detection", False) is True)

# The wrapped parser must RAISE on the envelope...
try:
    _f.parse_first_wrb_payload(ERR)
    check("wrapped parser raises on envelope", False, "no exception raised")
except SearchBackendError as ex:
    check("wrapped parser raises on envelope", ex.code == 13, "code=%s" % ex.code)
except Exception as ex:
    check("wrapped parser raises on envelope", False, "wrong type: %r" % ex)

# ...and stay transparent for a genuine empty response (returns, no raise).
try:
    _f.parse_first_wrb_payload(EMPTY)
    check("genuine empty does NOT raise", True)
except SearchBackendError:
    check("genuine empty does NOT raise", False, "raised on a valid empty result")

print("\n" + ("ALL TESTS PASSED" if not FAILED else "FAILURES: %s" % FAILED))
sys.exit(1 if FAILED else 0)
