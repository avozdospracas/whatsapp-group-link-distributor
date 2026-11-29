from integracao_waha import listar_grupos
import json
import sqlite3
import subprocess
import sys
from pathlib import Path
from urllib.request import Request, urlopen

BASE = Path(__file__).resolve().parent

config = dict(
    linha.strip().split("=", 1)
    for linha in (BASE / "waha/.env").read_text().splitlines()
    if "=" in linha and not linha.strip().startswith("#")
)

CHAVE = config["WAHA_API_KEY"].strip("'\"")

def processos():
    r = subprocess.run(
        ["systemctl", "is-active", "avp.service"],
        capture_output=True, text=True
    )
    return r.stdout.strip() == "active"


def api(caminho, metodo="GET"):
    req = Request(
        "http://localhost:3001" + caminho,
        headers={"X-Api-Key": CHAVE},
        method=metodo
    )
    with urlopen(req, timeout=30) as r:
        return json.load(r)

def status():
    try:
        print("WhatsApp:", api(
            "/api/sessions/default"
        )["status"])
    except Exception as e:
        print("WAHA indisponível:", e)

    print("Automação:",
          "ATIVA" if processos() else "INATIVA")

    grupos = json.loads(
        (BASE / "config/autorizados.json").read_text()
    )

    print("Grupos autorizados:", len(grupos))
    print("Modo de envio: GRUPOS AUTORIZADOS")

def iniciar():
    subprocess.run(
        ["sudo", "systemctl", "start", "avp.service"],
        check=True
    )
    print("Automação iniciada.")


def parar():
    subprocess.run(
        ["sudo", "systemctl", "stop", "avp.service"],
        check=True
    )
    print("Automação encerrada.")


def historico():
    with sqlite3.connect(BASE / "data/noticias.db") as db:
        print("Matérias cadastradas:", db.execute(
            "SELECT COUNT(*) FROM noticias"
        ).fetchone()[0])

        for estado, total in db.execute(
            "SELECT status, COUNT(*) FROM envios GROUP BY status"
        ):
            print(f"{estado}: {total}")

def atualizar():
    lista = listar_grupos()

    if not lista:
        raise RuntimeError("Nenhum grupo identificado.")

    autorizados = json.loads(
        (BASE / "config/autorizados.json").read_text()
    )

    registros = {g["id"]: g for g in lista}

    for g in autorizados:
        registros.setdefault(g["id"], g)

    arquivo = BASE / "config/grupos.json"

    arquivo.write_text(
        json.dumps(
            list(registros.values()),
            ensure_ascii=False,
            indent=2
        )
    )

    arquivo.chmod(0o600)

    print(len(lista), "grupos disponiveis.")


while True:
    print("""
========================================
         A VOZ DOS PRAÇAS
       CENTRAL DE AUTOMAÇÃO 1.0
========================================
1 - Status do sistema
2 - Iniciar automação
3 - Parar automação
4 - Gerenciar grupos autorizados
5 - Atualizar lista de grupos
6 - Acessar painel de distribuição manual
7 - Histórico de envios
8 - Visualizar registros
9 - Reiniciar sessão do WhatsApp
0 - Sair
========================================
""")

    opcao = input("Escolha: ").strip()

    try:
        if opcao == "1":
            status()
        elif opcao == "2":
            iniciar()
        elif opcao == "3":
            parar()
        elif opcao == "4":
            subprocess.run(
                [sys.executable, "grupos.py"], cwd=BASE
            )
        elif opcao == "5":
            atualizar()
        elif opcao == "6":
            print("Acesse http://localhost:8080/manual")
        elif opcao == "7":
            historico()
        elif opcao == "8":
            subprocess.run([
                "tail", "-n", "20",
                str(BASE / "logs/automacao.log")
            ])
        elif opcao == "9":
            if input("Reiniciar sessão? (s/n): ") == "s":
                print(api(
                    "/api/sessions/default/restart",
                    "POST"
                ).get("status"))
        elif opcao == "0":
            break
        else:
            print("Opção inválida.")

    except Exception as erro:
        print("Erro:", erro)

    input("\nPressione ENTER para continuar.")
