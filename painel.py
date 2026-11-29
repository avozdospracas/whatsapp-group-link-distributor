import json
import sqlite3
import subprocess
from pathlib import Path
from urllib.request import Request, urlopen
from flask import jsonify, Flask, render_template_string, request, redirect, url_for, abort
import secrets
import hmac
import os
import tempfile
import shutil

BASE = Path(__file__).resolve().parent
app = Flask(__name__)
TOKEN = secrets.token_hex(32)

def ler_json(nome):
    arquivo = BASE / "config" / nome
    return json.loads(arquivo.read_text()) if arquivo.exists() else []

def whatsapp():
    try:
        config = dict(
            linha.strip().split("=", 1)
            for linha in (BASE / "waha/.env").read_text().splitlines()
            if "=" in linha and not linha.strip().startswith("#")
        )
        chave = config["WAHA_API_KEY"].strip("'\"")
        req = Request(
            "http://localhost:3000/api/sessions/default",
            headers={"X-Api-Key": chave}
        )
        with urlopen(req, timeout=5) as r:
            return json.load(r)["status"]
    except Exception:
        return "DESCONECTADO"


@app.route("/salvar-grupos", methods=["POST"])
def salvar_grupos():
    if not hmac.compare_digest(
        request.form.get("token", ""), TOKEN
    ):
        abort(403)

    grupos = ler_json("grupos.json")
    ids = set(request.form.getlist("grupos"))
    existentes = {g["id"] for g in grupos}

    if not ids.issubset(existentes):
        abort(400)

    selecionados = [
        g for g in grupos if g["id"] in ids
    ]

    destino = BASE / "config/autorizados.json"

    if destino.exists():
        shutil.copy2(
            destino,
            BASE / "config/autorizados_painel_backup.json"
        )

    with tempfile.NamedTemporaryFile(
        mode="w",
        dir=destino.parent,
        delete=False,
        encoding="utf-8"
    ) as temporario:
        json.dump(
            selecionados,
            temporario,
            ensure_ascii=False,
            indent=2
        )
        nome = temporario.name

    os.chmod(nome, 0o600)
    os.replace(nome, destino)

    return redirect(url_for("painel", salvo=1))



@app.get("/automatico/status")
def automatico_status():
    with sqlite3.connect(BASE / "data/noticias.db") as db:
        db.row_factory = sqlite3.Row

        estados = dict(db.execute(
            "SELECT status, COUNT(*) FROM envios GROUP BY status"
        ).fetchall())

        materias = db.execute("""
            SELECT n.id, n.titulo, n.link,
                   COUNT(*) AS total,
                   SUM(e.status = 'ACEITO') AS aceitos,
                   SUM(e.status = 'PENDENTE') AS pendentes,
                   SUM(e.status = 'PROCESSANDO') AS processando,
                   SUM(e.status = 'REVISAR') AS revisar
            FROM envios e
            JOIN noticias n ON n.id = e.noticia_id
            GROUP BY n.id
            ORDER BY processando DESC,
                     (pendentes > 0) DESC,
                     n.publicado DESC
            LIMIT 10
        """).fetchall()

        grupos = {
            g["id"]: g["nome"]
            for g in ler_json("grupos.json")
        }

        resultado = []

        for materia in materias:
            item = dict(materia)

            item["grupos"] = [
                {
                    "nome": grupos.get(g[0], g[0]),
                    "status": g[1]
                }
                for g in db.execute("""
                    SELECT grupo_id, status
                    FROM envios
                    WHERE noticia_id = ?
                    ORDER BY grupo_id
                """, (materia["id"],))
            ]

            resultado.append(item)

    return jsonify(
        estados=estados,
        materias=resultado
    )



@app.post("/automacao/controle")
def automacao_controle():
    if not hmac.compare_digest(
        request.form.get("token", ""), TOKEN
    ):
        abort(403)

    acao = request.form.get("acao")
    pausa = BASE / "data/automacao.pausa"

    if acao == "pausar":
        pausa.touch(exist_ok=True)
    elif acao == "retomar":
        pausa.unlink(missing_ok=True)
    else:
        abort(400)

    return redirect(url_for("painel"))




