# Weather Backend API Documentation

Backend service for **ICON** and **WRF** weather models with support for reading GRIB2 and NetCDF data.

## Quick Start

### Prerequisites
- Python 3.9+
- FastAPI, uvicorn
- xarray, cfgrib (for GRIB reading)
- netCDF4 (for NetCDF reading)
- ICON and/or WRF model installed on your PC

### Installation

```bash
# Install dependencies
pip install fastapi uvicorn xarray cfgrib netCDF4 numpy

# Navigate to backend directory
cd backend

# Run backend
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Backend will be available at: **http://localhost:8000**

---

## API Endpoints

### 1. ICON Model Endpoints

#### Get ICON Data
```
GET /icon/data
```

**Parameters:**
- `variable` (str): Variable name (T_2M, PMSL, TOT_PREC, U_10M, V_10M, CAPE_ML)
- `filepath` (str, optional): Full path to ICON file
- `lat_min`, `lat_max` (float): Latitude bounds (default: 5-35°N)
- `lon_min`, `lon_max` (float): Longitude bounds (default: 60-100°E)

**Example:**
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
  "data": [[15.2, 15.4, ...], [15.1, 15.3, ...], ...],
  "stats": {
    "min": 10.5,
    "max": 35.2,
    "mean": 22.8,
    "std": 6.3,
    "valid_points": 30000
  },
  "metadata": {
    "shape": [150, 200],
    "units": "K",
    "lat_range": [5.0, 35.0],
    "lon_range": [60.0, 100.0]
  },
  "source": "/path/to/T_2M_000.nc"
}
```

#### List ICON Variables
```
GET /icon/variables
```

**Parameters:**
- `filepath` (str, optional): File to inspect

**Response:**
```json
{
  "source": "/path/to/file.nc",
  "count": 25,
  "variables": [
    {
      "name": "T_2M",
      "dimensions": ["lat", "lon"],
      "shape": [1440, 2880],
      "dtype": "float32",
      "units": "K",
      "long_name": "Temperature at 2m"
    },
    ...
  ]
}
```

#### Run ICON Simulation
```
POST /icon/simulate
```

**Body:**
```json
{
  "domain": "global",
  "resolution": "R02B09",
  "timestep": 300,
  "variables": ["T_2M", "PMSL", "U_10M", "V_10M"]
}
```

---

### 2. WRF Model Endpoints

#### Get WRF Data
```
GET /wrf/data
```

**Parameters:**
- `variable` (str): Variable name (T2, PSFC, U10, V10, RAINC, RAINNC, etc.)
- `filepath` (str, optional): Full path to WRF output file
- `lat_min`, `lat_max` (float): Latitude bounds (default: 5-35°N)
- `lon_min`, `lon_max` (float): Longitude bounds (default: 60-100°E)

**Example:**
```bash
curl "http://localhost:8000/wrf/data?variable=T2"
```

**Response:** Similar to ICON

#### List WRF Variables
```
GET /wrf/variables
```

**Parameters:**
- `filepath` (str, optional): File to inspect

#### Run WRF Simulation
```
POST /wrf/simulate
```

**Body:**
```json
{
  "domain": 1,
  "dx": 10000,
  "dy": 10000,
  "timestep": 20,
  "runtime_mins": 120,
  "variables": ["T2", "PSFC", "U10", "V10", "RAINC"]
}
```

---

### 3. Radar Endpoints

#### Get Radar Data
```
GET /radar
```

---

### 4. Meta Endpoints

#### List Available Models
```
GET /models/available
```

**Response:**
```json
{
  "models": [
    {
      "name": "ICON",
      "endpoints": ["/icon/data", "/icon/variables", "/icon/simulate"],
      "description": "ICON global model"
    },
    {
      "name": "WRF",
      "endpoints": ["/wrf/data", "/wrf/variables", "/wrf/simulate"],
      "description": "WRF regional model"
    },
    {
      "name": "Radar",
      "endpoints": ["/radar"],
      "description": "Doppler radar data"
    }
  ]
}
```

#### Health Check
```
GET /health
```

---

## Data Format Support

### Input Formats
- **GRIB2** (`.grib`, `.grib2`, `.grb2`) - via `cfgrib`
- **NetCDF** (`.nc`, `.ncdf`) - via `netCDF4` + `xarray`

### Output Format
- **JSON** with gridded data as 2D arrays
- Statistics included: min, max, mean, std, valid_points

---

## Variable Mappings

### ICON Variables

