#!/bin/bash
# ICON Automated Run Script
# Runs ICON forecast and logs performance to PostgreSQL

ICON_DIR=/home/janani/janani/projects/icon-model
BACKEND_URL="http://localhost:8000"
LOG_FILE=/home/janani/janani/projects/icon-model/system/logs/icon_runs.log
VENV=/home/janani/janani/projects/icon-model/system/.venvICON

export PATH=/home/janani/janani/projects/WRF_INSTALLATION_LATEST/Build_WRF/LIBRARIES/mpich/bin:$PATH

mkdir -p /home/janani/janani/projects/icon-model/system/logs

# get current UTC hour
UTC_HOUR=$(date -u +%H)
RUN_TIME=$(date -u +%Y%m%d_%H%M%S)

echo "[$RUN_TIME] Starting ICON run for UTC hour: $UTC_HOUR" >> $LOG_FILE

# determine forecast length based on run time (spec: 180h for 0,12 UTC; 120h for 6,18 UTC)
if [ "$UTC_HOUR" = "00" ] || [ "$UTC_HOUR" = "12" ]; then
    FORECAST_HOURS=180
elif [ "$UTC_HOUR" = "06" ] || [ "$UTC_HOUR" = "18" ]; then
    FORECAST_HOURS=120
else
    FORECAST_HOURS=48
fi

echo "[$RUN_TIME] Forecast length: ${FORECAST_HOURS}h" >> $LOG_FILE

# log run start to DB
RUN_ID=$(curl -s -X POST $BACKEND_URL/log/run \
    -H "Content-Type: application/json" \
    -d "{\"model\":\"ICON\",\"run_type\":\"forecast_${FORECAST_HOURS}h\",\"notes\":\"UTC ${UTC_HOUR} automated run\"}" \
    | python3 -c "import sys,json; print(json.load(sys.stdin)['run_id'])" 2>/dev/null)

echo "[$RUN_TIME] DB run_id: $RUN_ID" >> $LOG_FILE

# log setup time
START_SETUP=$(date +%s)

# activate venv and download latest GFS data
source $VENV/bin/activate
cd $ICON_DIR

# download latest GFS boundary conditions
python3 -c "
import subprocess, time
start = time.time()
# download latest GFS data for boundary conditions
result = subprocess.run(['python3', 'scripts/download_gfs.py'], 
                      capture_output=True, text=True, timeout=1800)
duration = time.time() - start
print(f'GFS download: {duration:.1f}s')
" >> $LOG_FILE 2>&1

END_SETUP=$(date +%s)
SETUP_DURATION=$((END_SETUP - START_SETUP))

# log setup performance
curl -s -X POST $BACKEND_URL/log/performance \
    -H "Content-Type: application/json" \
    -d "{\"model\":\"ICON\",\"component\":\"setup\",\"duration_s\":$SETUP_DURATION,\"run_id\":$RUN_ID}" > /dev/null

echo "[$RUN_TIME] Setup completed in ${SETUP_DURATION}s" >> $LOG_FILE

# run ICON model
START_MODEL=$(date +%s)
cd $ICON_DIR/run

# update ICON namelist for forecast length
# dynamically set ICON forecast dates
START_DATE=$(date -u +%Y-%m-%dT%H:00:00Z)

if [ "$UTC_HOUR" = "00" ] || [ "$UTC_HOUR" = "12" ]; then
    STOP_DATE=$(date -u -d "+180 hours" +%Y-%m-%dT%H:00:00Z)
elif [ "$UTC_HOUR" = "06" ] || [ "$UTC_HOUR" = "18" ]; then
    STOP_DATE=$(date -u -d "+120 hours" +%Y-%m-%dT%H:00:00Z)
else
    STOP_DATE=$(date -u -d "+48 hours" +%Y-%m-%dT%H:00:00Z)
fi

NAMELIST=/home/janani/janani/projects/icon-model/system/experiments/nwp_india/icon_master.namelist
sed -i "s/experimentStartDate  = '.*'/experimentStartDate  = '$START_DATE'/" $NAMELIST
sed -i "s/experimentStopDate   = '.*'/experimentStopDate   = '$STOP_DATE'/" $NAMELIST

echo "[$RUN_TIME] Forecast: $START_DATE to $STOP_DATE (${FORECAST_HOURS}h)" >> $LOG_FILE

# execute ICON
mpirun -np 4 $ICON_DIR/bin/icon icon.run >> $LOG_FILE 2>&1
ICON_EXIT=$?

END_MODEL=$(date +%s)
MODEL_DURATION=$((END_MODEL - START_MODEL))

# log model performance
curl -s -X POST $BACKEND_URL/log/performance \
    -H "Content-Type: application/json" \
    -d "{\"model\":\"ICON\",\"component\":\"dynamics\",\"duration_s\":$MODEL_DURATION,\"run_id\":$RUN_ID}" > /dev/null

if [ $ICON_EXIT -eq 0 ]; then
    STATUS="completed"
    echo "[$RUN_TIME] ICON run completed in ${MODEL_DURATION}s" >> $LOG_FILE
else
    STATUS="failed"
    echo "[$RUN_TIME] ICON run FAILED with exit code $ICON_EXIT" >> $LOG_FILE
fi

# finish run in DB
curl -s -X PUT $BACKEND_URL/log/run/$RUN_ID/finish \
    -H "Content-Type: application/json" \
    -d "{\"status\":\"$STATUS\",\"notes\":\"forecast_hours=$FORECAST_HOURS\"}" > /dev/null

echo "[$RUN_TIME] Run finished. Status: $STATUS" >> $LOG_FILE
echo "----------------------------------------" >> $LOG_FILE