def verificar_participacao(gid, chave, meus_ids):
    def normalizar(valor):
        if isinstance(valor, dict):
            valor = valor.get("_serialized")
        if isinstance(valor, str):
            return valor.replace("@s.whatsapp.net", "@c.us")
        return None

    req = Request(
        f"http://localhost:3000/api/default/groups/{gid}/participants/v2",
        headers={"X-Api-Key": chave}
    )

    with urlopen(req, timeout=30) as r:
        participantes = json.load(r)

    if not isinstance(participantes, list) or not participantes:
        return None

    if any(not isinstance(p, dict) for p in participantes):
        return None

    ids_encontrados = set()

    for p in participantes:
        ids = {
            normalizar(p.get("id")),
            normalizar(p.get("pn"))
        } - {None}

        ids_encontrados.update(ids)

        if ids & meus_ids:
            return p.get("role") != "left"

    formatos = {i.split("@")[-1] for i in meus_ids}
    formatos_encontrados = {
        i.split("@")[-1] for i in ids_encontrados
    }

    if not formatos.intersection(formatos_encontrados):
        return None

    return False

@app.post("/atualizar-grupos")
def atualizar_grupos():
    if not hmac.compare_digest(
        request.form.get("token", ""), TOKEN
    ):
        abort(403)

    try:
        config = dict(
            linha.strip().split("=", 1)
            for linha in
            (BASE / "waha/.env").read_text().splitlines()
            if "=" in linha
            and not linha.strip().startswith("#")
        )

        chave = config["WAHA_API_KEY"].strip(
            chr(34) + chr(39)
        )

        req = Request(
            "http://localhost:3000/api/default/groups"
            "?exclude=participants",
            headers={"X-Api-Key": chave}
        )

        with urlopen(req, timeout=60) as resposta:
            dados = json.load(resposta)

        if not isinstance(dados, list) or not dados:
            raise ValueError("Lista de grupos inválida.")

        encontrados = {}

        for g in dados:
            gid = g.get("id")

            if isinstance(gid, dict):
                gid = gid.get("_serialized")

            nome = g.get("subject") or g.get("name")

            if isinstance(gid, str) and nome:
                encontrados[gid] = {
                    "id": gid,
                    "nome": nome
                }

        if not encontrados:
            raise ValueError("Nenhum grupo identificado.")

        req_me = Request(
            "http://localhost:3000/api/sessions/default/me",
            headers={"X-Api-Key": chave}
        )

        with urlopen(req_me, timeout=30) as resposta:
            conta = json.load(resposta)

        meus_ids = {
            valor.replace("@s.whatsapp.net", "@c.us")
            for valor in (conta.get("id"), conta.get("lid"))
            if isinstance(valor, str) and "@" in valor
        }

        if not meus_ids:
            raise ValueError("Conta não identificada.")

        antigos = ler_json("grupos.json")
        autorizados = ler_json("autorizados.json")
        antigos_ids = {g["id"] for g in antigos}

        # Validação com um grupo autorizado conhecido.
        controle = autorizados[0]["id"] if autorizados else None

        if not controle or verificar_participacao(
            controle, chave, meus_ids
        ) is not True:
            raise ValueError("Não foi possível validar a participação.")

        removidos = set()
        incertos = set()

        for gid in list(encontrados):
            try:
                membro = verificar_participacao(
                    gid, chave, meus_ids
                )
            except Exception:
                membro = None

            if membro is False:
                removidos.add(gid)
                encontrados.pop(gid)

            elif membro is None:
                incertos.add(gid)

                if gid not in antigos_ids:
                    encontrados.pop(gid)

        # Preserva registros antigos não confirmados.
        for g in antigos:
            if g["id"] not in removidos:
                encontrados.setdefault(g["id"], g)

        if not encontrados:
            raise ValueError("Nenhum grupo confirmado.")

        restantes = [
            g for g in autorizados
            if g["id"] not in removidos
        ]

        with tempfile.NamedTemporaryFile(
            mode="w",
            dir=BASE / "config",
            delete=False,
            encoding="utf-8"
        ) as temp:
            json.dump(
                restantes, temp,
                ensure_ascii=False, indent=2
            )
            caminho = temp.name

        os.chmod(caminho, 0o600)
        os.replace(
            caminho,
            BASE / "config/autorizados.json"
        )

        antigos_ids = {g["id"] for g in antigos}

        novos = len(set(encontrados) - antigos_ids)

        lista = sorted(
            encontrados.values(),
            key=lambda g: g["nome"].casefold()
        )

        destino = BASE / "config/grupos.json"

        with tempfile.NamedTemporaryFile(
            mode="w",
            dir=destino.parent,
            delete=False,
            encoding="utf-8"
        ) as temporario:
            json.dump(
                lista,
                temporario,
                ensure_ascii=False,
                indent=2
            )
            nome = temporario.name

        os.chmod(nome, 0o600)
        os.replace(nome, destino)

        mensagem = (
            f"{len(lista)} grupos encontrados. "
            f"{novos} novos grupos identificados. "
            f"{len(removidos)} grupos removidos. "
            f"{len(incertos)} consultas inconclusivas."
        )

    except Exception:
        app.logger.exception("Falha ao atualizar grupos")
        mensagem = (
            "Não foi possível atualizar os grupos. "
            "A lista anterior foi preservada."
        )

    return redirect(
        url_for("painel", grupos_msg=mensagem)
    )



