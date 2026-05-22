from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional
import threading
import threading
_netcdf_inspect_lock = threading.Lock()

def _jsonify(value: Any) -> Any:
    """Best-effort conversion to JSON-serializable primitives."""
    if value is None:
        return None
    if isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8", errors="replace")
        except Exception:
            return str(value)
    if isinstance(value, (list, tuple)):
        return [_jsonify(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _jsonify(v) for k, v in value.items()}

    try:
        import numpy as np  # local import to avoid hard dependency at import time

        if isinstance(value, np.generic):
            return value.item()
        if isinstance(value, np.ndarray):
            if value.size > 2000:
                return f"<ndarray shape={list(value.shape)} dtype={value.dtype}>"
            return [_jsonify(v) for v in value.tolist()]
    except Exception:
        pass

    return str(value)


def file_stat(path: Path) -> Dict[str, Any]:
    st = path.stat()
    return {
        "name": path.name,
        "path": str(path),
        "size_bytes": int(st.st_size),
        "mtime": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
    }


_NETCDF_INFO_CACHE: Dict[str, Dict[str, Any]] = {}
_GRIB_INFO_CACHE: Dict[str, Dict[str, Any]] = {}



def inspect_netcdf_file(path, max_variables=200):
    # TEMPORARY SAFE VERSION (no file reading)
    return {
        "message": "inspection disabled for stability",
        "file": str(path)
    }
#def inspect_netcdf_file(path: Path, max_variables: int = 200) -> Dict[str, Any]:
#    key = f"{path.resolve()}::{path.stat().st_mtime}::{max_variables}"
#    cached = _NETCDF_INFO_CACHE.get(key)
#    if cached is not None:
#        return cached
#
#    import netCDF4 as nc
#
#    with _netcdf_inspect_lock:
#        ds = nc.Dataset(str(path), "r", format="NETCDF4")
#        ds.set_auto_mask(False)
#        ds.set_auto_scale(False)
#
#        try:
#
#            dims = {name: int(dim.size) for name, dim in ds.dimensions.items()}
#            global_attrs = {name: _jsonify(ds.getncattr(name)) for name in ds.ncattrs()}
#
#            variables = []
#            for i, (name, var) in enumerate(ds.variables.items()):
#                if i > 20:   # limit to first 20 variables
#                    break
#            variables.append(
#                    {
#                        "name": name,
#                        "dimensions": list(var.dimensions),
#                        "shape": list(var.shape) if hasattr(var, "shape") else [],
#                        "dtype": str(getattr(var, "dtype", "unknown")),
#                        "units": _jsonify(getattr(var, "units", None)),
#                        "long_name": _jsonify(getattr(var, "long_name", None)),
#                        "standard_name": _jsonify(getattr(var, "standard_name", None)),
#                    }
#                )
#
#            total = len(variables)
#            truncated = total > max_variables
#            if truncated:
#                variables = variables[:max_variables]
#
#            result = {
#                "file": file_stat(path),
#                "format": "NetCDF",
#                "dimensions": dims,
#                "global_attributes": global_attrs,
#                "variables": variables,
#                "variables_total": total,
#                "variables_truncated": truncated,
#            }
#        finally:
#            try:
#                ds.close()
#            except Exception:
#                pass
#
#    _NETCDF_INFO_CACHE[key] = result
#    return result


def inspect_grib_file(path: Path, max_variables: int = 200) -> Dict[str, Any]:
    key = f"{path.resolve()}::{path.stat().st_mtime}::{max_variables}"
    cached = _GRIB_INFO_CACHE.get(key)
    if cached is not None:
        return cached

    from app.services.icon_global_service import read_icon_grib

    ds = read_icon_grib(str(path))
    try:
        dims = {str(name): int(size) for name, size in ds.sizes.items()}
        attrs = {str(k): _jsonify(v) for k, v in ds.attrs.items()}
        coords = [str(c) for c in ds.coords]

        variables = []
        for name in list(ds.data_vars):
            var = ds[name]
            variables.append(
                {
                    "name": str(name),
                    "dimensions": [str(d) for d in var.dims],
                    "shape": list(var.shape) if hasattr(var, "shape") else [],
                    "dtype": str(var.dtype),
                    "units": _jsonify(var.attrs.get("units")),
                    "long_name": _jsonify(var.attrs.get("long_name")),
                    "standard_name": _jsonify(var.attrs.get("standard_name")),
                }
            )

        total = len(variables)
        truncated = total > max_variables
        if truncated:
            variables = variables[:max_variables]

        result = {
            "file": file_stat(path),
            "format": "GRIB2",
            "dimensions": dims,
            "coordinates": coords,
            "attributes": attrs,
            "variables": variables,
            "variables_total": total,
            "variables_truncated": truncated,
        }
    finally:
        try:
            ds.close()
        except Exception:
            pass

    _GRIB_INFO_CACHE[key] = result
    return result


def resolve_safe_child(base_dir: Path, filename: str) -> Optional[Path]:
    """Resolve a filename within a directory, preventing path traversal."""
    safe_name = Path(filename).name
    if safe_name != filename:
        return None
    candidate = (base_dir / safe_name).resolve()
    try:
        candidate.relative_to(base_dir.resolve())
    except Exception:
        return None
    return candidate
    ds.close()