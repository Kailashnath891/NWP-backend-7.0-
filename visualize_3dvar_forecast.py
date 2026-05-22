"""
visualize_3dvar_forecast.py
──────────────────────────────────────────────────────────
Reads the 3D-Var enhanced WRF forecast (wrfout files) and
produces a multi-panel plot for each available hour showing:
  - 2m Temperature (T2)
  - 10m Wind Speed (U10/V10)
  - Accumulated Rainfall (RAINC + RAINNC)
  - Radar Reflectivity (REFL_10CM) if available

Usage:
  python3 visualize_3dvar_forecast.py
Output:
  forecast/run_3dvar_forecast_*/plots/forecast_HH.png  (one per hour)
  forecast/run_3dvar_forecast_*/plots/forecast_summary.png  (all hours combined)
"""

import os
import glob
import numpy as np
import matplotlib
matplotlib.use('Agg')  # non-interactive backend
import matplotlib.pyplot as plt
import matplotlib.colors as mcolors
import netCDF4 as nc
from datetime import datetime

# ── Config ──────────────────────────────────────────────────────────────
FORECAST_DIR = os.path.join(
    os.path.dirname(__file__),
    "forecast/run_3dvar_forecast_20260521_152133"
)
OUTPUT_DIR = os.path.join(FORECAST_DIR, "plots")
os.makedirs(OUTPUT_DIR, exist_ok=True)

# ── Colormaps ────────────────────────────────────────────────────────────
TEMP_CMAP   = 'RdYlBu_r'
WIND_CMAP   = 'viridis'
RAIN_CMAP   = 'Blues'
REFL_CMAP   = 'turbo'

def read_wrfout(filepath):
    """Read key variables from a single wrfout file."""
    ds = nc.Dataset(filepath)
    
    # Lat/Lon grid
    lat = ds.variables['XLAT'][0]       # (south_north, west_east)
    lon = ds.variables['XLONG'][0]      # (south_north, west_east)
    
    # 2m Temperature (K → °C)
    T2  = ds.variables['T2'][0] - 273.15
    
    # 10m Wind components (m/s)
    U10 = ds.variables['U10'][0]
    V10 = ds.variables['V10'][0]
    wind_speed = np.sqrt(U10**2 + V10**2)
    
    # Accumulated Rain (mm)
    rainc  = ds.variables['RAINC'][0]   # convective
    rainnc = ds.variables['RAINNC'][0]  # non-convective
    total_rain = rainc + rainnc
    
    # Reflectivity (if available)
    if 'REFL_10CM' in ds.variables:
        refl = ds.variables['REFL_10CM'][0, 0]  # lowest level
    else:
        refl = None
    
    # Time string
    times = ds.variables['Times'][0]
    timestr = ''.join([t.decode() if isinstance(t, bytes) else t for t in times])
    
    ds.close()
    return {
        'lat': lat, 'lon': lon,
        'T2': T2, 'U10': U10, 'V10': V10,
        'wind_speed': wind_speed,
        'total_rain': total_rain,
        'refl': refl,
        'timestr': timestr
    }


