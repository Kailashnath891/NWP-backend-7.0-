# ICON & WRF Backend - Quick Start Guide

## What's Been Created

Your backend now supports **ICON** and **WRF** weather models with automatic data reading and API endpoints.

### ✅ What's Working
- **WRF Data**: Successfully reading temperature (T2), wind (U10/V10), pressure, and precipitation
- **ICON Data**: Variable maps configured for temperature, pressure, precipitation, wind
- **Automatic File Detection**: Backend finds files in your data directories
- **Regional Subsetting**: Automatically extracts South Asia region (5-35°N, 60-100°E)
- **Unit Conversion**: Handles K→°C, Pa→hPa conversions
- **Statistics Calculation**: Provides min/max/mean/std for visualization

### 📁 Project Structure
```
backend/app/
├── config.py                    # Model configuration & variables
├── routes/weather.py            # API endpoints (NEW)
├── services/
│   ├── icon_service.py         # ICON data handler (UPDATED)
│   ├── wrf_service.py          # WRF data handler (NEW)
│   └── radar_service.py        # Radar support
└── utils/
    └── data_readers.py         # GRIB/NetCDF readers (NEW)
```

---

## Starting the Backend

### 1. Activate Environment
```bash
cd /home/janani/janani/projects/icon-model/system
source .venvICON/bin/activate
```

### 2. Start Backend Server
```bash
cd backend
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

You should see:
```
INFO:     Uvicorn running on http://0.0.0.0:8000
INFO:     Application startup complete
```

### 3. Test Backend
In another terminal:
```bash
# List available models
curl http://localhost:8000/models/available

# Get ICON temperature data
curl "http://localhost:8000/icon/data?variable=T_2M"

# Get WRF temperature data
curl "http://localhost:8000/wrf/data?variable=T2"

# List available variables
curl http://localhost:8000/icon/variables
curl http://localhost:8000/wrf/variables
```

### 4. View Interactive API Docs
Open in browser:
- http://localhost:8000/docs (Swagger UI)
- http://localhost:8000/redoc (ReDoc)

---

## Available Endpoints

### ICON Model
| Endpoint | Method | Purpose |
|---|---|---|
| `/icon/data` | GET | Get specific ICON variable |
| `/icon/variables` | GET | List available ICON variables |
| `/icon/simulate` | POST | Run ICON simulation *(coming soon)* |

### WRF Model
| Endpoint | Method | Purpose |
|---|---|---|
| `/wrf/data` | GET | Get specific WRF variable |
| `/wrf/variables` | GET | List available WRF variables |
| `/wrf/simulate` | POST | Run WRF simulation *(coming soon)* |

### Info
| Endpoint | Method |
|---|---|
| `/models/available` | GET |
| `/health` | GET |

---

## Using in Frontend

Update `frontend/icon_weather_map.html` to use new endpoints:

### For ICON:
```javascript
// Old
const res = await fetch(API + '/icon');

// New - supports all regions via parameters
const res = await fetch(API + '/icon/data?variable=T_2M');
```

### For WRF:
```javascript
const res = await fetch(API + '/wrf/data?variable=T2');
```

### Switch between models in frontend:
```javascript
async function loadWeatherData(model = 'icon', variable = 'T_2M') {
  const endpoint = model === 'wrf' ? 'wrf/data' : 'icon/data';
  const response = await fetch(`${API}/${endpoint}?variable=${variable}`);
  const data = await response.json();
  // Same visualization data structure
  renderMap(data.data, data.lat, data.lon);
}
```

---

## Available Variables

### ICON Variables
```
T_2M      → 2m Temperature (°C)
PMSL      → Sea Level Pressure (hPa)  
TOT_PREC  → Total Precipitation (mm)
U_10M     → U Wind 10m (m/s)
V_10M     → V Wind 10m (m/s)
CAPE_ML   → CAPE Mixed Layer (J/kg)
```

### WRF Variables
```
T2        → Temperature 2m (°C)
PSFC      → Surface Pressure (hPa)
U10       → U Wind 10m (m/s)
V10       → V Wind 10m (m/s)
RAINC     → Convective Precipitation (mm)
RAINNC    → Non-convective Precipitation (mm)
```

---

## Example API Calls

### Get ICON Temperature (India region)
```bash
curl "http://localhost:8000/icon/data?variable=T_2M&lat_min=10&lat_max=30"
```

**Response:**
```json
{
  "model": "ICON",
  "variable": "T_2M",
  "unit": "°C",
  "shape": [150, 200],
  "lat": [5.0, 5.1, 5.2, ...],
  "lon": [60.0, 60.1, 60.2, ...],
  "data": [[15.2, 15.4, ...], ...],
  "stats": {
    "min": 10.5,
    "max": 35.2,
    "mean": 22.8,
    "std": 6.3
  }
}
```

### Get WRF Pressure
```bash
curl "http://localhost:8000/wrf/data?variable=PSFC"
```

### List all models
```bash
curl http://localhost:8000/models/available | jq
```

---

## Python Usage

```python
import requests

BASE = 'http://localhost:8000'

# Get ICON data
r = requests.get(f'{BASE}/icon/data?variable=T_2M')
icon_data = r.json()
print(f"ICON T_2M: {icon_data['stats']}")

# Get WRF data
r = requests.get(f'{BASE}/wrf/data?variable=T2')
wrf_data = r.json()
print(f"WRF T2: {wrf_data['stats']}")

# List variables
r = requests.get(f'{BASE}/icon/variables')
print(f"Available ICON vars: {r.json()['count']}")
```

---

## Troubleshooting

### "No WRF files found"
- Check `/data/processed/` for NetCDF files
- Files should be named with `.nc` extension
- Ensure files have variables: t_2m, u_10m, v_10m, etc.

### "Variable not found"
- Use `/wrf/variables` to see actual variable names in file
- Variable names are case-sensitive
- Backend has aliases configured (check `config.py`)

### ICON/WRF data isn't loading
- Check file permissions: `ls -la /data/processed*/`
- Verify files are valid NetCDF: `ncdump -h filename.nc`
- Check backend logs for detailed errors

### Backend won't start
```bash
# Check Python version
python --version  # Should be 3.9+

# Verify imports
python -c "from app.services.wrf_service import get_wrf_data; print('OK')"

# Check dependencies
pip list | grep -E 'xarray|cfgrib|netCDF4|fastapi'
```

---

## Next Steps

1. **Test the backend fully** - Run test_backend.py again to verify all features
2. **Update frontend** - Modify `icon_weather_map.html` to use new endpoints
3. **Add model selection** - Let users switch between ICON and WRF in UI
4. **Visualize WRF data** - Add WRF variables to the visualization
5. **Configure data paths** - Update paths in `config.py` if data is elsewhere

---

## File Locations

Your data is in:
```
/home/janani/janani/projects/icon-model/system/data/
├── processed/       ← WRF processed files
├── processed_global/← ICON processed files
├── grib/           ← Raw GRIB files
├── radar/          ← Radar data
└── grid/           ← Grid definition files
```

---

## API Response Structure

All data endpoints return consistent JSON:

```json
{
  "model": "ICON|WRF",
  "variable": "T_2M",
  "unit": "°C",
  "shape": [rows, cols],
  "lat": [lat1, lat2, ...],
  "lon": [lon1, lon2, ...],
  "data": [[val00, val01, ...], [val10, val11, ...], ...],
  "stats": {
    "min": number,
    "max": number,
    "mean": number,
    "std": number
  },
  "metadata": {...},
  "source": "filepath"
}
```

This structure is compatible with your frontend visualization! ✓

