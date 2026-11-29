import sqlite3
import shutil
import os
from pathlib import Path
from datetime import datetime, timedelta
from contextlib import closing

os.umask(0o077)

BASE = Path(__file__).resolve().parent
BACKUPS = BASE / "backups" / "automaticos"

BACKUPS.mkdir(parents=True, exist_ok=True)

agora = datetime.now()
destino = BACKUPS / agora.strftime("%Y-%m-%d_%H-%M-%S")
temporario = BACKUPS / (".tmp-" + destino.name)

temporario.mkdir()

try:
    arquivos = [
        "automacao.py",
        "avp.py",
        "grupos.py",
        "manual.py",
        "painel.py",
        "controle_envios.py",
        "integracao_waha.py",
        "preparacao_links.py",
        "backup.py",
        "config/grupos.json",
        "config/autorizados.json"
    ]

    for nome in arquivos:
        origem = BASE / nome
        copia = temporario / nome

        copia.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(origem, copia)

    with closing(sqlite3.connect(
        BASE / "data/noticias.db", timeout=30
    )) as origem:

        with closing(sqlite3.connect(
            temporario / "noticias.db"
        )) as copia:

            origem.backup(copia)

            resultado = copia.execute(
                "PRAGMA integrity_check"
            ).fetchone()[0]

            if resultado != "ok":
                raise RuntimeError(
                    "Falha na integridade do backup."
                )

    temporario.rename(destino)

    print("Backup criado:", destino)

except Exception:
    shutil.rmtree(temporario, ignore_errors=True)
    raise

limite = agora - timedelta(days=7)

for pasta in BACKUPS.iterdir():

    if not pasta.is_dir() or pasta.is_symlink():
        continue

    try:
        data = datetime.strptime(
            pasta.name, "%Y-%m-%d_%H-%M-%S"
        )
    except ValueError:
        continue

    if data < limite:
        shutil.rmtree(pasta)
        print("Backup antigo removido:", pasta.name)

print("Backup concluído com sucesso.")
