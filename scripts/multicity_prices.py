#!/usr/bin/env python
"""Price a single MULTI-CITY ticket (one PNR, multiple legs) via the `fli` library.

fli prices multi-city NATIVELY through Google's internal API:
pass N FlightSegments + TripType.MULTI_CITY and it returns the itinerary TOTAL
(both/all long-hauls on one ticket), no browser at all.

CLI:
    python multicity_prices.py JFK:LHR:2027-03-10 CDG:JFK:2027-03-20 --currency USD
    # only leg-1 flights departing 16:00 or later:
    python multicity_prices.py JFK:LHR:2027-03-10 CDG:JFK:2027-03-20 --leg1-from-hour 16

Each positional arg is one leg as DEP:ARR:YYYY-MM-DD.

"""
import os
import sys
import time

# PYTHONPATH defence: see fix_path() in _common.py.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from settings import cur as _cur  # noqa: E402
from _common import fix_path, airline_name  # noqa: E402

fix_path()

from fli.models import (  # noqa: E402
    FlightSearchFilters, FlightSegment, Airport, PassengerInfo,
    SeatType, TripType, MaxStops, SortBy,
)
from fli.search import SearchFlights  # noqa: E402


def multicity(legs, currency=None, retries=6):
    """legs = [(dep, arr, 'YYYY-MM-DD'), ...] -> raw fli result list (tuples per itinerary)."""
    currency = _cur(currency)
    segs = [FlightSegment(
        departure_airport=[[getattr(Airport, d), 0]],
        arrival_airport=[[getattr(Airport, a), 0]],
        travel_date=dt) for d, a, dt in legs]
    flt = FlightSearchFilters(
        trip_type=TripType.MULTI_CITY,
        passenger_info=PassengerInfo(adults=1),
        flight_segments=segs,
        stops=MaxStops.ANY,
        seat_type=SeatType.ECONOMY,
        sort_by=SortBy.CHEAPEST,
        show_all_results=True,
    )
    for _ in range(retries):
        try:
            res = SearchFlights().search(flt, currency=currency)
            if res:
                return res
        except Exception as e:
            print("  retry:", repr(e)[:100], file=sys.stderr)
        time.sleep(5)
    return None


def itineraries(legs, currency=None):
    """Return [(total_price, [FlightResult per leg]), ...] sorted cheapest-first.

    KEY: each result item is a tuple of FlightResult (one per leg); the itinerary
    TOTAL price is reported on each leg's .price field (same value) — read it from
    the first leg. Filter out price-less entries.
    """
    currency = _cur(currency)
    res = multicity(legs, currency=currency)
    if not res:
        return []
    out = []
    for item in res:
        lrs = list(item)
        prices = [lr.price for lr in lrs if lr.price is not None]
        if not prices:
            continue
        out.append((prices[0], lrs))
    out.sort(key=lambda x: x[0])
    return out


def _hm(minutes):
    if minutes is None:
        return "?"
    h, m = divmod(int(minutes), 60)
    return f"{h}h{m:02d}m"


def _leg_str(fr):
    if not fr.legs:
        return "?"
    a = "/".join(sorted({airline_name(l.airline) for l in fr.legs}))
    d0 = fr.legs[0].departure_datetime
    d1 = fr.legs[-1].arrival_datetime
    dep = d0.strftime("%b%d %H:%M")
    arr = d1.strftime("%b%d %H:%M")
    plus = (d1.date() - d0.date()).days
    arr += f"(+{plus})" if plus else ""
    return f"{a} | {dep}->{arr} | {fr.stops}stop {_hm(fr.duration)}"


def _leg_detail(fr):
    """Multi-line detail for one leg: times, flight numbers, layovers, amenities."""
    if not fr.legs:
        return ["?"]
    a = "/".join(sorted({airline_name(l.airline) for l in fr.legs}))
    d0 = fr.legs[0].departure_datetime
    d1 = fr.legs[-1].arrival_datetime
    plus = (d1.date() - d0.date()).days
    arr = d1.strftime("%H:%M") + (f" (+{plus}d)" if plus else "")
    fnums = " ".join(f"{l.airline.name}{l.flight_number}" for l in fr.legs)
    lines = [f"{a} · {fr.stops}stop · {_hm(fr.duration)} · "
             f"{d0.strftime('%b%d %H:%M')} → {arr}  [{fnums}]"]
    lays = getattr(fr, "layovers", None) or []
    if lays:
        segs = []
        for L in lays:
            tag = getattr(L, "city", "") or (L.airport.name if hasattr(L.airport, "name") else str(L.airport))
            extra = []
            if getattr(L, "overnight", False): extra.append("overnight")
            if getattr(L, "change_of_airport", False): extra.append("CHANGE airport")
            segs.append(f"{tag} {_hm(L.duration)}" + (f" ⚠️{','.join(extra)}" if extra else ""))
        lines.append("layover: " + " · ".join(segs))
    if getattr(fr, "self_transfer", False):
        lines.append("⚠️ SELF-TRANSFER (separate tickets, no protected connection)")
    main = max(fr.legs, key=lambda l: l.duration)
    extras = []
    if getattr(main, "aircraft", None): extras.append(main.aircraft)
    lr = getattr(main, "legroom_short", None) or getattr(main, "legroom", None)
    if lr: extras.append(f"legroom {lr}")
    am = getattr(main, "amenities", None)
    if am is not None and getattr(am, "wifi", None) is not None:
        extras.append("wifi" if am.wifi else "no wifi")
    co2 = getattr(fr, "co2_emissions_g", None)
    if co2:
        extras.append(f"{round(co2/1000)}kg CO₂" + (f" ({fr.emissions_tag})" if getattr(fr, "emissions_tag", None) else ""))
    if extras:
        lines.append(" · ".join(extras))
    return lines


def _main(argv):
    import argparse
    ap = argparse.ArgumentParser(description="Price a multi-city ticket via fli.")
    ap.add_argument("legs", nargs="+", help="each leg as DEP:ARR:YYYY-MM-DD")
    ap.add_argument("--currency", default=None, help="default: your settings (settings.py)")
    ap.add_argument("--top", type=int, default=6)
    ap.add_argument("--leg1-from-hour", type=int, default=None,
                    help="only show itineraries whose leg-1 departs at/after this local hour")
    ap.add_argument("--detail", action="store_true",
                    help="show times, layovers, co2, legroom, wifi per leg")
    a = ap.parse_args(argv)
    a.currency = _cur(a.currency)
    legs = []
    for s in a.legs:
        d, ar, dt = s.split(":")
        legs.append((d, ar, dt))
    its = itineraries(legs, currency=a.currency)
    if not its:
        print("No fares (thin route or rate-limited; retry).")
        return 1
    if a.leg1_from_hour is not None:
        its = [(t, lrs) for t, lrs in its
               if lrs[0].legs and lrs[0].legs[0].departure_datetime.hour >= a.leg1_from_hour]
        if not its:
            print(f"No itineraries with leg-1 dep >= {a.leg1_from_hour}:00")
            return 1
    label = " + ".join(f"{d}->{ar} {dt}" for d, ar, dt in legs)
    print(f"MULTI-CITY {label}  ({a.currency})\n")
    for total, lrs in its[:a.top]:
        print(f"{a.currency} {int(total)} TOTAL")
        for i, lr in enumerate(lrs, 1):
            if a.detail:
                dl = _leg_detail(lr)
                print(f"    leg{i}: {dl[0]}")
                for extra in dl[1:]:
                    print(f"          {extra}")
            else:
                print(f"    leg{i}: {_leg_str(lr)}")
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
