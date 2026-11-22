from __future__ import annotations

import json
import math
import warnings
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RIVER_PATH = ROOT / "gis" / "river.geojson"
RIVER_FULL_PATH = ROOT / "gis" / "river_full_stitched.geojson"

COORD_DECIMALS = 7
_CACHE = {}

# Batas chainage negatif (hulu S1) yang didukung dari sungai stitched
MAX_UPSTREAM_STITCHED_KM = 10.0


def _finite(value):
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(x):
        return None
    return x


def _haversine_km(lon1, lat1, lon2, lat2):
    r = 6371.0088
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.asin(math.sqrt(a))


def _extract_polylines(geo):
    """Ekstrak semua polyline dari GeoJSON, return list of list of (lon, lat)."""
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
                lon = _finite(c[0])
                lat = _finite(c[1])
                if lon is None or lat is None:
                    continue
                pts.append((lon, lat))
            cleaned = []
            for p in pts:
                if not cleaned:
                    cleaned.append(p)
                    continue
                if (
                    round(cleaned[-1][0], COORD_DECIMALS) != round(p[0], COORD_DECIMALS)
                    or round(cleaned[-1][1], COORD_DECIMALS) != round(p[1], COORD_DECIMALS)
                ):
                    cleaned.append(p)
            if len(cleaned) >= 2:
                polylines.append(cleaned)
    return polylines


def _orient_upstream_first(pts):
    """Cisadane mengalir selatan -> utara, hulu = latitude paling negatif."""
    if pts[0][1] > pts[-1][1]:
        return pts[::-1]
    return pts


def _build_cumulative(pts):
    """Bangun array kumulatif jarak (km) dari titik pertama."""
    cum = [0.0]
    for i in range(1, len(pts)):
        cum.append(cum[-1] + _haversine_km(pts[i - 1][0], pts[i - 1][1], pts[i][0], pts[i][1]))
    return cum


def _find_nearest_vertex(pts, target_lon, target_lat):
    """Cari indeks vertex terdekat ke target (lon, lat)."""
    best_idx = 0
    best_d = float("inf")
    for i, (lon, lat) in enumerate(pts):
        d = _haversine_km(lon, lat, target_lon, target_lat)
        if d < best_d:
            best_d = d
            best_idx = i
    return best_idx, best_d


def _load_stitched_extended():
    """
    Muat river_full_stitched.geojson dan bangun polyline yang diperluas ke hulu S1.

    Strategi:
    1. Muat stitched polyline (1547 titik Cisadane penuh)
    2. Temukan vertex S1 di stitched (match persis / terdekat)
    3. Muat river.geojson (S1→S5, 38 titik) untuk bagian hilir
    4. Gabung: titik hulu dari stitched + river.geojson untuk S1→S5
    5. Set chainage 0 = S1

    Ini memastikan:
    - Chainage >= 0: perilaku IDENTIK dengan sebelumnya (pakai river.geojson)
    - Chainage < 0: ikuti sungai nyata dari stitched

    Return: (pts, cum) atau (None, None)
    """
    cache_key = "__stitched_extended__"
    if cache_key in _CACHE:
        return _CACHE[cache_key]

    if not RIVER_FULL_PATH.exists():
        _CACHE[cache_key] = (None, None)
        return None, None

    # Muat stitched
    try:
        with RIVER_FULL_PATH.open("r", encoding="utf-8") as f:
            geo_full = json.load(f)
    except Exception:
        _CACHE[cache_key] = (None, None)
        return None, None

    full_polylines = _extract_polylines(geo_full)
    if not full_polylines:
        _CACHE[cache_key] = (None, None)
        return None, None

    # Ambil polyline terpanjang
    full_polylines.sort(key=lambda p: sum(
        _haversine_km(p[i-1][0], p[i-1][1], p[i][0], p[i][1])
        for i in range(1, len(p))
    ), reverse=True)
    full_pts = _orient_upstream_first(full_polylines[0])

    # Muat river.geojson (S1→S5) untuk bagian hilir
    river_pts, river_cum = _load_polyline_basic(RIVER_PATH)
    if river_pts is None:
        # Tanpa river.geojson, kita tidak bisa menjamin perilaku S1→S5 identik
        _CACHE[cache_key] = (None, None)
        return None, None

    # S1 = titik pertama river.geojson
    s1_lon, s1_lat = river_pts[0]

    # Cari S1 di stitched (toleransi 150 m karena jarak antar-vertex stitched Cisadane mencapai ~145 m)
    s1_idx, s1_dist = _find_nearest_vertex(full_pts, s1_lon, s1_lat)
    if s1_dist > 0.15:  # > 150 m berarti file stitched mungkin salah
        warnings.warn(
            f"S1 ({s1_lat}, {s1_lon}) berjarak {s1_dist * 1000:.0f} m dari vertex terdekat stitched. "
            f"Fallback ke river.geojson saja."
        )
        _CACHE[cache_key] = (None, None)
        return None, None

    # Potong titik hulu dari stitched: dari s1_idx ke hulu (indeks lebih kecil)
    # Hitung seberapa jauh kita bisa mundur (max MAX_UPSTREAM_STITCHED_KM)
    upstream_cum = 0.0
    upstream_start_idx = s1_idx
    for i in range(s1_idx, 0, -1):
        seg = _haversine_km(full_pts[i][0], full_pts[i][1], full_pts[i-1][0], full_pts[i-1][1])
        if upstream_cum + seg > MAX_UPSTREAM_STITCHED_KM:
            break
        upstream_cum += seg
        upstream_start_idx = i - 1

    # Bangun polyline gabungan: hulu stitched + river.geojson (S1→S5)
    # Bagian hulu: stitched[upstream_start_idx .. s1_idx] (tidak termasuk s1_idx sendiri,
    # karena river_pts[0] == S1)
    upstream_pts = list(full_pts[upstream_start_idx : s1_idx])  # sampai sebelum S1
    combined_pts = upstream_pts + list(river_pts)

    # Bangun kumulatif, tapi kita perlu chainage 0 = S1
    # S1 ada di indeks len(upstream_pts) di combined_pts
    raw_cum = _build_cumulative(combined_pts)
    s1_offset = raw_cum[len(upstream_pts)]  # jarak dari start ke S1
    cum = [c - s1_offset for c in raw_cum]

    _CACHE[cache_key] = (combined_pts, cum)
    return combined_pts, cum


