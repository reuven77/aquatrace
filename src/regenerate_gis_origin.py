"""
AQUATRACE - src/regenerate_gis_origin.py
=========================================
Regenerasi layer GIS berbasis origin baru proyeksi GPS sensor S1 ke alur sungai nyata.
- S1 physical sensor GPS: lat=-6.175244, lon=106.629263 (Jembatan Berendeng) diproyeksikan ke centerline gis/river_full_stitched.geojson -> O.
- Segmen studi gis/river.geojson dipotong dari O (c_rel = 0.0) s.d. c_rel = +6.0 km.
- Layer hulu gis/river_upstream_s1.geojson dipotong dari c_rel = -5.0 s.d. c_rel = 0.0 km.
- Profil elevasi gis/river_elevation.geojson diregenerasi sepanjang potongan baru (0..6 km).
- Stasiun gis/stations.geojson: S1 di O, S2-S5 pada chainage seragam 1.5, 3.0, 4.5, 6.0 km.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GIS_DIR = ROOT / "gis"

RIVER_FULL_STITCHED = GIS_DIR / "river_full_stitched.geojson"
VERT_CISADANE_RAW = GIS_DIR / "vert_cisadane_raw.geojson"

OUT_RIVER = GIS_DIR / "river.geojson"
OUT_RIVER_REAL = GIS_DIR / "river_real.geojson"
OUT_UPSTREAM = GIS_DIR / "river_upstream_s1.geojson"
OUT_ELEVATION = GIS_DIR / "river_elevation.geojson"
OUT_STATIONS = GIS_DIR / "stations.geojson"

S1_SENSOR_GPS_LAT = -6.175244
S1_SENSOR_GPS_LON = 106.629263

DESIRED_CHAINAGES = [0.0, 1.5, 3.0, 4.5, 6.0]
COORD_DECIMALS = 7


def haversine_km(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    r = 6371.0088
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.asin(math.sqrt(a))


def load_stitched_polyline(path: Path) -> tuple[list[tuple[float, float]], list[float]]:
    with path.open("r", encoding="utf-8") as f:
        geo = json.load(f)

    feature = geo["features"][0]
    coords = feature["geometry"]["coordinates"]
    pts = [(float(c[0]), float(c[1])) for c in coords]

    # Cisadane mengalir selatan -> utara, hulu = lat paling negatif
    if pts[0][1] > pts[-1][1]:
        pts = pts[::-1]

    cum = [0.0]
    for i in range(1, len(pts)):
        cum.append(cum[-1] + haversine_km(pts[i - 1][0], pts[i - 1][1], pts[i][0], pts[i][1]))

    return pts, cum


def load_elevation_lookup(path: Path) -> dict[tuple[float, float], float]:
    lookup = {}
    with path.open("r", encoding="utf-8") as f:
        geo = json.load(f)

    for feat in geo.get("features", []):
        geom = feat.get("geometry") or {}
        if geom.get("type") != "Point":
            continue
        coords = geom.get("coordinates") or []
        if len(coords) < 3:
            continue
        lon = round(float(coords[0]), COORD_DECIMALS)
        lat = round(float(coords[1]), COORD_DECIMALS)
        z = float(coords[2])
        lookup[(lon, lat)] = z

    return lookup


def project_to_polyline(
    lon: float, lat: float, pts: list[tuple[float, float]], cum: list[float]
) -> tuple[float, float, float, float]:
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
            t = max(0.0, min(1.0, t))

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


def interpolate_at(
    pts: list[tuple[float, float]], cum: list[float], target: float
) -> tuple[float, float]:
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


def slice_polyline(
    pts: list[tuple[float, float]], cum: list[float], c0: float, c1: float
) -> list[tuple[float, float]]:
    lo = min(c0, c1)
    hi = max(c0, c1)
    out = [interpolate_at(pts, cum, lo)]
    for p, c in zip(pts, cum):
        if lo < c < hi:
            out.append(p)
    out.append(interpolate_at(pts, cum, hi))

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


def build_elevation_interpolator(
    pts: list[tuple[float, float]], cum: list[float], elev_lookup: dict[tuple[float, float], float]
):
    z_list = [elev_lookup.get((round(p[0], COORD_DECIMALS), round(p[1], COORD_DECIMALS)), 0.0) for p in pts]

    def get_z_at_cum(c: float) -> float:
        if c <= cum[0]:
            return z_list[0]
        if c >= cum[-1]:
            return z_list[-1]
        for i in range(len(cum) - 1):
            if cum[i] <= c <= cum[i + 1]:
                denom = cum[i + 1] - cum[i]
                t = 0.0 if denom <= 0.0 else (c - cum[i]) / denom
                return z_list[i] + t * (z_list[i + 1] - z_list[i])
        return z_list[-1]

    return get_z_at_cum


def write_geojson(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def main():
    print("================================================================================")
    print("  AQUATRACE -- Redefinisi Origin & Potong Alur Sungai Nyata (gis/)")
    print("================================================================================")

    pts, cum = load_stitched_polyline(RIVER_FULL_STITCHED)
    elev_lookup = load_elevation_lookup(VERT_CISADANE_RAW)
    get_z = build_elevation_interpolator(pts, cum, elev_lookup)

    print(f"Stitched polyline: {len(pts)} vertices, panjang total: {cum[-1]:.3f} km")
    print(f"Elevation lookup : {len(elev_lookup)} titik terverifikasi dari vert_cisadane_raw")

    # Proyeksikan sensor S1 nyata ke polyline stitched
    snap_lon, snap_lat, ch_abs_o, dist_sensor_m = project_to_polyline(
        S1_SENSOR_GPS_LON, S1_SENSOR_GPS_LAT, pts, cum
    )
    origin_o = (round(snap_lon, COORD_DECIMALS), round(snap_lat, COORD_DECIMALS))

    print(f"\n[TITIK ACUAN S1 GPS]")
    print(f"  GPS Terverifikasi : lat={S1_SENSOR_GPS_LAT}, lon={S1_SENSOR_GPS_LON}")
    print(f"  Origin O (Snap)   : lat={origin_o[1]}, lon={origin_o[0]}")
    print(f"  chainage_abs_O    : {ch_abs_o:.4f} km dari hulu stitched")
    print(f"  Jarak GPS ke alur : {dist_sensor_m:.2f} m")

    # 1. Potong segmen studi: c_rel = 0.0 s.d. +6.0 km
    slice_study = slice_polyline(pts, cum, ch_abs_o, ch_abs_o + 6.0)
    cum_study = [0.0]
    for i in range(1, len(slice_study)):
        cum_study.append(cum_study[-1] + haversine_km(
            slice_study[i - 1][0], slice_study[i - 1][1], slice_study[i][0], slice_study[i][1]
        ))
    study_len_km = cum_study[-1]

    river_geo = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[round(p[0], 7), round(p[1], 7)] for p in slice_study],
                },
                "properties": {
                    "name": "Sungai Cisadane segmen Kota Tangerang (S1-S5)",
                    "source": "river_full_stitched.geojson via regenerate_gis_origin.py",
                    "length_km": round(study_len_km, 4),
                    "vertex_count": len(slice_study),
                    "origin_s1": {"lat": origin_o[1], "lon": origin_o[0]},
                },
            }
        ],
    }
    write_geojson(OUT_RIVER, river_geo)
    write_geojson(OUT_RIVER_REAL, river_geo)
    print(f"\n[SUKSES] Segmen studi S1-S5 ditulis ke: {OUT_RIVER}")
    print(f"  Panjang: {study_len_km:.4f} km ({len(slice_study)} vertices)")

    # 2. Potong layer hulu: c_rel = -5.0 s.d. 0.0 km
    slice_up = slice_polyline(pts, cum, ch_abs_o - 5.0, ch_abs_o)
    cum_up = [0.0]
    for i in range(1, len(slice_up)):
        cum_up.append(cum_up[-1] + haversine_km(
            slice_up[i - 1][0], slice_up[i - 1][1], slice_up[i][0], slice_up[i][1]
        ))
    up_len_km = cum_up[-1]

    upstream_geo = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {
                    "name": "Sungai Cisadane Hulu S1 (~5.0 km)",
                    "description": "Lapisan alur sungai hulu S1 dipotong dari origin O",
                    "upstream_km": round(up_len_km, 4),
                    "chainage_start_km": -5.0,
                    "chainage_end_km": 0.0,
                    "vertex_count": len(slice_up),
                },
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[round(p[0], 7), round(p[1], 7)] for p in slice_up],
                },
            }
        ],
    }
    write_geojson(OUT_UPSTREAM, upstream_geo)
    print(f"[SUKSES] Segmen hulu ditulis ke: {OUT_UPSTREAM}")
    print(f"  Panjang: {up_len_km:.4f} km ({len(slice_up)} vertices)")

    # 3. Profil elevasi sepanjang potongan baru (0..6 km)
    elev_features = []
    for p, ch in zip(slice_study, cum_study):
        elev_val = get_z(ch_abs_o + ch)
        elev_features.append({
            "type": "Feature",
            "geometry": {
                "type": "Point",
                "coordinates": [round(p[0], 7), round(p[1], 7)],
            },
            "properties": {
                "chainage_km": round(ch, 4),
                "elevation_m": round(elev_val, 3),
                "lon": round(p[0], 7),
                "lat": round(p[1], 7),
            },
        })
    write_geojson(OUT_ELEVATION, {"type": "FeatureCollection", "features": elev_features})
    print(f"[SUKSES] Profil elevasi ditulis ke: {OUT_ELEVATION} ({len(elev_features)} titik)")

    # 4. Stasiun S1-S5 pada centerline
    stations_features = []
    verification_rows = []

    for idx, ch_rel in enumerate(DESIRED_CHAINAGES, start=1):
        st_id = f"S{idx}"
        ch_abs = ch_abs_o + ch_rel
        pt = interpolate_at(pts, cum, ch_abs)
        elev = get_z(ch_abs)

        # Verifikasi keras jarak ke centerline polyline stitched
        _, _, _, d_to_poly_m = project_to_polyline(pt[0], pt[1], pts, cum)
        is_ok = d_to_poly_m <= 30.0
        verification_rows.append((st_id, ch_rel, pt[0], pt[1], elev, d_to_poly_m, is_ok))

        if not is_ok:
            raise SystemExit(
                f"VERIFIKASI GAGAL! Stasiun {st_id} berjarak {d_to_poly_m:.2f} m > 30 m dari centerline."
            )

        if st_id == "S1":
            props = {
                "station_id": st_id,
                "chainage_km": round(ch_rel, 4),
                "station_type": "physical",
                "station_gps_lat": S1_SENSOR_GPS_LAT,
                "station_gps_lon": S1_SENSOR_GPS_LON,
                "elevation_m": round(elev, 3),
                "lon": round(pt[0], 7),
                "lat": round(pt[1], 7),
                "note": "Proyeksi GPS sensor fisik S1 ke centerline sungai Cisadane.",
            }
        else:
            props = {
                "station_id": st_id,
                "chainage_km": round(ch_rel, 4),
                "station_type": "virtual",
                "station_gps_lat": None,
                "station_gps_lon": None,
                "elevation_m": round(elev, 3),
                "lon": round(pt[0], 7),
                "lat": round(pt[1], 7),
                "note": "Stasiun virtual pada centerline sungai Cisadane.",
            }

        stations_features.append({
            "type": "Feature",
            "geometry": {
                "type": "Point",
                "coordinates": [round(pt[0], 7), round(pt[1], 7)],
            },
            "properties": props,
        })

    write_geojson(OUT_STATIONS, {"type": "FeatureCollection", "features": stations_features})
    print(f"[SUKSES] Stasiun S1-S5 ditulis ke: {OUT_STATIONS}")

    # Tabel Verifikasi
    print("\n================================================================================")
    print("  TABEL VERIFIKASI GEOMETRI STASIUN S1-S5 (HARUS <= 30 M)")
    print("================================================================================")
    print(f"| {'Stasiun':<7} | {'Chainage (km)':<13} | {'Longitude':<11} | {'Latitude':<11} | {'Elev (m)':<8} | {'Jarak ke Alur':<13} | {'Status':<6} |")
    print("|---------|---------------|-------------|-------------|----------|---------------|--------|")
    for st_id, ch, lon, lat, elev, d_m, ok in verification_rows:
        status_str = "OK" if ok else "GAGAL"
        print(f"| {st_id:<7} | {ch:<13.2f} | {lon:<11.7f} | {lat:<11.7f} | {elev:<8.3f} | {d_m:<10.4f} m | {status_str:<6} |")
    print("================================================================================")


if __name__ == "__main__":
    main()
