from __future__ import annotations

import json
import math
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
GIS = ROOT / "gis"

RIVER = GIS / "river.geojson"

# File yang TIDAK boleh diubah (bahan mentah + sumbu sungai + profil elevasi).
SKIP = {
    "river.geojson",
    "river_raw.geojson",
    "cisadanevector_raw.geojson",
    "vert_cisadane_raw.geojson",
    "river_full_stitched.geojson",
    "river_elevation.geojson",
}

COORD_DECIMALS = 7


def finite_float(value):
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(x):
        return None
    return x


def round_or_none(value, ndigits=6):
    if value is None:
        return None
    try:
        return round(float(value), ndigits)
    except (TypeError, ValueError):
        return None


def haversine_km(lon1, lat1, lon2, lat2):
    r = 6371.0088
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.asin(math.sqrt(a))


def load_river_polyline(path):
    if not path.exists():
        raise FileNotFoundError(
            f"File sungai tidak ada: {path}\n"
            "Pastikan gis/river.geojson berisi garis sungai yang tampil di web."
        )

    with path.open("r", encoding="utf-8") as f:
        geo = json.load(f)

    polylines = []
    for feat in geo.get("features", []):
        geom = feat.get("geometry") or {}
        gtype = geom.get("type")
        lines = []
        if gtype == "LineString":
            lines = [geom.get("coordinates") or []]
        elif gtype == "MultiLineString":
            lines = geom.get("coordinates") or []
        for line in lines:
            pts = []
            for c in line:
                if not isinstance(c, list) or len(c) < 2:
                    continue
                lon = finite_float(c[0])
                lat = finite_float(c[1])
                if lon is None or lat is None:
                    continue
                pts.append((lon, lat))
            if len(pts) >= 2:
                polylines.append(pts)

    if not polylines:
        raise SystemExit("river.geojson tidak berisi LineString yang valid.")

    def length_of(pts):
        total = 0.0
        for i in range(1, len(pts)):
            total += haversine_km(pts[i - 1][0], pts[i - 1][1], pts[i][0], pts[i][1])
        return total

    polylines.sort(key=length_of, reverse=True)
    pts = polylines[0]

    # Orientasi hulu -> hilir. Cisadane selatan -> utara, jadi hulu = lat paling negatif.
    if pts[0][1] > pts[-1][1]:
        pts = pts[::-1]

    cum = [0.0]
    for i in range(1, len(pts)):
        cum.append(cum[-1] + haversine_km(pts[i - 1][0], pts[i - 1][1], pts[i][0], pts[i][1]))

    return pts, cum


def interpolate_at(pts, cum, target):
    if target <= cum[0]:
        return pts[0]
    if target >= cum[-1]:
        return pts[-1]
    for i in range(len(cum) - 1):
        if cum[i] <= target <= cum[i + 1]:
            denom = cum[i + 1] - cum[i]
            frac = 0.0 if denom <= 0.0 else (target - cum[i]) / denom
            lon = pts[i][0] + frac * (pts[i + 1][0] - pts[i][0])
            lat = pts[i][1] + frac * (pts[i + 1][1] - pts[i][1])
            return (lon, lat)
    return pts[-1]