def _load_polyline_basic(path):
    """
    Versi dasar _load_polyline: muat polyline terpanjang, orientasi hulu→hilir.
    Tidak ada stitched extension. Dipakai untuk river.geojson dan custom paths.
    Return: (pts, cum) atau (None, None).
    """
    key = str(path)
    if key in _CACHE:
        return _CACHE[key]

    if not path.exists():
        _CACHE[key] = (None, None)
        return None, None

    try:
        with path.open("r", encoding="utf-8") as f:
            geo = json.load(f)
    except Exception:
        _CACHE[key] = (None, None)
        return None, None

    polylines = _extract_polylines(geo)
    if not polylines:
        _CACHE[key] = (None, None)
        return None, None

    polylines.sort(key=lambda p: sum(
        _haversine_km(p[i-1][0], p[i-1][1], p[i][0], p[i][1])
        for i in range(1, len(p))
    ), reverse=True)
    pts = _orient_upstream_first(polylines[0])
    cum = _build_cumulative(pts)

    _CACHE[key] = (pts, cum)
    return pts, cum


def _load_polyline(path):
    """
    Ambil polyline dari file GeoJSON, diorientasi hulu -> hilir.

    Jika path == RIVER_PATH (default) DAN river_full_stitched.geojson ada,
    gunakan polyline gabungan (stitched hulu + river.geojson untuk S1→S5)
    agar chainage < 0 mengikuti sungai nyata.

    Jika river_path kustom diberikan (tes sintetis) atau stitched tidak ada,
    gunakan file yang diminta saja (perilaku lama: ekstrapolasi garis lurus).

    Return: (pts, cum) atau (None, None).
    """
    resolved = Path(path).resolve()
    default_resolved = RIVER_PATH.resolve()

    # Hanya untuk path default (river.geojson), coba pakai stitched
    if resolved == default_resolved:
        ext_pts, ext_cum = _load_stitched_extended()
        if ext_pts is not None:
            return ext_pts, ext_cum

    # Fallback: muat file biasa
    return _load_polyline_basic(path)


# Jarak (km) sepanjang sungai yang dipakai untuk menaksir arah ujung sungai
_EXTRAP_REF_KM = 0.3
# Ekstrapolasi di luar polyline dibatasi agar tidak melantur
MAX_EXTRAPOLATION_KM = 5.0


def _extrapolate(pts, cum, target):
    """
    Titik di luar polyline (chainage < min atau > max).
    Diekstrapolasi garis lurus mengikuti arah ujung sungai (aproksimasi
    bidang datar, memadai untuk beberapa km). Dibatasi MAX_EXTRAPOLATION_KM.
    """
    total = cum[-1]
    if target < cum[0]:
        dist = min(cum[0] - target, MAX_EXTRAPOLATION_KM)
        anchor = pts[0]
        ref = _interp(pts, cum, cum[0] + min(_EXTRAP_REF_KM, total - cum[0]))
        sign = -1.0
    else:
        dist = min(target - total, MAX_EXTRAPOLATION_KM)
        anchor = pts[-1]
        ref = _interp(pts, cum, total - min(_EXTRAP_REF_KM, total - cum[0]))
        sign = -1.0
    ref_km = min(_EXTRAP_REF_KM, total - cum[0])
    if ref_km <= 0:
        return anchor
    # vektor arah dari anchor menuju ref (ke dalam sungai); extrapolasi = berlawanan
    dlon = (ref[0] - anchor[0]) / ref_km
    dlat = (ref[1] - anchor[1]) / ref_km
    return (anchor[0] + sign * dlon * dist, anchor[1] + sign * dlat * dist)


