from __future__ import annotations

import json
import math
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
GIS = ROOT / "gis"

INPUT_VECTOR = GIS / "cisadanevector_raw.geojson"
INPUT_VERTICES = GIS / "vert_cisadane_raw.geojson"

OUT_FULL = GIS / "river_full_stitched.geojson"
OUT_RIVER = GIS / "river_real.geojson"
OUT_ELEV = GIS / "river_elevation.geojson"
OUT_STATION = GIS / "stations_template.geojson"

LON_MIN = 106.60
LON_MAX = 106.70
LAT_MIN = -6.25
LAT_MAX = -6.10

STUDY_LENGTH_KM = 6.0
DESIRED_CHAINAGES = [0.0, 1.0, 2.5, 4.0, 6.0]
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


def key_pt(lon, lat):
    return (round(float(lon), COORD_DECIMALS), round(float(lat), COORD_DECIMALS))


def inside_bbox(lon, lat):
    return LON_MIN <= lon <= LON_MAX and LAT_MIN <= lat <= LAT_MAX


def round_or_none(value, ndigits=6):
    if value is None:
        return None
    try:
        return round(float(value), ndigits)
    except (TypeError, ValueError):
        return None


def load_ways(path):
    if not path.exists():
        raise FileNotFoundError(
            f"File garis tidak ada: {path}\n"
            "Simpan file cisadanevector dari teman QGIS sebagai "
            "gis/cisadanevector_raw.geojson."
        )

    with path.open("r", encoding="utf-8") as f:
        geo = json.load(f)

    ways = []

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
                z = None
                if len(c) >= 3:
                    z = finite_float(c[2])
                pts.append({"lon": lon, "lat": lat, "z": z})

            cleaned = []
            for p in pts:
                if not cleaned:
                    cleaned.append(p)
                    continue
                last_key = key_pt(cleaned[-1]["lon"], cleaned[-1]["lat"])
                this_key = key_pt(p["lon"], p["lat"])
                if last_key != this_key:
                    cleaned.append(p)

            if len(cleaned) >= 2:
                start_key = key_pt(cleaned[0]["lon"], cleaned[0]["lat"])
                end_key = key_pt(cleaned[-1]["lon"], cleaned[-1]["lat"])
                if start_key != end_key:
                    ways.append(cleaned)

    return ways


def load_elevation_lookup(path):
    lookup = {}

    if not path.exists():
        print(f"WARNING: file elevasi tidak ditemukan: {path}")
        print("Script tetap jalan, tapi elevation_m akan null.")
        return lookup, False

    try:
        with path.open("r", encoding="utf-8") as f:
            geo = json.load(f)
    except Exception as exc:
        print(f"WARNING: file elevasi gagal dibaca: {exc}")
        print("Script tetap jalan, tapi elevation_m akan null.")
        return lookup, False

    for feat in geo.get("features", []):
        geom = feat.get("geometry") or {}
        if geom.get("type") != "Point":
            continue

        coords = geom.get("coordinates") or []
        if len(coords) < 2:
            continue

        lon = finite_float(coords[0])
        lat = finite_float(coords[1])
        if lon is None or lat is None:
            continue

        z = None
        if len(coords) >= 3:
            z = finite_float(coords[2])

        if z is None:
            props = feat.get("properties") or {}
            for field in ("z", "elevation", "ele", "height", "z_first_2", "z_first"):
                value = finite_float(props.get(field))
                if value is not None:
                    z = value
                    break

        if z is not None:
            k = key_pt(lon, lat)
            if k in lookup:
                lookup[k] = (lookup[k] + z) / 2.0
            else:
                lookup[k] = z

    return lookup, True


def way_length(way):
    total = 0.0
    for i in range(1, len(way)):
        total += haversine_km(
            way[i - 1]["lon"], way[i - 1]["lat"],
            way[i]["lon"], way[i]["lat"],
        )
    return total


def path_length(points):
    total = 0.0
    for i in range(1, len(points)):
        total += haversine_km(
            points[i - 1]["lon"], points[i - 1]["lat"],
            points[i]["lon"], points[i]["lat"],
        )
    return total


