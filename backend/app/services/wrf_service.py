"""
WRF (Weather Research & Forecasting) model data service
Handles reading WRF output files (NetCDF) and extracting meteorological fields
"""
import numpy as np
import base64
import io
import matplotlib
matplotlib.use('Agg')
import matplotlib.cm as cm
from PIL import Image
from pathlib import Path
from typing import Optional, Dict, List
from app.utils.data_readers import DataReader
import xarray as xr

BASE_DIR = Path(__file__).resolve().parents[3]
DATA_DIR = BASE_DIR / "data"
WRF_DIR = Path("/home/janani/janani/projects/WRF_INSTALLATION_LATEST/Build_WRF/WRF/run")
ENS_DIR = BASE_DIR / "data" / "ensemble"
WRF_SEARCH_DIRS = [
    WRF_DIR,
    ENS_DIR,
    BASE_DIR / "simulation_engine",
]

# WRF variable mappings - adjusted for actual file contents
WRF_VARIABLES = {
    'T2': {'display': 'Temperature 2m', 'unit': 'K', 'convert': lambda x: x - 273.15 if x > 100 else x, 'unit_out': '°C', 'aliases': ['T2', 't2m', 'temperature_2m', 't_2m']},
    'PSFC': {'display': 'Surface Pressure', 'unit': 'Pa', 'convert': lambda x: x * 0.01, 'unit_out': 'hPa', 'aliases': ['PSFC', 'psfc', 'pres_sfc', 'pres_msl']},
    'RAINNC': {'display': 'Cumulus Precipitation', 'unit': 'mm', 'convert': None, 'unit_out': 'mm', 'aliases': ['RAINNC', 'rainnc', 'tot_prec']},
    'RAINC': {'display': 'Convective Precipitation', 'unit': 'mm', 'convert': None, 'unit_out': 'mm', 'aliases': ['RAINC', 'rainc']},
    'RAINSH': {'display': 'Shallow Convective Precip', 'unit': 'mm', 'convert': None, 'unit_out': 'mm', 'aliases': ['RAINSH', 'rainsh']},
    'U10': {'display': 'U Wind 10m', 'unit': 'm/s', 'convert': None, 'unit_out': 'm/s', 'aliases': ['U10', 'u10m', 'wind_u', 'u_10m']},
    'V10': {'display': 'V Wind 10m', 'unit': 'm/s', 'convert': None, 'unit_out': 'm/s', 'aliases': ['V10', 'v10m', 'wind_v', 'v_10m']},
    'REFL_10CM': {'display': 'Simulated Radar Reflectivity', 'unit': 'dBZ', 'convert': None, 'unit_out': 'dBZ', 'aliases': ['REFL_10CM'], '4d_level': 0},
    'SWDOWN': {'display': 'Solar Radiation', 'unit': 'W/m²', 'convert': None, 'unit_out': 'W/m²', 'aliases': ['SWDOWN', 'swdown']},
    'GLW': {'display': 'Longwave Radiation', 'unit': 'W/m²', 'convert': None, 'unit_out': 'W/m²', 'aliases': ['GLW', 'glw']},
    'SEAICE': {'display': 'Sea Ice', 'unit': 'fraction', 'convert': None, 'unit_out': 'fraction', 'aliases': ['SEAICE', 'seaice']},
    'SNOW': {'display': 'Snow Depth', 'unit': 'mm', 'convert': None, 'unit_out': 'mm', 'aliases': ['SNOW', 'snow']},
    'IMR': {'display': 'Infrared Merged Rain (IMR)', 'unit': 'mm/h', 'convert': None, 'unit_out': 'mm/h', 'aliases': ['RAINNC']},
    'CTP': {'display': 'Cloud Top Pressure (CTP)', 'unit': 'Pa', 'convert': lambda x: x * 0.01, 'unit_out': 'hPa', 'aliases': ['PSFC']},
    'CTR': {'display': 'Cloud Top Temperature (CTR)', 'unit': 'K', 'convert': lambda x: x - 273.15, 'unit_out': '°C', 'aliases': ['T2']},
}

