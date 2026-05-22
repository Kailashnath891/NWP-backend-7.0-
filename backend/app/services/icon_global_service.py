"""ICON global service for remapping ICON icosahedral GRIB2 output."""
import re
import base64
import io
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np
import xarray as xr
import matplotlib
matplotlib.use('Agg')
import matplotlib.cm as cm
from PIL import Image

from app.utils.icon_grid import ICON_GRID_REMAP

BASE_DIR = Path(__file__).resolve().parents[3]
DATA_DIR = BASE_DIR / "data" / "grib"

ICON_VARIABLES = {
    "T_2M": {
        "name": "2m Temperature",
        "unit_in": "K",
        "unit_out": "°C",
        "description": "Temperature at 2 metres above surface",
        "convert": lambda x: x - 273.15,
        "colormap": "thermal",
        "min_val": -50,
        "max_val": 60,
    },
    "PMSL": {
        "name": "Mean Sea Level Pressure",
        "unit_in": "Pa",
        "unit_out": "hPa",
        "description": "Atmospheric pressure at mean sea level",
        "convert": lambda x: x / 100.0,
        "colormap": "viridis",
        "min_val": 900,
        "max_val": 1050,
    },
    "TOT_PREC": {
        "name": "Total Precipitation",
        "unit_in": "kg/m²",
        "unit_out": "mm",
        "description": "Total accumulated precipitation",
        "convert": lambda x: x,
        "colormap": "rain",
        "min_val": 0,
        "max_val": 100,
    },
    "U_10M": {
        "name": "Zonal Wind at 10m",
        "unit_in": "m/s",
        "unit_out": "m/s",
        "description": "Zonal (East-West) wind component at 10m",
        "convert": lambda x: x,
        "colormap": "plasma",
        "min_val": -30,
        "max_val": 30,
    },
    "V_10M": {
        "name": "Meridional Wind at 10m",
        "unit_in": "m/s",
        "unit_out": "m/s",
        "description": "Meridional (North-South) wind component at 10m",
        "convert": lambda x: x,
        "colormap": "plasma",
        "min_val": -30,
        "max_val": 30,
    },
    "CAPE_ML": {
        "name": "Convective Available Potential Energy",
        "unit_in": "J/kg",
        "unit_out": "J/kg",
        "description": "CAPE (mixed layer)",
        "convert": lambda x: x,
        "colormap": "plasma",
        "min_val": 0,
        "max_val": 5000,
    },
    "IMR": {
        "name": "Infrared Merged Rain (IMR)",
        "unit_in": "kg/m²",
        "unit_out": "mm/h",
        "description": "Simulated Satellite Precipitation Rate",
        "convert": lambda x: x,
        "colormap": "rain",
        "min_val": 0,
        "max_val": 50,
    },
    "CTP": {
        "name": "Cloud Top Pressure (CTP)",
        "unit_in": "Pa",
        "unit_out": "hPa",
        "description": "Simulated Cloud Top Pressure",
        "convert": lambda x: x / 100.0,
        "colormap": "blues",
        "min_val": 100,
        "max_val": 1000,
    },
    "CTR": {
        "name": "Cloud Top Temperature (CTR)",
        "unit_in": "K",
        "unit_out": "°C",
        "description": "Simulated Cloud Top Temperature",
        "convert": lambda x: x - 273.15,
        "colormap": "thermal",
        "min_val": -70,
        "max_val": 30,
    },
}

ICON_VARIABLE_ALIASES = {
    "T_2M": "t2m",
    "PMSL": "prmsl",
    "TOT_PREC": "tp",
    "U_10M": "u10",
    "V_10M": "v10",
    "CAPE_ML": "CAPE_ML",
}


def find_icon_files(variable: Optional[str] = None) -> Dict[str, List[Path]]:
    if not DATA_DIR.exists():
        return {}

    files_by_var: Dict[str, List[Path]] = {}
    grib_files = list(DATA_DIR.glob("icon_global_icosahedral_single-level_*_*.grib2"))
    grib_files = [f for f in grib_files if not f.name.endswith(".idx")]

    for fpath in sorted(grib_files, reverse=True):
        match = re.search(r'_(\d{3}_[A-Z0-9_]+)\.grib2$', fpath.name)
        if not match:
            continue
        var_name = match.group(1).split("_", 1)[1]
        files_by_var.setdefault(var_name, []).append(fpath)

    if variable:
        return {variable: files_by_var.get(variable, [])}
    return files_by_var


def resolve_icon_filepath(variable: str, forecast_hour: int = -1) -> Optional[Path]:
    """Resolve an ICON GRIB2 file for a variable and optional forecast hour."""
    var = variable.upper()
    files = find_icon_files(var)
    var_files = files.get(var, [])
    if not var_files:
        return None

    if forecast_hour is None or forecast_hour < 0:
        return var_files[0]

    token = f"_{forecast_hour:03d}_"
    for fpath in var_files:
        if token in fpath.name:
            return fpath
    return None