def project_to_polyline(lon, lat, pts, cum):
    """
    Proyeksikan satu titik ke polyline sungai.
    Return: (snap_lon, snap_lat, chainage_km, jarak_meter_ke_sungai)
    """
    best = None
    best_d2 = float("inf")

    for i in range(len(pts) - 1):
        ax, ay = pts[i]
        bx, by = pts[i + 1]

        lat_mid = (ay + by) / 2.0
        m_per_deg_lat = 111320.0
        m_per_deg_lon = 111320.0 * math.cos(math.radians(lat_mid))
        if m_per_deg_lon <= 0.0:
            m_per_deg_lon = 1.0

        vx = (bx - ax) * m_per_deg_lon
        vy = (by - ay) * m_per_deg_lat
        wx = (lon - ax) * m_per_deg_lon
        wy = (lat - ay) * m_per_deg_lat

        vv = vx * vx + vy * vy
        if vv <= 0.0:
            t = 0.0
        else:
            t = (wx * vx + wy * vy) / vv
            if t < 0.0:
                t = 0.0
            elif t > 1.0:
                t = 1.0

        px_m = t * vx
        py_m = t * vy
        dx_m = wx - px_m
        dy_m = wy - py_m
        d2 = dx_m * dx_m + dy_m * dy_m

        if d2 < best_d2:
            best_d2 = d2
            snap_lon = ax + px_m / m_per_deg_lon
            snap_lat = ay + py_m / m_per_deg_lat
            chainage = cum[i] + t * (cum[i + 1] - cum[i])
            best = (snap_lon, snap_lat, chainage, math.sqrt(d2))

    if best is None:
        return (lon, lat, 0.0, 0.0)
    return best


def slice_polyline(pts, cum, c0, c1):
    """
    Ambil potongan polyline antara chainage c0 dan c1 (mengikuti kelokan).
    """
    lo = min(c0, c1)
    hi = max(c0, c1)
    out = [interpolate_at(pts, cum, lo)]
    for p, c in zip(pts, cum):
        if lo < c < hi:
            out.append(p)
    out.append(interpolate_at(pts, cum, hi))

    # Buang duplikat beruntun.
    cleaned = []
    for p in out:
        if not cleaned:
            cleaned.append(p)
            continue
        if (
            round(cleaned[-1][0], COORD_DECIMALS) != round(p[0], COORD_DECIMALS)
            or round(cleaned[-1][1], COORD_DECIMALS) != round(p[1], COORD_DECIMALS)
        ):
            cleaned.append(p)
    return cleaned


def snap_geometry(geom, pts, cum, stats):
    gtype = geom.get("type")

    if gtype == "Point":
        coords = geom.get("coordinates") or []
        if len(coords) >= 2:
            lon = finite_float(coords[0])
            lat = finite_float(coords[1])
            if lon is not None and lat is not None:
                slon, slat, ch, dist = project_to_polyline(lon, lat, pts, cum)
                new_coords = [round_or_none(slon, 7), round_or_none(slat, 7)]
                if len(coords) >= 3:
                    new_coords.append(coords[2])
                geom["coordinates"] = new_coords
                stats["points"] += 1
                stats["shift_m"] += dist
                stats["chainage"].append(ch)
        return geom

    if gtype == "LineString":
        coords = geom.get("coordinates") or []
        if len(coords) >= 2:
            a = coords[0]
            b = coords[-1]
            if len(a) >= 2 and len(b) >= 2:
                alon, alat = finite_float(a[0]), finite_float(a[1])
                blon, blat = finite_float(b[0]), finite_float(b[1])
                if None not in (alon, alat, blon, blat):
                    _, _, c0, d0 = project_to_polyline(alon, alat, pts, cum)
                    _, _, c1, d1 = project_to_polyline(blon, blat, pts, cum)
                    sliced = slice_polyline(pts, cum, c0, c1)
                    geom["coordinates"] = [
                        [round_or_none(p[0], 7), round_or_none(p[1], 7)] for p in sliced
                    ]
                    stats["lines"] += 1
                    stats["shift_m"] += (d0 + d1) / 2.0
        return geom

    if gtype == "MultiPoint":
        geom["coordinates"] = [
            snap_geometry({"type": "Point", "coordinates": c}, pts, cum, stats)["coordinates"]
            for c in (geom.get("coordinates") or [])
        ]
        return geom

    if gtype == "MultiLineString":
        geom["coordinates"] = [
            snap_geometry({"type": "LineString", "coordinates": ln}, pts, cum, stats)["coordinates"]
            for ln in (geom.get("coordinates") or [])
        ]
        return geom

    return geom


