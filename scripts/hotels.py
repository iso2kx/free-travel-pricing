#!/usr/bin/env python
"""hotels.py - keyless hotel sources (Wego, Skiplagged, Trivago), one row shape.

Every function returns rows shaped:
    {"source", "name", "total", "per_night", "tax_note", "stars", "score", "reviews",
     "lat", "lon", "area", "type", "refundable", "breakfast", "seller", "book_url", "id"}
"total" is the WHOLE stay for the whole party in the requested currency.

What each source's price means (measured 2026-12-11, Tokyo 3 nights, 2 adults):
  wego        per night for all rooms, tax INCLUDED (taxInclusive=true), x nights = total.
  trivago     price per stay from the cheapest advertiser (Trivago's own number).
  skiplagged  list price is per night EXCLUDING tax; its own room detail showed
              one Tokyo capsule hotel at US$118 list vs US$142.49 with tax (+21%). List rows are
              therefore marked tax_note="excl. tax" and sk_hotel_rooms() gives the real total.
No source here requires a key, an account or a browser.
"""
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _mcp import McpClient, McpError  # noqa: E402

WEGO_URL = "https://mcp.wego.com/public-app/v1/mcp"
TRIVAGO_URL = "https://mcp.trivago.com/mcp"
_clients = {}


def _client(url, gap=1.0):
    if url not in _clients:
        _clients[url] = McpClient(url, min_gap=gap, timeout=90)
    return _clients[url]


def nights_between(ci, co):
    return max(1, (date.fromisoformat(co) - date.fromisoformat(ci)).days)


def _num(s):
    """Price text -> float, for both '1,033' / '1,033.50' and European '1.033' / '1.033,50'."""
    m = re.search(r"\d[\d.,\s\u00a0\u202f]*", str(s or ""))
    if not m:
        return None
    t = re.sub(r"[\s\u00a0\u202f]", "", m.group(0)).rstrip(".,")
    if "," in t and "." in t:  # the later separator is the decimal one
        t = t.replace(".", "").replace(",", ".") if t.rfind(",") > t.rfind(".") else t.replace(",", "")
    elif "," in t:
        t = t.replace(",", ".") if re.fullmatch(r"\d+,\d{1,2}", t) else t.replace(",", "")
    elif "." in t and re.fullmatch(r"\d{1,3}(\.\d{3})+", t):
        t = t.replace(".", "")  # 1.033 = one thousand thirty-three
    try:
        return float(t)
    except ValueError:
        return None


# ---------------------------------------------------------------- Wego
def wego_city_code(query):
    r = _client(WEGO_URL).call("places_find_location", {"query": query, "types": ["city"]})
    res = r.get("results") or []
    if not res:
        raise McpError(f"wego: no city found for {query!r}")
    return res[0].get("cityCode") or res[0].get("code"), res[0].get("name")


