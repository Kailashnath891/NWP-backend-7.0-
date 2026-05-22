# ──────────────────────────────────────────────────────────────────
# ISTRAC NWP Dashboard — Backend Dockerfile
# FastAPI + Uvicorn running on Python 3.11
# ──────────────────────────────────────────────────────────────────

# Use official slim Python image
FROM python:3.11-slim

# Install system-level libraries needed by scientific packages
# (NetCDF4, GRIB, Cartopy, eccodes, PROJ, GDAL deps)
RUN apt-get update && apt-get install -y --no-install-recommends \
    libeccodes-dev \
    libproj-dev \
    proj-bin \
    libgeos-dev \
    libhdf5-dev \
    libnetcdf-dev \
    libopenblas-dev \
    gcc \
    g++ \
    gfortran \
    git \
    curl \
    && apt-get clean && rm -rf /var/lib/apt/lists/*

# Set working directory inside the container
WORKDIR /app

# Copy requirements first (for layer caching)
COPY requirements.txt .

# Install Python dependencies
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

# Copy the backend application code
COPY backend/ ./backend/

# Copy radar/verification/increment data (lightweight NetCDF obs files)
COPY data/ ./data/

# Copy assimilation run directories (wrfvar_output, ob.radar, etc.)
# NOTE: simulation_engine/ is NOT copied here — it is 100s of GB of WRF outputs.
# It is mounted at runtime via docker-compose volume mount instead.

# Expose the FastAPI port
EXPOSE 8000

# Start the FastAPI server
CMD ["python", "-m", "uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2"]
