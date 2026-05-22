#!/bin/bash
fuser -k 8000/tcp
sleep 2
cd "/home/janani/janani/projects/icon-model/backend(7.0)/backend"
source /home/janani/janani/projects/icon-model/system/.venvICON/bin/activate
uvicorn main:app --host 0.0.0.0 --port 8000 --limit-concurrency 5 &
