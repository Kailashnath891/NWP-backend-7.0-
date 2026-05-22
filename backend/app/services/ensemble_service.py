import numpy as np
import netCDF4 as nc
from pathlib import Path
from typing import Optional, Dict, List
from app.utils.data_readers import DataReader
import xarray as xr

BASE_DIR = Path(__file__).resolve().parents[3]
ENSEMBLE_DIR = BASE_DIR / "data" / "ensemble"

# Map friendly names to WRF internal variables
VARIABLE_MAPPING = {
    "Temperature": "T2",
    "Pressure": "PSFC",
    "Rain": "RAINNC",
    "Wind_U": "U10",
    "Wind_V": "V10",
    "T": "T2",
    "T2": "T2",
}

def get_ensemble_status() -> dict:
    """Get the current status of the ensemble, showing only completed members."""
    all_members = sorted(ENSEMBLE_DIR.glob("member_*"))
    completed_members = []
    
    for m in all_members:
        success_file = m / "rsl.out.0000"
        if success_file.exists():
            try:
                # Check the last 1000 characters for SUCCESS (to skip trailing UCX errors)
                with open(success_file, 'rb') as f:
                    f.seek(-1000, 2)

                    content = f.read().decode('utf-8', errors='ignore')
                    if "SUCCESS" in content:
                        completed_members.append(m.name)
            except:
                # Fallback to full read if seek fails
                try:
                    if "SUCCESS" in success_file.read_text():
                        completed_members.append(m.name)
                except:
                    pass

    return {
        "total_members": len(all_members),
        "completed_count": len(completed_members),
        "status": "ready" if len(completed_members) >= 50 else "incomplete",
        "members": completed_members,
    }


def get_ensemble_hours() -> list:
    """Get available forecast hours by scanning per-hour wrfout_d01 filenames."""
    import re
    members = sorted(ENSEMBLE_DIR.glob("member_*"))
    if not members:
        return []
    # Use the member with the most files to determine available hours
    best_hours = []
    for member in members:
        files = sorted(member.glob("wrfout_d01_*"))
        hours = []
        for f in files:
            m = re.search(r'_(\d{2}):\d{2}:\d{2}$', f.name)
            if m:
                hours.append(int(m.group(1)))
        if len(hours) > len(best_hours):
            best_hours = hours
    return sorted(set(best_hours))


def get_ensemble_stats(variable: str = "T", time_idx: int = 0, region: Optional[Dict] = None, mode: str = "ensemble_mean") -> dict:
    """
    Calculate ensemble mean/spread or return data for a specific member.
    
    Args:
        variable: Variable name or alias (e.g., 'Temperature')
        time_idx: Forecast hour index
        region: Optional dict with lat_min, lat_max, lon_min, lon_max
        mode: 'ensemble_mean', 'ensemble_spread', or 'member_001', etc.
    """
    members = sorted(ENSEMBLE_DIR.glob("member_*"))
    if not members:
        return {"error": "No ensemble members found"}

    # Map variable name if an alias is used
    wrf_var = VARIABLE_MAPPING.get(variable, variable)
    
    all_data = []
    lats = None
    lons = None
    info = None

    # Determine which domain to use based on region
    target_domain = "d01" # Default to parent
    if region:
        lon_min = region.get("lon_min", 0)
        # South East (d03) starts around 77.8E in our new config
        if lon_min >= 77.8:
            target_domain = "d03"
        # South West (d02) covers up to 77.8E
        elif lon_min >= 68:
            target_domain = "d02"

    import re as _re
    loaded_member_names = []

    # Limit to first 50 members if more exist
    for member in members[:50]:
        # Resolve per-hour wrfout file: find the file whose filename matches time_idx hour
        files = sorted(member.glob(f"wrfout_{target_domain}_*"))
        fpath = None
        for f in files:
            m = _re.search(r'_(\d{2}):\d{2}:\d{2}$', f.name)
            if m and int(m.group(1)) == time_idx:
                fpath = f
                break
        # No fallback: if the hour-specific file is not found, this member is incomplete for this time_idx
        if fpath is None:
            continue


        if not fpath or not fpath.exists():
            continue

        try:
            # Each per-hour file has exactly 1 timestep — always read index 0
            with xr.open_dataset(fpath) as ds:
                data, lat_arr, lon_arr, var_info = DataReader.extract_variable(
                    ds, wrf_var, region=region, time_idx=0
                )

                # Apply unit conversions
                if wrf_var in ["T2", "T"]:
                    data = np.where(data > 100, data - 273.15, data)
                elif wrf_var in ["PSFC", "PMSL"]:
                    data = data * 0.01

                all_data.append(data)
                loaded_member_names.append(member.name)

                if lats is None:
                    lats = lat_arr
                    lons = lon_arr
                    info = var_info
        except Exception:
            continue

    if not all_data:
        return {"error": f"Variable '{wrf_var}' not found or no valid data in ensemble members"}

    # Perform ensemble calculations
    stack = np.stack(all_data, axis=0)

    if mode == "ensemble_spread":
        final_data = np.nanstd(stack, axis=0)
        label = "Spread"
    elif mode.startswith("member_"):
        member_name = mode
        # Look up in the list of members that actually loaded data
        try:
            m_idx = loaded_member_names.index(member_name)
            final_data = all_data[m_idx]
            label = f"Member {member_name[-3:]}"
        except ValueError:
            final_data = np.nanmean(stack, axis=0)
            label = "Mean (Fallback)"
    else:
        final_data = np.nanmean(stack, axis=0)
        label = "Mean"

    # Downsample for frontend performance (keep under ~250 points per axis)
    max_pts = 250
    step_y = max(1, final_data.shape[0] // max_pts)
    step_x = max(1, final_data.shape[1] // max_pts)
    
    data_d = final_data[::step_y, ::step_x]
    lat_d = lats[::step_y, ::step_x] if lats is not None else []
    lon_d = lons[::step_y, ::step_x] if lons is not None else []

    return {
        "variable": variable,
        "wrf_variable": wrf_var,
        "n_members": len(all_data),
        "loaded_members": loaded_member_names,
        "mode": mode,
        "mode_label": label,
        "forecast_hour": time_idx,
        "lat": lat_d.tolist() if hasattr(lat_d, 'tolist') else lat_d,
        "lon": lon_d.tolist() if hasattr(lon_d, 'tolist') else lon_d,
        mode: np.nan_to_num(data_d, nan=-999.0).round(3).tolist(),
        "unit": info.get("units", "unknown") if info else "unknown",
        "statistics": {
            "mean": float(np.nanmean(final_data)),
            "min": float(np.nanmin(final_data)),
            "max": float(np.nanmax(final_data))
        },
        "resolution": "3km (Ensemble Member Native)"
    }