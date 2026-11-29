#!/usr/bin/env bash

set -euo pipefail
umask 077

cd "$(dirname "$0")"

echo "WhatsApp Group Link Distributor"
echo "Preparando ambiente..."

mkdir -p config data logs backups waha/sessions-gows

for arquivo in config/grupos.json config/autorizados.json; do
    if [ ! -f "$arquivo" ]; then
        printf '[]\n' > "$arquivo"
    fi
done

if [ ! -f waha/.env ]; then
    cp .env.example waha/.env
    chmod 600 waha/.env
fi

python3 - <<'PY'
import sqlite3
from pathlib import Path

with sqlite3.connect("data/noticias.db") as db:
    db.executescript(
        Path("schema.sql").read_text()
    )

print("Banco de dados preparado.")
PY

if [ ! -d .venv ]; then
    python3 -m venv .venv
fi

.venv/bin/python -m pip install -r requirements.txt

echo
echo "Ambiente preparado."
echo "Configure as credenciais em waha/.env."
echo "Configure o portal de origem."
echo "Autorize somente grupos que consentiram com os envios."
echo "Nenhum serviço foi iniciado automaticamente."
