"""Offline tests for hotel_verify's fee (all-in total) helpers.

No network, no browser. Run:  py -3.13 -B test_hotel_fees.py
Prints ALL TESTS PASSED and exits 0, or exits 1 on the first failure.
"""
import contextlib
import io
import json
import os
import sys
import traceback

os.environ.setdefault("FTP_NO_SETUP", "1")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hotel_verify as hv  # noqa: E402
import _common  # noqa: E402


@contextlib.contextmanager
def _patched(obj, **attrs):
    """Temporarily replace attributes on a module/object."""
    old = {k: getattr(obj, k) for k in attrs}
    for k, v in attrs.items():
        setattr(obj, k, v)
    try:
        yield
    finally:
        for k, v in old.items():
            setattr(obj, k, v)


def _layer(total=None, prepay=None, at_hotel=None):
    """Trip.com roomInfo[0].priceInfoLayer, same shape as the live payload."""
    lay = {"titleInfo": {"title": "Price Details"}}
    if prepay is not None:
        lay["payInfo"] = {"total": {"title": "Prepay Online", "content": prepay}}
    if at_hotel is not None:
        items, due = at_hotel
        lay["payAtHotel"] = {"items": [{"title": t, "content": c} for t, c in items],
                             "total": {"title": "Extra Charges (Due at Hotel)", "content": due}}
    if total is not None:
        lay["total"] = {"content": total}
    return lay


def test_money():
    m = hv._money
    assert m("$248.39") == 248.39 and m("$1,234.79") == 1234.79 and m("EUR 1,234") == 1234.0
    assert m("€24.00") == 24.0 and m("$607.") == 607.0
    # a lone comma / dot is not a number (the old regex matched "," and float("") raised)
    assert m(",") is None and m("€.") is None and m("") is None and m(None) is None and m("n/a") is None
    # decimal-comma forms are read right when they are unambiguous
    assert m("248,39 €") == 248.39 and m("1.234,56 €") == 1234.56 and m("1.234.567") == 1234567.0
    # Trip.com is always asked for an English locale, so "," there is a thousands separator
    assert hv._locale().startswith("en-"), hv._locale()
    for cc in ("PT", "DE", "FR", "GB", "SG", "US"):
        assert hv._locale(cc).startswith("en-"), (cc, hv._locale(cc))


def test_trip_fees():
    # Circus Circus, Las Vegas 2027-04-14..17 (live, 18 Dec 2026)
    room = {"priceInfoLayer": _layer("$248.39", "$95.33", ([("Resort fee", "$153.06")], "$153.06"))}
    assert hv._trip_fees(room) == (248.39, 153.06, ["Resort fee"]), hv._trip_fees(room)
    # two fee items, thousands separator
    room = {"priceInfoLayer": _layer("$1,234.79", "$1,122.95",
                                     ([("Other taxes", "$12.87"), ("Resort fee", "$98.97")], "$111.84"))}
    assert hv._trip_fees(room) == (1234.79, 111.84, ["Other taxes", "Resort fee"]), hv._trip_fees(room)
    # no payAtHotel: everything is prepaid; the layer has no "total" at all, only payInfo
    room = {"priceInfoLayer": _layer(prepay="$285.32")}
    assert hv._trip_fees(room) == (285.32, None, []), hv._trip_fees(room)
    # payAtHotel present but no layer total: total = prepay + due
    room = {"priceInfoLayer": _layer(prepay="€135.56", at_hotel=([("Other taxes", "€24.00")], "€24.00"))}
    tot, due, items = hv._trip_fees(room)
    assert abs(tot - 159.56) < 1e-9 and due == 24.0 and items == ["Other taxes"], (tot, due, items)
    # nothing at all
    assert hv._trip_fees({}) == (None, None, []), hv._trip_fees({})
    # a malformed amount does not raise
    assert hv._trip_fees({"priceInfoLayer": _layer(total=",")}) == (None, None, [])


def _agoda_room(book_incl, base_all_incl, book_excl=None):
    lo = {"basePrice": {"exclusive": book_excl, "allInclusive": base_all_incl}}
    return {"pricing": [{"currency": "USD", "price": {
        "perBook": {"exclusive": {"display": book_excl}, "inclusive": {"display": book_incl}},
        "perRoomPerNight": {"exclusive": {"display": 23.77, "loyaltyOfferSummary": lo},
                            "inclusive": {"display": 77.97, "loyaltyOfferSummary": lo}}}}]}