@app.get("/whatsapp/status")
def whatsapp_status():
    return jsonify(status=whatsapp())


@app.post("/whatsapp/reiniciar")
def whatsapp_reiniciar():
    import fcntl

    if not hmac.compare_digest(
        request.form.get("token", ""), TOKEN
    ):
        abort(403)

    with (BASE / "data/envios.lock").open("a") as lock:
        try:
            fcntl.flock(
                lock,
                fcntl.LOCK_EX | fcntl.LOCK_NB
            )
        except BlockingIOError:
            return redirect(url_for(
                "painel",
                wa_msg="Distribuição em andamento. Reinício bloqueado."
            ))

        try:
            config = dict(
                l.strip().split("=", 1)
                for l in
                (BASE / "waha/.env").read_text().splitlines()
                if "=" in l and not l.strip().startswith("#")
            )

            chave = config["WAHA_API_KEY"].strip(
                chr(34) + chr(39)
            )

            req = Request(
                "http://localhost:3000/api/sessions/default/restart",
                headers={"X-Api-Key": chave},
                method="POST"
            )

            with urlopen(req, timeout=60):
                mensagem = "Reinicialização solicitada."

        except Exception:
            app.logger.exception("Falha ao reiniciar WhatsApp")
            mensagem = "Não foi possível reiniciar a sessão."

        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)

    return redirect(url_for("painel", wa_msg=mensagem))


@app.get("/whatsapp/qr")
def whatsapp_qr():
    from flask import Response

    if whatsapp() != "SCAN_QR_CODE":
        abort(409)

    config = dict(
        l.strip().split("=", 1)
        for l in
        (BASE / "waha/.env").read_text().splitlines()
        if "=" in l and not l.strip().startswith("#")
    )

    chave = config["WAHA_API_KEY"].strip(
        chr(34) + chr(39)
    )

    req = Request(
        "http://localhost:3000/api/default/auth/qr",
        headers={
            "X-Api-Key": chave,
            "Accept": "image/png"
        }
    )

    try:
        with urlopen(req, timeout=15) as r:
            imagem = r.read()

        return Response(
            imagem,
            mimetype="image/png",
            headers={"Cache-Control": "no-store"}
        )

    except Exception:
        abort(503)



@app.get("/historico/status")
def historico_distribuicoes():
    from contextlib import closing

    busca = request.args.get("busca", "").strip().casefold()
    modalidade = request.args.get("modalidade", "TODOS")
    situacao = request.args.get("situacao", "TODOS")

    grupos = {
        g["id"]: g["nome"]
        for g in ler_json("grupos.json")
    }

    resultado = []

    with closing(sqlite3.connect(BASE / "data/noticias.db")) as db:

        if modalidade in ("TODOS", "AUTOMATICO"):

            registros = db.execute("""
                SELECT n.titulo, n.link, e.grupo_id,
                       e.status, datetime(e.data, 'localtime'),
                       e.entrega
                FROM envios e
                JOIN noticias n ON n.id = e.noticia_id
                ORDER BY e.data DESC
            """).fetchall()

            for titulo, link, gid, status, data, entrega in registros:

                if busca and busca not in (
                    titulo + " " + link
                ).casefold():
                    continue

                if situacao != "TODOS" and situacao != status:
                    continue

                resultado.append({
                    "titulo": titulo,
                    "link": link,
                    "grupo": grupos.get(gid, gid),
                    "status": status,
                    "data": data,
                    "entrega": entrega or "NÃO CONFIRMADA",
                    "tipo": "AUTOMATICO"
                })

        if modalidade in ("TODOS", "MANUAL"):

            registros = db.execute("""
                SELECT COALESCE(
                    (SELECT n.titulo FROM noticias n
                     WHERE n.link = m.link LIMIT 1),
                    m.link
                ),
                m.link, m.grupo, m.status,
                datetime(m.data, 'localtime'), m.entrega
                FROM envios_manuais m
                ORDER BY m.data DESC
            """).fetchall()

            for titulo, link, grupo, status, data, entrega in registros:

                if busca and busca not in (
                    titulo + " " + link
                ).casefold():
                    continue

                if situacao != "TODOS" and situacao != status:
                    continue

                resultado.append({
                    "titulo": titulo,
                    "link": link,
                    "grupo": grupo,
                    "status": status,
                    "data": data,
                    "entrega": entrega or "NÃO CONFIRMADA",
                    "tipo": "MANUAL"
                })

    resultado.sort(
        key=lambda x: x["data"] or "",
        reverse=True
    )

    materias = {}

    for item in resultado:

        link = item["link"]

        if link not in materias:
            materias[link] = {
                "titulo": item["titulo"],
                "link": link,
                "registros": []
            }

        materias[link]["registros"].append(item)

    return jsonify(
        total=len(resultado),
        materias=list(materias.values())
    )


