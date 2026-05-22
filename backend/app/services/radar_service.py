import logging
import netCDF4 as nc
import numpy as np
from pathlib import Path
from typing import Optional
import threading
import base64
import io
from PIL import Image
from scipy.interpolate import griddata

logger = logging.getLogger(__name__)
BASE_DIR = Path(__file__).resolve().parents[3]
RADAR_DIR = BASE_DIR / "data" / "radar"

STATIONS = {
    "CDWRTERLS": {"name": "Thiruvananthapuram", "lat": 8.5374, "lon": 76.8657},
    "DWRCHN":    {"name": "Chennai",            "lat": 12.9451,"lon": 80.2115},
    "DWRIGCAR":  {"name": "IGCAR Kalpakkam",    "lat": 12.5788,"lon": 80.1832},
    "SRIHARIKOTA":{"name":"Sriharikota",        "lat": 13.6645,"lon": 80.2274},
}

_radar_lock = threading.Lock()

def get_station_list():
    import time
    from datetime import datetime, timezone

    logger.info("Radar station list requested")
    result = []
    for sid, info in STATIONS.items():
        files = sorted(RADAR_DIR.glob(f"{sid}*.nc"))
        latest = files[-1] if files else None
        result.append({
            "id": sid,
            "name": info["name"],
            "lat": info["lat"],
            "lon": info["lon"],
            "files": len(files),
            "latest": latest.name if latest else None,
            "latest_mtime": datetime.fromtimestamp(latest.stat().st_mtime, tz=timezone.utc).isoformat() if latest else None,
            "latest_size_bytes": int(latest.stat().st_size) if latest else None,
        })
    payload = {"stations": result, "total": len(result)}
    return payload

def _resolve_radar_filepath(station: str, filename: Optional[str] = None) -> Optional[Path]:
    station = station.upper()
    if filename:
        safe_name = Path(filename).name
        if safe_name != filename:
            return None
        if not safe_name.upper().startswith(station) or not safe_name.lower().endswith(".nc"):
            return None
        candidate = (RADAR_DIR / safe_name).resolve()
        try:
            candidate.relative_to(RADAR_DIR.resolve())
        except Exception:
            return None
        return candidate if candidate.exists() else None

    files = sorted(RADAR_DIR.glob(f"{station}*.nc"))
    return files[-1] if files else None