def test_agoda_fees():
    # Circus Circus (live): 233.92 all-in, 80.86 room+taxes -> 153.06 resort fee
    assert hv._agoda_fees(_agoda_room(233.92, 80.86, 71.32)) == 153.06
    # Lisbon (live): easyHotel 237.48 vs 231.48 -> 6.00 city tax
    assert hv._agoda_fees(_agoda_room(237.48, 231.48, 220.0)) == 6.0
    # no fee: Four Queens 254.30 == 254.30
    assert hv._agoda_fees(_agoda_room(254.30, 254.30, 225.05)) is None
    # a gap of 1 or less is rounding noise, not a fee
    assert hv._agoda_fees(_agoda_room(100.50, 100.00)) is None
    # missing fields
    assert hv._agoda_fees({}) is None
    assert hv._agoda_fees({"pricing": [{"price": {"perBook": {"inclusive": {"display": 99.0}}}}]}) is None
    # _agoda_fee_parts tells "no fee" (computable) from "cannot tell"
    assert hv._agoda_fee_parts(_agoda_room(254.30, 254.30)) == (None, True)
    assert hv._agoda_fee_parts({}) == (None, False)
    assert hv._agoda_fee_parts(_agoda_room(233.92, 80.86)) == (153.06, True)


def test_tripcom_rows_all_in():
    hotel = {
        "hotelInfo": {"summary": {"hotelId": 2027},
                      "nameInfo": {"name": "Circus Circus Hotel, Casino & Theme Park"},
                      "commentInfo": {"commentScore": "8.1", "commenterNumber": "1,234 reviews"},
                      "positionInfo": {"positionDescs": ["The Strip"]}},
        "roomInfo": [{
            "summary": {"physicsName": "Run Of House"},
            "priceInfo": {"price": 32, "priceExplanation": "Total price: $248\n1 room × 3 nights incl. taxes & fees"},
            "priceInfoLayer": _layer("$248.39", "$95.33", ([("Resort fee", "$153.06")], "$153.06")),
        }],
    }
    raw = hv._tripcom_rows([hotel], 3, "USD")
    assert len(raw) == 1, raw
    r = raw[0]
    assert r["price"] == "248.39", r["price"]          # all-in, not the 95.33 prepay part
    assert r["_due_at_hotel"] == 153.06 and r["_fee_items"] == ["Resort fee"]
    assert r["_room_name"] == "Run Of House" and r["_fees_basis"] == "itemised"
    rows = hv._normalise(raw, "tripcom", "Las Vegas, Nevada", 3, "USD")
    assert len(rows) == 1, rows
    n = rows[0]
    assert n["total"] == 248 and n["per_night"] == 83, (n["total"], n["per_night"])
    assert n["due_at_hotel"] == 153.06 and n["fee_items"] == ["Resort fee"] and n["room_name"] == "Run Of House"
    assert n["fees_basis"] == "itemised"
    # cents are rounded, not truncated (248.61 -> 249)
    raw[0]["price"] = "248.61"
    assert hv._normalise(raw, "tripcom", "Las Vegas, Nevada", 3, "USD")[0]["total"] == 249
    # a room with only payInfo (no fees due at the hotel) keeps the prepaid total
    hotel["roomInfo"][0]["priceInfoLayer"] = _layer(prepay="$206.00")
    r = hv._tripcom_rows([hotel], 3, "USD")[0]
    assert r["price"] == "206.00" and r["_due_at_hotel"] is None and r["_fees_basis"] == "itemised", r
    # no layer at all: falls back to the "Total price" text, and the fee basis is unknown
    del hotel["roomInfo"][0]["priceInfoLayer"]
    r = hv._tripcom_rows([hotel], 3, "USD")[0]
    assert r["price"] == "248.00" and r["_fees_basis"] == "unknown", r
    hotel["roomInfo"][0]["priceInfo"]["priceExplanation"] = "Total price: US$1,607.50\n1 room × 3 nights"
    assert hv._tripcom_rows([hotel], 3, "USD")[0]["price"] == "1607.50"


def main():
    tests = [test_money, test_trip_fees, test_agoda_fees, test_tripcom_rows_all_in]
    failed = 0
    for t in tests:
        try:
            t()
            print(f"ok   {t.__name__}")
        except Exception:
            failed += 1
            print(f"FAIL {t.__name__}")
            traceback.print_exc()
    if failed:
        print(f"{failed} TEST(S) FAILED")
        return 1
    print("ALL TESTS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
