from __future__ import annotations

import json
import math
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
GIS = ROOT / "gis"

RIVER = GIS / "river.geojson"
ELEV = GIS / "river_elevation.geojson"
OUT_STATIONS = GIS / "stations.geojson"

# Chainage target S1-S5 dalam km dari hulu.
DESIRED_CHAINAGES = [0.0, 1.5, 3.0, 4.5, 6.0]

# Pembulatan koordinat.
COORD_DECIMALS = 7


def finite_float(value):
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(x):
        return None
    return x


def haversine_km(lon1, lat1, lon2, lat2):
    r = 6371.0088
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.asin(math.sqrt(a))


def round_or_none(value, ndigits=6):
    if value is None:
        return None
    try:
        return round(float(value), ndigits)
    except (TypeError, ValueError):
        return None


def extract_longest_polyline(path):
    """
    Mengambil polyline terpanjang dari river.geojson.
    Mengembalikan list point dict {"lon","lat"}.
    """
    if not path.exists():
        raise FileNotFoundError(
            f"File garis tidak ada: {path}\n"
            "Pastikan gis/river.geojson sudah ada (garis sungai yang tampil di web)."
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
                pts.append({"lon": lon, "lat": lat})

            # Hapus duplikat beruntun.
            cleaned = []
            for p in pts:
                if not cleaned:
                    cleaned.append(p)
                    continue
                if (
                    round(cleaned[-1]["lon"], COORD_DECIMALS) != round(p["lon"], COORD_DECIMALS)
                    or round(cleaned[-1]["lat"], COORD_DECIMALS) != round(p["lat"], COORD_DECIMALS)
                ):
                    cleaned.append(p)

            if len(cleaned) >= 2:
                polylines.append(cleaned)

    if not polylines:
        raise SystemExit(
            "river.geojson tidak berisi LineString dengan minimal 2 titik.\n"
            "Tidak bisa menempelkan stasiun."
        )

    # Ambil polyline terpanjang sebagai sumbu utama sungai.
    def length_of(pts):
        total = 0.0
        for i in range(1, len(pts)):
            total += haversine_km(pts[i-1]["lon"], pts[i-1]["lat"], pts[i]["lon"], pts[i]["lat"])
        return total

    polylines.sort(key=length_of, reverse=True)
    return polylines[0]


def orient_upstream_to_downstream(pts):
    """
    Mengarahkan urutan titik dari hulu ke hilir.
    Cisadane mengalir selatan -> utara.
    Hulu = latitude lebih negatif (lebih selatan).
    Jadi index 0 harus punya lat paling negatif.
    """
    if len(pts) < 2:
        return pts
    if pts[0]["lat"] > pts[-1]["lat"]:
        pts.reverse()
    return pts


def cumulative_distance(pts):
    cum = [0.0]
    for i in range(1, len(pts)):
        d = haversine_km(pts[i-1]["lon"], pts[i-1]["lat"], pts[i]["lon"], pts[i]["lat"])
        cum.append(cum[-1] + d)
    return cum


def interpolate_at(pts, cum, target):
    if not pts:
        raise ValueError("Polyline kosong.")
    if target <= cum[0]:
        return dict(pts[0]), cum[0]
    if target >= cum[-1]:
        return dict(pts[-1]), cum[-1]
    for i in range(len(cum) - 1):
        if cum[i] <= target <= cum[i + 1]:
            denom = cum[i + 1] - cum[i]
            frac = 0.0 if denom <= 0.0 else (target - cum[i]) / denom
            a = pts[i]
            b = pts[i + 1]
            lon = a["lon"] + frac * (b["lon"] - a["lon"])
            lat = a["lat"] + frac * (b["lat"] - a["lat"])
            return {"lon": lon, "lat": lat}, target
    return dict(pts[-1]), cum[-1]


def load_elevation_profile(path):
    """
    Membaca river_elevation.geojson bila ada.
    Mengembalikan list (chainage_km, elevation_m) yang terurut,
    atau list kosong bila file tidak ada / tidak valid.
    """
    if not path.exists():
        return []

    try:
        with path.open("r", encoding="utf-8") as f:
            geo = json.load(f)
    except Exception:
        return []

    profile = []
    for feat in geo.get("features", []):
        props = feat.get("properties") or {}
        ch = finite_float(props.get("chainage_km"))
        el = finite_float(props.get("elevation_m"))
        if ch is not None and el is not None:
            profile.append((ch, el))

    profile.sort(key=lambda x: x[0])
    return profile


def elevation_at(profile, chainage):
    """
    Mengambil elevasi pada chainage tertentu dari profil,
    dengan interpolasi linear antar titik profil.
    """
    if not profile:
        return None
    if chainage <= profile[0][0]:
        return profile[0][1]
    if chainage >= profile[-1][0]:
        return profile[-1][1]
    for i in range(len(profile) - 1):
        c0, e0 = profile[i]
        c1, e1 = profile[i + 1]
        if c0 <= chainage <= c1:
            denom = c1 - c0
            frac = 0.0 if denom <= 0.0 else (chainage - c0) / denom
            return e0 + frac * (e1 - e0)
    return profile[-1][1]


def write_geojson(path, features):
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"type": "FeatureCollection", "features": features}
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def main():
    pts = extract_longest_polyline(RIVER)
    pts = orient_upstream_to_downstream(pts)
    cum = cumulative_distance(pts)
    total_km = cum[-1]

    profile = load_elevation_profile(ELEV)

    print("=======================================================")
    print("  AQUATRACE -- Snap Stations to River")
    print("=======================================================")
    print(f"  River sumber        : {RIVER}")
    print(f"  Vertices sungai     : {len(pts)}")
    print(f"  Panjang sungai      : {total_km:.3f} km")
    print(f"  Profil elevasi      : {'ADA (' + str(len(profile)) + ' titik)' if profile else 'TIDAK ADA (elevation_m = null)'}")
    print("=======================================================")

    if total_km < 0.5:
        raise SystemExit(
            "Panjang sungai di river.geojson terlalu pendek. "
            "Pastikan river.geojson berisi garis sungai yang benar."
        )

    # Tentukan chainage target.
    if total_km + 1e-9 >= max(DESIRED_CHAINAGES):
        targets = DESIRED_CHAINAGES[:]
    else:
        n = len(DESIRED_CHAINAGES)
        targets = [total_km * i / float(n - 1) for i in range(n)]
        print()
        print("CATATAN:")
        print(f"  Sungai hanya {total_km:.3f} km, lebih pendek dari target 6 km.")
        print("  S1-S5 disebar merata sepanjang sungai.")
        print()

    features = []
    for idx, target in enumerate(targets, start=1):
        pt, actual_ch = interpolate_at(pts, cum, target)
        elev = elevation_at(profile, actual_ch)

        features.append({
            "type": "Feature",
            "geometry": {
                "type": "Point",
                "coordinates": [
                    round_or_none(pt["lon"], 7),
                    round_or_none(pt["lat"], 7),
                ],
            },
            "properties": {
                "station_id": f"S{idx}",
                "chainage_km": round_or_none(actual_ch, 4),
                "elevation_m": round_or_none(elev, 3),
                "lon": round_or_none(pt["lon"], 7),
                "lat": round_or_none(pt["lat"], 7),
                "note": "Ditempelkan ke garis river.geojson oleh snap_stations_to_river.py.",
            },
        })

    write_geojson(OUT_STATIONS, features)

    print("Stasiun baru (sudah di atas alur sungai):")
    for feat in features:
        p = feat["properties"]
        print(
            f"  {p['station_id']}: "
            f"chainage={p['chainage_km']} km, "
            f"elev={p['elevation_m']} m, "
            f"lon={p['lon']}, lat={p['lat']}"
        )

    print()
    print(f"Output ditulis ke: {OUT_STATIONS}")
    print()
    print("Langkah selanjutnya:")
    print("  1. Jalankan source_point.py (posisi stasiun berubah).")
    print("  2. Jalankan export_json.py.")
    print("  3. Restart web, lalu hard refresh browser (Ctrl + F5).")
    print("=======================================================")


if __name__ == "__main__":
    main()