def get_radar_data(station: str, variable: str = "reflectivity", filename: Optional[str] = None):
    from datetime import datetime, timezone

    station = station.upper()
    logger.info("Radar request: station=%s variable=%s filename=%s", station, variable, filename)
    filepath = _resolve_radar_filepath(station, filename=filename)
    if not filepath:
        logger.warning("Radar file lookup failed for station %s filename=%s", station, filename)
        return {"error": f"No files found for station {station}"}
    try:
        with _radar_lock:
            ds = nc.Dataset(str(filepath))
            try:
                # Prefer the first sweep if sweep indices exist; otherwise fall back to full ray list.
                s0 = 0
                s1 = None
                if "sweep_start_ray_index" in ds.variables and "sweep_end_ray_index" in ds.variables:
                    s0 = int(np.asarray(ds.variables["sweep_start_ray_index"][0]))
                    s1 = int(np.asarray(ds.variables["sweep_end_ray_index"][0]))
    
                if "azimuth" not in ds.variables or "range" not in ds.variables:
                    return {"error": "Radar file missing required azimuth/range variables", "file": filepath.name}
    
                az_var = ds.variables["azimuth"]

                if s1 is None:
                    s1 = len(az_var) - 1
                az = np.asarray(az_var[s0 : s1 + 1], dtype=np.float64)    
                rng_var = ds.variables["range"]
                rng = np.asarray(rng_var[:], dtype=np.float64) / 1000.0
                max_range_km = float(np.nanmax(rng)) if rng.size else 0.0
    
                # Resolve variable name with safe fallbacks.
                candidates = [
                    variable,
                    variable.lower(),
                    variable.upper(),
                    "reflectivity",
                    "REFLECTIVITY",
                    "DBZ",
                    "dBZ",
                ]
                var_name = next((c for c in candidates if c in ds.variables), None)
                if not var_name:
                    avail = sorted(ds.variables.keys())
                    return {
                        "error": f"Variable '{variable}' not found in radar file",
                        "station": station,
                        "file": filepath.name,
                        "available_variables": avail[:200],
                        "available_variables_total": len(avail),
                    }
    
                var_obj = ds.variables[var_name]
                var_units = getattr(var_obj, "units", None)
                var_long_name = getattr(var_obj, "long_name", None)
                if getattr(var_obj, "ndim", 0) != 2:
                    return {
                        "error": f"Radar variable '{var_name}' has unsupported shape {list(getattr(var_obj, 'shape', []))}",
                        "station": station,
                        "file": filepath.name,
                    }
    
                rlat = float(np.asarray(ds.variables["latitude"][:]).squeeze()) if "latitude" in ds.variables else float(STATIONS.get(station, {}).get("lat", 0.0))
                rlon = float(np.asarray(ds.variables["longitude"][:]).squeeze()) if "longitude" in ds.variables else float(STATIONS.get(station, {}).get("lon", 0.0))
    
                # Downsample before reading the field to keep responses fast/lightweight.
                step_az = max(1, len(az) // 180)
                step_rng = max(1, len(rng) // 200)
                data_sampled = np.asarray(
                    var_obj[s0 : s1 + 1 : step_az, ::step_rng], dtype=np.float64
                )
            finally:
                try:
                    ds.close()
                except Exception:
                    pass

        az_d = az[::step_az].round(1).tolist()
        rng_d = rng[::step_rng].round(1).tolist()
        data_d = (
            np.where(
                np.isfinite(data_sampled) & (data_sampled < 1e10) & (data_sampled > -1e10),
                data_sampled,
                -999
            ).round(1).tolist()
        )
        return {
            "station": station,
            "name": STATIONS.get(station, {}).get("name", station),
            "lat": rlat, "lon": rlon,
            "variable": var_name,
            "variable_units": var_units,
            "variable_long_name": var_long_name,
            "native_shape": [int(len(az)), int(len(rng))],
            "downsample": {"az": int(step_az), "range": int(step_rng)},
            "az": az_d,
            "rng_km": rng_d,
            "max_range_km": round(float(max_range_km), 2),
            "coverage": {
                "center": {"lat": rlat, "lon": rlon},
                "radius_km": round(float(max_range_km), 2),
            },
            "data": data_d,
            "file": filepath.name,
            "file_mtime": datetime.fromtimestamp(filepath.stat().st_mtime, tz=timezone.utc).isoformat(),
            "file_size_bytes": int(filepath.stat().st_size),
        }
    except Exception as e:
        logger.exception("Radar data request failed for station %s", station)
        return {"error": str(e)}
def get_station_files(station: str):
    """List all .nc files for a station, grouped by date."""
    station = station.upper()
    files = sorted(RADAR_DIR.glob(f"{station}*.nc"))
    from collections import defaultdict
    from datetime import datetime, timezone

    groups = defaultdict(list)
    for f in files:
        # Extract date from filename (YYYYMMDD portion)
        parts = f.stem.split('_')
        date_str = next((p for p in parts if len(p) == 8 and p.isdigit()), None)
        date_label = date_str if date_str else 'unknown'
        groups[date_label].append({
            'filename': f.name,
            'date': date_label,
            'time': next((p for p in parts if len(p) == 6 and p.isdigit()), '?'),
            'size_mb': round(f.stat().st_size / (1024*1024), 2),
            'mtime': datetime.fromtimestamp(f.stat().st_mtime, tz=timezone.utc).isoformat(),
        })

    return {
        'station': station,
        'name': STATIONS.get(station, {}).get('name', station),
        'total_files': len(files),
        'dates': [
            {'date': d, 'files': flist, 'count': len(flist)}
            for d, flist in sorted(groups.items())
        ]
    }


def merge_radar_data(station: str, date: str = None):
    """
    Merge all .nc files for a station (optionally filtered by date YYYYMMDD).
    For each azimuth row, averages reflectivity across all files and all time samples.
    Then projects polar -> Cartesian lat/lon grid for heatmap display.
    Returns same format as ICON/WRF data: {lat, lon, data, statistics}.
    """
    station = station.upper()
    files = sorted(RADAR_DIR.glob(f"{station}*.nc"))
    if not files:
        return {'error': f'No files found for station {station}'}

    # Filter by date if requested
    if date:
        files = [f for f in files if date in f.name]
    if not files:
        return {'error': f'No files found for station {station} on date {date}'}

    info = STATIONS.get(station, {})
    st_lat = info.get('lat', 0.0)
    st_lon = info.get('lon', 0.0)

    # Load and average all files
    all_mean_profiles = []   # list of (az_arr, rng_arr, mean_ref_row)
    rng_ref = None

    for fpath in files:
        try:
            with _radar_lock:
                ds = nc.Dataset(str(fpath))
                try:
                    az = np.asarray(ds.variables['azimuth'][:], dtype=np.float64)
                    rng = np.asarray(ds.variables['range'][:], dtype=np.float64) / 1000.0

                    ref_var = next(
                        (v for v in ['reflectivity', 'REFLECTIVITY', 'DBZ', 'dBZ'] if v in ds.variables),
                        None
                    )
                    if ref_var is None:
                        continue

                    data = np.asarray(ds.variables[ref_var][:], dtype=np.float64)
                    data = np.where((data < -900) | (data > 100), np.nan, data)

                    # Temporal mean: if multiple sweeps exist, average across time
                    # data shape: (time/az, range)
                    # Group by 360-degree azimuth bins (0.5-degree bins)
                    az_bins = np.arange(0, 360.5, 0.5)
                    n_bins = len(az_bins) - 1
                    mean_grid = np.full((n_bins, len(rng)), np.nan)
                    for i in range(n_bins):
                        mask = (az >= az_bins[i]) & (az < az_bins[i+1])
                        if mask.sum() > 0:
                            mean_grid[i] = np.nanmean(data[mask], axis=0)

                    az_centers = (az_bins[:-1] + az_bins[1:]) / 2
                    if rng_ref is None:
                        rng_ref = rng
                    all_mean_profiles.append((az_centers, rng, mean_grid))
                finally:
                    ds.close()
        except Exception as e:
            logger.warning('merge_radar_data: skipping %s: %s', fpath.name, e)
            continue

    if not all_mean_profiles:
        return {'error': 'Could not read any radar files for merging'}

    # Stack all profiles and take mean
    # Use common azimuth (0.5-deg bins) and interpolate to common range
    az_centers = all_mean_profiles[0][0]
    max_rng = max(r[1][-1] for r in all_mean_profiles)
    common_rng = np.arange(0, max_rng + 1, 2.0)  # 2-km steps

    stacked = []
    for (az_c, rng_i, grid_i) in all_mean_profiles:
        # Interpolate each azimuth profile to common range
        interp_grid = np.full((len(az_centers), len(common_rng)), np.nan)
        for ai in range(len(az_centers)):
            finite_mask = np.isfinite(grid_i[ai])
            if finite_mask.sum() >= 2:
                interp_grid[ai] = np.interp(
                    common_rng, rng_i[finite_mask], grid_i[ai][finite_mask],
                    left=np.nan, right=np.nan
                )
        stacked.append(interp_grid)

    merged_grid = np.nanmean(np.stack(stacked, axis=0), axis=0)  # (az, rng)

    # Project polar → Cartesian lat/lon
    DEG2RAD = np.PI / 180 if hasattr(np, 'PI') else np.pi / 180
    R = 6371.0
    cart_pts = []  # (lat, lon, value)

    step_az = max(1, len(az_centers) // 360)
    step_rng = max(1, len(common_rng) // 150)

    for ai in range(0, len(az_centers), step_az):
        az_rad = az_centers[ai] * DEG2RAD
        for ri in range(0, len(common_rng), step_rng):
            val = merged_grid[ai, ri]
            if not np.isfinite(val) or val < 5:
                continue
            dist = common_rng[ri]
            lat = st_lat + (dist / R) * (180 / np.pi) * np.cos(az_rad)
            lon = st_lon + (dist / R) * (180 / np.pi) * np.sin(az_rad) / np.cos(st_lat * DEG2RAD)
            cart_pts.append((round(lat, 4), round(lon, 4), round(float(val), 2)))

    if not cart_pts:
        return {'error': 'Merged data produced no valid points above threshold'}

    # Build a regular lat/lon grid at 0.02-degree resolution (High Fidelity)
    res = 0.015
    lat_min, lat_max = min(p[0] for p in cart_pts) - 0.1, max(p[0] for p in cart_pts) + 0.1
    lon_min, lon_max = min(p[1] for p in cart_pts) - 0.1, max(p[1] for p in cart_pts) + 0.1
    
    grid_lat, grid_lon = np.mgrid[lat_min:lat_max:res, lon_min:lon_max:res]
    
    # Extract points for interpolation
    points = np.array([[p[0], p[1]] for p in cart_pts])
    values = np.array([p[2] for p in cart_pts])
    
    # Perform cubic interpolation for smoothness
    grid_z = griddata(points, values, (grid_lat, grid_lon), method='cubic', fill_value=0)
    grid_z = np.nan_to_num(grid_z)
    
    # Statistics
    valid_vals = values[np.isfinite(values)]
    stats = {
        'min': round(float(np.min(valid_vals)), 2) if valid_vals.size else 0,
        'max': round(float(np.max(valid_vals)), 2) if valid_vals.size else 0,
        'mean': round(float(np.mean(valid_vals)), 2) if valid_vals.size else 0,
    }

    return {
        'status': 'success',
        'station': station,
        'name': info.get('name', station),
        'lat': st_lat, 'lon': st_lon,
        'files_merged': len(files),
        'grid_shape': list(grid_z.shape),
        'bounds': [[float(lon_min), float(lat_min)], [float(lon_max), float(lat_max)]],
        'lat_2d': grid_lat.tolist(),
        'lon_2d': grid_lon.tolist(),
        'data': grid_z.tolist(),
        'statistics': stats,
        'points': [{'lat': p[0], 'lon': p[1], 'value': p[2]} for p in cart_pts] # Keep for point info
    }

def get_radar_bitmap(station: str, variable: str = "reflectivity"):
    """Generates a smooth PNG bitmap for radar focus visualization."""
    res = merge_radar_data(station)
    if "error" in res:
        return res
        
    data = np.array(res["data"])
    
    # Create colormap (Reflectivity style: Blue -> Green -> Yellow -> Red)
    from matplotlib import cm
    norm_data = np.clip(data / 70.0, 0, 1) # Normalize dBZ (0-70)
    cmap = cm.get_cmap('jet')
    rgba_data = cmap(norm_data)
    
    # Set transparency for low values
    rgba_data[..., 3] = np.where(data > 5, 0.8, 0)
    
    # Convert to image
    img_data = (rgba_data * 255).astype(np.uint8)
    img = Image.fromarray(img_data)
    
    buffered = io.BytesIO()
    img.save(buffered, format="PNG")
    img_str = base64.b64encode(buffered.getvalue()).decode()
    
    return {
        "status": "success",
        "image": f"data:image/png;base64,{img_str}",
        "bounds": res["bounds"],
        "statistics": res["statistics"]
    }
