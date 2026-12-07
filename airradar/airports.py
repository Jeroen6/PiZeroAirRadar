"""Airport search for the settings page, over data/airports.tsv (OurAirports).

Loaded on the first search only, so it costs no memory until someone uses it.
"""
import os
import threading

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "airports.tsv")
KIND_RANK = {"L": 0, "M": 1, "S": 2}

_lock = threading.Lock()
_rows = None


def _load():
    global _rows
    with _lock:
        if _rows is None:
            rows = []
            with open(PATH, encoding="utf-8") as f:
                for line in f:
                    if line.startswith("#") or not line.strip():
                        continue
                    code, iata, kind, name, city, country, lat, lon = line.rstrip("\n").split("\t")
                    rows.append((code, iata, kind, name, city, country, float(lat), float(lon),
                                 f"{name} {city}".lower()))
            _rows = rows
    return _rows


def search(query, limit=12):
    """Best matches for an ICAO/IATA code, airport name or town."""
    q = " ".join(query.lower().split())
    if len(q) < 2:
        return []
    qu = q.upper()
    scored = []
    for row in _load():
        code, iata, kind, _name, _city, _country, _lat, _lon, text = row
        if qu == code or qu == iata:
            score = 0
        elif text.startswith(q) or f" {q}" in f" {text}":
            score = 1  # a word starts with the query
        elif q in text:
            score = 2
        elif code.startswith(qu):
            score = 3
        else:
            continue
        scored.append((score, KIND_RANK[kind], row))
    scored.sort(key=lambda s: (s[0], s[1], s[2][3]))
    return [{"code": r[0], "iata": r[1], "name": r[3], "city": r[4], "country": r[5],
             "lat": r[6], "lon": r[7]} for _, _, r in scored[:limit]]
