#!/bin/bash
# Arranca el bot en background y redirige stdout+stderr al log
cd "$(dirname "$0")"

if [ -f bot.pid ] && kill -0 "$(cat bot.pid)" 2>/dev/null; then
    echo "El bot ya está corriendo (PID $(cat bot.pid))"
    exit 1
fi

if [ -f .env ]; then set -a; source .env; set +a; fi

nohup python3 bot.py >> bot.log 2>&1 &
echo $! > bot.pid
echo "Bot arrancado con PID $!"
echo "Logs: tail -f $(pwd)/bot.log"
