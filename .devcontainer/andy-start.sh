#!/usr/bin/env bash
set -u
cd /workspaces/IA-ANDY || exit 1

LOG=/tmp/andy-start.log
API_LOG=/tmp/andy-uvicorn.log
TUNNEL_LOG=/tmp/andy-tunnel.log
KEY=/home/codespace/.ssh/andy_reverse_tunnel
HEALTH=http://127.0.0.1:8000/health

if [[ "${1:-}" != "--worker" ]]; then
  nohup bash "$0" --worker >>"$LOG" 2>&1 </dev/null &
  echo "Inicializador do Andy iniciado."
  exit 0
fi

exec 9>/tmp/andy-start.lock
flock -n 9 || exit 0

echo "$(date -Is) Inicializador do Andy ativo." >>"$LOG"

while true; do
  # Inicia a API somente se ela não estiver saudável e não houver Uvicorn ativo.
  if ! curl -fsS --max-time 3 "$HEALTH" >/dev/null 2>&1; then
    if ! pgrep -f '[u]vicorn app.main:app' >/dev/null 2>&1; then
      echo "$(date -Is) API indisponível; iniciando Uvicorn." >>"$LOG"
      nohup .venv/bin/python -m uvicorn app.main:app \
        --host 127.0.0.1 --port 8000 \
        >>"$API_LOG" 2>&1 </dev/null &
    fi

    # Não abre o túnel enquanto a API não responder.
    until curl -fsS --max-time 3 "$HEALTH" >/dev/null 2>&1; do
      echo "$(date -Is) Aguardando API em 127.0.0.1:8000." >>"$LOG"
      sleep 5
      if ! pgrep -f '[u]vicorn app.main:app' >/dev/null 2>&1; then
        echo "$(date -Is) Uvicorn encerrou; tentando iniciar novamente." >>"$LOG"
        nohup .venv/bin/python -m uvicorn app.main:app \
          --host 127.0.0.1 --port 8000 \
          >>"$API_LOG" 2>&1 </dev/null &
      fi
    done
  fi

  if [[ ! -r "$KEY" ]]; then
    echo "$(date -Is) ERRO: chave SSH ausente: $KEY" >>"$LOG"
    sleep 15
    continue
  fi

  echo "$(date -Is) API saudável; conectando túnel reverso." >>"$LOG"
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

  echo "$(date -Is) Túnel encerrado; nova tentativa em 5 segundos." >>"$LOG"
  sleep 5
done
