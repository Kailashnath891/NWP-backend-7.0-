"""
Unified data reader for GRIB2 and NetCDF formats (ICON, WRF, etc.)
"""
import numpy as np
import xarray as xr
from typing import Dict, Tuple, Optional, List
import os


class DataReader:
    """Base class for reading meteorological data"""
    
    @staticmethod
    def read_file(filepath: str) -> xr.Dataset:
        """Auto-detect and read GRIB2 or NetCDF files"""
        if not os.path.exists(filepath):
            raise FileNotFoundError(f"File not found: {filepath}")
        
        if filepath.endswith(('.grib', '.grib2', '.grb', '.grb2')):
            return DataReader.read_grib(filepath)
        elif filepath.endswith(('.nc', '.ncdf', '.netcdf')):
            return DataReader.read_netcdf(filepath)
        else:
            raise ValueError(f"Unsupported file format: {filepath}")

    @staticmethod
    def read_grib(filepath: str) -> xr.Dataset:
        """Read GRIB2 file using cfgrib"""
        try:
            import cfgrib
            ds = xr.open_dataset(filepath, engine='cfgrib', backend_kwargs={'read_keys': ['parameterName']})
            return ds
        except ImportError:
            raise ImportError("cfgrib not installed. Install with: pip install cfgrib")
        except Exception as e:
            raise Exception(f"Error reading GRIB file: {e}")

    @staticmethod
    def read_netcdf(filepath: str) -> xr.Dataset:
        """Read NetCDF file using xarray"""
        try:
            ds = xr.open_dataset(filepath)
            return ds
        except Exception as e:
            raise Exception(f"Error reading NetCDF file: {e}")

    @staticmethod
    def get_metadata(ds: xr.Dataset) -> Dict:
        """Extract metadata from xarray Dataset"""
        metadata = {
            "dimensions": dict(ds.dims),
            "variables": list(ds.data_vars),
            "coordinates": list(ds.coords),
            "attributes": dict(ds.attrs)
        }
        return metadata

    @staticmethod
    def extract_variable(
        ds: xr.Dataset,
        var_name: str,
        region: Optional[Dict] = None,
        time_idx: int = 0,
    ) -> Tuple[np.ndarray, np.ndarray, np.ndarray, Dict]:
        """Extract a specific variable with optional regional subset.

        Returns a 2D data array plus latitude/longitude arrays aligned to the extracted slice.
        """
        if var_name not in ds.data_vars:
            raise ValueError(f"Variable '{var_name}' not found in dataset. Available: {list(ds.data_vars)}")
        
        data = ds[var_name]
        
        # Get coordinate names (handle different naming conventions)
        lat_names = ['lat', 'latitude', 'y', 'XLAT']
        lon_names = ['lon', 'longitude', 'x', 'XLONG']
        
        lat_coord = next((c for c in lat_names if c in ds.coords), None)
        lon_coord = next((c for c in lon_names if c in ds.coords), None)

        # WRF stores XLAT/XLONG as data variables not coordinates
        if not lat_coord:
            lat_coord = next((c for c in lat_names if c in ds.data_vars), None)
        if not lon_coord:
            lon_coord = next((c for c in lon_names if c in ds.data_vars), None)

        if not lat_coord or not lon_coord:
            raise ValueError(f"Could not find latitude/longitude coordinates. Available: {list(ds.coords)}")
        
        indexers: Dict[str, int] = {}

        # Apply regional subset if provided
        if region:
            lat_min, lat_max = region.get('lat_min'), region.get('lat_max')
            lon_min, lon_max = region.get('lon_min'), region.get('lon_max')

            if all(v is not None for v in [lat_min, lat_max, lon_min, lon_max]):
                try:
                    # Attempt standard xarray selection if coordinates are dimensions
                    data = data.sel({
                        lat_coord: slice(lat_min, lat_max),
                        lon_coord: slice(lon_min, lon_max)
                    })
                except Exception:
                    # Fallback for 2D coordinates (e.g., WRF XLAT/XLONG)
                    # We find the indices that bound the requested box
                    lat_vals = ds[lat_coord].values
                    lon_vals = ds[lon_coord].values
                    
                    # Handle Time dimension if present (take first step for mask)
                    if lat_vals.ndim > 2: lat_vals = lat_vals[0]
                    if lon_vals.ndim > 2: lon_vals = lon_vals[0]
                    
                    mask = (lat_vals >= lat_min) & (lat_vals <= lat_max) & \
                           (lon_vals >= lon_min) & (lon_vals <= lon_max)
                    
                    if np.any(mask):
                        # Find the bounding box indices in the 2D array
                        rows = np.any(mask, axis=1)
                        cols = np.any(mask, axis=0)
                        rmin, rmax = np.where(rows)[0][[0, -1]]
                        cmin, cmax = np.where(cols)[0][[0, -1]]
                        
                        # Slice data and coordinates
                        # We use isel on the last two dimensions (assumed y, x)
                        lat_slice = {data.dims[-2]: slice(rmin, rmax+1), 
                                     data.dims[-1]: slice(cmin, cmax+1)}
                        data = data.isel(lat_slice)
                        
                        # Also crop the coordinate arrays to match
                        lat_da = ds[lat_coord]
                        lon_da = ds[lon_coord]
                        if all(d in lat_da.dims for d in lat_slice):
                            lat_da = lat_da.isel(lat_slice)
                        if all(d in lon_da.dims for d in lat_slice):
                            lon_da = lon_da.isel(lat_slice)
                        
                        # We must update the source datasets so later code doesn't overwrite
                        # our newly cropped lat/lon
                        lat_coord_cropped = lat_da
                        lon_coord_cropped = lon_da
        
        # Reduce to 2D (drop time, level dimensions)
        while data.ndim > 2:
            dim = list(data.dims)[0]
            idx = min(time_idx, data.sizes[dim]-1)
            indexers[dim] = idx
            data = data.isel({dim: idx})
        
        result_array = data.values.astype(np.float32)

        # Align lat/lon arrays with any indices selected above (e.g. Time dimension in WRF XLAT/XLONG)
        # Use cropped versions if they exist
        if 'lat_da' not in locals():
            lat_da = ds[lat_coord]
        if 'lon_da' not in locals():
            lon_da = ds[lon_coord]

        for dim, idx in indexers.items():
            if dim in lat_da.dims:
                lat_da = lat_da.isel({dim: idx})
            if dim in lon_da.dims:
                lon_da = lon_da.isel({dim: idx})

        # If still higher-dimensional, try selecting a time-like dimension.
        for dim_name in ("Time", "time", "Times", "times"):
            if lat_da.ndim > 2 and dim_name in lat_da.dims:
                lat_da = lat_da.isel({dim_name: min(time_idx, lat_da.sizes[dim_name] - 1)})
            if lon_da.ndim > 2 and dim_name in lon_da.dims:
                lon_da = lon_da.isel({dim_name: min(time_idx, lon_da.sizes[dim_name] - 1)})

        lats = lat_da.values.astype(np.float32)
        lons = lon_da.values.astype(np.float32)
        
        info = {
            "shape": result_array.shape,
            "units": data.attrs.get('units', 'unknown'),
            "long_name": data.attrs.get('long_name', var_name),
            "lat_range": [float(lats.min()), float(lats.max())],
            "lon_range": [float(lons.min()), float(lons.max())]
        }
        
        print(f"DEBUG: Extracted {var_name}, shape: {result_array.shape}, lat range: {lats.min():.2f} to {lats.max():.2f}, lon range: {lons.min():.2f} to {lons.max():.2f}")
        return result_array, lats, lons, info

    @staticmethod
    def list_variables(filepath: str) -> List[str]:
        """List all data variables in a file"""
        ds = DataReader.read_file(filepath)
        try:
            return list(ds.data_vars)
        finally:
            try:
                ds.close()
            except Exception:
                pass

    @staticmethod
    def get_variable_info(ds: xr.Dataset, var_name: str) -> Dict:
        """Get detailed info about a variable"""
        if var_name not in ds.data_vars:
            return None
        
        var = ds[var_name]
        return {
            "name": var_name,
            "dimensions": var.dims,
            "shape": var.shape,
            "dtype": str(var.dtype),
            "units": var.attrs.get('units', 'unknown'),
            "long_name": var.attrs.get('long_name', var_name),
            "attributes": dict(var.attrs)
        }
