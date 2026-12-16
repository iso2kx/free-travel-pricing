"""Hotelist (hotelist.com, by @levelsio) — AI hotel ratings 0-10 across review sources, no pay-to-play.
Calls its public MCP endpoint over plain JSON-RPC. No auth. Limits per IP: 30/min, 400/day, 50 get_hotel/day.

  hotelist.py search <city> [--max-usd N] [--min-rating N] [--query WORDS] [--all]
  hotelist.py hotel <slug-or-url-or-name> [--city C]
  hotelist.py cities [country]

Use as a QUALITY SHORTLIST only, then price with hotel_verify.py (dated). Hotelist prices are undated
ballparks; its booking_links are undated affiliate searches (don't hand them to the user as "book" links).
search results include neighbouring cities (a search for one city can return the next city over); by default
rows whose city != the requested city are dropped. --all keeps them.
"""
import argparse, json, sys, urllib.request

URL = "https://hotelist.com/mcp"


def call(tool, args):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": tool, "arguments": args}}).encode()
    req = urllib.request.Request(URL, body, {"Content-Type": "application/json",
                                             "Accept": "application/json, text/event-stream",
                                             # Cloudflare 403s the default "Python-urllib/x" UA; curl + named UAs pass
                                             "User-Agent": "free-travel-pricing-hotelist/1.0"})
    d = json.load(urllib.request.urlopen(req, timeout=40))
    if "error" in d:
        sys.exit(f"hotelist error: {d['error']}")
    text = d["result"]["content"][0]["text"]
    if d["result"].get("isError"):  # e.g. 'Hotel not found' for a slug without its -<id> suffix
        sys.exit(f"hotelist: {text}")
    return json.loads(text)


def same_city(row_city, wanted):
    norm = lambda s: s.lower().replace("-", " ").strip()
    return norm(row_city) == norm(wanted)


def main(argv=None):
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search"); s.add_argument("city"); s.add_argument("--max-usd", type=float)
    s.add_argument("--min-rating", type=float); s.add_argument("--query"); s.add_argument("--all", action="store_true")
    h = sub.add_parser("hotel"); h.add_argument("hotel"); h.add_argument("--city")
    c = sub.add_parser("cities"); c.add_argument("country", nargs="?")
    a = p.parse_args(argv)

    if a.cmd == "search":
        args = {"city": a.city, **{k: v for k, v in (("max_price_usd", a.max_usd), ("min_rating", a.min_rating),
                                                      ("query", a.query)) if v is not None}}
        rows = call("search_hotels", args)["hotels"]
        kept = rows if a.all else [r for r in rows if same_city(r["city"], a.city)]
        for r in kept:
            print(f"{r['ai_rating']:4.1f}  ${r['price_per_night_usd']:<4} {r['km_from_center'] or 0:5.1f} km  "
                  f"{r['name'][:44]:44}  {r['url']}")
            print(f"      + {' | '.join(r['pros'])}" + (f"\n      - {' | '.join(r['cons'])}" if r["cons"] else ""))
        if len(kept) < len(rows):
            print(f"({len(rows) - len(kept)} rows from other cities dropped: "
                  f"{sorted({r['city'] for r in rows if not same_city(r['city'], a.city)})}; --all to keep)")
    elif a.cmd == "hotel":
        r = call("get_hotel", {"hotel": a.hotel, **({"city": a.city} if a.city else {})})
        r.pop("booking_links", None)  # undated affiliate searches; use hotel_verify.py for book: links
        print(json.dumps(r, indent=1, ensure_ascii=False))
    else:
        for r in call("list_cities", {"country": a.country} if a.country else {})["cities"]:
            print(f"{r['hotels']:5}  {r['avg_ai_rating']:4}  {r['city']}, {r['country']}")


if __name__ == "__main__":
    assert same_city("chiang-mai", "Chiang Mai") and not same_city("Sintra", "Lisbon")
    main()