def fill_missing_z(points):
    n = len(points)
    if n < 2:
        return

    dists = [0.0]
    for i in range(1, n):
        d = haversine_km(
            points[i - 1]["lon"], points[i - 1]["lat"],
            points[i]["lon"], points[i]["lat"],
        )
        dists.append(dists[-1] + d)

    known = [i for i, p in enumerate(points) if p.get("z") is not None]
    if not known:
        return

    if known[0] > 0:
        z0 = points[known[0]]["z"]
        for i in range(known[0]):
            points[i]["z"] = z0

    for a, b in zip(known, known[1:]):
        if b <= a + 1:
            continue
        za = points[a]["z"]
        zb = points[b]["z"]
        da = dists[a]
        db = dists[b]
        for i in range(a + 1, b):
            denom = db - da
            frac = 0.0 if denom <= 0.0 else (dists[i] - da) / denom
            points[i]["z"] = za + frac * (zb - za)

    last = known[-1]
    if last < n - 1:
        zl = points[last]["z"]
        for i in range(last + 1, n):
            points[i]["z"] = zl


def orient_path(points):
    if len(points) < 2:
        return
    first = points[0]
    last = points[-1]

    if first.get("z") is not None and last.get("z") is not None:
        if first["z"] < last["z"]:
            points.reverse()
        return

    if first["lat"] > last["lat"]:
        points.reverse()


def stitch_ways(ways, elev_lookup):
    if not ways:
        return []

    adj = {}
    lengths = []
    way_keys = []

    for i, way in enumerate(ways):
        lengths.append(way_length(way))
        sk = key_pt(way[0]["lon"], way[0]["lat"])
        ek = key_pt(way[-1]["lon"], way[-1]["lat"])
        way_keys.append((sk, ek))
        adj.setdefault(sk, []).append((i, 0))
        adj.setdefault(ek, []).append((i, 1))

    def node_score(node):
        z = elev_lookup.get(node)
        if z is not None:
            return (1, float(z))
        return (0, -float(node[1]))

    endpoints = [node for node, items in adj.items() if len(items) == 1]
    endpoints.sort(key=node_score, reverse=True)

    used = set()
    best_path = []
    best_len = -1.0

    def traverse(start_node):
        path = []
        current = start_node
        while True:
            candidates = [
                (wi, role)
                for wi, role in adj.get(current, [])
                if wi not in used
            ]
            if not candidates:
                break
            wi, role = max(candidates, key=lambda x: lengths[x[0]])
            used.add(wi)
            way = ways[wi]
            if role == 0:
                pts = way
                next_node = way_keys[wi][1]
            else:
                pts = list(reversed(way))
                next_node = way_keys[wi][0]
            if not path:
                path.extend([dict(p) for p in pts])
            else:
                first_key = key_pt(pts[0]["lon"], pts[0]["lat"])
                last_key = key_pt(path[-1]["lon"], path[-1]["lat"])
                start_idx = 1 if first_key == last_key else 0
                path.extend([dict(p) for p in pts[start_idx:]])
            current = next_node
        return path

    for ep in endpoints:
        p = traverse(ep)
        if len(p) >= 2:
            l = path_length(p)
            if l > best_len:
                best_len = l
                best_path = p

    if len(used) < len(ways):
        for i, (sk, ek) in enumerate(way_keys):
            if i in used:
                continue
            for node in (sk, ek):
                p = traverse(node)
                if len(p) >= 2:
                    l = path_length(p)
                    if l > best_len:
                        best_len = l
                        best_path = p

    for p in best_path:
        p["z"] = elev_lookup.get(key_pt(p["lon"], p["lat"]))

    fill_missing_z(best_path)
    orient_path(best_path)

    return best_path


def cumulative_distance(points):
    cum = [0.0]
    for i in range(1, len(points)):
        d = haversine_km(
            points[i - 1]["lon"], points[i - 1]["lat"],
            points[i]["lon"], points[i]["lat"],
        )
        cum.append(cum[-1] + d)
    return cum


def interpolate_at(points, cum, target):
    if not points:
        raise ValueError("Polyline kosong.")
    if target <= cum[0]:
        return dict(points[0]), cum[0]
    if target >= cum[-1]:
        return dict(points[-1]), cum[-1]
    for i in range(len(cum) - 1):
        if cum[i] <= target <= cum[i + 1]:
            denom = cum[i + 1] - cum[i]
            frac = 0.0 if denom <= 0.0 else (target - cum[i]) / denom
            a = points[i]
            b = points[i + 1]
            lon = a["lon"] + frac * (b["lon"] - a["lon"])
            lat = a["lat"] + frac * (b["lat"] - a["lat"])
            z = None
            if a.get("z") is not None and b.get("z") is not None:
                z = a["z"] + frac * (b["z"] - a["z"])
            elif a.get("z") is not None:
                z = a["z"]
            elif b.get("z") is not None:
                z = b["z"]
            return {"lon": lon, "lat": lat, "z": z}, target
    return dict(points[-1]), cum[-1]


