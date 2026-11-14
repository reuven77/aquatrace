"""
AQUATRACE - generate_upstream_geojson.py
Menghasilkan layer GeoJSON turunan untuk sungai hulu S1 (±5 km ke arah hulu).
Sumber data: river_geom (berbasis gis/river_full_stitched.geojson).
Output: gis/river_upstream_s1.geojson (file turunan, bukan edit manual data mentah).
"""

from __future__ import annotations

import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import river_geom as rg  # noqa: E402

OUTPUT_GEOJSON = ROOT / "gis" / "river_upstream_s1.geojson"
UPSTREAM_KM = 5.0


def generate_upstream_geojson(km: float = UPSTREAM_KM, out_path: Path = OUTPUT_GEOJSON) -> dict:
    """
    Ekstrak koordinat [lon, lat] sungai hulu S1 dari chainage -km hingga 0.0.
    Simpan sebagai GeoJSON LineString.
    """
    pts = rg.reach_lonlat_polyline(-km, 0.0)
    if not pts or len(pts) < 2:
        raise RuntimeError(f"Gagal mengekstrak polyline hulu S1 sepanjang {km} km.")

    geo = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {
                    "name": f"Sungai Cisadane Hulu S1 (~{km} km)",
                    "description": "Lapisan turunan sungai hulu S1 untuk visualisasi dashboard",
                    "upstream_km": km,
                    "chainage_start_km": -km,
                    "chainage_end_km": 0.0,
                    "vertex_count": len(pts),
                },
                "geometry": {
                    "type": "LineString",
                    "coordinates": pts,  # GeoJSON standard: [lon, lat]
                },
            }
        ],
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as f:
        json.dump(geo, f, indent=2, ensure_ascii=False)

    print(f"Berhasil menghasilkan: {out_path} ({len(pts)} koordinat)")
    return geo


if __name__ == "__main__":
    generate_upstream_geojson()
