"""
ICON grid remapping utilities for ICON global unstructured output.

This module reads the ICON grid archive in `data/grid/` and uses the
precomputed remapping weights to convert native ICON icosahedral cell
values into a regular lon/lat grid for visualization.
"""
import bz2
import os
import tarfile
import tempfile
from pathlib import Path
from typing import Dict, Tuple

import numpy as np
import xarray as xr

ICON_GRID_ARCHIVE = Path(
    "/home/janani/janani/projects/icon-model/system/data/grid/icon_grid_0026_R02B09_G.nc"
)
TARGET_GRID_MEMBER = "ICON_GLOBAL2WORLD_0125_EASY/target_grid_world_0125.txt"
WEIGHTS_MEMBER = "ICON_GLOBAL2WORLD_0125_EASY/weights_icogl2world_0125.nc"


class ICONGridRemap:
    """ICON remapping helper for ICON global unstructured grids."""

    def __init__(self, archive_path: Path = ICON_GRID_ARCHIVE):
        self.archive_path = Path(archive_path)
        self._load_target_grid()
        self._load_weights()

    def _load_target_grid(self) -> None:
        if not self.archive_path.exists():
            raise FileNotFoundError(f"ICON grid archive not found: {self.archive_path}")

        with bz2.open(self.archive_path, "rb") as compressed:
            with tarfile.open(fileobj=compressed, mode="r:") as tar:
                member = tar.getmember(TARGET_GRID_MEMBER)
                with tar.extractfile(member) as fh:
                    if fh is None:
                        raise FileNotFoundError(
                            f"Missing target grid description: {TARGET_GRID_MEMBER}"
                        )
                    content = fh.read().decode("utf-8")

        grid_desc = self._parse_target_grid_description(content)
        self.xsize = int(grid_desc["xsize"])
        self.ysize = int(grid_desc["ysize"])
        self.xfirst = float(grid_desc["xfirst"])
        self.xinc = float(grid_desc["xinc"])
        self.yfirst = float(grid_desc["yfirst"])
        self.yinc = float(grid_desc["yinc"])
        self.lons = np.linspace(
            self.xfirst,
            self.xfirst + self.xinc * (self.xsize - 1),
            self.xsize,
            dtype=np.float32,
        )
        self.lats = np.linspace(
            self.yfirst,
            self.yfirst + self.yinc * (self.ysize - 1),
            self.ysize,
            dtype=np.float32,
        )
        self.dst_size = int(self.xsize * self.ysize)

    @staticmethod
    def _parse_target_grid_description(content: str) -> Dict[str, str]:
        grid_desc: Dict[str, str] = {}
        for line in content.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" in line:
                key, value = line.split("=", 1)
                grid_desc[key.strip()] = value.strip()
        return grid_desc

    def _load_weights(self) -> None:
        with bz2.open(self.archive_path, "rb") as compressed:
            with tarfile.open(fileobj=compressed, mode="r:") as tar:
                member = tar.getmember(WEIGHTS_MEMBER)
                with tar.extractfile(member) as fh:
                    if fh is None:
                        raise FileNotFoundError(f"Missing weights member: {WEIGHTS_MEMBER}")
                    with tempfile.NamedTemporaryFile(suffix=".nc", delete=False) as tmp:
                        tmp.write(fh.read())
                        tmp_path = tmp.name

        try:
            ds = xr.open_dataset(tmp_path)
            ds = ds.load()
            ds.close()
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

        self.src_address = ds["src_address"].values.astype(np.int64) - 1
        self.dst_address = ds["dst_address"].values.astype(np.int64) - 1
        self.remap_weights = ds["remap_matrix"][:, 0].values.astype(np.float64)
        self.src_size = int(ds.sizes["src_grid_size"])
        self.dst_size = int(ds.sizes["dst_grid_size"])

        if self.dst_size != int(self.xsize * self.ysize):
            raise ValueError(
                "Destination grid size from weights does not match target grid description"
            )

        self.dst_weight_sum = np.bincount(
            self.dst_address,
            weights=self.remap_weights,
            minlength=self.dst_size,
        )

        if not np.any(self.dst_weight_sum > 0):
            raise ValueError("ICON remap weights did not map to any destination grid cells")

    def remap_values(self, src_values: np.ndarray) -> np.ndarray:
        values = np.asarray(src_values, dtype=np.float64).ravel()
        if values.shape[0] != self.src_size:
            raise ValueError(
                f"Source field length {values.shape[0]} does not match ICON source grid size {self.src_size}"
            )

        invalid = ~np.isfinite(values) | (np.abs(values) > 1e30)
        values[invalid] = 0.0

        weighted = values[self.src_address] * self.remap_weights
        dst_sum = np.bincount(
            self.dst_address,
            weights=weighted,
            minlength=self.dst_size,
        )

        output = np.full(self.dst_size, np.nan, dtype=np.float32)
        valid = self.dst_weight_sum > 0
        output[valid] = dst_sum[valid] / self.dst_weight_sum[valid]
        return output.reshape((self.ysize, self.xsize))

    def subset_region(
        self,
        data_2d: np.ndarray,
        lat_min: float,
        lat_max: float,
        lon_min: float,
        lon_max: float,
    ) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        if data_2d.shape != (self.ysize, self.xsize):
            raise ValueError(
                f"Input data must have shape {(self.ysize, self.xsize)}, got {data_2d.shape}"
            )

        lat_min = max(lat_min, float(self.lats[0]))
        lat_max = min(lat_max, float(self.lats[-1]))
        if lat_min > lat_max:
            raise ValueError("Latitude bounds are invalid")

        lon_min_input = float(lon_min)
        lon_max_input = float(lon_max)
        lon_min = self._normalize_longitude(lon_min_input)
        lon_max = self._normalize_longitude(lon_max_input)

        lat_idx = np.where((self.lats >= lat_min) & (self.lats <= lat_max))[0]
        if lat_idx.size == 0:
            raise ValueError("Latitude bounds are outside ICON grid range")

        if lon_min_input <= -180.0 and lon_max_input >= 180.0:
            lon_idx = np.arange(self.xsize)
        elif lon_min <= lon_max:
            lon_idx = np.where((self.lons >= lon_min) & (self.lons <= lon_max))[0]
        else:
            part1 = np.where((self.lons >= lon_min) & (self.lons <= 180.0))[0]
            part2 = np.where((self.lons >= -180.0) & (self.lons <= lon_max))[0]
            lon_idx = np.concatenate((part1, part2))

        if lon_idx.size == 0:
            raise ValueError("Longitude bounds are outside ICON grid range")

        return (
            data_2d[lat_idx[:, None], lon_idx],
            self.lats[lat_idx],
            self.lons[lon_idx],
        )

    @staticmethod
    def _normalize_longitude(value: float) -> float:
        return float(((value + 180.0) % 360.0) - 180.0)


_icon_grid_remap = None

def get_icon_grid_remap():
    global _icon_grid_remap
    if _icon_grid_remap is None:
        try:
            _icon_grid_remap = ICONGridRemap()
        except Exception as e:
            print(f"Warning: Could not load ICON grid remap: {e}")
            return None
    return _icon_grid_remap

# Keep backward compatibility
class _LazyRemap:
    def __getattr__(self, name):
        remap = get_icon_grid_remap()
        if remap is None:
            raise RuntimeError("ICON grid remap not available")
        return getattr(remap, name)

ICON_GRID_REMAP = _LazyRemap()