def select_segment_in_bbox(points, cum):
    segments = []
    cur_pts = []
    cur_cum = []

    for p, c in zip(points, cum):
        if inside_bbox(p["lon"], p["lat"]):
            cur_pts.append(dict(p))
            cur_cum.append(float(c))
        else:
            if len(cur_pts) >= 2:
                segments.append((cur_pts, cur_cum))
            cur_pts = []
            cur_cum = []

    if len(cur_pts) >= 2:
        segments.append((cur_pts, cur_cum))

    if not segments:
        return None

    best = None
    best_len = -1.0
    for pts, cums in segments:
        seg_len = cums[-1] - cums[0]
        if seg_len > best_len:
            best_len = seg_len
            best = (pts, cums)

    pts, cums = best
    offset = cums[0]
    rel_cum = [c - offset for c in cums]
    return pts, rel_cum, rel_cum[-1]


def trim_to_length(points, cum, max_km):
    if not points:
        return points, cum, 0.0
    if cum[-1] <= max_km + 1e-9:
        return points, cum, cum[-1]

    new_pts = []
    new_cum = []
    for p, c in zip(points, cum):
        if c < max_km - 1e-9:
            new_pts.append(dict(p))
            new_cum.append(c)

    end_pt, _ = interpolate_at(points, cum, max_km)
    new_pts.append(end_pt)
    new_cum.append(max_km)
    return new_pts, new_cum, max_km


def write_geojson(path, features):
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"type": "FeatureCollection", "features": features}
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def write_line_geojson(path, points, name, extra_props=None):
    coords = [[round_or_none(p["lon"], 7), round_or_none(p["lat"], 7)] for p in points]
    props = {"name": name, "source": "prepare_gis_cisadane_v2.py"}
    if extra_props:
        props.update(extra_props)
    feature = [{
        "type": "Feature",
        "geometry": {"type": "LineString", "coordinates": coords},
        "properties": props,
    }]
    write_geojson(path, feature)


def write_elevation_geojson(path, points, cum):
    features = []
    for p, ch in zip(points, cum):
        features.append({
            "type": "Feature",
            "geometry": {
                "type": "Point",
                "coordinates": [round_or_none(p["lon"], 7), round_or_none(p["lat"], 7)],
            },
            "properties": {
                "chainage_km": round_or_none(ch, 4),
                "elevation_m": round_or_none(p.get("z"), 3),
                "lon": round_or_none(p["lon"], 7),
                "lat": round_or_none(p["lat"], 7),
            },
        })
    write_geojson(path, features)


def write_station_template_geojson(path, points, cum, total_km):
    if total_km + 1e-9 >= STUDY_LENGTH_KM:
        targets = DESIRED_CHAINAGES[:]
    else:
        if len(DESIRED_CHAINAGES) <= 1:
            targets = [0.0]
        else:
            targets = [
                total_km * i / float(len(DESIRED_CHAINAGES) - 1)
                for i in range(len(DESIRED_CHAINAGES))
            ]

    features = []
    for idx, target in enumerate(targets, start=1):
        pt, actual_ch = interpolate_at(points, cum, target)
        features.append({
            "type": "Feature",
            "geometry": {
                "type": "Point",
                "coordinates": [round_or_none(pt["lon"], 7), round_or_none(pt["lat"], 7)],
            },
            "properties": {
                "station_id": f"S{idx}",
                "chainage_km": round_or_none(actual_ch, 4),
                "elevation_m": round_or_none(pt.get("z"), 3),
                "lon": round_or_none(pt["lon"], 7),
                "lat": round_or_none(pt["lat"], 7),
                "note": "Template otomatis. Review sebelum dijadikan stations.geojson final.",
            },
        })

    write_geojson(path, features)
    return features


