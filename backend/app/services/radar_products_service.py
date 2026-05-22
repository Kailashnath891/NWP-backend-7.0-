import numpy as np
import netCDF4 as nc
from pathlib import Path
from typing import Dict
import threading

BASE_DIR = Path(__file__).resolve().parents[3]
RADAR_DIR = BASE_DIR / "data" / "radar"

STATIONS = {
    "CDWRTERLS":  {"name": "Thiruvananthapuram", "lat": 8.5374,  "lon": 76.8657},
    "DWRCHN":     {"name": "Chennai",             "lat": 12.9451, "lon": 80.2115},
    "DWRIGCAR":   {"name": "IGCAR Kalpakkam",     "lat": 12.5788, "lon": 80.1832},
    "SRIHARIKOTA":{"name": "Sriharikota",         "lat": 13.6645, "lon": 80.2274},
}

from app.services.radar_service import _radar_lock

def _get_latest_file(station_id: str) -> Path:
    files = sorted(RADAR_DIR.glob(f"{station_id}*.nc"))
    if not files:
        raise FileNotFoundError(f"No files for station {station_id}")
    return files[-1]

def _load_radar(station_id: str):
    fpath = _get_latest_file(station_id)
    with _radar_lock:
        f = nc.Dataset(str(fpath))
        refl = np.array(f.variables["reflectivity"][:], dtype=np.float64)
        az   = np.array(f.variables["azimuth"][:],       dtype=np.float64)
        rng  = np.array(f.variables["range"][:],          dtype=np.float64)
        elev = np.array(f.variables["elevation"][:],      dtype=np.float64)
    
        # load ZDR if available
        zdr = None
        if "differential_reflectivity" in f.variables:
            zdr = np.array(f.variables["differential_reflectivity"][:], dtype=np.float64)
    
        sweep_start = np.array(f.variables["sweep_start_ray_index"][:])
        sweep_end   = np.array(f.variables["sweep_end_ray_index"][:])
        fixed_angle = np.array(f.variables["fixed_angle"][:])
    
        lat = float(f.variables["latitude"][:])
        lon = float(f.variables["longitude"][:])
        fname = Path(str(fpath)).name
        f.close()

    return refl, az, rng, elev, zdr, sweep_start, sweep_end, fixed_angle, lat, lon, fname

def _polar_to_cartesian(az_deg, rng_m, data_2d, grid_size=200):
    """Convert polar (az, range) to cartesian grid."""
    az_rad = np.deg2rad(az_deg)
    max_range = rng_m.max()
    x = np.linspace(-max_range, max_range, grid_size)
    y = np.linspace(-max_range, max_range, grid_size)
    grid = np.full((grid_size, grid_size), np.nan)

    for i, (a, row) in enumerate(zip(az_rad, data_2d)):
        xi = ((np.cos(np.pi/2 - a) * rng_m + max_range) / (2*max_range) * (grid_size-1)).astype(int)
        yi = ((np.sin(np.pi/2 - a) * rng_m + max_range) / (2*max_range) * (grid_size-1)).astype(int)
        mask = (xi >= 0) & (xi < grid_size) & (yi >= 0) & (yi < grid_size)
        grid[yi[mask], xi[mask]] = row[mask]

    return grid, x, y