def plot_hour(data, hour_idx, outpath):
    """Create a 2×2 panel plot for one forecast hour."""
    lat, lon = data['lat'], data['lon']
    ts = data['timestr']
    # Parse: 2026-02-09_01:00:00
    try:
        dt = datetime.strptime(ts, "%Y-%m-%d_%H:%M:%S")
        title_time = dt.strftime("%Y-%m-%d %H:%M UTC")
    except:
        title_time = ts

    fig, axes = plt.subplots(2, 2, figsize=(16, 12),
                             facecolor='#0d1117')
    fig.suptitle(f"3D-Var WRF Forecast — {title_time}",
                 fontsize=16, color='white', fontweight='bold', y=0.98)

    def base_map_style(ax, title):
        ax.set_facecolor('#0d1117')
        ax.tick_params(colors='#aaaaaa', labelsize=8)
        ax.set_title(title, color='white', fontsize=11, pad=8)
        for spine in ax.spines.values():
            spine.set_edgecolor('#333333')

    # ── Panel 1: 2m Temperature ──────────────────────────────────────
    ax = axes[0, 0]
    base_map_style(ax, f"2m Temperature (°C)")
    vmin, vmax = np.nanpercentile(data['T2'], 2), np.nanpercentile(data['T2'], 98)
    cf = ax.contourf(lon, lat, data['T2'], levels=20,
                     cmap=TEMP_CMAP, vmin=vmin, vmax=vmax)
    cb = plt.colorbar(cf, ax=ax, fraction=0.046, pad=0.04)
    cb.ax.yaxis.set_tick_params(color='white')
    plt.setp(cb.ax.yaxis.get_ticklabels(), color='white', fontsize=8)
    cb.set_label('°C', color='white', fontsize=9)
    ax.set_xlabel('Longitude', color='#aaaaaa', fontsize=8)
    ax.set_ylabel('Latitude', color='#aaaaaa', fontsize=8)

    # ── Panel 2: 10m Wind Speed ─────────────────────────────────────
    ax = axes[0, 1]
    base_map_style(ax, "10m Wind Speed (m/s)")
    vmax_w = np.nanpercentile(data['wind_speed'], 98)
    cf = ax.contourf(lon, lat, data['wind_speed'], levels=20,
                     cmap=WIND_CMAP, vmin=0, vmax=vmax_w)
    cb = plt.colorbar(cf, ax=ax, fraction=0.046, pad=0.04)
    cb.ax.yaxis.set_tick_params(color='white')
    plt.setp(cb.ax.yaxis.get_ticklabels(), color='white', fontsize=8)
    cb.set_label('m/s', color='white', fontsize=9)
    # Wind vectors (subsample)
    step = max(1, lat.shape[0] // 20)
    ax.quiver(lon[::step, ::step], lat[::step, ::step],
              data['U10'][::step, ::step], data['V10'][::step, ::step],
              color='white', alpha=0.6, scale=200, width=0.003)
    ax.set_xlabel('Longitude', color='#aaaaaa', fontsize=8)
    ax.set_ylabel('Latitude', color='#aaaaaa', fontsize=8)

    # ── Panel 3: Accumulated Rainfall ───────────────────────────────
    ax = axes[1, 0]
    base_map_style(ax, "Accumulated Rainfall (mm)")
    rain = data['total_rain']
    rain_masked = np.ma.masked_less(rain, 0.1)
    cf = ax.contourf(lon, lat, rain_masked, levels=15,
                     cmap=RAIN_CMAP, vmin=0)
    cb = plt.colorbar(cf, ax=ax, fraction=0.046, pad=0.04)
    cb.ax.yaxis.set_tick_params(color='white')
    plt.setp(cb.ax.yaxis.get_ticklabels(), color='white', fontsize=8)
    cb.set_label('mm', color='white', fontsize=9)
    ax.set_xlabel('Longitude', color='#aaaaaa', fontsize=8)
    ax.set_ylabel('Latitude', color='#aaaaaa', fontsize=8)
    ax.text(0.02, 0.02, f"Max: {np.nanmax(rain):.1f} mm",
            transform=ax.transAxes, color='cyan', fontsize=9)

    # ── Panel 4: Reflectivity or Wind Divergence ────────────────────
    ax = axes[1, 1]
    if data['refl'] is not None:
        base_map_style(ax, "Simulated Reflectivity (dBZ)")
        refl = np.ma.masked_less(data['refl'], 0)
        cf = ax.contourf(lon, lat, refl, levels=20,
                         cmap=REFL_CMAP, vmin=0, vmax=60)
        cb = plt.colorbar(cf, ax=ax, fraction=0.046, pad=0.04)
        cb.ax.yaxis.set_tick_params(color='white')
        plt.setp(cb.ax.yaxis.get_ticklabels(), color='white', fontsize=8)
        cb.set_label('dBZ', color='white', fontsize=9)
    else:
        # Wind divergence as alternative
        base_map_style(ax, "10m Wind Speed Magnitude (m/s) — Detail")
        cf = ax.pcolormesh(lon, lat, data['wind_speed'],
                           cmap=WIND_CMAP, shading='auto')
        plt.colorbar(cf, ax=ax, fraction=0.046, pad=0.04)
    ax.set_xlabel('Longitude', color='#aaaaaa', fontsize=8)
    ax.set_ylabel('Latitude', color='#aaaaaa', fontsize=8)

    # Add 3D-Var label
    fig.text(0.01, 0.01,
             "Initial conditions corrected by 3D-Var (WRFDA) using ISRO DWR radar observations",
             color='#00ff88', fontsize=8, style='italic')

    plt.tight_layout(rect=[0, 0.03, 1, 0.97])
    plt.savefig(outpath, dpi=120, bbox_inches='tight',
                facecolor='#0d1117')
    plt.close(fig)
    print(f"  Saved: {outpath}")


def plot_summary(all_data, outpath):
    """Rain accumulation time series + max wind over all hours."""
    hours  = list(range(len(all_data)))
    max_rain  = [np.nanmax(d['total_rain']) for d in all_data]
    max_wind  = [np.nanmax(d['wind_speed']) for d in all_data]
    mean_temp = [np.nanmean(d['T2']) for d in all_data]
    labels = [d['timestr'][11:13] + ":00" for d in all_data]

    fig, axes = plt.subplots(3, 1, figsize=(14, 10), facecolor='#0d1117')
    fig.suptitle("3D-Var WRF 12-Hour Forecast Summary",
                 color='white', fontsize=14, fontweight='bold')

    styles = [
        (max_rain,  'Accumulated Rainfall (mm)',  '#00aaff', axes[0]),
        (max_wind,  'Max Wind Speed (m/s)',        '#ff6600', axes[1]),
        (mean_temp, 'Mean 2m Temperature (°C)',    '#ff4444', axes[2]),
    ]
    for values, ylabel, color, ax in styles:
        ax.set_facecolor('#0d1117')
        ax.plot(hours, values, color=color, linewidth=2.5, marker='o',
                markersize=6, markerfacecolor='white')
        ax.fill_between(hours, values, alpha=0.15, color=color)
        ax.set_xticks(hours)
        ax.set_xticklabels(labels, color='#aaaaaa', fontsize=9)
        ax.set_ylabel(ylabel, color='white', fontsize=10)
        ax.tick_params(colors='#aaaaaa')
        for spine in ax.spines.values():
            spine.set_edgecolor('#333333')
        ax.grid(alpha=0.2, color='#aaaaaa')

    axes[2].set_xlabel("Forecast Hour (UTC)", color='#aaaaaa', fontsize=10)
    plt.tight_layout()
    plt.savefig(outpath, dpi=120, bbox_inches='tight', facecolor='#0d1117')
    plt.close(fig)
    print(f"  Summary saved: {outpath}")


# ── Main ─────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    wrfouts = sorted(glob.glob(os.path.join(FORECAST_DIR, "wrfout_d01_*")))
    if not wrfouts:
        print("No wrfout files found yet. Run again once WRF produces output.")
        exit(0)

    print(f"\nFound {len(wrfouts)} forecast hours. Generating plots...\n")
    all_data = []
    for i, fpath in enumerate(wrfouts):
        fname = os.path.basename(fpath)
        print(f"[{i+1}/{len(wrfouts)}] Reading {fname}...")
        try:
            data = read_wrfout(fpath)
            all_data.append(data)
            outpng = os.path.join(OUTPUT_DIR, f"forecast_H{i:02d}.png")
            plot_hour(data, i, outpng)
        except Exception as e:
            print(f"  ERROR: {e}")

    if len(all_data) > 1:
        print("\nGenerating summary chart...")
        plot_summary(all_data, os.path.join(OUTPUT_DIR, "forecast_summary.png"))

    print(f"\nAll plots saved to: {OUTPUT_DIR}")
    print("\nVariables plotted:")
    print("  - 2m Temperature (T2) in °C")
    print("  - 10m Wind Speed + vectors (U10, V10)")
    print("  - Accumulated Rainfall (RAINC + RAINNC)")
    print("  - Simulated Reflectivity (REFL_10CM) if available")