def get_weather_condition(t2: float, psfc: float, rain: float, wind: float) -> str:
    """Determine weather condition string from parameters."""
    if rain > 5.0: return "⛈ Thunderstorm / Heavy Rain"
    if rain > 0.5: return "🌦 Light Rain"
    if wind > 12.0: return "💨 Windy"
    if t2 > 35.0: return "☀️ Very Hot / Sunny"
    if t2 > 25.0: return "🌤 Partly Cloudy"
    if t2 < 10.0: return "❄️ Cold"
    return "☀️ Clear / Fair"


_wrf_cache = {}
_wrf_cache_time = {}
_WRF_CACHE_TTL = 300
_WRF_FILE_META_CACHE = {}

def _wrf_cache_get(key):
    import time
    if key in _wrf_cache and (time.time() - _wrf_cache_time.get(key, 0)) < _WRF_CACHE_TTL:
        return _wrf_cache[key]
    return None

def _wrf_cache_set(key, val):
    import time
    _wrf_cache[key] = val
    _wrf_cache_time[key] = time.time()


def _iter_wrf_output_files() -> List[Path]:
    """Search known WRF output locations and de-duplicate candidate files."""
    seen = set()
    files: List[Path] = []
    
    # Also grab member_* subdirectories
    search_paths = []
    for base_dir in WRF_SEARCH_DIRS:
        if not base_dir.exists(): continue
        search_paths.append(base_dir)
        if base_dir.name == "ensemble":
            for d in base_dir.glob("member_*"):
                if d.is_dir(): search_paths.append(d)
                
    for base_dir in search_paths:
        for fpath in sorted(base_dir.glob("wrfout_d01_*")):
            key = str(fpath.resolve())
            if key in seen:
                continue
            seen.add(key)
            files.append(fpath)
            
    if not files:
        for fpath in sorted(DATA_DIR.glob("**/wrfout_d01_*")):
            key = str(fpath.resolve())
            if key in seen:
                continue
            seen.add(key)
            files.append(fpath)
    return files


def _get_wrf_file_metadata(filepath: Path) -> Optional[Dict]:
    cached = _WRF_FILE_META_CACHE.get(str(filepath))
    if cached is not None:
        return cached

    try:
        ds = xr.open_dataset(filepath, engine="netcdf4")
        lats = np.asarray(ds["XLAT"].values, dtype=np.float64)
        lons = np.asarray(ds["XLONG"].values, dtype=np.float64)
        n_times = int(ds.sizes.get("Time", lats.shape[0] if lats.ndim > 2 else 1))
        lat_min = float(np.nanmin(lats))
        lat_max = float(np.nanmax(lats))
        lon_min = float(np.nanmin(lons))
        lon_max = float(np.nanmax(lons))
        ds.close()
    except Exception:
        return None

    meta = {
        "path": filepath,
        "n_times": n_times,
        "lat_min": lat_min,
        "lat_max": lat_max,
        "lon_min": lon_min,
        "lon_max": lon_max,
        "area_score": max(0.0, lat_max - lat_min) * max(0.0, lon_max - lon_min),
        "mtime": filepath.stat().st_mtime,
    }
    _WRF_FILE_META_CACHE[str(filepath)] = meta
    return meta


