import netCDF4 as nc
import numpy as np

ICON_FILE = "/home/janani/janani/projects/icon-model/system/data/processed/nwp_india_sfc_ml_20260209T000000Z.nc"

VARIABLES = {
    "t_2m":    {"name": "Temperature 2m",      "unit": "°C",    "convert": lambda x: x - 273.15},
    "u_10m":   {"name": "U Wind 10m",          "unit": "m/s",   "convert": None},
    "v_10m":   {"name": "V Wind 10m",          "unit": "m/s",   "convert": None},
    "pres_msl":{"name": "Mean Sea Level Press","unit": "hPa",   "convert": lambda x: x / 100.0},
    "tot_prec":{"name": "Total Precipitation", "unit": "mm",    "convert": None},
    "tqv":     {"name": "Total Water Vapour",  "unit": "kg/m²", "convert": None},
    "cape_ml": {"name": "CAPE",                "unit": "J/kg",  "convert": None},
    "clct":    {"name": "Cloud Cover",         "unit": "%",     "convert": None},
}

def get_icon_data(variable: str = "t_2m", time_idx: int = 0):
    try:
        ds = nc.Dataset(ICON_FILE)
        if variable not in ds.variables:
            ds.close()
            return {"error": f"Variable {variable} not found", "available": list(VARIABLES.keys())}

        var = ds.variables[variable]
        raw = np.array(var[:])

        # squeeze height dimension if present
        if raw.ndim == 4:
            data_all = raw[:, 0, :, :]
        else:
            data_all = raw

        lat = np.array(ds.variables['lat'][:])
        lon = np.array(ds.variables['lon'][:])
        ntimes = data_all.shape[0]
        ds.close()

        t = min(time_idx, ntimes - 1)
        data = data_all[t]

        meta = VARIABLES.get(variable, {})
        if meta.get("convert"):
            data = meta["convert"](data)
            data_all = meta["convert"](data_all)

        valid = data[np.isfinite(data)]

        return {
            "variable": variable,
            "name": meta.get("name", variable),
            "unit": meta.get("unit", "?"),
            "time_idx": t,
            "n_times": ntimes,
            "times": [f"2026-02-09 {h:02d}:00 UTC" for h in range(ntimes)],
            "lat": lat.tolist(),
            "lon": lon.tolist(),
            "shape": list(data.shape),
            "data": np.nan_to_num(data, nan=-999.0).round(3).tolist(),
            "all_times": np.nan_to_num(data_all, nan=-999.0).round(3).tolist(),
            "stats": {
                "min":  round(float(np.nanmin(valid)), 2) if len(valid) else None,
                "max":  round(float(np.nanmax(valid)), 2) if len(valid) else None,
                "mean": round(float(np.nanmean(valid)), 2) if len(valid) else None,
            }
        }
    except Exception as e:
        import traceback
        return {"error": str(e), "traceback": traceback.format_exc()}

def get_icon_variables():
    return {"variables": [
        {"id": k, "name": v["name"], "unit": v["unit"]}
        for k, v in VARIABLES.items()
    ]}