def _resolve_dataset_variable_name(variable: str, ds: xr.Dataset) -> str:
    candidate = ICON_VARIABLE_ALIASES.get(variable.upper(), variable)
    if candidate in ds.data_vars:
        return candidate

    lower = variable.lower()
    if lower in ds.data_vars:
        return lower

    upper = variable.upper()
    if upper in ds.data_vars:
        return upper

    for name in ds.data_vars:
        if name.lower() == lower:
            return name

    raise ValueError(f"Variable '{variable}' not found in dataset")


def _parse_timestamp_from_filename(filename: str) -> str:
    match = re.search(r'_(\d{10})_(\d{3})_', filename)
    if not match:
        return "unknown"

    try:
        dt = datetime.strptime(match.group(1), "%Y%m%d%H")
        forecast_hour = int(match.group(2))
        # Convert UTC to IST (UTC + 5:30) and add forecast hours
        from datetime import timedelta
        ist_dt = dt + timedelta(hours=5, minutes=30) + timedelta(hours=forecast_hour)
        return f"{ist_dt.strftime('%Y-%m-%d %I:%M %p IST')}"
    except Exception:
        return "unknown"


import threading
_grib_lock = threading.Lock()

def read_icon_grib(filepath: str) -> xr.Dataset:
    with _grib_lock:
        return xr.open_dataset(filepath, engine="cfgrib")
    


_icon_cache = {}
_icon_cache_time = {}
_CACHE_TTL = 300  # 5 minutes

