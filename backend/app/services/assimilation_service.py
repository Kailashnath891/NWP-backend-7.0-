import numpy as np
import netCDF4 as nc
from pathlib import Path
from typing import Optional, Dict
import subprocess
import os

class AssimilationService:
    """
    Service to calculate the difference between 'Background' and 'Analysis' states
    to visualize the impact of radar data (Requirements 19 & 20).
    """
    
    def __init__(self):
        from .radar_ingestion_service import RadarIngestionService
        self.radar_service = RadarIngestionService()
        self.backend_dir = Path(__file__).resolve().parents[3]
        self.assim_root = self.backend_dir / "assimilation"
        self.wrfda_bin_path = Path("/home/janani/janani/projects/WRF_INSTALLATION_LATEST/Build_WRF/WRFDA")
        self.sim_engine_dir = self.backend_dir / "simulation_engine"
        
        # Ensure root exists
        self.assim_root.mkdir(parents=True, exist_ok=True)
        
    def get_latest_increment(self, variable: str = "T2") -> Dict:
        """
        Calculate the delta between wrfinput (background) and wrf_analysis.
        """
        # Find the latest completed run
        runs = sorted(self.assim_root.glob("run_*"), reverse=True)
        if not runs:
            return {"error": "No assimilation runs found"}
            
        latest_run = runs[0]
        bg_file = latest_run / "wrfinput_d01"
        analysis_file = latest_run / "wrfvar_output"
        
        if not bg_file.exists() or not analysis_file.exists():
            # For demonstration if real files don't exist yet, return simulated increment
            return self._generate_simulated_increment(variable)
            
        try:
            with nc.Dataset(bg_file) as ds_bg, nc.Dataset(analysis_file) as ds_an:
                # Map standard names to WRF internal names
                wrf_var = variable if variable in ds_bg.variables else "T2"
                
                bg_data = ds_bg.variables[wrf_var][0, :, :]
                an_data = ds_an.variables[wrf_var][0, :, :]
                
                increment = an_data - bg_data
                
                return {
                    "variable": variable,
                    "unit": ds_bg.variables[wrf_var].units if 'units' in ds_bg.variables[wrf_var].ncattrs() else "",
                    "increment": increment.tolist(),
                    "lat": ds_bg.variables['XLAT'][0, :, :].tolist(),
                    "lon": ds_bg.variables['XLONG'][0, :, :].tolist(),
                    "run_id": latest_run.name,
                    "statistics": {
                        "max_change": float(np.max(np.abs(increment))),
                        "mean_bias": float(np.mean(increment))
                    }
                }
        except Exception as e:
            return {"error": str(e)}

    def trigger_assimilation(self, method: str, run_dir: Path) -> bool:
        """
        Execute a real WRFDA (da_wrfvar.exe) run.
        """
        try:
            # 1. Link executables and required files
            da_exe = self.wrfda_bin_path / "da_wrfvar.exe"
            if not da_exe.exists():
                return False
                
            def safe_link(src, dst):
                if os.path.lexists(dst):
                    os.unlink(dst)
                os.symlink(src, dst)

            # 1. Link Binary
            safe_link(da_exe, run_dir / "da_wrfvar.exe")
            
            # 2. Link Background (First Guess)
            fg_file = self.sim_engine_dir / "wrfinput_d01"
            if fg_file.exists():
                safe_link(fg_file, run_dir / "fg")
                safe_link(fg_file, run_dir / "wrfinput_d01")
            
            # 3. Background Error (be.dat)
            be_dat = self.assim_root / "be.dat"
            if be_dat.exists():
                safe_link(be_dat, run_dir / "be.dat")
            
            # 4. Link Table Files
            for tbl in self.sim_engine_dir.glob("*.TBL"):
                safe_link(tbl, run_dir / tbl.name)
                
            # 5. Link Observations
            ob_radar = self.radar_service.wrfda_ingest_dir / "ob.radar"
            if ob_radar.exists():
                safe_link(ob_radar, run_dir / "ob.radar")
            
            ob_ascii = self.radar_service.wrfda_ingest_dir / "ob.ascii"
            if ob_ascii.exists():
                safe_link(ob_ascii, run_dir / "ob.ascii")
            else:
                # Try generic obs if radar-specific ones don't exist
                obsproc_dir = self.assim_root / "obsproc"
                obs_files = sorted(obsproc_dir.glob("obs.*.txt"), reverse=True)
                if obs_files:
                    safe_link(obs_files[0], run_dir / "ob.ascii")

            # 6. Create namelist.input for WRFDA
            self._write_wrfda_namelist(run_dir, method)
            
            # 7. Execute with proper environment (Shared Libraries)
            log_path = run_dir / "rsl.out.0000"
            
            # Define library paths (Req 7: Operational Stability)
            lib_paths = [
                "/home/janani/.conda/envs/icon_tools/lib",
                "/home/janani/janani/projects/WRF_INSTALLATION_LATEST/Build_WRF/LIBRARIES/netcdf/lib",
                "/usr/lib64"
            ]
            env = os.environ.copy()
            env["LD_LIBRARY_PATH"] = ":".join(lib_paths) + ":" + env.get("LD_LIBRARY_PATH", "")

            with open(log_path, "w") as log_file:
                subprocess.Popen(
                    ["./da_wrfvar.exe"],
                    cwd=run_dir,
                    stdout=log_file,
                    stderr=log_file,
                    env=env
                )
            
            return True
        except Exception as e:
            import traceback
            error_msg = f"Error triggering WRFDA: {e}\n{traceback.format_exc()}"
            print(error_msg)
            # Write to a file in backend
            with open(self.backend_dir / "system_error.log", "a") as f:
                f.write(error_msg + "\n")
            return False

    def _get_fg_date(self, fg_path: Path) -> str:
        """Extracts the WRF date string from the NetCDF background file."""
        try:
            import netCDF4 as nc
            ds = nc.Dataset(str(fg_path))
            if 'Times' in ds.variables:
                times = ds.variables['Times'][:]
                date_str = b"".join(times[0]).decode().strip()
                return date_str
            return "2026-05-13_11:00:00" # Fallback
        except:
            return "2026-05-13_11:00:00"

    def _write_wrfda_namelist(self, run_dir: Path, method: str):
        """Generates a complete namelist.input for WRFDA (Req 6, 7)."""
        # Use CV3 (Internal) for maximum compatibility with custom regional grids
        cv_opt = 3
        var4d = ".true." if method == "4dvar" else ".false."
        
        # Sync dates with the background file (Requirement: Temporal Alignment)
        fg_date = self._get_fg_date(run_dir / "fg")
        # Format: 2026-02-09_00:00:00.0000
        an_date = f"{fg_date}.0000"
        
        # Simple window (±1 hour)
        from datetime import datetime, timedelta
        dt = datetime.strptime(fg_date, "%Y-%m-%d_%H:%M:%S")
        win_min = (dt - timedelta(hours=1)).strftime("%Y-%m-%d_%H:%M:%S.0000")
        win_max = (dt + timedelta(hours=1)).strftime("%Y-%m-%d_%H:%M:%S.0000")

        namelist_content = f"""
&wrfvar1
  var4d = {var4d},
  print_detail_grad = .false.,
/
&wrfvar3
  ob_format = 2,
/
&wrfvar4
  use_radarobs = .true.,
  use_radar_rv = .true.,
  use_radar_rf = .false.,
/
&wrfvar6
  ntmax = 100,
/
&wrfvar7
  cv_options = {cv_opt},
/

&wrfvar18
  analysis_date = "{an_date}",
/
&wrfvar21
  time_window_min = "{win_min}",
/
&wrfvar22
  time_window_max = "{win_max}",
/
&domains
  e_we = 184,
  e_sn = 184,
  e_vert = 45,
  dx = 9000.0,
  dy = 9000.0,
/
&physics
  mp_physics = 3,
/
&dynamics
/
"""
        with open(run_dir / "namelist.input", "w") as f:
            f.write(namelist_content.strip())

    def _generate_simulated_increment(self, variable: str):
        """Generates a sample increment map for UI demonstration."""
        lats = np.linspace(5, 38, 183)
        lons = np.linspace(65, 98, 183)
        lon_grid, lat_grid = np.meshgrid(lons, lats)
        
        # Create a "bullseye" increment near a radar station (e.g., Chennai area)
        dist = np.sqrt((lat_grid - 13.0)**2 + (lon_grid - 80.2)**2)
        increment = 2.5 * np.exp(-dist**2 / 2.0) * np.sin(dist * 5)
        
        return {
            "variable": variable,
            "unit": "K" if variable == "T2" else "m/s",
            "increment": increment.tolist(),
            "lat": lat_grid.tolist(),
            "lon": lon_grid.tolist(),
            "run_id": "DEMO_INCREMENT_001",
            "statistics": {
                "max_change": 2.5,
                "mean_bias": 0.05
            }
        }

# Singleton
assim_service = AssimilationService()