def wego_hotels(city, ci, co, *, adults=2, children=0, children_ages=(), rooms=1, currency="USD",
                country="US", min_review=None, min_stars=None, max_price_night=None, pages=4,
                property_types=None, near=None, radius_km=10):
    """City (or near=(lat, lon)) search, cheapest first. Up to 100 x pages hotels."""
    c = _client(WEGO_URL)
    n = nights_between(ci, co)
    per_room = max(1, adults // rooms)
    room_list = [{"adultsCount": per_room, "childrenCount": 0} for _ in range(rooms)]
    room_list[0]["adultsCount"] += adults - per_room * rooms
    if children:
        ages = list(children_ages)[:children]
        if len(ages) < children:
            raise ValueError("children_ages is required for hotels when children > 0 (set it in settings.py)")
        room_list[0].update(childrenCount=children, childrenAges=ages)
    args = {"checkIn": ci, "checkOut": co, "rooms": room_list, "currencyCode": currency, "siteCode": country}
    if near:
        args["geoSearch"] = {"latitude": near[0], "longitude": near[1], "radius": max(10, radius_km)}
    else:
        code = city if re.fullmatch(r"[A-Z]{3}", city or "") else wego_city_code(city)[0]
        args["citySearch"] = {"cityCode": code}
        _clients["last_wego_city"] = code
    sc = c.call("hotels_search", args)
    sid = sc.get("searchId") or (sc.get("search") or {}).get("id")
    filters = {}
    if min_review:
        filters["reviewScore"] = {"min": float(min_review)}
    if min_stars:
        filters["starRating"] = {"min": int(min_stars)}
    if max_price_night:
        filters["priceRange"] = {"max": float(max_price_night) * rooms}
    if property_types:
        filters["propertyTypes"] = list(property_types)
    base = {"searchId": sid, "currencyCode": currency, "sorting": "price_asc",
            "pagination": {"page": 1, "perPage": 100}}
    if filters:
        base["filters"] = filters
    reads = 0
    while sc.get("status") != "complete" and reads < 4:
        time.sleep(max(5, sc.get("pollAgainInSeconds") or 5))
        sc = c.call("hotels_search", base)
        reads += 1
    if reads == 0:  # search finished instantly: still need a sorted, filtered read
        sc = c.call("hotels_search", base)
    hotels = list(sc.get("hotels") or [])
    for pg in range(2, pages + 1):
        if not (sc.get("pagination") or {}).get("hasMore"):
            break
        sc = c.call("hotels_search", {**base, "pagination": {"page": pg, "perPage": 100}})
        hotels += sc.get("hotels") or []
    out = []
    for h in hotels:
        pr = h.get("price") or {}
        pn = pr.get("amountPerNight")
        if not pn:
            continue
        rv = h.get("review") or {}
        amen = {a.get("name") for a in h.get("rateAmenities") or []}
        out.append({"source": "wego", "name": h.get("name"), "total": float(pn) * n, "per_night": float(pn),
                    "tax_note": "incl. tax" if pr.get("taxInclusive") else "excl. tax",
                    "stars": h.get("star"), "score": rv.get("score"), "reviews": rv.get("count"),
                    "lat": h.get("latitude"), "lon": h.get("longitude"), "area": h.get("districtName"),
                    "type": h.get("propertyType"), "refundable": "Free Cancellation" in amen or None,
                    "breakfast": "Breakfast Included" in amen or None, "seller": None,
                    "book_url": None,  # real per-room links come from wego_rooms(); see best_hotels --confirm
                    "id": h.get("id"), "search_id": sid, "km_centre": h.get("distanceToCityCentre")})
    return out


def wego_search_link(city_code, ci, co, *, adults=2, children=0, children_ages=(), currency="USD", country="US"):
    """Non-expiring wego.com city search link (Wego's own tool)."""
    args = {"cityCode": city_code, "checkIn": ci, "checkOut": co, "adults": adults, "siteCode": country,
            "currency": currency}
    if children:
        args.update(children=children, childrenAges=list(children_ages)[:children])
    return _client(WEGO_URL).call("hotels_get_search_link", args).get("searchUrl")


SHARED_ROOM = re.compile(r"(?i)\b(dorm|dormitory|bed in|bunk|capsule|pod|shared|mixed)\b|\b(male|female)[- ]only\b")


def room_kind(name):
    """'shared' (dorm bed, capsule, pod) or 'private'. Name-based: say so when you quote it."""
    return "shared" if SHARED_ROOM.search(name or "") else "private"


def wego_rooms(hotel_id, search_id, *, currency="USD", nights=1):
    """Room types and per-provider rates for one Wego hotel (per night, all rooms)."""
    r = _client(WEGO_URL).call("hotels_get_rooms", {"hotelId": int(hotel_id), "searchId": search_id,
                                                    "currencyCode": currency, "perPage": 10})
    out = []
    for rt in r.get("roomTypes") or []:
        for rate in rt.get("rates") or []:
            pn = (rate.get("price") or {}).get("perNight")
            if pn:
                out.append({"room": rt.get("name"), "provider": rate.get("provider"), "per_night": pn,
                            "total": pn * nights, "refundable": (rate.get("cancellation") or {}).get("refundable"),
                            "meals": rate.get("meals"), "book_url": rate.get("bookingUrl")})
    return sorted(out, key=lambda x: x["total"])


# ---------------------------------------------------------- Skiplagged
def _sk_tool(*need):
    """Skiplagged tool names are looked up by their parameters, so a rename cannot break us."""
    import skiplagged as sk
    if "tools" not in _clients:
        m = sk._post({"jsonrpc": "2.0", "id": 9, "method": "tools/list"})
        _clients["tools"] = {t["name"]: set(t["inputSchema"].get("properties", {})) for t in m["result"]["tools"]}
    for name, props in _clients["tools"].items():
        if set(need) <= props:
            return name
    raise McpError(f"skiplagged: no tool with params {need}")


def sk_hotels(city, ci, co, *, adults=2, children=0, rooms=1, currency="USD", limit=100):
    import skiplagged as sk
    n = nights_between(ci, co)
    sc = sk._call(_sk_tool("city", "checkin", "checkout"), {
        "city": city, "checkin": ci, "checkout": co, "limit": min(limit, 100), "sort": "price",
        "currency": currency, "numRooms": rooms, "numAdults": adults, "numChildren": children})
    out = []
    for h in sc.get("results") or []:
        pr = h.get("price") or {}
        if pr.get("amount") is None:
            continue
        hid = str(h.get("id", "")).split("_")[-1]
        out.append({"source": "skiplagged", "name": h.get("name"), "total": float(pr["amount"]) * n,
                    "per_night": float(pr["amount"]), "tax_note": "excl. tax",
                    "stars": (h.get("rating") or {}).get("stars"), "score": None, "reviews": None,
                    "lat": None, "lon": None, "area": h.get("location"), "type": None, "refundable": None,
                    "breakfast": None, "seller": None, "book_url": h.get("deepLink"),
                    "id": int(hid) if hid.isdigit() else None,
                    "approx_fx": bool((sc.get("pricing") or {}).get("approximate"))})
    return out


def sk_hotel_rooms(hotel_id, ci, co, *, adults=2, children=0, rooms=1, currency="USD"):
    """Live rooms for one hotel WITH taxes. Totals are USD from Skiplagged (converted if asked)."""
    import skiplagged as sk
    d = sk._call(_sk_tool("hotelId", "checkin", "checkout"), {
        "hotelId": int(hotel_id), "checkin": ci, "checkout": co, "currency": currency,
        "numRooms": rooms, "numAdults": adults, "numChildren": children, "live": True})
    rate = ((d.get("pricing") or {}).get("rate") or 1.0) if currency.upper() != "USD" else 1.0
    out = []
    for r in d.get("rooms") or []:
        t = r.get("totalPriceInDollars")
        if t:
            out.append({"room": r.get("title"), "total": round(t * rate, 2), "total_usd": t,
                        "tax": round((r.get("taxesAndFeesInDollars") or 0) * rate, 2),
                        "refundable": r.get("refundable"), "free_cancel": r.get("freeCancellation"),
                        "sleeps": r.get("occupancyLimit"), "book_url": r.get("bookingLink")})
    return {"name": d.get("hotelName"), "score": d.get("reviewRating"), "reviews": d.get("reviewCount"),
            "stars": d.get("starRating"), "lat": (d.get("location") or {}).get("lat"),
            "lon": (d.get("location") or {}).get("lng"), "rooms": sorted(out, key=lambda x: x["total"])}


# ------------------------------------------------------------- Trivago
def _tv_call(tool, args):
    c = _client(TRIVAGO_URL)
    return c.call(tool, args)


def trivago_hotels(city, ci, co, *, adults=2, children=0, children_ages=(), rooms=1, currency="USD",
                   country="US", near=None):
    args = {"arrival": ci, "departure": co, "adults": adults, "rooms": rooms, "currency": currency,
            "country": country}
    if children:
        args.update(children=children, children_ages=",".join(map(str, list(children_ages)[:children])))
    if near:
        sc = _tv_call("trivago-accommodation-radius-search", {**args, "latitude": near[0], "longitude": near[1]})
    else:
        sc = _tv_call("trivago-accommodation-search", {**args, "query": city})
    hotels = sc.get("output") if isinstance(sc, dict) and "output" in sc else sc
    if isinstance(hotels, dict):
        hotels = hotels.get("accommodations") or hotels.get("results") or []
    n = nights_between(ci, co)
    out = []
    for h in hotels or []:
        deals = [d for d in h.get("deals") or [] if _num(d.get("price_per_stay"))]
        if not deals:
            continue
        best = min(deals, key=lambda d: _num(d["price_per_stay"]))
        total = _num(best["price_per_stay"])
        out.append({"source": "trivago", "name": h.get("accommodation_name"), "total": total,
                    "per_night": round(total / n, 2), "tax_note": "as advertised",
                    "stars": h.get("hotel_rating"), "score": _num(h.get("review_rating")),
                    "reviews": int(_num(h.get("review_count")) or 0) or None,
                    "lat": h.get("latitude"), "lon": h.get("longitude"), "area": h.get("distance"),
                    "type": None, "refundable": None, "breakfast": None, "seller": best.get("advertiser"),
                    "book_url": best.get("deal_url"), "id": None})
    return out
