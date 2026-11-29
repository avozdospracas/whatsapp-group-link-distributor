from integracao_waha import autorizados_disponiveis, listar_grupos_publicaveis
from controle_envios import controle_envios
from preparacao_links import preparar_link, esperar, ESPERA_INICIAL, ESPERA_PRIMEIRO, ESPERA_DEMAIS
import json
import time
import sqlite3
import logging
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urlencode

BASE = Path(__file__).resolve().parent

API = "https://uwcla7p8.api.sanity.io/v2025-02-19/data/query/production"
SITE = "https://avozdospracas.com.br"
WAHA = "http://localhost:3001"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(message)s",
    handlers=[
        logging.FileHandler(BASE / "logs/automacao.log"),
        logging.StreamHandler()
    ]
)

config = dict(
    linha.strip().split("=", 1)
    for linha in (BASE / "waha/.env").read_text().splitlines()
    if "=" in linha and not linha.strip().startswith("#")
)

CHAVE = config["WAHA_API_KEY"].strip("'\"")

db = sqlite3.connect(BASE / "data/noticias.db")

db.execute("""
CREATE TABLE IF NOT EXISTS envios (
    noticia_id TEXT,
    grupo_id TEXT,
    status TEXT,
    data TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (noticia_id, grupo_id)
)
""")

db.commit()

def grupos():
    lista = json.loads(
        (BASE / "config/autorizados.json").read_text()
    )
    return lista

def buscar():
    query = '''
    *[_type == "post" && defined(publishedAt)
    && defined(slug.current)]
    | order(publishedAt asc){
        _id, title,
        "slug": slug.current,
        publishedAt
    }
    '''

    params = urlencode({
        "query": query,
        "perspective": "published"
    })

    with urlopen(API + "?" + params, timeout=30) as r:
        return json.load(r)["result"]

def conectado():
    req = Request(
        WAHA + "/api/sessions/default",
        headers={"X-Api-Key": CHAVE}
    )

    with urlopen(req, timeout=15) as r:
        return json.load(r)["status"] == "WORKING"


def registrar_entrega(resposta):
    dados = json.load(resposta)

    if not isinstance(dados, dict):
        return None, None, None

    mid = dados.get("id")

    if isinstance(mid, dict):
        mid = mid.get("_serialized")

    ack = dados.get("ack")

    estados = {
        -1: "FALHA",
         0: "PENDENTE",
         1: "ENVIADO",
         2: "ENTREGUE",
         3: "LIDO",
         4: "REPRODUZIDO"
    }

    return mid, ack, estados.get(ack, "NAO_CONFIRMADO")

def enviar(grupo_id, link):
    dados = {
        "session": "default",
        "chatId": grupo_id,
        "text": link,
        "linkPreview": True,
        "linkPreviewHighQuality": True
    }

    req = Request(
        WAHA + "/api/sendText",
        data=json.dumps(dados).encode(),
        headers={
            "X-Api-Key": CHAVE,
            "Content-Type": "application/json"
        },
        method="POST"
    )

    with urlopen(req, timeout=90) as r:
        if 200 <= r.status < 300:
            try:
                return registrar_entrega(r)
            except Exception:
                return None, None, "NAO_CONFIRMADO"
        raise RuntimeError("Resposta inesperada do WAHA")

def verificar():
    destinos = grupos()

    if not destinos:
        logging.warning("Grupo de teste não autorizado.")
        return

    noticias = buscar()
    novas = 0

    with db:
        for n in noticias:
            link = SITE + "/noticia/" + n["slug"]

            cursor = db.execute("""
                INSERT OR IGNORE INTO noticias
                VALUES (?, ?, ?, ?)
            """, (
                n["_id"], n["title"],
                link, n["publishedAt"]
            ))

            if cursor.rowcount:
                novas += 1
                logging.info("Nova matéria: %s", n["title"])

                for g in destinos:
                    db.execute("""
                        INSERT OR IGNORE INTO envios
                        (noticia_id, grupo_id, status)
                        VALUES (?, ?, 'PENDENTE')
                    """, (n["_id"], g["id"]))

    logging.info("Verificação: %s novas matérias.", novas)

    with controle_envios():
        distribuir()


def distribuicao_pausada():
    return (
        (BASE / "data/automacao.pausa").exists()
        or (BASE / "data/envios.suspensos").exists()
    )

def distribuir():
    if distribuicao_pausada():
        return
    destinos = autorizados_disponiveis()
    if not conectado():
        logging.warning("WhatsApp desconectado.")
        return

    pendentes = db.execute("""
        SELECT e.noticia_id, e.grupo_id, n.link
        FROM envios e
        JOIN noticias n ON n.id = e.noticia_id
        WHERE e.status = 'PENDENTE'
    """).fetchall()

    publicaveis = listar_grupos_publicaveis()
    autorizados = {g["id"] for g in destinos} & publicaveis
    preparados = set()
    tentativas = {}
    intervalo = 0

    for noticia_id, grupo_id, link in pendentes:
        if distribuicao_pausada():
            logging.info('Distribuição pausada.')
            break
        if grupo_id not in autorizados:
            continue

        if not esperar(intervalo, distribuicao_pausada):
            break

        if link not in preparados:
            logging.info("Preparando reportagem: %s", link)
            preparar_link(link)

            if not esperar(ESPERA_INICIAL, distribuicao_pausada):
                break

            preparados.add(link)

        if distribuicao_pausada():
            break

        tentativas[link] = tentativas.get(link, 0) + 1

        intervalo = (
            ESPERA_PRIMEIRO
            if tentativas[link] == 1
            else ESPERA_DEMAIS
        )

        with db:
            db.execute("""
                UPDATE envios SET status = 'PROCESSANDO'
                WHERE noticia_id = ? AND grupo_id = ?
            """, (noticia_id, grupo_id))

        try:
            mensagem_id, ack, entrega = enviar(grupo_id, link)
            if True:
                with db:
                    db.execute("""
                        UPDATE envios
                        SET status = 'ACEITO',
                            mensagem_id = ?,
                            ack = ?,
                            entrega = ?,
                            entrega_atualizada = CURRENT_TIMESTAMP,
                            data = CURRENT_TIMESTAMP
                        WHERE noticia_id = ? AND grupo_id = ?
                    """, (
                        mensagem_id, ack, entrega,
                        noticia_id, grupo_id
                    ))

                logging.info("Envio aceito: %s", link)

        except Exception as erro:
            with db:
                db.execute("""
                    UPDATE envios SET status = 'REVISAR'
                    WHERE noticia_id = ? AND grupo_id = ?
                """, (noticia_id, grupo_id))

            logging.error("Envio precisa de revisão: %s", erro)
            (BASE / "data/envios.suspensos").touch()
            logging.warning("Distribuição suspensa para revisão.")
            break

print("=" * 50)
print(" A VOZ DOS PRAÇAS - AUTOMAÇÃO")
print("=" * 50)
print("Modo: GRUPOS AUTORIZADOS")
print("Monitoramento: 600 segundos (10 minutos)")
print("CTRL+C para encerrar.")
print("=" * 50)

try:
    while True:
        try:
            verificar()
        except Exception as erro:
            logging.error("Falha: %s", erro)

        time.sleep(600)

except KeyboardInterrupt:
    print("\nAutomação encerrada.")

finally:
    db.close()
