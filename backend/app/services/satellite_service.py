try:
    import h5py
except Exception:
    h5py = None
import numpy as np
from pathlib import Path

import time as _time
_sat_cache = {}
_sat_cache_ts = {}
_SAT_TTL = 300

def _sat_get(k):
    if k in _sat_cache and (_time.time() - _sat_cache_ts.get(k,0)) < _SAT_TTL:
        return _sat_cache[k]
    return None

def _sat_set(k, v):
    _sat_cache[k] = v
    _sat_cache_ts[k] = _time.time()

BASE_DIR = Path(__file__).resolve().parents[3]
SAT_DIR = BASE_DIR / "data" / "satellite"

PRODUCTS = {
    "IMR": {"name": "Infrared Merged Rain",   "unit": "mm/hr", "variable": "IMR", "pattern": "IMR"},
    "CTP": {"name": "Cloud Top Pressure",     "unit": "hPa",   "variable": "CTP", "pattern": "CTP"},
    "CTT": {"name": "Cloud Top Temperature",  "unit": "K",     "variable": "CTT", "pattern": "CTP"},
}

def get_satellite_list():
    result = []
    for prod, info in PRODUCTS.items():
        files = sorted(SAT_DIR.glob(f"*{info.get('pattern', prod)}*.h5"))
        result.append({
            "id":     prod,
            "name":   info["name"],
            "unit":   info["unit"],
            "files":  len(files),
            "latest": files[-1].name if files else None
        })
    return {"products": result, "total": len(result)}

def get_satellite_data(product: str = "IMR"):
    info = PRODUCTS.get(product.upper())
    if not info:
        return {"error": f"Unknown product '{product}'", "available": list(PRODUCTS.keys())}

    # Check cache first
    cached = _sat_get(product.upper())
    if cached is not None:
        return cached

    pattern = info.get("pattern", product.upper())
    files = sorted(SAT_DIR.glob(f"*{pattern}*.h5"))
    if not files:
        return {"error": f"No files found for product '{product}'"}

    filepath = files[-1]
    try:
        with h5py.File(str(filepath), "r") as f:
            varname = info["variable"]
            if varname not in f:
                return {"error": f"Variable '{varname}' not in file", "keys": list(f.keys())}

            data = np.squeeze(np.array(f[varname][:], dtype=np.float32))

            # Handle fill value — may be scalar or 1-element array
            fill_raw = f[varname].attrs.get("_FillValue", None)
            if fill_raw is not None:
                fill_val = float(fill_raw[0] if hasattr(fill_raw, '__len__') and len(fill_raw) > 0 else fill_raw)
                data[data == fill_val] = np.nan

            # Try both lowercase and Title-case lat/lon keys
            lat_key = next((k for k in ["latitude", "Latitude"] if k in f), None)
            lon_key = next((k for k in ["longitude", "Longitude"] if k in f), None)
            if lat_key is None or lon_key is None:
                return {"error": "Lat/Lon keys not found in file", "keys": list(f.keys())}

            lat = np.array(f[lat_key][:], dtype=np.float64)
            lon = np.array(f[lon_key][:], dtype=np.float64)

            # scale_factor may be scalar or array
            def _attr_float(attr_val, default=1.0):
                if attr_val is None:
                    return default
                if hasattr(attr_val, '__len__') and len(attr_val) > 0:
                    return float(attr_val[0])
                return float(attr_val)

            lat_sf   = _attr_float(f[lat_key].attrs.get("scale_factor", None))
            lon_sf   = _attr_float(f[lon_key].attrs.get("scale_factor", None))
            lat_fill = _attr_float(f[lat_key].attrs.get("_FillValue", None), default=9999.0)
            lon_fill = _attr_float(f[lon_key].attrs.get("_FillValue", None), default=9999.0)

            lat = np.where(lat == lat_fill, np.nan, lat * lat_sf)
            lon = np.where(lon == lon_fill, np.nan, lon * lon_sf)

        step = max(1, data.shape[0] // 200)
        data_s = data[::step, ::step]
        lat_s  = lat[::step] if lat.ndim == 1 else lat[::step, ::step]
        lon_s  = lon[::step] if lon.ndim == 1 else lon[::step, ::step]

        data_clean = np.where(np.isfinite(data_s), data_s, -999).round(2).tolist()
        lat_out    = np.where(np.isfinite(lat_s), lat_s, -999).round(3).tolist()
        lon_out    = np.where(np.isfinite(lon_s), lon_s, -999).round(3).tolist()

        rows = len(data_clean)
        cols = len(data_clean[0]) if rows > 0 and isinstance(data_clean[0], list) else 0

        result = {
            "product": product.upper(),
            "name":    info["name"],
            "unit":    info["unit"],
            "lat":     lat_out,
            "lon":     lon_out,
            "data":    data_clean,
            "shape":   [rows, cols],
            "file":    filepath.name
        }
        _sat_set(product.upper(), result)
        return result
    except Exception as e:
        return {"error": str(e), "file": filepath.name}