"""Per-flight Google Flights booking links (no network).

Ported from fli 0.11.1 (MIT, punitarani/fli, `fli/search/_proto.py`
build_tfs_token): the `tfs` token names the exact flights, so the link opens
Google's booking page for THAT itinerary with its seller list, instead of a
route search the user must filter by hand. Deterministic: same flights, same URL.

Installed fli is 0.9.0, which lacks this; the port keeps our engine pinned
(README.md, Known limits). Golden values in test_gflink.py were
produced by fli 0.11.1 itself on 2026-12-11.

    from gflink import booking_url
    booking_url([("JFK", "2027-03-10", "LHR", "BA", "112")], currency="USD")
    booking_url(out_legs, ret_legs=back_legs, adults=2, cabin="business")
"""
import base64
import re

_MAX_U64 = (1 << 64) - 1
_CABIN = {"economy": 1, "premium": 2, "business": 3, "first": 4}


def _varint(v):
    out = bytearray()
    while True:
        b, v = v & 0x7F, v >> 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _ld(field, payload):
    return _varint((field << 3) | 2) + _varint(len(payload)) + payload


def _vf(field, value):
    return _varint(field << 3) + _varint(value)


def _segment(legs):
    """legs: [(origin, dep_date, dest, airline, number), ...] for one direction."""
    body = _ld(2, legs[0][1].encode())
    for o, d, a, al, n in legs:
        body += _ld(4, _ld(1, o.encode()) + _ld(2, d.encode()) + _ld(3, a.encode())
                    + _ld(5, al.encode()) + _ld(6, str(n).encode()))
    body += _ld(13, _vf(1, 1) + _ld(2, legs[0][0].encode()))
    body += _ld(14, _vf(1, 1) + _ld(2, legs[-1][2].encode()))
    return _ld(3, body)


def tfs_token(out_legs, ret_legs=None, *, adults=1, children=0, cabin="economy"):
    if not out_legs:
        raise ValueError("out_legs must be non-empty")
    payload = _vf(1, 28) + _vf(2, 2) + _segment(out_legs)
    if ret_legs:
        payload += _segment(ret_legs)
    for kind in [1] * adults + [2] * children:
        payload += _vf(8, kind)
    payload += _vf(9, _CABIN.get(cabin, 1)) + _vf(14, 1)
    payload += _ld(16, _vf(1, _MAX_U64))
    payload += _vf(19, 1 if ret_legs else 2)
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def booking_url(out_legs, ret_legs=None, *, currency=None, **kw):
    url = "https://www.google.com/travel/flights/booking?tfs=" + tfs_token(out_legs, ret_legs, **kw)
    return url + (f"&curr={currency.upper()}" if currency else "")


def legs_from_row(row):
    """Build legs from a flight_prices.fares() one-way row (needs flight_numbers + leg_route)."""
    route = row.get("leg_route")
    if not route:
        return None
    legs = []
    for fn, (o, d, a) in zip(row["flight_numbers"], route):
        m = re.match(r"([A-Z0-9]{2})(\d+)", fn)
        if not m:
            return None
        legs.append((o, d, a, m.group(1), m.group(2)))
    return legs