@app.route("/")
def painel():
    grupos = ler_json("grupos.json")
    autorizados = ler_json("autorizados.json")
    ids = {g["id"] for g in autorizados}

    ativo = subprocess.run(
        ["systemctl", "is-active", "avp.service"],
        capture_output=True, text=True
    ).stdout.strip() == "active"

    with sqlite3.connect(BASE / "data/noticias.db") as db:
        total = db.execute(
            "SELECT COUNT(*) FROM noticias"
        ).fetchone()[0]

        estados = dict(db.execute(
            "SELECT status, COUNT(*) FROM envios GROUP BY status"
        ).fetchall())

        noticias = db.execute("""
            SELECT n.titulo, n.link, n.publicado,
            (SELECT COUNT(*) FROM envios e
             WHERE e.noticia_id = n.id
             AND e.status = 'ACEITO')
            FROM noticias n
            ORDER BY n.publicado DESC LIMIT 20
        """).fetchall()

    log = BASE / "logs/automacao.log"
    registros = "\n".join(
        log.read_text().splitlines()[-30:]
    ) if log.exists() else ""

    return render_template_string(
        HTML,
        token=TOKEN,
        salvo=request.args.get('salvo'),
        grupos=sorted(grupos, key=lambda g: g["nome"].casefold()),
        autorizados=autorizados,
        ids=ids,
        conectado=whatsapp(),
        ativo=ativo,
        pausada=(BASE / 'data/automacao.pausa').exists(),
        total=total,
        estados=estados,
        noticias=noticias,
        registros=registros
    )