def sync_properties_lonlat(props, coords):
    if not isinstance(props, dict) or not isinstance(coords, list) or len(coords) < 2:
        return
    lon = finite_float(coords[0])
    lat = finite_float(coords[1])
    if lon is None or lat is None:
        return
    if "lon" in props:
        props["lon"] = round_or_none(lon, 7)
    if "lat" in props:
        props["lat"] = round_or_none(lat, 7)


def process_file(path, pts, cum):
    with path.open("r", encoding="utf-8") as f:
        geo = json.load(f)

    stats = {"points": 0, "lines": 0, "shift_m": 0.0, "chainage": []}

    for feat in geo.get("features", []):
        geom = feat.get("geometry")
        if not isinstance(geom, dict):
            continue
        snap_geometry(geom, pts, cum, stats)
        if geom.get("type") == "Point":
            sync_properties_lonlat(feat.get("properties"), geom.get("coordinates"))

    if stats["points"] == 0 and stats["lines"] == 0:
        return None

    backup = path.with_suffix(".presnap.geojson")
    if not backup.exists():
        with backup.open("w", encoding="utf-8") as f:
            json.dump(json.load(path.open("r", encoding="utf-8")), f, ensure_ascii=False, indent=2)

    with path.open("w", encoding="utf-8") as f:
        json.dump(geo, f, ensure_ascii=False, indent=2)

    avg_shift = (stats["shift_m"] / float(stats["points"] + stats["lines"])) if (stats["points"] + stats["lines"]) else 0.0
    return stats, avg_shift


def main():
    pts, cum = load_river_polyline(RIVER)
    total_km = cum[-1]

    print("=======================================================")
    print("  AQUATRACE -- Snap All Overlay to River")
    print("=======================================================")
    print(f"  Sumbu sungai : {RIVER.name}")
    print(f"  Panjang      : {total_km:.3f} km")
    print(f"  Folder gis   : {GIS}")
    print("-------------------------------------------------------")

    targets = sorted(
        p for p in GIS.glob("*.geojson")
        if p.name not in SKIP and not p.name.endswith(".presnap.geojson") and not p.name.endswith("_dummy_backup.geojson")
    )

    if not targets:
        print("  Tidak ada file overlay selain river.geojson.")
        print("=======================================================")
        return

    any_change = False
    for path in targets:
        result = process_file(path, pts, cum)
        if result is None:
            print(f"  [lewat] {path.name} (tidak ada Point/LineString yang perlu di-snap)")
            continue
        stats, avg_shift = result
        any_change = True
        print(
            f"  [snap ] {path.name}: "
            f"{stats['points']} titik + {stats['lines']} garis, "
            f"rata-rata geser {avg_shift:.1f} m ke sungai"
        )

    print("-------------------------------------------------------")
    if not any_change:
        print("  Tidak ada yang diubah. Kemungkinan kotak merah & garis oranye")
        print("  TIDAK disimpan sebagai GeoJSON, melainkan digambar langsung oleh")
        print("  web dari angka nowcasting. Lihat catatan lanjutan di bawah.")
    else:
        print("  Selesai. Restart web lalu hard refresh browser (Ctrl + F5).")
    print("=======================================================")

    print()
    print("CATATAN LANJUTAN (baca kalau kotak/garis oranye masih lepas):")
    print("  Skrip ini hanya bisa memperbaiki marker yang berasal dari file .geojson.")
    print("  Kalau setelah restart web kotak merah & garis oranye MASIH di daratan,")
    print("  berarti mereka dihitung langsung oleh model/web pakai garis lurus antar")
    print("  stasiun. Untuk itu perlu diubah cara hitungnya agar mengikuti sungai.")
    print("  Kirimkan ke asisten dua hal kecil ini supaya bisa dibuat patch-nya:")
    print("    1) isi src/source_point.py (atau file yang menghasilkan 'source'/'reach')")
    print("    2) bagian web/app.py atau file JS yang menggambar warna oranye/kotak")
    print("       (cari kata kunci: orange, PolyLine, marker, source, reach, mean, average)")
    print("=======================================================")


if __name__ == "__main__":
    main()