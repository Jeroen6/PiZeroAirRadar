#!/usr/bin/python3
"""Build airradar/data/airports.tsv from OurAirports' airports.csv (public domain).

    curl -O https://davidmegginson.github.io/ourairports-data/airports.csv
    python3 tools/make-airports.py airports.csv airradar/data/airports.tsv

Keeps large and medium airports, and small airfields that have an ICAO-style
code, so the settings page can search it quickly on a Pi Zero.
Columns: code, iata, kind (L/M/S), name, municipality, country, lat, lon.
"""
import csv
import sys


def icao_like(code):
    return len(code) == 4 and code.isalpha() and code.isupper()


def main(src, dst):
    kinds = {"large_airport": "L", "medium_airport": "M", "small_airport": "S"}
    out = []
    with open(src, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            kind = kinds.get(r["type"])
            if not kind:
                continue
            code = r.get("icao_code") or r["gps_code"] or r["ident"]
            if kind == "S" and not icao_like(code):
                continue
            fields = [code, r["iata_code"], kind, r["name"], r["municipality"], r["iso_country"],
                      f"{float(r['latitude_deg']):.5f}", f"{float(r['longitude_deg']):.5f}"]
            out.append("\t".join(x.replace("\t", " ").strip() for x in fields))
    out.sort()
    with open(dst, "w", encoding="utf-8", newline="\n") as f:
        f.write("# From OurAirports (https://ourairports.com/data/, public domain). "
                "Rebuild with tools/make-airports.py\n")
        f.write("\n".join(out) + "\n")
    print(f"{len(out)} airports written to {dst}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
