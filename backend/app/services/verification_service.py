import numpy as np
import netCDF4 as nc
import xarray as xr
from pathlib import Path
from typing import Dict
from app.services.logging_service import log_verification

BASE_DIR = Path(__file__).resolve().parents[3]
RADAR_DIR = BASE_DIR / "data" / "radar"
GRIB_DIR  = BASE_DIR / "data" / "grib"

STATIONS = {
    "CDWRTERLS":  {"lat": 8.5374,  "lon": 76.8657},
    "DWRCHN":     {"lat": 12.9451, "lon": 80.2115},
    "DWRIGCAR":   {"lat": 12.5788, "lon": 80.1832},
    "SRIHARIKOTA":{"lat": 13.6645, "lon": 80.2274},
}

# DWR → WRF/ICON parameter mapping
PARAMETER_MAP = {
    "reflectivity": {
        "dwr_var":   "reflectivity",
        "wrf_var":   "REFL_10CM",
        "icon_var":  "TOT_PREC",
        "unit":      "dBZ",
        "desc":      "Radar Reflectivity"
    },
    "wind_speed": {
        "dwr_var":   "velocity",
        "wrf_var":   "U10",
        "icon_var":  "U_10M",
        "unit":      "m/s",
        "desc":      "Wind Speed"
    },
    "precipitation": {
        "dwr_var":   "reflectivity",   # QPE derived from reflectivity
        "wrf_var":   "RAINC",
        "icon_var":  "TOT_PREC",
        "unit":      "mm/hr",
        "desc":      "Precipitation Rate (QPE vs model)"
    },
    "differential_reflectivity": {
        "dwr_var":   "differential_reflectivity",
        "wrf_var":   "QRAIN",
        "icon_var":  "TOT_PREC",
        "unit":      "dB",
        "desc":      "Differential Reflectivity"
    },
    "spectrum_width": {
        "dwr_var":   "spectrum_width",
        "wrf_var":   "TKE_PBL",
        "icon_var":  "U_10M",
        "unit":      "m/s",
        "desc":      "Spectrum Width / Turbulence"
    },
    "cross_correlation": {
        "dwr_var":   "cross_correlation_ratio",
        "wrf_var":   "QRAIN",
        "icon_var":  "TOT_PREC",
        "unit":      "dimensionless",
        "desc":      "Cross Correlation Ratio"
    },
}

def _compute_stats(forecast: np.ndarray, observed: np.ndarray) -> Dict:
    mask = np.isfinite(forecast) & np.isfinite(observed) & (np.abs(observed) < 1e10)
    if mask.sum() < 2:
        return {"rmse": None, "bias": None, "correlation": None, "n_points": 0}
    f = forecast[mask]
    o = observed[mask]
    rmse = float(np.sqrt(np.mean((f - o) ** 2)))
    bias = float(np.mean(f - o))
    correlation = float(np.corrcoef(f, o)[0, 1]) if np.std(f) > 0 and np.std(o) > 0 else 0.0
    return {
        "rmse":        round(rmse, 4),
        "bias":        round(bias, 4),
        "correlation": round(correlation, 4),
        "n_points":    int(mask.sum())
    }

def _get_dwr_value(station_id: str, variable: str) -> float:
    files = sorted(RADAR_DIR.glob(f"{station_id}*.nc"))
    if not files:
        return np.nan
    try:
        f = nc.Dataset(str(files[-1]))
        if variable not in f.variables:
            f.close()
            return np.nan
        data = np.array(f.variables[variable][:], dtype=np.float64)
        f.close()
        data = np.where((data < -900) | (data > 1e10), np.nan, data)
        return float(np.nanmean(data)) if np.any(np.isfinite(data)) else np.nan
    except:
        return np.nan

def _get_wrf_value(lat: float, lon: float, variable: str) -> float:
    try:
        from app.services.wrf_service import resolve_wrf_output_file
        # Pick hour 1 (index 1) to ensure accumulated variables have data
        wrf_path = resolve_wrf_output_file(time_idx=1)
        if not wrf_path:
            return np.nan
            
        f = nc.Dataset(str(wrf_path))
        xlat = np.array(f.variables["XLAT"][0])
        xlon = np.array(f.variables["XLONG"][0])
        dist = np.sqrt((xlat - lat)**2 + (xlon - lon)**2)
        iy, ix = np.unravel_index(np.argmin(dist), dist.shape)

        if variable == "RAINC":
            rainc  = np.array(f.variables.get("RAINC",  np.zeros_like(xlat))[0])
            rainnc = np.array(f.variables.get("RAINNC", np.zeros_like(xlat))[0])
            val = float((rainc + rainnc)[iy, ix])
        elif variable in f.variables:
            data = np.array(f.variables[variable][0])
            if data.ndim == 3:
                val = float(data[0, iy, ix])
            else:
                val = float(data[iy, ix])
        else:
            f.close()
            return np.nan

        f.close()
        return val
    except:
        return np.nan

