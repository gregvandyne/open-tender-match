"""Build static/europe-dots.json, the dot-matrix map of Europe used by the web UI.

Usage:
    curl -LO https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_50m_admin_0_countries.geojson
    python scripts/make_dot_map.py ne_50m_admin_0_countries.geojson src/tendermatch/static/europe-dots.json

Natural Earth data is in the public domain.
"""

from __future__ import annotations

import json
import math
import sys

LON0, LON1, LAT0, LAT1 = -25.0, 35.0, 34.0, 71.5
STEP = 0.42  # degrees of latitude between dot rows
SKIP = {"USA", "GRL", "CAN"}
KX = math.cos(math.radians(52))  # squash longitude so mid-Europe keeps its shape


def rings(geom):
    polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
    return polys


def inside_ring(x, y, ring):
    hit = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            hit = not hit
        j = i
    return hit


def inside(lon, lat, polys):
    for poly in polys:
        if inside_ring(lon, lat, poly[0]) and not any(inside_ring(lon, lat, h) for h in poly[1:]):
            return True
    return False


def main(src: str, dst: str) -> None:
    feats = []
    for f in json.load(open(src))["features"]:
        code = f["properties"]["ADM0_A3"]
        if code in SKIP:
            continue
        polys = rings(f["geometry"])
        pts = [p for poly in polys for p in poly[0]]
        bb = (min(p[0] for p in pts), max(p[0] for p in pts), min(p[1] for p in pts), max(p[1] for p in pts))
        if bb[1] < LON0 or bb[0] > LON1 or bb[3] < LAT0 or bb[2] > LAT1:
            continue
        feats.append((code, polys, bb))

    cols = int((LON1 - LON0) * KX / STEP) + 1
    rows = int((LAT1 - LAT0) / STEP) + 1
    dots: dict[str, list[int]] = {}
    for r in range(rows):
        lat = LAT1 - r * STEP
        for c in range(cols):
            lon = LON0 + c * STEP / KX
            for code, polys, bb in feats:
                if bb[0] <= lon <= bb[1] and bb[2] <= lat <= bb[3] and inside(lon, lat, polys):
                    dots.setdefault(code, []).extend([c, r])
                    break

    # Small states can fall between grid points: give each one dot at its centre.
    for code, polys, bb in feats:
        if code not in dots:
            lon, lat = (bb[0] + bb[1]) / 2, (bb[2] + bb[3]) / 2
            if LON0 <= lon <= LON1 and LAT0 <= lat <= LAT1:
                dots[code] = [round((lon - LON0) * KX / STEP), round((LAT1 - lat) / STEP)]

    json.dump({"cols": cols, "rows": rows, "dots": dots}, open(dst, "w"), separators=(",", ":"))
    print(f"{cols}x{rows} grid, {sum(len(v) // 2 for v in dots.values())} dots, {len(dots)} countries")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