def resolve_wrf_output_file(time_idx: int = 0) -> Optional[Path]:
    """
    Pick the WRF d01 output file corresponding to the requested hour.
    Supports both single-file (multi-timestep) and multi-file (hourly) WRF outputs.
    """
    # Group files by directory
    dir_files = {}
    for fpath in _iter_wrf_output_files():
        d = fpath.parent
        if d not in dir_files: dir_files[d] = []
        dir_files[d].append(fpath)
        
    if not dir_files:
        return None
        
    # Find the directory with the most recent files or most hours
    best_dir = None
    max_score = -1
    
    for d, files in dir_files.items():
        files.sort()
        meta = _get_wrf_file_metadata(files[0])
        if not meta: continue
        
        n_files = len(files)
        mtime = files[-1].stat().st_mtime
        n_times_first = meta["n_times"]
        
        # Score based on total available hours and recency
        total_hours = n_files if n_times_first == 1 else n_times_first
        score = total_hours * 10000000000 + mtime
        
        if score > max_score:
            max_score = score
            best_dir = d
            
    if not best_dir:
        return None
        
    best_files = sorted(dir_files[best_dir])
    meta = _get_wrf_file_metadata(best_files[0])
    
    if meta and meta["n_times"] > 1:
        # Single large file handles multiple time steps
        return best_files[0]
    else:
        # One file per hour
        if time_idx < len(best_files):
            return best_files[time_idx]
        return best_files[-1]

def get_available_wrf_hours() -> int:
    """Helper to get max available hours for the active run."""
    dir_files = {}
    for fpath in _iter_wrf_output_files():
        d = fpath.parent
        if d not in dir_files: dir_files[d] = []
        dir_files[d].append(fpath)
        
    if not dir_files: return 0
    
    max_hours = 0
    for d, files in dir_files.items():
        files.sort()
        meta = _get_wrf_file_metadata(files[0])
        if not meta: continue
        
        n_files = len(files)
        total_hours = n_files if meta["n_times"] == 1 else meta["n_times"]
        if total_hours > max_hours:
            max_hours = total_hours
            
    return max_hours

def get_wrf_levels() -> List[Dict]:
    """Returns available vertical levels for WRF with average pressure."""
    resolved = resolve_wrf_output_file()
    if not resolved: return []
    try:
        ds = xr.open_dataset(resolved, engine='netcdf4')
        if 'P' not in ds.variables or 'PB' not in ds.variables:
            ds.close()
            return [{"idx": 0, "pressure_hPa": 1000.0, "label": "Surface"}]
        
        # P is perturbation pressure, PB is base state pressure
        p = (ds['P'][0] + ds['PB'][0]) / 100.0 # hPa
        levels = []
        for i in range(ds.sizes['bottom_top']):
            p_avg = float(np.mean(p[i].values))
            levels.append({
                "idx": i,
                "pressure_hPa": round(p_avg, 1),
                "label": f"{round(p_avg)} hPa"
            })
        ds.close()
        # WRF is usually bottom-to-top, return sorted by pressure desc (surface first)
        return sorted(levels, key=lambda x: x["pressure_hPa"], reverse=True)
    except:
        return [{"idx": 0, "pressure_hPa": 1000.0, "label": "Surface"}]

