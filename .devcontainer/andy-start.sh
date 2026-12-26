#!/usr/bin/env bash
set -u
cd /workspaces/IA-ANDY || exit 1

LOG=/tmp/andy-start.log
API_LOG=/tmp/andy-uvicorn.log
TUNNEL_LOG=/tmp/andy-tunnel.log
KEY=/home/codespace/.ssh/andy_reverse_tunnel
HEALTH=http://127.0.0.1:8000/health
API_PATTERN='[u]vicorn app.main:app'

if [[ "${1:-}" != "--worker" ]]; then
  nohup bash "$0" --worker >>"$LOG" 2>&1 </dev/null &
  echo "Inicializador do Andy iniciado."
  exit 0
fi

exec 9>/tmp/andy-start.lock
flock -n 9 || exit 0

log() {
  echo "$(date -Is) $*" >>"$LOG"
}

api_running() {
  pgrep -f "$API_PATTERN" >/dev/null 2>&1
}

api_healthy() {
  curl -fsS --max-time 25 "$HEALTH" >/dev/null 2>&1
}

start_api() {
  if ! api_running; then
    log "Iniciando Uvicorn."
    nohup .venv/bin/python -m uvicorn app.main:app \
      --host 127.0.0.1 --port 8000 \
      >>"$API_LOG" 2>&1 </dev/null &
  fi
}

restart_api() {
  log "API sem resposta após tentativas; reiniciando Uvicorn."
  pkill -f "$API_PATTERN" >/dev/null 2>&1 || true
  sleep 2
  start_api
}

log "Watchdog do Andy ativo."

while true; do
  if ! api_healthy; then
    start_api
    healthy=false

    # A rota /health pode levar até 15 segundos para iniciar/verificar o Ollama.
    for attempt in 1 2 3; do
      if api_healthy; then
        healthy=true
        break
      fi
      log "Health check falhou (tentativa $attempt/3)."
      sleep 3
    done

    if [[ "$healthy" != true ]]; then
      restart_api
      sleep 5
      continue
    fi
  fi

  if [[ ! -r "$KEY" ]]; then
    log "ERRO: chave SSH ausente: $KEY"
    sleep 15
    continue
  fi

  log "API saudável; conectando túnel reverso."
  ssh -NT -i "$KEY" \
    -o IdentitiesOnly=yes \
    -o BatchMode=yes \
    -o StrictHostKeyChecking=yes \
    -o ConnectTimeout=10 \
    -o ServerAliveInterval=20 \
    -o ServerAliveCountMax=3 \
    -o ExitOnForwardFailure=yes \
    -R 127.0.0.1:3352:127.0.0.1:8000 \
    ubuntu@163.176.245.107 >>"$TUNNEL_LOG" 2>&1

  log "Túnel encerrado; nova tentativa em 5 segundos."
  sleep 5
done
