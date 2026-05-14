#!/bin/bash
cd /home/fab/Documents/W/V1

# Kill any existing instance on port 7860
OLD=$(lsof -ti tcp:7860 2>/dev/null)
if [ -n "$OLD" ]; then
    echo "Killing old instance (PID $OLD)…"
    kill "$OLD"
    sleep 2
fi

exec .venv/bin/python ui_app.py
