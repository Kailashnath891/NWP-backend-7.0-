import netCDF4 as nc
import numpy as np
from pathlib import Path

# Resolve path relative to this file
BASE_DIR = Path(__file__).resolve().parents[3]
RADAR_FILE = BASE_DIR / "data" / "radar" / "DWRCHN_L1D_E201_6_20211106_035235.nc"

print(f"Opening radar file: {RADAR_FILE}")

# 1. Open the radar .nc file
ds = nc.Dataset(str(RADAR_FILE), "r")

# 2. Extract variables
reflectivity = ds.variables["reflectivity"][:]  # 3D cloud density
azimuth = ds.variables["azimuth"][:]            # Angles
range_m = ds.variables["range"][:]              # Distances (in meters)
lat = ds.variables["latitude"][:]
lon = ds.variables["longitude"][:]

# 3. Clean up bad/empty scans
reflectivity = np.where(reflectivity < -30, np.nan, reflectivity)

# 4. Perform calculations (Z-R relationship: R = (Z/200)^(1/1.6))
Z_linear = 10 ** (reflectivity / 10.0)
rain_rate = (Z_linear / 200.0) ** (1.0 / 1.6)

print("--- Radar Scan Metadata ---")
print(f"Station Coordinates: Lat {float(lat):.4f}, Lon {float(lon):.4f}")
print(f"Reflectivity Array Shape: {reflectivity.shape}")
print(f"Max Reflectivity Value: {float(np.nanmax(reflectivity)):.2f} dBZ")
print(f"Max Calculated Rain Rate: {float(np.nanmax(rain_rate)):.2f} mm/hr")

ds.close()
