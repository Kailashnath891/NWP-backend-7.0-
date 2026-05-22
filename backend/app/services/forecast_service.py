import json, os, glob
from pathlib import Path
from typing import Dict, List

PROCESSED_DIR = Path("/home/janani/janani/projects/icon-model/backend(7.0)/assimilation/processed_forecast")

def get_available_hours() -> List[str]:
    """Returns a list of all processed forecast hours."""
    files = sorted(glob.glob(str(PROCESSED_DIR / "*.json")))
    hours = []
    for f in files:
        # Extract timestamp from filename or JSON
        try:
            with open(f, 'r') as jf:
                data = json.load(jf)
                hours.append(data.get("timestamp", Path(f).stem))
        except:
            hours.append(Path(f).stem)
    return hours

def get_forecast_product(hour_idx: int, product_type: str) -> Dict:
    """
    Returns specific forecast data (reflectivity, hail, or vil).
    product_type: 'max_reflectivity', 'hail_max', 'vil', or 'temp_2m'
    """
    files = sorted(glob.glob(str(PROCESSED_DIR / "*.json")))
    if not (0 <= hour_idx < len(files)):
        return {"error": "Forecast hour not available", "available_count": len(files)}
    
    fpath = files[hour_idx]
    try:
        with open(fpath, 'r') as f:
            data = json.load(f)
            
        if product_type not in data:
            return {"error": f"Product {product_type} not found in forecast data"}
            
        return {
            "timestamp": data["timestamp"],
            "product": product_type,
            "unit": "dBZ" if product_type == "max_reflectivity" else "kg/m²" if product_type == "vil" else "mm" if product_type == "hail_max" else "°C",
            "grid_dims": data["grid_dims"],
            "lat": data.get("lat"),
            "lon": data.get("lon"),
            "data": data[product_type]
        }
    except Exception as e:
        return {"error": str(e)}

def get_full_forecast_step(hour_idx: int) -> Dict:
    """Returns all parameters for a specific forecast hour."""
    files = sorted(glob.glob(str(PROCESSED_DIR / "*.json")))
    if not (0 <= hour_idx < len(files)):
        return {"error": "Forecast hour not available"}
    
    with open(files[hour_idx], 'r') as f:
        return json.load(f)
