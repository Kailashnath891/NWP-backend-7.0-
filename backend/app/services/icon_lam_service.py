"""
ICON LAM forecast visualization service (V2 - Remapped Output support).

Data sources:
  Priority: nwp_india_sfc_ml_<datetime>.nc (Remapped 0.1 deg regular grid)
  Fallback: Restart files (Unstructured grid reconstruction)
"""

import numpy as np
import base64
import io
import netCDF4 as nc
import matplotlib
matplotlib.use('Agg')
import matplotlib.cm as cm
from PIL import Image
from pathlib import Path
from typing import Dict, List
import time as _time
from datetime import datetime, timedelta
import re
from scipy.interpolate import griddata
from scipy.ndimage import gaussian_filter

# ── Paths ─────────────────────────────────────────────────────────────────────

# Direct to backend(4.0) simulation engine
BASE_DIR = Path(__file__).resolve().parents[3]
SIM_DIR = BASE_DIR / "simulation_engine"
SYS_DIR = BASE_DIR / "simulation_engine"

GRID_FILE    = SIM_DIR / "india_lam_R02B07_DOM01.nc"
IFS_H0_FILE  = SIM_DIR / "ifs2icon_R2B07_DOM01.nc" # Using the one in sim_engine

FORECAST_HOURS = list(range(13)) # 0 to 12 hourly

# Regular grid definitions (from namelist)
# reg_lon_def = 60.0, 0.1, 100.0 (401 points)
# reg_lat_def = 5.0, 0.1, 40.0 (351 points)
REG_GRID_NY, REG_GRID_NX = 351, 401

LAM_VARIABLES = {
    "t_2m":    {"name": "2m Temperature",            "unit": "°C",    "nc_var": "temp"},
    "u_10m":   {"name": "10m Zonal Wind",            "unit": "m/s",   "nc_var": "u"},
    "v_10m":   {"name": "10m Meridional Wind",       "unit": "m/s",   "nc_var": "v"},
    "pres_msl":{"name": "MSL Pressure",              "unit": "hPa",   "nc_var": "pres"},
    "tqv":     {"name": "Total Column Water Vapour", "unit": "kg/m²", "nc_var": "qv"},
    "tot_prec":{"name": "Total Precipitation",       "unit": "mm",    "nc_var": "tot_prec"},
    "cape_ml": {"name": "CAPE",                      "unit": "J/kg",  "nc_var": "cape_ml"},
    "clct":    {"name": "Total Cloud Cover",         "unit": "%",     "nc_var": "clct"},
}

_CACHE: dict = {}
_CACHE_TTL = 300 

_grid_data = None

def _get_filename_for_hour(hour: int) -> str:
    # Target format: nwp_india_sfc_ml_20260209T000000Z.nc
    base_dt = datetime(2026, 2, 9, 0, 0)
    target_dt = base_dt + timedelta(hours=hour)
    return f"nwp_india_sfc_ml_{target_dt.strftime('%Y%m%dT%H%M%S')}Z.nc"

def get_lam_forecast_hours() -> List[int]:
    """Dynamically detect hours that have non-zero data."""
    available = []
    for h in range(13):
        fname = f"nwp_india_sfc_ml_20260209T{h:02d}0000Z.nc"
        fpath = SIM_DIR / fname
        if fpath.exists():
            try:
                with nc.Dataset(str(fpath), 'r') as ds:
                    if ds.dimensions["time"].size > 0:
                        available.append(h)
            except:
                pass
    return available

def get_lam_levels() -> List[Dict]:
    """Returns available vertical levels with their average pressure in hPa."""
    fpath = _get_latest_lam_file()
    try:
        with nc.Dataset(str(fpath), 'r') as ds:
            if "pres" not in ds.variables:
                return [{"idx": 0, "pressure_hPa": 1000.0, "label": "Surface"}]
            
            p_var = ds.variables["pres"]
            # p_var shape is (time, height, lat, lon)
            levels = []
            for i in range(p_var.shape[1]):
                # Calculate average pressure for this level across the domain
                p_avg = float(np.mean(p_var[0, i, :, :])) / 100.0
                levels.append({
                    "idx": i,
                    "pressure_hPa": round(p_avg, 1),
                    "label": f"{round(p_avg)} hPa"
                })
            # Return levels sorted by pressure (descending, so surface is first)
            return sorted(levels, key=lambda x: x["pressure_hPa"], reverse=True)
    except:
        return [{"idx": 29, "pressure_hPa": 1000.0, "label": "Surface"}]

def get_lam_variables():
    return {"variables": [{"name": k, "display_name": v["name"], "unit": v["unit"]} for k, v in LAM_VARIABLES.items()]}

