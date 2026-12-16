"""Compare hotels side by side: price, ratings AND a photo of each, in one image you can look at.

No browser, no key. Sources (both public MCP endpoints, read 2026-12-16):
  - Trivago `trivago-accommodation-search`: dated price per stay, review score, one photo per hotel.
  - Hotelist (hotelist.com) `get_hotel`, optional (--hotelist): a larger photo, AI sub-ratings
    (cleanliness, newness...) and review pros/cons. Hotelist allows 50 get_hotel calls a day per IP.

    python hotel_compare.py Lisbon 2027-04-14 2027-04-17 [--adults 2] [--top 8] [--min-review 8]
                            [--max-stay 400] [--hotelist] [--out grid.jpg] [--json]
    python hotel_compare.py --selftest

Output: a numbered grid image (default ~/.cache/free-travel-pricing/compare/<city>_<dates>.jpg),
plus a numbered text list with the same numbers. An agent that can see images should LOOK at the
grid before it recommends a hotel: the photo catches what the numbers hide (a tired room, a dark
windowless box, a building site next door).

Limits: one photo per hotel, picked by the hotel or the site. It is usually the best room, not
the cheapest one you would book. Use the grid to reject hotels, not to prove a room is good.
Prices are Trivago metasearch deals: re-check the price on the booking site before you pay.
"""
import argparse
import io
import json
import os
import re
import sys
import textwrap
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

UA = {"User-Agent": "free-travel-pricing/1.0"}
CELL_W, PHOTO_H, TEXT_H, COLS = 420, 280, 92, 4


def _num(s):
    m = re.search(r"[\d,]+(?:\.\d+)?", str(s or ""))
    return float(m.group(0).replace(",", "")) if m else None


def _bigger(url):
    """Trivago image URLs carry the size: ask for a 2x version of the cell (same photo)."""
    return re.sub(r"h_\d+,q_\d+,w_\d+", f"h_{PHOTO_H * 2},q_80,w_{CELL_W * 2}", url or "")


def trivago_rows(city, arrival, departure, adults, currency, country):
    from _mcp import McpClient
    r = McpClient("https://mcp.trivago.com/mcp").call("trivago-accommodation-search", {
        "query": city, "arrival": arrival, "departure": departure, "adults": adults,
        "currency": currency, "country": country})
    acc = r.get("accommodations") if isinstance(r, dict) else None
    if isinstance(acc, str):
        acc = json.loads(acc)
    return parse_trivago(acc or [], currency)


def parse_trivago(acc, currency):
    out = []
    for h in acc:
        deals = [d for d in (h.get("deals") or []) if _num(d.get("price_per_stay"))]
        best = min(deals, key=lambda d: _num(d["price_per_stay"]), default=None)
        if not best:
            continue
        out.append({
            "name": h.get("accommodation_name") or "?",
            "stars": h.get("hotel_rating"),
            "review": _num(h.get("review_rating")) or 0.0,
            "reviews": int(_num(h.get("review_count")) or 0),
            "where": h.get("distance") or "",
            "stay": _num(best["price_per_stay"]),
            "night": _num(best.get("price_per_night")),
            "currency": best.get("currency") or currency,
            "via": best.get("advertiser"),
            "url": best.get("deal_url"),
            "photo": _bigger(h.get("main_image")),
            "amenities": h.get("top_amenities") or "",
        })
    return out


_STOP = {"hotel", "hotels", "the", "and", "by", "inn", "suites", "&", "-", "of", "de", "da", "do", "la", "le", "el"}


def same_hotel(a, b, city=""):
    """True when two hotel names share most of their distinctive words ("Smy Lisboa" ~ "SMY Lisboa Hotel").
    Words of the city name do not count (every hotel in Lisbon may say "Lisboa")."""
    stop = _STOP | set(re.findall(r"\w+", city.lower()))
    ta = {w for w in re.findall(r"\w+", a.lower()) if w not in stop}
    tb = {w for w in re.findall(r"\w+", b.lower()) if w not in stop}
    if not ta or not tb:
        return a.strip().lower() == b.strip().lower()
    return len(ta & tb) / min(len(ta), len(tb)) >= 0.6


def add_hotelist(rows, city):
    """Best-effort: match each row to a Hotelist hotel by name; add sub-ratings, pros/cons, photo."""
    import hotelist
    for r in rows:
        try:
            h = hotelist.call("get_hotel", {"hotel": r["name"], "city": city})
        except SystemExit:
            continue  # not on Hotelist, or the daily limit is used up
        except Exception:
            continue
        if not isinstance(h, dict) or not h.get("name"):
            continue
        if not same_hotel(r["name"], h["name"], city):
            continue  # Hotelist answered with a different hotel: never attach its ratings
        r["hotelist"] = {
            "ai_rating": h.get("ai_rating"),
            "breakdown": h.get("rating_breakdown"),
            "pros": (h.get("pros") or [])[:3],
            "cons": (h.get("cons") or [])[:3],
            "url": h.get("url"),
        }
        if h.get("photo"):
            r["photo2"] = h["photo"]
    return rows