# ── QPE ───────────────────────────────────────────────────────
def get_qpe(station_id: str) -> Dict:
    """Quantitative Precipitation Estimation using Z-R relationship."""
    if station_id not in STATIONS:
        return {"error": f"Unknown station {station_id}", "available": list(STATIONS.keys())}
    try:
        refl, az, rng, elev, _, sweep_start, sweep_end, fixed_angle, lat, lon, fname = _load_radar(station_id)

        # use lowest elevation sweep
        s0, s1 = int(sweep_start[0]), int(sweep_end[0])
        refl_sweep = refl[s0:s1+1, :]
        az_sweep   = az[s0:s1+1]

        # mask invalid
        refl_sweep = np.where(refl_sweep < -30, np.nan, refl_sweep)

        # Z-R: R = (Z/200)^(1/1.6), where Z is linear
        Z_linear = 10 ** (refl_sweep / 10.0)
        rain_rate = (Z_linear / 200.0) ** (1.0 / 1.6)
        rain_rate = np.where(np.isfinite(rain_rate), rain_rate, 0.0)

        # convert to cartesian grid
        grid, x, y = _polar_to_cartesian(az_sweep, rng, rain_rate)

        valid = grid[np.isfinite(grid)]
        step = max(1, grid.shape[0] // 100)

        return {
            "product": "QPE",
            "station": station_id,
            "name": STATIONS[station_id]["name"],
            "station_lat": lat,
            "station_lon": lon,
            "unit": "mm/hr",
            "elevation_deg": float(fixed_angle[0]),
            "grid_size": grid.shape[0],
            "data": np.nan_to_num(grid[::step, ::step], nan=0.0).round(2).tolist(),
            "statistics": {
                "max_rain_rate": float(np.nanmax(valid)) if valid.size > 0 else 0,
                "mean_rain_rate": float(np.nanmean(valid)) if valid.size > 0 else 0,
                "rainy_pixels": int(np.sum(valid > 0.1)),
            },
            "file": fname
        }
    except Exception as e:
        return {"error": str(e), "station": station_id}


# ── VIL ───────────────────────────────────────────────────────
def get_vil(station_id: str) -> Dict:
    """Vertically Integrated Liquid water content."""
    if station_id not in STATIONS:
        return {"error": f"Unknown station {station_id}", "available": list(STATIONS.keys())}
    try:
        refl, az, rng, elev, _, sweep_start, sweep_end, fixed_angle, lat, lon, fname = _load_radar(station_id)

        n_sweeps = len(sweep_start)
        vil_accum = None

        for i in range(n_sweeps - 1):
            s0, s1 = int(sweep_start[i]), int(sweep_end[i])
            s0n, s1n = int(sweep_start[i+1]), int(sweep_end[i+1])

            refl_lo = refl[s0:s1+1, :]
            refl_hi = refl[s0n:s1n+1, :]
            az_lo   = az[s0:s1+1]

            # use minimum rays for both sweeps
            min_rays = min(refl_lo.shape[0], refl_hi.shape[0])
            refl_lo  = refl_lo[:min_rays, :]
            refl_hi  = refl_hi[:min_rays, :]
            az_lo    = az_lo[:min_rays]

            refl_lo  = np.where(refl_lo < -30, np.nan, refl_lo)
            refl_hi  = np.where(refl_hi < -30, np.nan, refl_hi)

            Z_lo = 10 ** (refl_lo / 10.0)
            Z_hi = 10 ** (refl_hi / 10.0)
            Z_avg = (Z_lo + Z_hi) / 2.0

            # height difference between sweeps
            elev_lo  = np.deg2rad(fixed_angle[i])
            elev_hi  = np.deg2rad(fixed_angle[i+1])
            dh = rng * (np.sin(elev_hi) - np.sin(elev_lo))
            dh = np.abs(dh)

            # VIL density
            vil_layer = 3.44e-6 * (Z_avg ** (4/7)) * dh[np.newaxis, :]
            vil_layer = np.where(np.isfinite(vil_layer), vil_layer, 0.0)

            grid, x, y = _polar_to_cartesian(az_lo, rng, vil_layer)

            if vil_accum is None:
                vil_accum = np.nan_to_num(grid, nan=0.0)
            else:
                min_shape = (min(vil_accum.shape[0], grid.shape[0]),
                             min(vil_accum.shape[1], grid.shape[1]))
                vil_accum = vil_accum[:min_shape[0], :min_shape[1]]
                grid      = grid[:min_shape[0], :min_shape[1]]
                vil_accum += np.nan_to_num(grid, nan=0.0)

        if vil_accum is None:
            return {"error": "Could not compute VIL — not enough sweeps"}

        step = max(1, vil_accum.shape[0] // 100)
        valid = vil_accum[vil_accum > 0]

        return {
            "product": "VIL",
            "station": station_id,
            "name": STATIONS[station_id]["name"],
            "station_lat": lat,
            "station_lon": lon,
            "unit": "kg/m²",
            "n_sweeps": n_sweeps,
            "data": vil_accum[::step, ::step].round(3).tolist(),
            "statistics": {
                "max_vil": float(np.max(valid)) if valid.size > 0 else 0,
                "mean_vil": float(np.mean(valid)) if valid.size > 0 else 0,
                "coverage_percent": float(100 * valid.size / vil_accum.size),
            },
            "file": fname
        }
    except Exception as e:
        return {"error": str(e), "station": station_id}


# ── Hail ──────────────────────────────────────────────────────
def get_hail(station_id: str) -> Dict:
    """Hail detection using reflectivity threshold and ZDR."""
    if station_id not in STATIONS:
        return {"error": f"Unknown station {station_id}", "available": list(STATIONS.keys())}
    try:
        refl, az, rng, elev, zdr, sweep_start, sweep_end, fixed_angle, lat, lon, fname = _load_radar(station_id)

        # use lowest sweep
        s0, s1 = int(sweep_start[0]), int(sweep_end[0])
        refl_sweep = refl[s0:s1+1, :]
        az_sweep   = az[s0:s1+1]

        refl_sweep = np.where(refl_sweep < -30, np.nan, refl_sweep)

        # hail threshold: Z > 55 dBZ
        hail_prob = np.zeros_like(refl_sweep)
        hail_prob = np.where(refl_sweep >= 55, 1.0, hail_prob)  # likely hail
        hail_prob = np.where(refl_sweep >= 45, 0.5, hail_prob)  # possible hail

        # if ZDR available — low ZDR with high Z confirms hail
        if zdr is not None:
            zdr_sweep = zdr[s0:s1+1, :]
            hail_prob = np.where(
                (refl_sweep >= 55) & (zdr_sweep < 1.0),
                1.0, hail_prob
            )

        grid, x, y = _polar_to_cartesian(az_sweep, rng, hail_prob)
        grid = np.nan_to_num(grid, nan=0.0)

        step = max(1, grid.shape[0] // 100)
        hail_pixels = int(np.sum(grid >= 1.0))
        possible_pixels = int(np.sum(grid >= 0.5))

        return {
            "product": "Hail",
            "station": station_id,
            "name": STATIONS[station_id]["name"],
            "station_lat": lat,
            "station_lon": lon,
            "unit": "probability (0=none, 0.5=possible, 1.0=likely)",
            "elevation_deg": float(fixed_angle[0]),
            "zdr_used": zdr is not None,
            "data": grid[::step, ::step].round(2).tolist(),
            "statistics": {
                "hail_likely_pixels": hail_pixels,
                "hail_possible_pixels": possible_pixels,
                "max_reflectivity_dbz": float(np.nanmax(refl_sweep)),
            },
            "file": fname
        }
    except Exception as e:
        return {"error": str(e), "station": station_id}