def _get_icon_value(lat: float, lon: float, variable: str) -> float:
    try:
        from app.utils.icon_grid import ICON_GRID_REMAP
        files = sorted(GRIB_DIR.glob(f"icon_global_icosahedral_single-level_*_{variable}.grib2"))
        files = [f for f in files if not f.name.endswith(".idx")]
        if not files:
            return np.nan
        # Pick the latest available forecast hour to ensure accumulated variables (like TOT_PREC) have non-zero data
        target_file = files[-1] if len(files) > 1 else files[0]
        ds = xr.open_dataset(str(target_file), engine="cfgrib")
        var_name = list(ds.data_vars)[0]
        field = np.asarray(ds[var_name].values, dtype=np.float64).ravel()
        ds.close()
        remapped = ICON_GRID_REMAP.remap_values(field)
        lats = ICON_GRID_REMAP.yfirst + np.arange(ICON_GRID_REMAP.ysize) * ICON_GRID_REMAP.yinc
        lons = ICON_GRID_REMAP.xfirst + np.arange(ICON_GRID_REMAP.xsize) * ICON_GRID_REMAP.xinc
        lat_idx = int(np.argmin(np.abs(lats - lat)))
        lon_idx = int(np.argmin(np.abs(lons - lon)))
        val = float(remapped[lat_idx, lon_idx])
        if variable == "T_2M" and val > 100:
            val -= 273.15
        return val
    except:
        return np.nan

def _dwr_to_qpe(reflectivity_dbz: float) -> float:
    """Convert reflectivity dBZ to rain rate mm/hr using Z-R relationship."""
    if not np.isfinite(reflectivity_dbz) or reflectivity_dbz < -30:
        return 0.0
    Z = 10 ** (reflectivity_dbz / 10.0)
    return float((Z / 200.0) ** (1.0 / 1.6))

def verify_all_parameters(model: str = "ICON") -> Dict:
    """Compare model forecast vs DWR for ALL parameters."""
    results = {}

    for param_name, param_info in PARAMETER_MAP.items():
        station_results = []
        all_forecast = []
        all_observed = []

        for station_id, info in STATIONS.items():
            # get DWR observed value
            obs_raw = _get_dwr_value(station_id, param_info["dwr_var"])

            # convert QPE if needed
            if param_name == "precipitation":
                obs = _dwr_to_qpe(obs_raw)
            else:
                obs = obs_raw

            # get model forecast value
            if model == "ICON":
                fct = _get_icon_value(info["lat"], info["lon"], param_info["icon_var"])
            else:
                fct = _get_wrf_value(info["lat"], info["lon"], param_info["wrf_var"])

            station_results.append({
                "station":  station_id,
                "lat":      info["lat"],
                "lon":      info["lon"],
                "forecast": round(fct, 3) if np.isfinite(fct) else None,
                "observed": round(obs, 3) if np.isfinite(obs) else None,
            })

            if np.isfinite(fct) and np.isfinite(obs):
                all_forecast.append(fct)
                all_observed.append(obs)

        stats = _compute_stats(np.array(all_forecast), np.array(all_observed))

        # save to DB
        if stats["n_points"] > 0:
            log_verification(
                model=model,
                variable=param_name,
                rmse=stats["rmse"] or 0,
                bias=stats["bias"] or 0,
                correlation=stats["correlation"] or 0
            )

        results[param_name] = {
            "description": param_info["desc"],
            "unit":        param_info["unit"],
            "stations":    station_results,
            "statistics":  stats
        }

    return {
        "model":      model,
        "parameters": results,
        "summary": {
            p: {
                "rmse":        results[p]["statistics"]["rmse"],
                "bias":        results[p]["statistics"]["bias"],
                "correlation": results[p]["statistics"]["correlation"]
            }
            for p in results
        }
    }

def verify_icon(variable: str = "T_2M") -> Dict:
    return verify_all_parameters("ICON")

def verify_wrf(variable: str = "T2") -> Dict:
    return verify_all_parameters("WRF")

def get_verification_report() -> Dict:
    icon_results = verify_all_parameters("ICON")
    wrf_results  = verify_all_parameters("WRF")
    return {
        "report": "NWP Full Verification Report vs DWR",
        "parameters_compared": list(PARAMETER_MAP.keys()),
        "ICON": icon_results["summary"],
        "WRF":  wrf_results["summary"],
        "details": {
            "ICON": icon_results["parameters"],
            "WRF":  wrf_results["parameters"],
        },
        "note": "All parameters compared between model forecast and DWR observations at 4 radar station locations"
    }