HTML = """
<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>A Voz dos Praças | Central de Automação</title>
<style>
*{box-sizing:border-box}
body{margin:0;background:#101714;color:#e8eee9;
font-family:Arial,sans-serif}
header{background:#19251e;padding:25px 35px;
border-bottom:3px solid #ef6c32}
header h1{margin:0;font-size:25px}
header p{color:#a9b7ae;margin-bottom:0}
main{max-width:1400px;margin:auto;padding:25px}
nav{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:25px}
button{background:#26382e;color:white;border:1px solid #405548;
padding:12px 18px;border-radius:7px;cursor:pointer}
button:hover{background:#4c6446}
.grid{display:grid;grid-template-columns:
repeat(auto-fit,minmax(180px,1fr));gap:15px}
.card{background:#19251e;padding:22px;border-radius:10px;
border:1px solid #2e4034}
.numero{font-size:36px;font-weight:bold;color:#ef6c32;
margin-top:10px}
.verde{color:#73d99a}
.vermelho{color:#ff7979}
small{color:#a9b7ae}
section{margin-top:20px}
table{width:100%;border-collapse:collapse}
td,th{padding:13px;text-align:left;
border-bottom:1px solid #334239}
th{color:#a9b7ae}
a{color:#ef9a70;text-decoration:none}
input{width:100%;padding:13px;background:#101714;
color:white;border:1px solid #405548;border-radius:6px;
margin-bottom:15px}
pre{white-space:pre-wrap;color:#8ee7a9;
font-size:13px;overflow:auto;max-height:500px}
.hidden{display:none}
.scroll{overflow:auto}
</style>
</head>
<body>
<header>
<h1>A VOZ DOS PRAÇAS</h1>
<p>Central de distribuição automática de notícias</p>
</header>
<main>
<nav>
<button onclick="mostrar('inicio')">Visão geral</button>
<button onclick="mostrar('whatsapp')">WhatsApp</button>
<button onclick="mostrar('grupos')">Grupos</button>
<button onclick="mostrar('noticias')">Notícias</button>
<button onclick="mostrar('historico');consultarHistorico()">Histórico</button>
<button onclick="mostrar('logs')">Registros</button>
<button onclick="location.href='/manual'">Envio manual</button>
<button onclick="location.reload()">Atualizar dados</button>
</nav>

<div id="inicio" class="pagina">
<section class="card">
<h2>Controle da distribuição automática</h2>

<h3 class="{{ 'vermelho' if pausada else 'verde' }}">
{{ 'DISTRIBUIÇÃO PAUSADA' if pausada else
   'DISTRIBUIÇÃO HABILITADA' }}
</h3>

<form method="POST" action="/automacao/controle">
<input type="hidden" name="token" value="{{ token }}">

{% if pausada %}
<button name="acao" value="retomar"
style="background:#4c6446">
Retomar distribuição automática
</button>
{% else %}
<button name="acao" value="pausar"
style="background:#763a37">
Pausar distribuição automática
</button>
{% endif %}

</form>

<p><small>
O monitoramento de novas matérias permanece ativo.
</small></p>
</section>

<div class="grid">
<div class="card">WhatsApp
<h2 class="{{ 'verde' if conectado == 'WORKING' else 'vermelho' }}">
{{ conectado }}</h2></div>
<div class="card">Automação
<h2 class="{{ 'verde' if ativo else 'vermelho' }}">
{{ 'ATIVA' if ativo else 'INATIVA' }}</h2></div>
<div class="card">Grupos identificados
<div class="numero">{{ grupos|length }}</div></div>
<div class="card">Grupos autorizados
<div class="numero">{{ autorizados|length }}</div></div>
<div class="card">Matérias cadastradas
<div class="numero">{{ total }}</div></div>
<div class="card">Envios aceitos
<div class="numero">{{ estados.get('ACEITO',0) }}</div></div>
<div class="card">Envios pendentes
<div class="numero">{{ estados.get('PENDENTE',0) }}</div></div>
<div class="card">Envios para revisão
<div class="numero">{{ estados.get('REVISAR',0)
+ estados.get('PROCESSANDO',0) }}</div></div>
</div>

<section class="card">
<h2>Distribuições automáticas</h2>

<p id="auto-situacao">
Consultando banco de dados...
</p>

<div id="auto-materias"></div>

<small>
Atualização automática a cada cinco segundos.
</small>
</section>
</div>


<div id="grupos" class="pagina hidden">
<section class="card scroll">
<h2>Gerenciamento de grupos</h2>
<form method="POST" action="/atualizar-grupos"
onsubmit="this.querySelector('button').disabled=true;
this.querySelector('button').textContent='Consultando WhatsApp...';">

<input type="hidden" name="token" value="{{ token }}">

<button type="submit" style="background:#4c6446">
Atualizar lista de grupos
</button>

</form>

{% if request.args.get('grupos_msg') %}
<p>{{ request.args.get('grupos_msg') }}</p>
{% endif %}


{% if salvo %}
<p style="color:#73d99a">
Configurações salvas com sucesso!
</p>
{% endif %}

<input id="busca" placeholder="Pesquisar grupo..."
oninput="filtrar()">

<form method="POST" action="/salvar-grupos"
onsubmit="return confirm('Confirma que os grupos selecionados autorizam receber as notícias?')">

<input type="hidden" name="token" value="{{ token }}">

<div style="display:flex;gap:10px;flex-wrap:wrap">
<button type="button" onclick="somenteAutorizados()">
Mostrar selecionados
</button>
<button type="button" onclick="mostrarTodos()">
Mostrar todos
</button>
<button type="button" onclick="desmarcarVisiveis()">
Desmarcar visíveis
</button>
</div>

<p>
Selecionados:
<strong id="contador" style="color:#ef6c32">
{{ autorizados|length }}
</strong>
</p>

<button type="submit" style="background:#4c6446">
Salvar alterações
</button>

<table id="tabela">
<tr>
<th>Selecionar</th>
<th>Nome do grupo</th>
<th>Situação</th>
</tr>

{% for g in grupos %}
<tr>
<td>
<input type="checkbox"
name="grupos"
value="{{ g.id }}"
{% if g.id in ids %}checked{% endif %}
onchange="contar()"
style="width:20px;height:20px;margin:0;accent-color:#ef6c32">
</td>
<td>{{ g.nome }}</td>
<td class="situacao">
{{ 'Autorizado' if g.id in ids else 'Não selecionado' }}
</td>
</tr>
{% endfor %}

</table>

<br>
<button type="submit" style="background:#4c6446">
Salvar alterações
</button>

</form>
</section>
</div>

<div id="noticias" class="pagina hidden">
<section class="card scroll">
<h2>Últimas matérias cadastradas</h2>
<table>
<tr><th>Manchete</th><th>Envios aceitos</th></tr>
{% for n in noticias %}
<tr><td><a href="{{ n[1] }}" target="_blank"
rel="noopener noreferrer">{{ n[0] }}</a></td>
<td>{{ n[3] }}</td></tr>
{% endfor %}
</table>
</section>
</div>

<div id="logs" class="pagina hidden">
<section class="card">
<h2>Registros da automação</h2>
<pre>{{ registros }}</pre>
</section>
</div>

<div id="whatsapp" class="pagina hidden">

<section class="card">

<h2>Gerenciamento do WhatsApp</h2>

<p>Sessão: default</p>

<h2 id="wa-status">Consultando...</h2>

{% if request.args.get('wa_msg') %}
<p>{{ request.args.get('wa_msg') }}</p>
{% endif %}

<form method="POST" action="/whatsapp/reiniciar"
onsubmit="return confirm('Confirma a reinicialização do WhatsApp?')">

<input type="hidden" name="token" value="{{ token }}">

<button type="submit">
Reiniciar conexão
</button>

</form>

<div id="wa-qr-area" hidden>

<h3>Conectar WhatsApp</h3>

<p>Abra o WhatsApp no celular, acesse
Aparelhos conectados e escaneie o QR Code.</p>

<img id="wa-qr" width="280"
style="max-width:100%;background:white;padding:10px;
border-radius:8px">

</div>

<p><small>
A conexão é consultada automaticamente.
</small></p>

</section>

</div>


<div id="historico" class="pagina hidden">

<section class="card">

<h2>Histórico de distribuições</h2>

<p>Consulte os envios automáticos e manuais de cada reportagem.</p>

<input id="hist-busca"
placeholder="Digite o título ou cole o link da reportagem">

<div style="display:flex;gap:12px;flex-wrap:wrap">

<select id="hist-modalidade"
style="padding:12px;background:#101714;color:white;
border:1px solid #405548;border-radius:6px">

<option value="TODOS">Todos os envios</option>
<option value="AUTOMATICO">Somente automáticos</option>
<option value="MANUAL">Somente manuais</option>

</select>

<select id="hist-situacao"
style="padding:12px;background:#101714;color:white;
border:1px solid #405548;border-radius:6px">

<option value="TODOS">Todas as situações</option>
<option value="ACEITO">Aceitos</option>
<option value="PENDENTE">Pendentes</option>
<option value="PROCESSANDO">Processando</option>
<option value="REVISAR">Para revisão</option>

</select>

<button onclick="consultarHistorico()"
style="background:#4c6446">
Pesquisar
</button>

</div>

<p id="hist-resumo"></p>

<div id="hist-resultados"></div>

</section>

</div>

</main>
<script>
function mostrar(id){
document.querySelectorAll('.pagina').forEach(
p=>p.classList.add('hidden'));
document.getElementById(id).classList.remove('hidden');
}
function filtrar(){
let busca=document.getElementById('busca').value.toLowerCase();
document.querySelectorAll('#tabela tr').forEach((tr,i)=>{
if(i>0)tr.style.display=
tr.textContent.toLowerCase().includes(busca)?'':'none';
});
}

let apenasSelecionados = false;

function contar(){
    let total = 0;

    document.querySelectorAll(
        'input[name="grupos"]'
    ).forEach(c=>{
        if(c.checked) total++;

        let situacao = c.closest('tr')
            .querySelector('.situacao');

        situacao.textContent = c.checked
            ? 'Selecionado'
            : 'Não selecionado';

        situacao.style.color = c.checked
            ? '#73d99a'
            : '#a9b7ae';
    });

    document.getElementById('contador')
        .textContent = total;
}

function filtrar(){
    let busca = document.getElementById('busca')
        .value.toLowerCase();

    document.querySelectorAll(
        '#tabela tr'
    ).forEach((tr,i)=>{
        if(i === 0) return;

        let c = tr.querySelector('input[type=checkbox]');
        let nome = tr.cells[1].textContent.toLowerCase();

        let visivel = nome.includes(busca)
            && (!apenasSelecionados || c.checked);

        tr.style.display = visivel ? '' : 'none';
    });
}

function somenteAutorizados(){
    apenasSelecionados = true;
    filtrar();
}

function mostrarTodos(){
    apenasSelecionados = false;
    document.getElementById('busca').value = '';
    filtrar();
}

function desmarcarVisiveis(){
    document.querySelectorAll(
        '#tabela tr'
    ).forEach(tr=>{
        if(tr.style.display !== 'none'){
            let c = tr.querySelector('input[type=checkbox]');
            if(c) c.checked = false;
        }
    });
    contar();
}

contar();

if(new URLSearchParams(location.search).has('salvo') || new URLSearchParams(location.search).has('grupos_msg')){
    mostrar('grupos');
}

</script>

<script>
async function atualizarAutomatico(){
    try {
        const resposta = await fetch(
            '/automatico/status',
            {cache:'no-store'}
        );

        if(!resposta.ok) throw new Error();

        const dados = await resposta.json();
        const area = document.getElementById(
            'auto-materias'
        );

        area.replaceChildren();

        const pendentes = dados.estados.PENDENTE || 0;
        const processando =
            dados.estados.PROCESSANDO || 0;

        document.getElementById(
            'auto-situacao'
        ).textContent = processando
            ? 'Distribuição em processamento ou aguardando revisão'
            : pendentes
            ? 'Existem envios pendentes'
            : 'Nenhum envio automático pendente';

        for(const m of dados.materias){

            const bloco = document.createElement('div');
            bloco.style.cssText =
                'background:#101714;padding:18px;' +
                'margin:15px 0;border-radius:8px';

            const titulo = document.createElement('h3');
            titulo.textContent = m.titulo;

            const percentual = m.total
                ? Math.round(100*m.aceitos/m.total)
                : 0;

            const barra = document.createElement('progress');
            barra.max = 100;
            barra.value = percentual;
            barra.style.cssText =
                'width:100%;height:22px;' +
                'accent-color:#73d99a';

            const resumo = document.createElement('p');

            resumo.textContent =
                percentual + '% aceitos | ' +
                m.aceitos + '/' + m.total +
                ' grupos | Pendentes: ' + m.pendentes +
                ' | Processando: ' + m.processando +
                ' | Revisar: ' + m.revisar;

            const detalhes = document.createElement('details');
            const legenda = document.createElement('summary');
            legenda.textContent = 'Consultar grupos';
            detalhes.appendChild(legenda);

            for(const g of m.grupos){
                const linha = document.createElement('p');

                linha.textContent =
                    g.nome + ' — ' + g.status;

                linha.style.color =
                    g.status === 'ACEITO'
                    ? '#73d99a'
                    : g.status === 'REVISAR'
                    ? '#ff7979'
                    : '#e8eee9';

                detalhes.appendChild(linha);
            }

            bloco.append(titulo, barra, resumo, detalhes);
            area.appendChild(bloco);
        }

    } catch(e) {
        document.getElementById(
            'auto-situacao'
        ).textContent =
            'Não foi possível atualizar os dados.';
    }
}

atualizarAutomatico();

setInterval(atualizarAutomatico, 5000);
</script>


<script>
async function atualizarWhatsApp(){

    const pagina = document.getElementById('whatsapp');

    if(!pagina.classList.contains('hidden')){

        const status = document.getElementById('wa-status');
        const area = document.getElementById('wa-qr-area');

        try {
            const resposta = await fetch(
                '/whatsapp/status',
                {cache:'no-store'}
            );

            if(!resposta.ok) throw Error();

            const dados = await resposta.json();

            const nomes = {
                WORKING:'CONECTADO',
                STARTING:'INICIALIZANDO',
                SCAN_QR_CODE:'AGUARDANDO QR CODE',
                FAILED:'FALHA NA CONEXÃO',
                STOPPED:'SESSÃO PARADA',
                DESCONECTADO:'DESCONECTADO'
            };

            status.textContent =
                nomes[dados.status] || dados.status;

            status.style.color =
                dados.status === 'WORKING'
                ? '#73d99a'
                : '#ef9a70';

            area.hidden =
                dados.status !== 'SCAN_QR_CODE';

            if(dados.status === 'SCAN_QR_CODE'){
                document.getElementById('wa-qr').src =
                    '/whatsapp/qr?t=' + Date.now();
            }else{
                document.getElementById('wa-qr')
                    .removeAttribute('src');
            }

        } catch(e){
            status.textContent = 'FALHA NA CONSULTA';
            area.hidden = true;
        }
    }

    setTimeout(atualizarWhatsApp, 5000);
}

if(new URLSearchParams(location.search).has('wa_msg')){
    mostrar('whatsapp');
}

atualizarWhatsApp();
</script>


<script>
async function consultarHistorico(){

    const resumo = document.getElementById('hist-resumo');
    const area = document.getElementById('hist-resultados');

    resumo.textContent = 'Pesquisando...';
    area.replaceChildren();

    const params = new URLSearchParams({
        busca: document.getElementById('hist-busca').value,
        modalidade: document.getElementById('hist-modalidade').value,
        situacao: document.getElementById('hist-situacao').value
    });

    try {

        const resposta = await fetch(
            '/historico/status?' + params.toString(),
            {cache:'no-store'}
        );

        if(!resposta.ok) throw new Error();

        const dados = await resposta.json();

        resumo.textContent =
            dados.materias.length + ' reportagens | ' +
            dados.total + ' registros de envio';

        for(const materia of dados.materias){

            const bloco = document.createElement('section');

            bloco.style.cssText =
                'background:#101714;padding:20px;' +
                'border-radius:8px;margin:15px 0';

            const titulo = document.createElement('h3');
            titulo.textContent = materia.titulo;

            const abrir = document.createElement('a');

            if(materia.link.startsWith('https://avozdospracas.com.br/')){
                abrir.href = materia.link;
                abrir.target = '_blank';
                abrir.rel = 'noopener noreferrer';
                abrir.textContent = 'Abrir reportagem';
            }

            const aceitos = materia.registros.filter(
                r=>r.status === 'ACEITO'
            ).length;

            const automaticos = materia.registros.filter(
                r=>r.tipo === 'AUTOMATICO'
            ).length;

            const manuais = materia.registros.filter(
                r=>r.tipo === 'MANUAL'
            ).length;

            const contagem = document.createElement('p');

            contagem.textContent =
                'Aceitos: ' + aceitos +
                ' | Registros automáticos: ' + automaticos +
                ' | Registros manuais: ' + manuais;

            const detalhes = document.createElement('details');
            const legenda = document.createElement('summary');

            legenda.textContent = 'Consultar histórico por grupo';
            legenda.style.cursor = 'pointer';

            detalhes.appendChild(legenda);

            detalhes.addEventListener('toggle', function(){

                if(!detalhes.open || detalhes.dataset.carregado)
                    return;

                const tabela = document.createElement('table');
                const cabecalho = document.createElement('tr');

                for(const nome of ['Data e horário','Grupo','Tipo','Situação','Entrega']){
                    const th = document.createElement('th');
                    th.textContent = nome;
                    cabecalho.appendChild(th);
                }

                tabela.appendChild(cabecalho);

                for(const r of materia.registros){

                    const linha = document.createElement('tr');

                    for(const valor of [
                        r.data, r.grupo, r.tipo, r.status, r.entrega
                    ]){
                        const td = document.createElement('td');
                        td.textContent = valor || '—';
                        linha.appendChild(td);
                    }

                    linha.cells[3].style.color =
                        r.status === 'ACEITO'
                        ? '#73d99a'
                        : r.status === 'REVISAR'
                        ? '#ff7979'
                        : '#ef9a70';

                    tabela.appendChild(linha);
                }

                const scroll = document.createElement('div');
                scroll.style.overflow = 'auto';
                scroll.appendChild(tabela);

                detalhes.appendChild(scroll);
                detalhes.dataset.carregado = '1';

            });

            bloco.append(titulo, abrir, contagem, detalhes);
            area.appendChild(bloco);
        }

    }catch(e){

        resumo.textContent =
            'Não foi possível consultar o histórico.';
    }
}

document.getElementById('hist-busca')
.addEventListener('keydown', function(e){
    if(e.key === 'Enter'){
        consultarHistorico();
    }
});
</script>

</body>
</html>
"""

from manual import instalar_manual
instalar_manual(app, TOKEN, ler_json, whatsapp)

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8080, debug=False)