def main():
    ways = load_ways(INPUT_VECTOR)
    if not ways:
        raise SystemExit("Tidak ada LineString yang terbaca dari cisadanevector_raw.geojson.")

    elev_lookup, has_elev_file = load_elevation_lookup(INPUT_VERTICES)

    full_path = stitch_ways(ways, elev_lookup)
    if len(full_path) < 2:
        raise SystemExit("Penyambungan LineString gagal menghasilkan polyline yang cukup panjang.")

    full_cum = cumulative_distance(full_path)
    full_km = full_cum[-1]

    print("=======================================================")
    print("  AQUATRACE -- Prepare GIS Cisadane v2")
    print("=======================================================")
    print(f"  Input garis 2D       : {INPUT_VECTOR}")
    print(f"  Input elevasi        : {INPUT_VERTICES}")
    print(f"  File elevasi terbaca : {'YA' if has_elev_file else 'TIDAK'}")
    print(f"  Jumlah way mentah    : {len(ways)}")
    print(f"  Vertices hasil stitch: {len(full_path)}")
    print(f"  Panjang sungai utuh  : {full_km:.3f} km")
    print(f"  Titik elevasi lookup : {len(elev_lookup)}")
    print("=======================================================")

    write_line_geojson(
        OUT_FULL, full_path,
        "Sungai Cisadane utuh hasil penyambungan otomatis",
        {"length_km": round_or_none(full_km, 4), "vertex_count": len(full_path)},
    )

    selected = select_segment_in_bbox(full_path, full_cum)

    if selected is None:
        print()
        print("WARNING:")
        print("  Tidak ada segmen yang masuk bounding box studi.")
        print("  Script memakai fallback: 6 km pertama dari hulu sungai utuh.")
        print("  Kalau ini bukan segmen Kota Tangerang, ubah LON_MIN, LON_MAX,")
        print("  LAT_MIN, LAT_MAX di bagian atas script, lalu jalankan ulang.")
        print()
        pts, cum, total_km = trim_to_length(full_path, full_cum, STUDY_LENGTH_KM)
    else:
        pts, cum, total_km = selected
        pts, cum, total_km = trim_to_length(pts, cum, STUDY_LENGTH_KM)

    if total_km < 1.0:
        raise SystemExit("Segmen terpilih terlalu pendek. Cek bounding box atau file garis dari teman QGIS.")

    known_z = sum(1 for p in pts if p.get("z") is not None)
    z_pct = (known_z / float(len(pts))) * 100.0 if pts else 0.0

    print("Segmen studi terpilih:")
    print(f"  Bounding box          : lon {LON_MIN} sampai {LON_MAX}")
    print(f"                        lat {LAT_MIN} sampai {LAT_MAX}")
    print(f"  Panjang segmen studi  : {total_km:.3f} km")
    print(f"  Vertices segmen studi : {len(pts)}")
    print(f"  Elevasi terisi        : {known_z} / {len(pts)} ({z_pct:.1f}%)")
    print("=======================================================")

    write_line_geojson(
        OUT_RIVER, pts,
        "Sungai Cisadane segmen Kota Tangerang",
        {"length_km": round_or_none(total_km, 4), "vertex_count": len(pts)},
    )

    write_elevation_geojson(OUT_ELEV, pts, cum)

    station_features = write_station_template_geojson(OUT_STATION, pts, cum, total_km)

    print("Output yang dibuat:")
    print(f"  River full QC        : {OUT_FULL}")
    print(f"  River 2D untuk web   : {OUT_RIVER}")
    print(f"  Elevation profile    : {OUT_ELEV}")
    print(f"  Station template     : {OUT_STATION}")
    print()
    print("Stasiun template:")
    for feat in station_features:
        p = feat["properties"]
        print(
            f"  {p['station_id']}: "
            f"chainage={p['chainage_km']} km, "
            f"elev={p['elevation_m']} m, "
            f"lon={p['lon']}, lat={p['lat']}"
        )
    print()
    print("Catatan penting:")
    print("  - river_real.geojson adalah garis 2D untuk web/Leaflet.")
    print("  - river_elevation.geojson adalah profil elevasi terpisah.")
    print("  - stations_template.geojson harus kamu review dulu.")
    print("  - Jangan langsung menimpa stations.geojson sebelum validasi.")
    print("  - Jika elevasi banyak null, pastikan vert_cisadane_raw.geojson lengkap.")
    print("=======================================================")


if __name__ == "__main__":
    main()