def _fetch_image(url):
    from PIL import Image
    req = urllib.request.Request(url, headers={**UA, "User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return Image.open(io.BytesIO(resp.read())).convert("RGB")


def _fit(img, w, h):
    """Crop-to-fill: keep the centre, no stretching."""
    from PIL import Image
    sw, sh = img.size
    scale = max(w / sw, h / sh)
    img = img.resize((max(1, int(sw * scale)), max(1, int(sh * scale))), Image.LANCZOS)
    x, y = (img.size[0] - w) // 2, (img.size[1] - h) // 2
    return img.crop((x, y, x + w, y + h))


def _font(size):
    from PIL import ImageFont
    for f in ("arial.ttf", "DejaVuSans.ttf", "Helvetica.ttc", "LiberationSans-Regular.ttf"):
        try:
            return ImageFont.truetype(f, size)
        except OSError:
            pass
    return ImageFont.load_default()


def grid(rows, out, fetch=_fetch_image):
    """Draw the numbered grid. Rows without a usable photo get a grey 'no photo' cell."""
    from PIL import Image, ImageDraw
    n = len(rows)
    cols = min(COLS, n) or 1
    nrows = (n + cols - 1) // cols
    W, H = cols * CELL_W, nrows * (PHOTO_H + TEXT_H)
    canvas = Image.new("RGB", (W, H), (255, 255, 255))
    d = ImageDraw.Draw(canvas)
    big, small, badge = _font(17), _font(14), _font(22)
    for i, r in enumerate(rows):
        x, y = (i % cols) * CELL_W, (i // cols) * (PHOTO_H + TEXT_H)
        img = None
        for u in (r.get("photo2"), r.get("photo")):
            if u:
                try:
                    img = fetch(u)
                    break
                except Exception:
                    pass
        if img is not None:
            canvas.paste(_fit(img, CELL_W - 6, PHOTO_H - 6), (x + 3, y + 3))
        else:
            d.rectangle([x + 3, y + 3, x + CELL_W - 3, y + PHOTO_H - 3], fill=(225, 225, 225))
            d.text((x + 20, y + PHOTO_H // 2 - 10), "no photo", fill=(90, 90, 90), font=big)
        d.rectangle([x + 3, y + 3, x + 43, y + 37], fill=(20, 20, 20))
        d.text((x + 12, y + 7), str(i + 1), fill=(255, 255, 255), font=badge)
        ty = y + PHOTO_H + 4
        name = textwrap.shorten(r["name"], 40, placeholder="…")
        d.text((x + 8, ty), name, fill=(0, 0, 0), font=big)
        price = f"{r['currency']} {r['stay']:.0f} stay" + (f" ({r['night']:.0f}/night)" if r.get("night") else "")
        d.text((x + 8, ty + 24), price, fill=(0, 90, 0), font=small)
        rating = f"review {r['review']:.1f} ({r['reviews']:,})" + (f" · {r['stars']}*" if r.get("stars") else "")
        hl = r.get("hotelist") or {}
        if hl.get("ai_rating"):
            rating += f" · Hotelist {hl['ai_rating']}"
        d.text((x + 8, ty + 44), rating, fill=(40, 40, 40), font=small)
        d.text((x + 8, ty + 64), textwrap.shorten(r["where"], 52, placeholder="…"), fill=(90, 90, 90), font=small)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    canvas.save(out, "JPEG", quality=85)  # plain JPEG: no EXIF/metadata written
    return out


def text_lines(rows):
    lines = []
    for i, r in enumerate(rows, 1):
        lines.append(f"{i:>2}. {r['currency']} {r['stay']:>6.0f} stay  review {r['review']:.1f} ({r['reviews']:,})  "
                     f"{r['name']}  |  {r['where']}  |  via {r['via']}")
        hl = r.get("hotelist") or {}
        if hl.get("breakdown"):
            lines.append("      Hotelist: " + ", ".join(f"{k} {v}" for k, v in hl["breakdown"].items()))
        if hl.get("pros"):
            lines.append("      + " + " | ".join(hl["pros"]))
        if hl.get("cons"):
            lines.append("      - " + " | ".join(hl["cons"]))
        if r.get("url"):
            lines.append(f"      deal: {r['url']}")
    return lines


def _default_out(city, a, b):
    base = os.environ.get("FTP_PHOTO_DIR") or os.path.join(os.path.expanduser("~"), ".cache", "free-travel-pricing", "compare")
    slug = re.sub(r"[^a-z0-9]+", "-", city.lower()).strip("-") or "city"
    return os.path.join(base, f"{slug}_{a}_{b}.jpg")


def main(argv=None):
    import settings as S
    ap = argparse.ArgumentParser(description="Hotel photo + price grid (Trivago, optional Hotelist). No browser, no key.")
    ap.add_argument("city"); ap.add_argument("arrival"); ap.add_argument("departure")
    ap.add_argument("--adults", type=int, default=None)
    ap.add_argument("--currency", default=None)
    ap.add_argument("--top", type=int, default=8)
    ap.add_argument("--min-review", type=float, default=0.0)
    ap.add_argument("--max-stay", type=float, default=None, help="drop hotels above this whole-stay price")
    ap.add_argument("--sort", choices=("price", "review"), default="price")
    ap.add_argument("--hotelist", action="store_true", help="add Hotelist sub-ratings, pros/cons and photo (50 lookups/day)")
    ap.add_argument("--out", default=None)
    ap.add_argument("--json", action="store_true")
    a = S.fill_party(ap.parse_args(argv))
    cur = S.cur(a.currency)
    country = (S.get("country") or "US").upper()
    rows = trivago_rows(a.city, a.arrival, a.departure, a.adults or 1, cur, country)
    rows = [r for r in rows if r["review"] >= a.min_review and (a.max_stay is None or r["stay"] <= a.max_stay)]
    rows.sort(key=(lambda r: r["stay"]) if a.sort == "price" else (lambda r: (-r["review"], r["stay"])))
    rows = rows[:a.top]
    if not rows:
        sys.exit("no hotels matched (try a lower --min-review or a higher --max-stay)")
    if a.hotelist:
        rows = add_hotelist(rows, a.city)
    out = grid(rows, a.out or _default_out(a.city, a.arrival, a.departure))
    if a.json:
        print(json.dumps({"grid": out, "hotels": rows}, ensure_ascii=False, indent=1))
        return
    print(f"Hotels in {a.city}, {a.arrival} -> {a.departure}, {a.adults or 1} adult(s), {cur} "
          f"(Trivago deals, sorted by {a.sort}; re-check the price before you pay)")
    print("\n".join(text_lines(rows)))
    print(f"\nPHOTO GRID: {out}")
    print("Look at the grid before you recommend: one photo per hotel, usually its best room.")


def _selftest():
    import tempfile
    from PIL import Image
    acc = [
        {"accommodation_name": "Hotel A", "hotel_rating": "4", "review_rating": "8.6", "review_count": "1,204",
         "distance": "0.5 km to centre", "main_image": "https://imgcy.trivago.com/c_fill,h_267,q_40,w_400/a.jpeg",
         "deals": [{"advertiser": "X", "price_per_stay": "300€", "price_per_night": "100€", "currency": "EUR", "deal_url": "u1"},
                   {"advertiser": "Y", "price_per_stay": "280€", "price_per_night": "93€", "currency": "EUR", "deal_url": "u2"}]},
        {"accommodation_name": "Hostel B", "review_rating": "7.1", "review_count": "88", "distance": "2 km",
         "main_image": "", "deals": [{"advertiser": "Z", "price_per_stay": "90€", "currency": "EUR", "deal_url": "u3"}]},
        {"accommodation_name": "No deals C", "review_rating": "9.0", "deals": []},
    ]
    rows = parse_trivago(acc, "EUR")
    assert [r["name"] for r in rows] == ["Hotel A", "Hostel B"], rows      # no-deal hotel dropped
    assert rows[0]["stay"] == 280 and rows[0]["via"] == "Y"                 # cheapest deal wins
    assert rows[0]["reviews"] == 1204 and rows[0]["review"] == 8.6
    assert "h_560,q_80,w_840" in rows[0]["photo"]                            # asks for the larger image
    fake = lambda u: Image.new("RGB", (400, 267), (120, 160, 200))
    out = os.path.join(tempfile.mkdtemp(), "g.jpg")
    grid(rows, out, fetch=fake)
    im = Image.open(out)
    assert im.size == (2 * CELL_W, PHOTO_H + TEXT_H), im.size
    assert not im.info.get("exif"), "grid must carry no EXIF"
    assert any("Hotel A" in l for l in text_lines(rows))
    assert same_hotel("Smy Lisboa", "SMY Lisboa Hotel") and same_hotel("HF Fenix Lisboa", "Hotel HF Fenix Lisboa")
    assert not same_hotel("Radisson Blu Hotel, Lisbon", "Moov Hotel Lisboa Oriente")
    print("ALL TESTS PASSED")


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        _selftest()
    else:
        main()
