#!/usr/bin/env bash
set -u
cd /workspaces/IA-ANDY

LOG=/tmp/andy-start.log
KEY=/home/codespace/.ssh/andy_reverse_tunnel

if [[ "${1:-}" != "--worker" ]]; then
  nohup bash "$0" --worker >>"$LOG" 2>&1 </dev/null &
  echo "Inicializador do Andy iniciado."
  exit 0
fi

exec 9>/tmp/andy-start.lock
flock -n 9 || exit 0

while true; do
  if ! curl -fsS --max-time 3 http://127.0.0.1:8000/health >/dev/null; then
    nohup .venv/bin/python -m uvicorn app.main:app \
      --host 127.0.0.1 --port 8000 \
      >>/tmp/andy-uvicorn.log 2>&1 </dev/null &
    for i in $(seq 1 30); do
      curl -fsS --max-time 2 http://127.0.0.1:8000/health >/dev/null && break
      sleep 2
    done
  fi

  if [[ ! -r "$KEY" ]]; then
    echo "ERRO: chave SSH ausente: $KEY"
    sleep 15
    continue
  fi

  ssh -NT -i "$KEY" \
    -o IdentitiesOnly=yes \
    -o BatchMode=yes \
    -o StrictHostKeyChecking=yes \
    -o ServerAliveInterval=20 \
    -o ServerAliveCountMax=3 \
    -o ExitOnForwardFailure=yes \
    -R 127.0.0.1:3352:127.0.0.1:8000 \
    ubuntu@163.176.245.107

  echo "$(date -Is) Túnel caiu; reconectando em 5 segundos."
  sleep 5
done
