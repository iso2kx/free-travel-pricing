#!/usr/bin/env python
"""trip_planner.py — one command to price a whole multi-stop trip: flights + hotels.

Give it a home airport and an ordered list of stops (city + check-in/out dates +
that city's airport). It chains the flights between consecutive stops (home -> stop1
-> stop2 -> ... -> home) and prices each stop's hotel, then prints a per-leg
breakdown plus a grand total. Uses the cached fares()/hotel_fares() under the hood,
so re-runs while you tweak the plan are instant.

CLI (each stop = CITY:AIRPORT:CHECKIN:CHECKOUT):
    python trip_planner.py FRA \
        Lisbon:LIS:2027-04-14:2027-04-17 \
        Porto:OPO:2027-04-17:2027-04-20 \
        --currency EUR

Flights: FRA->LIS (Apr14), LIS->OPO (Apr17), OPO->FRA (Apr20 = last checkout).
Hotels: one per stop for its date span.

Notes:
- Hotel prices are Google Hotels DATED ballparks (hotel_fares.py), NOT availability-
  verified. For the stops you'll actually book, re-check with hotel_verify.py (live
  Booking.com). The planner labels them as ballpark.
- Flight legs are one-way cheapest each; --max-hours caps absurd routings.
"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import fix_path, normalize_currency, fx_note  # noqa: E402
fix_path()

from flight_prices import fares  # noqa: E402
from hotel_fares import run as hotel_run  # noqa: E402


def _hm(minutes):
    if minutes is None:
        return "?"
    h, m = divmod(int(minutes), 60)
    return f"{h}h{m:02d}m"


def plan(home, stops, currency=None, max_hours=None, cache_ttl=3600):
    """home = IATA str; stops = [(city, airport, checkin, checkout), ...].
    Returns dict with flight legs, hotel stays, and totals."""
    import settings as S
    currency = normalize_currency(S.cur(currency))
    flights = []
    # build the airport+date chain: home -> each stop airport on its checkin -> home on last checkout
    seq = [home] + [s[1] for s in stops] + [home]
    dates = [stops[0][2]] + [s[2] for s in stops[1:]] + [stops[-1][3]]
    for i in range(len(seq) - 1):
        dep, arr, d = seq[i], seq[i + 1], dates[i]
        rows = fares(dep, arr, d, currency=currency, max_hours=max_hours, cache_ttl=cache_ttl)
        best = rows[0] if rows else None
        flights.append({"dep": dep, "arr": arr, "date": d, "best": best})

    hotels = []
    for city, apt, ci, co in stops:
        nights, lowest, rows = hotel_run(city, ci, co, currency=currency, limit=3, cache_ttl=cache_ttl)
        hotels.append({"city": city, "checkin": ci, "checkout": co, "nights": nights,
                       "lowest": lowest, "picks": rows})

    flight_total = sum(f["best"]["price"] for f in flights if f["best"])
    hotel_total = sum(h["lowest"] for h in hotels if h["lowest"])
    return {"home": home, "currency": currency, "flights": flights, "hotels": hotels,
            "flight_total": flight_total, "hotel_total": hotel_total,
            "grand_total": flight_total + hotel_total}


def _main(argv):
    import argparse
    ap = argparse.ArgumentParser(description="Price a whole multi-stop trip: flights + hotels.")
    ap.add_argument("home", help="home airport IATA, e.g. FRA")
    ap.add_argument("stops", nargs="+", help="each stop as CITY:AIRPORT:CHECKIN:CHECKOUT")
    ap.add_argument("--currency", default=None, help="default: your settings.py currency")
    ap.add_argument("--max-hours", type=int, default=None)
    ap.add_argument("--no-cache", action="store_true")
    a = ap.parse_args(argv)
    import settings as S
    cur = normalize_currency(S.cur(a.currency))
    stops = []
    for s in a.stops:
        parts = s.split(":")
        if len(parts) != 4:
            print(f"Bad stop '{s}' — expected CITY:AIRPORT:CHECKIN:CHECKOUT"); return 1
        stops.append(tuple(parts))
    res = plan(a.home, stops, currency=cur, max_hours=a.max_hours,
               cache_ttl=0 if a.no_cache else 3600)

    print(f"\n=== TRIP PLAN from {a.home}  ({cur}) ===")
    print(fx_note(cur))

    print("\n✈️  FLIGHTS")
    for f in res["flights"]:
        b = f["best"]
        if not b:
            print(f"  {f['dep']}→{f['arr']} {f['date']}:  (no fare — thin/rate-limited, retry)")
            continue
        arr = b["arrive"] + (f"+{b['plus_days']}" if b.get("plus_days") else "")
        print(f"  {f['dep']}→{f['arr']} {f['date']}:  {cur} {int(b['price']):>5}  "
              f"{b['stops']}stop {_hm(b['dur_min'])}  {b['depart']}→{arr}  {b['airlines']}")
    print(f"  flights subtotal: {cur} {int(res['flight_total'])}")

    print("\n🏨 HOTELS (Google Hotels dated ballpark — verify before booking)")
    for h in res["hotels"]:
        if not h["lowest"]:
            print(f"  {h['city']} {h['checkin']}→{h['checkout']} ({h['nights']}nt):  (no result, retry)")
            continue
        per = h["lowest"] / h["nights"]
        top = h["picks"][0]["name"][:34] if h["picks"] else ""
        print(f"  {h['city']:<8} {h['checkin']}→{h['checkout']} ({h['nights']}nt):  "
              f"{cur} {int(h['lowest']):>4} ({int(per)}/nt)  e.g. {top}")
    print(f"  hotels subtotal: {cur} {int(res['hotel_total'])}")

    print(f"\n💰 GRAND TOTAL: {cur} {int(res['grand_total'])}  "
          f"(flights {int(res['flight_total'])} + hotels {int(res['hotel_total'])})")
    print("   ⚠️ hotels are ballpark 'from' rates; re-verify the ones you'll book with "
          "hotel_verify.py (live Booking.com).")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