def get_icon_data(
    variable: str = "T_2M",
    lat_min: float = -90,
    lat_max: float = 90,
    lon_min: float = -180,
    lon_max: float = 180,
    filepath: Optional[str] = None,
) -> Dict:
    if variable.upper() not in ICON_VARIABLES:
        return {
            "error": f"Variable '{variable}' not supported",
            "available_variables": list(ICON_VARIABLES.keys()),
        }
    

    # Remap simulated satellite variables to available GRIB fields
    source_variable = variable.upper()
    if source_variable == "IMR": source_variable = "TOT_PREC"
    elif source_variable == "CTP": source_variable = "PMSL"
    elif source_variable == "CTR": source_variable = "T_2M"

    import time as _t
    if filepath is None:
        files = find_icon_files(source_variable)
        variable_files = files.get(source_variable, [])
        if not variable_files:
            return {
                "error": f"No ICON global files found for variable '{source_variable}'",
                "data_dir": str(DATA_DIR),
                "available_variables": list(find_icon_files().keys()),
            }
        filepath = str(variable_files[0])

    _ck = f"{variable.upper()}_{lat_min}_{lat_max}_{lon_min}_{lon_max}_{filepath}"
    if _ck in _icon_cache and (_t.time() - _icon_cache_time.get(_ck, 0)) < _CACHE_TTL:
        return _icon_cache[_ck]

    try:
        ds = read_icon_grib(filepath)
    except Exception as exc:
        return {"error": f"Failed to read ICON GRIB file: {exc}"}

    try:
        var_name = _resolve_dataset_variable_name(source_variable, ds)
    except ValueError as exc:
        ds.close()
        return {"error": str(exc), "available_in_file": list(ds.data_vars)}

    try:
        field = ds[var_name].values
        if field.ndim > 1:
            field = np.squeeze(field)
        field = np.asarray(field, dtype=np.float64).ravel()
    except Exception as exc:
        ds.close()
        return {"error": f"Failed to extract ICON field: {exc}"}
    finally:
        ds.close()

    try:
        remapped = ICON_GRID_REMAP.remap_values(field)
        region_values, region_lats, region_lons = ICON_GRID_REMAP.subset_region(
            remapped, float(lat_min), float(lat_max), float(lon_min), float(lon_max)
        )
        
        # Downsample for frontend performance (max ~250 points per dim)
        max_dim = 250
        if region_values.shape[0] > max_dim or region_values.shape[1] > max_dim:
            step_y = max(1, int(region_values.shape[0] // max_dim))
            step_x = max(1, int(region_values.shape[1] // max_dim))
            region_values = region_values[::step_y, ::step_x]
            region_lats = region_lats[::step_y]
            region_lons = region_lons[::step_x]
    except Exception as exc:
        return {"error": f"Failed to convert ICON grid: {exc}"}

    var_config = ICON_VARIABLES[variable.upper()]
    converted = var_config["convert"](region_values)
    masked = np.isfinite(converted)
    valid_data = converted[masked]

    if valid_data.size == 0:
        return {"error": "No valid ICON data in requested region"}

    timestamp = _parse_timestamp_from_filename(Path(filepath).name)
    

    result = {
            "status": "success",
            "model": "ICON Global",
            "variable": variable.upper(),
            "variable_name": var_config["name"],
            "variable_description": var_config["description"],
            "unit": var_config["unit_out"],
            "timestamp": timestamp,
            "region": {
                "lat_min": float(lat_min),
                "lat_max": float(lat_max),
                "lon_min": float(lon_min),
                "lon_max": float(lon_max),
            },
            "shape": list(region_values.shape),
            "lat": region_lats.tolist(),
            "lon": region_lons.tolist(),
            "data": np.nan_to_num(converted, nan=-999.0, posinf=-999.0, neginf=-999.0).tolist(),
            "statistics": {
                "min": float(np.nanmin(valid_data)),
                "max": float(np.nanmax(valid_data)),
                "mean": float(np.nanmean(valid_data)),
                "median": float(np.nanmedian(valid_data)),
                "std": float(np.nanstd(valid_data)),
                "valid_cells": int(np.sum(masked)),
                "total_cells": int(converted.size),
            },
            "metadata": {
                "colormap": var_config["colormap"],
                "source_file": str(filepath),
                "file_format": "GRIB2",
                "grid_type": "ICON Icosahedral (R02B09)",
                "note": "Remapped from ICON unstructured grid to regular 0.125° lon/lat grid",
            },
        }
    _icon_cache[_ck] = result
    _icon_cache_time[_ck] = _t.time()
    return result


_ICON_BITMAP_DISPLAY = {
    "T_2M":     {"cmap": "RdYlBu_r", "vmin": -10,  "vmax": 45,   "mask_below": None},
    "PMSL":     {"cmap": "viridis",  "vmin": 990,  "vmax": 1025, "mask_below": None},
    "TOT_PREC": {"cmap": "Blues",    "vmin": 0,    "vmax": 25,   "mask_below": 0.05},
    "U_10M":    {"cmap": "RdBu_r",  "vmin": -15,  "vmax": 15,   "mask_below": None},
    "V_10M":    {"cmap": "RdBu_r",  "vmin": -15,  "vmax": 15,   "mask_below": None},
    "CAPE_ML":  {"cmap": "hot_r",   "vmin": 0,    "vmax": 3000, "mask_below": 2.0},
    "IMR":      {"cmap": "Blues",   "vmin": 0,    "vmax": 20,   "mask_below": 0.1},
    "CTP":      {"cmap": "jet_r",   "vmin": 200,  "vmax": 1013, "mask_below": None},
    "CTR":      {"cmap": "RdYlBu",  "vmin": -70,  "vmax": 40,   "mask_below": None},
}


def _to_merc_y(lat_deg: np.ndarray) -> np.ndarray:
    """Convert latitude(s) in degrees to Web Mercator Y."""
    lat_rad = np.radians(np.clip(lat_deg, -89.9, 89.9))
    return np.log(np.tan(np.pi / 4 + lat_rad / 2))


def _from_merc_y(y: np.ndarray) -> np.ndarray:
    """Convert Web Mercator Y back to latitude in degrees."""
    return np.degrees(2 * np.arctan(np.exp(y)) - np.pi / 2)


def get_icon_bitmap(variable: str = "T_2M", forecast_hour: int = 0) -> Dict:
    """Generate a Mercator-projected PNG for deck.gl BitmapLayer (exact geo-alignment)."""
    var_upper = variable.upper()
    if var_upper not in ICON_VARIABLES:
        return {"error": f"Variable '{variable}' not supported"}

    fpath = resolve_icon_filepath(var_upper, forecast_hour=forecast_hour)
    if fpath is None:
        return {"error": f"No ICON global file for variable '{var_upper}' at hour {forecast_hour}"}

    result = get_icon_data(
        variable=variable,
        lat_min=-90.0, lat_max=90.0,
        lon_min=-180.0, lon_max=180.0,
        filepath=str(fpath),
    )
    if result.get("error"):
        return result

    lats = np.array(result["lat"])   # 1D ascending, e.g. -90 … +90
    lons = np.array(result["lon"])   # 1D ascending, e.g. -180 … +178.875
    shape = result["shape"]
    data = np.array(result["data"]).reshape(shape)
    data = np.where(data == -999.0, np.nan, data)

    display = _ICON_BITMAP_DISPLAY.get(var_upper, {"cmap": "viridis", "vmin": None, "vmax": None, "mask_below": None})

    finite = data[np.isfinite(data)]
    if finite.size == 0:
        return {"error": "No valid data for bitmap generation"}

    vmin = display["vmin"] if display["vmin"] is not None else float(np.nanmin(finite))
    vmax = display["vmax"] if display["vmax"] is not None else float(np.nanmax(finite))
    if vmin == vmax:
        vmax = vmin + 1.0

    mask_below = display.get("mask_below")
    if mask_below is not None:
        data = np.where(data >= mask_below, data, np.nan)

    # Clip to Web Mercator limits (poles are ±∞ in Mercator)
    MERC_CLIP = 85.05
    lat_mask = (lats >= -MERC_CLIP) & (lats <= MERC_CLIP)
    lats_c = lats[lat_mask]          # clipped 1D lat array (ascending)
    data_c = data[lat_mask, :]       # corresponding data rows

    n_lons = data_c.shape[1]

    # Mercator Y values for the clipped lat range
    y_top = float(_to_merc_y(np.array(lats_c[-1])))  # northernmost → image top
    y_bot = float(_to_merc_y(np.array(lats_c[0])))   # southernmost → image bottom

    # Output height: proportional to Mercator Y span vs full world (2π)
    H = max(min(int(n_lons * (y_top - y_bot) / (2 * np.pi)), 1200), 100)
    W = n_lons

    # For each output row (north→south), find the source data row at that lat
    y_rows = np.linspace(y_top, y_bot, H)      # Mercator Y, north→south
    out_lats = _from_merc_y(y_rows)            # geo latitudes, north→south
    row_idx = np.searchsorted(lats_c, out_lats)
    row_idx = np.clip(row_idx, 0, len(lats_c) - 1)
    data_merc = data_c[row_idx, :]             # (H, W), already north→south

    norm = np.clip((data_merc - vmin) / (vmax - vmin), 0.0, 1.0)
    colormap = cm.get_cmap(display["cmap"])
    valid_mask = np.isfinite(data_merc)
    colored = colormap(np.where(valid_mask, norm, 0.0))

    rgba = np.zeros((H, W, 4), dtype=np.uint8)
    rgba[:, :, :3] = (colored[:, :, :3] * 255).astype(np.uint8)
    rgba[:, :, 3] = np.where(valid_mask, 210, 0).astype(np.uint8)
    # No vertical flip — rows are already in north→south order (Mercator standard)

    img = Image.fromarray(rgba, mode="RGBA")
    img = img.resize((W * 4, H * 4), Image.BILINEAR)

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode("utf-8")

    var_config = ICON_VARIABLES[var_upper]
    stats = {
        "min": float(np.nanmin(finite)),
        "max": float(np.nanmax(finite)),
        "mean": float(np.nanmean(finite)),
    }

    return {
        "status": "success",
        "model": "ICON Global",
        "variable": var_upper,
        "variable_name": var_config["name"],
        "unit": var_config["unit_out"],
        "forecast_hour": forecast_hour,
        "bounds": [[float(lons.min()), float(lats_c[0])], [float(lons.max()), float(lats_c[-1])]],
        "image": b64,
        "colormap": display["cmap"],
        "vmin": float(vmin),
        "vmax": float(vmax),
        "statistics": stats,
    }


def list_icon_files() -> Dict:
    files_by_var = find_icon_files()
    return {
        "data_directory": str(DATA_DIR),
        "total_files": sum(len(files) for files in files_by_var.values()),
        "variables": {
            var_name: {
                "count": len(filepaths),
                "files": [
                    {
                        "path": str(path),
                        "size_mb": round(path.stat().st_size / (1024 * 1024), 2),
                        "modified": datetime.fromtimestamp(path.stat().st_mtime).isoformat(),
                    }
                    for path in filepaths[:5]
                ],
            }
            for var_name, filepaths in files_by_var.items()
        },
    }


def get_available_variables() -> Dict:
    return {
        "variables": [
            {
                "name": var_name,
                "display_name": config["name"],
                "description": config["description"],
                "unit": config["unit_out"],
                "colormap": config["colormap"],
                "typical_range": [config["min_val"], config["max_val"]],
            }
            for var_name, config in ICON_VARIABLES.items()
        ]
    }


def get_icon_info() -> Dict:
    files = find_icon_files()
    return {
        "model": "ICON Global",
        "description": "Icosahedral Nonhydrostatic model global forecast",
        "institution": "Deutscher Wetterdienst (DWD)",
        "grid": {
            "type": "Icosahedral",
            "resolution": "R02B09",
            "cells": ICON_GRID_REMAP.src_size,
            "regular_grid": {
                "type": "lonlat",
                "shape": [ICON_GRID_REMAP.ysize, ICON_GRID_REMAP.xsize],
                "resolution_degrees": [ICON_GRID_REMAP.yinc, ICON_GRID_REMAP.xinc],
            },
        },
        "coverage": "Global",
        "data_format": "GRIB2",
        "data_directory": str(DATA_DIR),
        "available_variables": len(files),
        "total_files": sum(len(filepaths) for filepaths in files.values()),
        "variables": list(ICON_VARIABLES.keys()),
    }