def get_lam_data(variable: str = "t_2m", time_idx: int = 0, level_idx: int = -1) -> Dict:
    var_lower = variable.lower()
    if var_lower not in LAM_VARIABLES:
        return {"error": f"Variable '{variable}' not supported"}
    
    hour = time_idx
    ck = f"lam_v2_{var_lower}_{hour}_{level_idx}"
    cached = _CACHE.get(ck)
    if cached and (_time.time() - cached[1]) < _CACHE_TTL:
        return cached[0]

    fname = _get_filename_for_hour(hour)
    fpath = SIM_DIR / fname
    
    try:
        if not fpath.exists():
            # Fallback to h=0 if within first hour
            if hour == 0:
                 # Check if the file name exists without ml_
                 fpath = SIM_DIR / f"nwp_india_sfc_ml_20260209T000000Z.nc"
            
            if not fpath.exists():
                return {"status": "pending", "message": f"Forecast hour {hour} not yet generated"}

        with nc.Dataset(str(fpath)) as f:
            vinfo = LAM_VARIABLES[var_lower]
            nc_var_name = vinfo["nc_var"]
            
            if nc_var_name not in f.variables:
                 return {"error": f"Variable {nc_var_name} missing in output file"}
            
            # Check if file is still being written (time=0)
            if f.dimensions["time"].size == 0:
                return {"status": "pending", "message": "File created but no data written yet"}

            # ICON Remapped output can be (time, lat, lon) or (time, height, lat, lon)
            nc_var = f.variables[nc_var_name]
            if nc_var.ndim == 4:
                # Use specified level, default to lowest (-1)
                l_idx = level_idx if level_idx >= 0 else -1
                data = np.array(nc_var[0, l_idx, :, :], dtype=float)
            else:
                data = np.array(nc_var[0, :, :], dtype=float)
            
            lats = np.array(f.variables["lat"][:], dtype=float)
            lons = np.array(f.variables["lon"][:], dtype=float)
            
            # Basic conversions
            if var_lower == "t_2m": data -= 273.15
            if var_lower == "pres_msl": data /= 100.0
            
            finite = data[np.isfinite(data)]
            stats = {
                "min": float(np.nanmin(finite)) if finite.size else 0,
                "max": float(np.nanmax(finite)) if finite.size else 0,
                "mean": float(np.nanmean(finite)) if finite.size else 0
            }
            
            res = {
                "status": "success",
                "model": "ICON LAM",
                "variable": var_lower,
                "unit": vinfo["unit"],
                "forecast_hour": hour,
                "lat": lats.tolist(),
                "lon": lons.tolist(),
                "data": np.nan_to_num(data, nan=-999.0).round(3).tolist(),
                "statistics": stats,
                "timestamp": (datetime(2026,2,9,0,0) + timedelta(hours=hour, minutes=330)).strftime('%Y-%m-%d %I:%M %p IST')
            }
            _CACHE[ck] = (res, _time.time())
            return res
            
    except Exception as e:
        return {"error": str(e)}

def get_lam_wind(time_idx: int = 0, level_idx: int = -1) -> Dict:
    hour = time_idx
    ck = f"lam_v2_wind_{hour}_{level_idx}"
    cached = _CACHE.get(ck)
    if cached and (_time.time() - cached[1]) < _CACHE_TTL:
        return cached[0]
        
    fname = _get_filename_for_hour(hour)
    fpath = SIM_DIR / fname
    
    try:
        if not fpath.exists():
            return {"status": "pending"}
            
        with nc.Dataset(str(fpath)) as f:
            # Check if file is still being written (time=0)
            if f.dimensions["time"].size == 0:
                return {"status": "pending", "message": "File created but no data written yet"}
            
            u_var = f.variables["u"]
            v_var = f.variables["v"]
            
            if u_var.ndim == 4:
                l_idx = level_idx if level_idx >= 0 else -1
                u = np.array(u_var[0, l_idx, :, :], dtype=float)
                v = np.array(v_var[0, l_idx, :, :], dtype=float)
            else:
                u = np.array(u_var[0, :, :], dtype=float)
                v = np.array(v_var[0, :, :], dtype=float)

            lats = np.array(f.variables["lat"][:], dtype=float)
            lons = np.array(f.variables["lon"][:], dtype=float)
            
            res = {
                "status": "success",
                "u": np.nan_to_num(u, nan=0.0).round(3).tolist(),
                "v": np.nan_to_num(v, nan=0.0).round(3).tolist(),
                "lat": lats.tolist(),
                "lon": lons.tolist()
            }
            _CACHE[ck] = (res, _time.time())
            return res
    except Exception as e:
        return {"error": str(e)}