| Frontend Name | Display Name | Unit | Aliases |
|---|---|---|---|
| `T_2M` | 2m Temperature | °C | 2t, t2m, temperature_2m |
| `PMSL` | Sea Level Pressure | hPa | prmsl, sp, surface_pressure |
| `TOT_PREC` | Total Precipitation | mm | tp, tp_6h, precipitation |
| `U_10M` | U Wind 10m | m/s | 10u, u10m, wind_u |
| `V_10M` | V Wind 10m | m/s | 10v, v10m, wind_v |
| `CAPE_ML` | CAPE (Mixed Layer) | J/kg | cape, CAPE |

### WRF Variables

| Frontend Name | Display Name | Unit |
|---|---|---|
| `T2` | Temperature 2m | °C |
| `PSFC` | Surface Pressure | hPa |
| `U10` | U Wind 10m | m/s |
| `V10` | V Wind 10m | m/s |
| `RAINC` | Convective Precipitation | mm |
| `RAINNC` | Non-convex Precipitation | mm |
| `SWDOWN` | Solar Radiation | W/m² |
| `GLW` | Longwave Radiation | W/m² |

---

## Usage Examples

### Python Client
```python
import requests

BASE_URL = "http://localhost:8000"

# Get ICON temperature data
response = requests.get(f"{BASE_URL}/icon/data", params={
    "variable": "T_2M",
    "lat_min": 10,
    "lat_max": 30,
    "lon_min": 65,
    "lon_max": 95
})
data = response.json()
print(f"Temperature range: {data['stats']['min']} to {data['stats']['max']} °C")

# Get WRF pressure data
response = requests.get(f"{BASE_URL}/wrf/data", params={"variable": "PSFC"})
print(response.json()['stats'])

# List available models
models = requests.get(f"{BASE_URL}/models/available").json()
print(models)
```

### JavaScript/Frontend
```javascript
async function getIconData(variable = 'T_2M') {
  const response = await fetch(`http://localhost:8000/icon/data?variable=${variable}`);
  const data = await response.json();
  console.log(data);
  return data;
}

async function listModels() {
  const response = await fetch('http://localhost:8000/models/available');
  return await response.json();
}
```

### cURL
```bash
# Get ICON temperature
curl "http://localhost:8000/icon/data?variable=T_2M" | jq

# Get WRF wind
curl "http://localhost:8000/wrf/data?variable=U10&lat_min=15&lat_max=25" | jq

# List models
curl "http://localhost:8000/models/available" | jq
```

---

## Configuration

Edit `app/config.py` to customize:
- Data directories
- Default regions (lat/lon bounds)
- Variable mappings
- Colormaps for visualization

---

## File Structure

```
backend/
├── app/
│   ├── __init__.py
│   ├── main.py                 # FastAPI app
│   ├── config.py              # Configuration
│   ├── routes/
│   │   └── weather.py         # API endpoints
│   ├── services/
│   │   ├── icon_service.py    # ICON data handler
│   │   ├── wrf_service.py     # WRF data handler
│   │   └── radar_service.py   # Radar data handler
│   └── utils/
│       └── data_readers.py    # GRIB/NetCDF readers
└── main.py
```

---

## Troubleshooting

### "No files found" error
- Check data directory paths in `/app/config.py`
- Ensure ICON/WRF output files exist in specified directories
- Verify file permissions

### cfgrib ImportError
```bash
pip install cfgrib
# Or with system GRIB library:
conda install -c conda-forge cfgrib
```

### Variable not found
- Use `/icon/variables` or `/wrf/variables` to list available variables
- Check variable naming conventions in your model output
- May need aliases configured in `config.py`

---

## Integration with Frontend

The frontend at `../frontend/icon_weather_map.html` connects to this backend:
- Current endpoint: `/icon` → now use `/icon/data`
- Supports all new WRF endpoints via `/wrf/data`
- Returns data in format compatible with visualization

To connect frontend to new endpoints, update `icon_weather_map.html`:
```javascript
const API = 'http://127.0.0.1:8000';
// Use new endpoints:
const res = await fetch(`${API}/icon/data?variable=${currentVar}`);
// or
const res = await fetch(`${API}/wrf/data?variable=${currentVar}`);
```

---

## Future Enhancements

- [ ] Actual ICON/WRF simulation runners
- [ ] Model parameter upload/validation
- [ ] Real-time data ingestion
- [ ] Multi-model ensemble support
- [ ] Data caching layer
- [ ] Async job queuing for long simulations
- [ ] WebSocket for live updates