def _interp(pts, cum, target):
    if cum[0] < -1e-6:
        # Mode sungai gabungan (stitched): hulu S1 dibatasi hingga awal polyline stitched (~10 km)
        if target < cum[0]:
            warnings.warn(
                f"Chainage {target:.2f} km melebihi batas hulu polyline ({cum[0]:.2f} km). Di-clamp.",
                UserWarning,
                stacklevel=2,
            )
            return pts[0]
        if target > cum[-1]:
            return _extrapolate(pts, cum, target)
    else:
        # Mode dasar / fallback: ekstrapolasi garis lurus
        if target < cum[0] or target > cum[-1]:
            return _extrapolate(pts, cum, target)
    if target == cum[0]:
        return pts[0]
    if target == cum[-1]:
        return pts[-1]
    for i in range(len(cum) - 1):
        if cum[i] <= target <= cum[i + 1]:
            denom = cum[i + 1] - cum[i]
            frac = 0.0 if denom <= 0.0 else (target - cum[i]) / denom
            lon = pts[i][0] + frac * (pts[i + 1][0] - pts[i][0])
            lat = pts[i][1] + frac * (pts[i + 1][1] - pts[i][1])
            return (lon, lat)
    return pts[-1]


def chainage_to_lonlat(chainage_km, river_path=None):
    """
    Konversi chainage (km dari S1) ke koordinat di sepanjang polyline sungai.
    Chainage < 0: mengikuti sungai nyata (dari stitched) atau ekstrapolasi garis
    lurus (fallback). Chainage > panjang sungai: ekstrapolasi garis lurus (maks 5 km).
    Return (lon, lat) atau None bila river tidak tersedia.
    """
    c = _finite(chainage_km)
    if c is None:
        return None
    path = Path(river_path) if river_path is not None else RIVER_PATH
    pts, cum = _load_polyline(path)
    if pts is None:
        return None
    return _interp(pts, cum, c)


def chainage_to_latlon(chainage_km, river_path=None):
    """
    Sama seperti chainage_to_lonlat, tapi return (lat, lon) agar cocok
    dengan konvensi source_point.py.
    """
    out = chainage_to_lonlat(chainage_km, river_path)
    if out is None:
        return None
    lon, lat = out
    return (lat, lon)


def reach_lonlat_polyline(c_start, c_end, river_path=None):
    """
    Potongan koordinat sepanjang sungai dari chainage c_start ke c_end.
    Return list of [lon, lat] atau None.
    """
    cs = _finite(c_start)
    ce = _finite(c_end)
    if cs is None or ce is None:
        return None
    path = Path(river_path) if river_path is not None else RIVER_PATH
    pts, cum = _load_polyline(path)
    if pts is None:
        return None
    lo = min(cs, ce)
    hi = max(cs, ce)
    out = [_interp(pts, cum, lo)]
    for p, c in zip(pts, cum):
        if lo < c < hi:
            out.append(p)
    out.append(_interp(pts, cum, hi))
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
    return [[round(x, 7), round(y, 7)] for (x, y) in cleaned]


def reach_latlon_polyline(c_start, c_end, river_path=None):
    """
    Sama seperti reach_lonlat_polyline, tapi return list of [lat, lon].
    Dipakai oleh source_point.py untuk field reach_polyline di JSON dashboard.
    """
    lonlat = reach_lonlat_polyline(c_start, c_end, river_path)
    if lonlat is None:
        return None
    return [[lat, lon] for lon, lat in lonlat]


def get_upstream_polyline_latlon(km=5.0):
    """
    Return list of [lat, lon] untuk sungai hulu S1 (chainage -km hingga 0).
    Dipakai untuk membuat gis/river_upstream_s1.geojson.
    Return None jika stitched tidak tersedia.
    """
    pts, cum = _load_stitched_extended()
    if pts is None:
        return None
    # chainage -km sampai 0
    start_c = max(-km, cum[0])
    result = reach_lonlat_polyline(start_c, 0.0)
    if result is None:
        return None
    return [[lat, lon] for lon, lat in result]


def clear_cache():
    """Hapus cache (untuk tes)."""
    _CACHE.clear()
