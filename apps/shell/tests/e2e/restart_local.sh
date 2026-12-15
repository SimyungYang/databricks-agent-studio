#!/bin/zsh
# Restart the track L local shell (picks up modules other tracks added since the last start). Log: /tmp/t190l/local_server.log
cd "$(dirname "$0")/../../../.."
# Only track L's own ports (other tracks run local_server.py on their own ports — never kill those).
for P in 8710 5710; do lsof -tiTCP:$P -sTCP:LISTEN 2>/dev/null | xargs kill 2>/dev/null; done
pkill -f "local_server.py$" 2>/dev/null   # a default-port server (no --port) is track L's
sleep 2
mkdir -p /tmp/t190l
nohup .venv311/bin/python apps/shell/tests/e2e/local_server.py "$@" > /tmp/t190l/local_server.log 2>&1 &
for i in {1..60}; do
  curl -s -m 5 -o /dev/null http://127.0.0.1:8710/api/core/health && { echo "up after ${i}x2s"; exit 0; }
  sleep 2
done
echo "not up — see /tmp/t190l/local_server.log"; tail -20 /tmp/t190l/local_server.log; exit 1