def get_wrf_data(variable: str = 'T2', filepath: Optional[str] = None, 
                 region: Optional[Dict] = None, time_idx: int = 0, level_idx: int = -1) -> Dict:
    """
    Extract WRF data for visualization
    
    Args:
        variable: WRF variable name (T2, PSFC, U, V, etc.)
        filepath: Path to WRF output file (auto-detect if None)
        region: {'lat_min', 'lat_max', 'lon_min', 'lon_max'} for regional subset
        time_idx: Time step
        level_idx: Vertical level index (for 3D variables)
    """
    try:
        # Check cache first
        _ck = f"wrf_{variable}_{time_idx}_{level_idx}"
        _cached = _wrf_cache_get(_ck)
        if _cached is not None:
            return _cached
        # Auto-find WRF file if not specified
        if not filepath:
            resolved = resolve_wrf_output_file(time_idx=time_idx)
            if not resolved:
                return {"error": "No WRF output files found"}
            filepath = str(resolved)
        
        # Read dataset (always close; repeated dashboard requests can otherwise exhaust file descriptors)
        ds = None
        try:
            if not str(filepath).endswith(('.nc', '.ncdf', '.grib', '.grib2')):
                # WRF output files have no extension - read directly
                ds = xr.open_dataset(filepath, engine='netcdf4')
            else:
                ds = DataReader.read_file(filepath)
        
            # Find variable using aliases
            var_meta = WRF_VARIABLES.get(variable, {})
            var_aliases = var_meta.get('aliases', [variable])
            
            var_name = None
            for alias in var_aliases:
                if alias in ds.data_vars:
                    var_name = alias
                    break
            
            if not var_name:
                available_vars = list(ds.data_vars)
                response = {
                    "error": f"Variable '{variable}' not found",
                    "available": available_vars[:10],  # Show first 10
                    "available_total": len(available_vars),
                    "source": str(filepath),
                }
                # Cache the negative result briefly to avoid hammering the file.
                _wrf_cache_set(_ck, response)
                return response

            # Handle 4D variables (Time, level, y, x)
            # If variable is 3D (Time, level, y, x) in file, we need to pick a level
            da = ds[var_name]
            if da.ndim == 4:
                # dims are typically (Time, bottom_top, south_north, west_east)
                level_dim = da.dims[1]
                # Priority: 1. level_idx passed to function, 2. var_meta default, 3. bottom level (0)
                l_idx = level_idx if level_idx >= 0 else var_meta.get('4d_level', 0)
                ds = ds.assign({var_name: da.isel({level_dim: min(l_idx, ds.sizes[level_dim]-1)})})
            elif da.ndim == 3 and level_idx >= 0:
                 # If user asked for a level but variable is 2D at surface, we might be asking for the 3D version
                 # e.g. user asks for 'U' at level 5 but variable was 'U10'. 
                 # We should ideally handle variable renaming but let's assume 'U' or 'V' was passed.
                 pass
            
            # For hourly files, the time index inside the file is ALWAYS 0
            # because resolve_wrf_output_file already picked the correct file for that hour!
            file_meta = _get_wrf_file_metadata(Path(filepath))
            internal_time_idx = time_idx if (file_meta and file_meta["n_times"] > 1) else 0

            # Extract data
            try:
                data, lats, lons, info = DataReader.extract_variable(
                    ds, var_name, region, time_idx=internal_time_idx
                )
            except Exception as e:
                response = {"error": f"Failed to extract variable: {str(e)}"}
                _wrf_cache_set(_ck, response)
                return response
            
            # Apply unit conversion if specified
            unit_out = var_meta.get('unit_out', info['units'])
            
            if var_meta.get('convert'):
                # Vectorize conversion
                convert_func = np.vectorize(var_meta['convert'])
                data = convert_func(data)

            # Handle NaN values
            valid_mask = np.isfinite(data)
            valid_data = data[valid_mask]
            
            if len(valid_data) == 0:
                response = {"error": "No valid data after filtering"}
                _wrf_cache_set(_ck, response)
                return response
            
            native_shape = list(data.shape)

            # Downsample large grids to keep API responses stable (prevents OOM / timeouts on big domains).
            max_dim = 250
            step_y = max(1, int(native_shape[0] // max_dim))
            step_x = max(1, int(native_shape[1] // max_dim))
            if step_y > 1 or step_x > 1:
                data = data[::step_y, ::step_x]
                if hasattr(lats, "ndim") and lats.ndim == 3:
                    lats = lats[min(time_idx, lats.shape[0] - 1)]
                if hasattr(lons, "ndim") and lons.ndim == 3:
                    lons = lons[min(time_idx, lons.shape[0] - 1)]
                if hasattr(lats, "ndim") and lats.ndim == 2:
                    lats = lats[::step_y, ::step_x]
                elif hasattr(lats, "ndim") and lats.ndim == 1:
                    lats = lats[::step_y]
                if hasattr(lons, "ndim") and lons.ndim == 2:
                    lons = lons[::step_y, ::step_x]
                elif hasattr(lons, "ndim") and lons.ndim == 1:
                    lons = lons[::step_x]

            # Derive weather condition if enough variables exist
            condition = "N/A"
            try:
                mean_t2 = float(np.nanmean(valid_data)) if variable == 'T2' else 25.0
                mean_rain = float(np.nanmean(valid_data)) if 'RAIN' in variable else 0.0
                mean_wind = float(np.nanmean(valid_data)) if 'U10' in variable or 'V10' in variable else 5.0
                condition = get_weather_condition(mean_t2 if variable == 'T2' else 25, 0, mean_rain, mean_wind)
            except: pass

            # Extract timestamp from WRF 'Times' variable
            wrf_timestamp = "unknown"
            try:
                times_var = ds.variables.get('Times')
                if times_var is not None:
                    # Times is typically (Time, DateStrLen)
                    time_bytes = times_var[time_idx].values
                    if isinstance(time_bytes, np.ndarray):
                        time_str = "".join([b.decode('utf-8') if isinstance(b, bytes) else str(b) for b in time_bytes])
                    else:
                        time_str = time_bytes.decode('utf-8') if isinstance(time_bytes, bytes) else str(time_bytes)
                    
                    # WRF time format is usually YYYY-MM-DD_HH:mm:ss
                    from datetime import datetime, timedelta
                    dt_utc = datetime.strptime(time_str.replace('_', ' '), '%Y-%m-%d %H:%M:%S')
                    dt_ist = dt_utc + timedelta(hours=5, minutes=30)
                    wrf_timestamp = dt_ist.strftime('%Y-%m-%d %I:%M %p IST')
            except Exception:
                pass

            response = {
                "model": "WRF",
                "variable": variable,
                "display_name": var_meta.get('display', var_name),
                "unit": unit_out,
                "timestamp": wrf_timestamp,
                "native_shape": native_shape,
                "downsample": {"y": int(step_y), "x": int(step_x)},
                "shape": list(data.shape),
                "lat": lats.tolist() if lats.ndim == 1 else lats.tolist() if lats.ndim == 2 else lats[0].tolist(),
                "lon": lons.tolist() if lons.ndim == 1 else lons.tolist() if lons.ndim == 2 else lons[0].tolist(),
                "data": np.nan_to_num(data, nan=-999.0).tolist(),
                "metadata": {**info, "weather_condition": condition},
                "domain_bounds": {
                    "lat_min": float(np.nanmin(lats)),
                    "lat_max": float(np.nanmax(lats)),
                    "lon_min": float(np.nanmin(lons)),
                    "lon_max": float(np.nanmax(lons)),
                },
                "stats": {
                    "min": float(np.nanmin(valid_data)),
                    "max": float(np.nanmax(valid_data)),
                    "mean": float(np.nanmean(valid_data)),
                    "std": float(np.nanstd(valid_data))
                },
                "source": str(filepath)
            }
            _wrf_cache_set(_ck, response)
            return response
        finally:
            if ds is not None:
                try:
                    ds.close()
                except Exception:
                    pass
        
    except Exception as e:
        import traceback
        return {
            "error": str(e),
            "traceback": traceback.format_exc()
        }


def list_wrf_variables(filepath: Optional[str] = None) -> Dict:
    """List all available variables in WRF output file"""
    try:
        if not filepath:
            resolved = resolve_wrf_output_file()
            if not resolved:
                return {"error": "No WRF files found"}
            filepath = str(resolved)

        ds = None
        try:
            if not str(filepath).endswith(('.nc', '.ncdf', '.grib', '.grib2')):
                ds = xr.open_dataset(filepath, engine='netcdf4')
            else:
                ds = DataReader.read_file(filepath)
            variables = []
            
            for var_name in ds.data_vars:
                var_info = DataReader.get_variable_info(ds, var_name)
                if var_info:
                    variables.append(var_info)
            
            return {
                "source": str(filepath),
                "count": len(variables),
                "variables": variables
            }
        finally:
            if ds is not None:
                try:
                    ds.close()
                except Exception:
                    pass
    except Exception as e:
        return {"error": str(e)}


def run_wrf_simulation(config: Dict) -> Dict:
    """
    Placeholder for WRF simulation runner
    In production, this would call WRF namelist builder and wrf.exe
    """
    return {
        "status": "pending",
        "message": "WRF simulation support coming soon",
        "config": config
    }


_WRF_BITMAP_DISPLAY = {
    "T2":        {"cmap": "RdYlBu_r", "vmin": 10,   "vmax": 45,   "mask_below": None},
    "PSFC":      {"cmap": "viridis",  "vmin": 850,  "vmax": 1015, "mask_below": None},
    "U10":       {"cmap": "RdBu_r",  "vmin": -15,  "vmax": 15,   "mask_below": None},
    "V10":       {"cmap": "RdBu_r",  "vmin": -15,  "vmax": 15,   "mask_below": None},
    "RAINNC":    {"cmap": "Blues",   "vmin": 0,    "vmax": 25,   "mask_below": 0.05},
    "RAINC":     {"cmap": "Blues",   "vmin": 0,    "vmax": 25,   "mask_below": 0.05},
    "REFL_10CM": {"cmap": "turbo",   "vmin": -10,  "vmax": 65,   "mask_below": None},
    "IMR":       {"cmap": "Blues",   "vmin": 0,    "vmax": 20,   "mask_below": 0.1},
    "CTP":       {"cmap": "jet_r",   "vmin": 200,  "vmax": 1013, "mask_below": None},
    "CTR":       {"cmap": "RdYlBu",  "vmin": -70,  "vmax": 40,   "mask_below": None},
    "SWDOWN":    {"cmap": "YlOrRd",  "vmin": 0,    "vmax": 1000, "mask_below": None},
    "GLW":       {"cmap": "YlOrRd",  "vmin": 200,  "vmax": 500,  "mask_below": None},
}


def get_wrf_bitmap(variable: str = "T2", time_idx: int = 0, level_idx: int = -1) -> dict:
    """Generate a georeferenced PNG for deck.gl BitmapLayer (exact bounds, PIL-based)."""
    data_res = get_wrf_data(variable, time_idx=time_idx, level_idx=level_idx)
    if "error" in data_res:
        return data_res

    raw_lats = np.array(data_res["lat"])
    raw_lons = np.array(data_res["lon"])
    data = np.array(data_res["data"])
    data = np.where(data == -999, np.nan, data)

    # WRF lat/lon can be 2D (y,x) — reduce to 1D vectors
    if raw_lats.ndim == 2:
        lat = raw_lats[:, 0]
        lon = raw_lons[0, :]
    else:
        lat = raw_lats
        lon = raw_lons

    if data.ndim == 1:
        data = data.reshape(lat.size, lon.size)

    display = _WRF_BITMAP_DISPLAY.get(variable.upper(),
                                      {"cmap": "turbo", "vmin": None, "vmax": None, "mask_below": None})

    finite = data[np.isfinite(data)]
    if finite.size == 0:
        return {"error": "No valid WRF data for bitmap"}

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
    rgba[:, :, 3] = np.where(valid_mask, 210, 0).astype(np.uint8)

    # Flip vertically if lats are ascending south→north so north is at top for deck.gl
    if lat.size > 1 and lat[0] < lat[-1]:
        rgba = rgba[::-1, :, :]

    img = Image.fromarray(rgba, mode="RGBA")
    img = img.resize((w * 4, h * 4), Image.BILINEAR)

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode("utf-8")

    stats = data_res.get("statistics") or data_res.get("stats") or {}

    return {
        "status": "success",
        "model": "WRF",
        "variable": variable,
        "time_idx": time_idx,
        "bounds": [[float(lon.min()), float(lat.min())], [float(lon.max()), float(lat.max())]],
        "image": f"data:image/png;base64,{b64}",
        "colormap": display["cmap"],
        "vmin": float(vmin),
        "vmax": float(vmax),
        "statistics": stats,
    }