def get_lam_info():
    return {
        "model": "ICON LAM",
        "resolution": "0.1 deg (Remapped)",
        "forecast_window": "12h",
        "status": "Active High-Fidelity Simulation"
    }

_LAM_BITMAP_DISPLAY = {
    "t_2m":     {"cmap": "RdYlBu_r", "vmin": 10,   "vmax": 40,   "mask_below": None},


    "u_10m":    {"cmap": "RdBu_r",   "vmin": -15, "vmax": 15,   "mask_below": None},
    "v_10m":    {"cmap": "RdBu_r",   "vmin": -15, "vmax": 15,   "mask_below": None},
    "pres_msl": {"cmap": "viridis",  "vmin": 990, "vmax": 1025, "mask_below": None},
    "tqv":      {"cmap": "Blues",    "vmin": 0,   "vmax": 60,   "mask_below": None},
    "tot_prec": {"cmap": "Blues",    "vmin": 0,   "vmax": 50,   "mask_below": 0.05},
    "cape_ml":  {"cmap": "hot_r",    "vmin": 0,   "vmax": 3000, "mask_below": 2.0},
    "clct":     {"cmap": "Blues_r",  "vmin": 0,   "vmax": 100,  "mask_below": None},
}


def get_lam_bitmap(variable: str = "t_2m", time_idx: int = 0, level_idx: int = -1) -> Dict:
    """Generate a georeferenced PNG for deck.gl BitmapLayer (PIL-based, exact bounds)."""
    var_lower = variable.lower()
    if var_lower not in LAM_VARIABLES:
        return {"error": f"Variable '{variable}' not supported"}

    hour = time_idx
    fname = _get_filename_for_hour(hour)
    fpath = SIM_DIR / fname
    if not fpath.exists():
        return {"error": f"Forecast hour {hour} not yet generated"}

    try:
        with nc.Dataset(str(fpath)) as f:
            if f.dimensions["time"].size == 0:
                return {"error": "File has no data yet"}

            vinfo = LAM_VARIABLES[var_lower]
            nc_var_name = vinfo["nc_var"]
            if nc_var_name not in f.variables:
                return {"error": f"Variable {nc_var_name} missing in file"}

            nc_var = f.variables[nc_var_name]
            if nc_var.ndim == 4:
                l_idx = level_idx if level_idx >= 0 else -1
                data = np.array(nc_var[0, l_idx, :, :], dtype=float)
            else:
                data = np.array(nc_var[0, :, :], dtype=float)

            lats = np.array(f.variables["lat"][:], dtype=float)
            lons = np.array(f.variables["lon"][:], dtype=float)

            if var_lower == "t_2m":
                data -= 273.15
            elif var_lower == "pres_msl":
                data /= 100.0
    except Exception as e:
        return {"error": str(e)}

    display = _LAM_BITMAP_DISPLAY.get(var_lower, {"cmap": "viridis", "vmin": None, "vmax": None, "mask_below": None})

    data = np.where(np.isfinite(data), data, np.nan)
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

    norm = np.clip((data - vmin) / (vmax - vmin), 0.0, 1.0)
    colormap = cm.get_cmap(display["cmap"])
    h, w = norm.shape
    valid_mask = np.isfinite(data)
    colored = colormap(np.where(valid_mask, norm, 0.0))

    rgba = np.zeros((h, w, 4), dtype=np.uint8)
    rgba[:, :, :3] = (colored[:, :, :3] * 255).astype(np.uint8)
    rgba[:, :, 3] = np.where(valid_mask, 255, 0).astype(np.uint8)


    # Flip vertically if lats ascending (south→north) so north is at top for deck.gl
    if lats.size > 1 and lats[0] < lats[-1]:
        rgba = rgba[::-1, :, :]

    img = Image.fromarray(rgba, mode="RGBA")
    img = img.resize((w * 4, h * 4), Image.BILINEAR)

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode("utf-8")

    return {
        "status": "success",
        "model": "ICON LAM",
        "variable": var_lower,
        "unit": vinfo["unit"],
        "forecast_hour": hour,
        "bounds": [[float(lons.min()), float(lats.min())], [float(lons.max()), float(lats.max())]],
        "image": b64,
        "colormap": display["cmap"],
        "vmin": float(vmin),
        "vmax": float(vmax),
        "statistics": {
            "min": float(np.nanmin(finite)),
            "max": float(np.nanmax(finite)),
            "mean": float(np.nanmean(finite)),
        },
    }

def _get_latest_lam_file():
    """Returns the latest generated NetCDF forecast file."""
    files = list(SIM_DIR.glob("nwp_india_sfc_ml_*.nc"))
    if not files:
        return SIM_DIR / "nwp_india_sfc_ml_20260209T000000Z.nc"
    return sorted(files)[-1]
