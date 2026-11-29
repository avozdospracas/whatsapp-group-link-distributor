from integracao_waha import grupos_disponiveis
from controle_envios import controle_envios
from preparacao_links import preparar_link, esperar, ESPERA_INICIAL, ESPERA_PRIMEIRO, ESPERA_DEMAIS
import json
import sqlite3
import hmac
import threading
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from contextlib import closing
from flask import request, render_template_string, abort, redirect, url_for, jsonify

BASE = Path(__file__).resolve().parent

def dbopen():
    db = sqlite3.connect(BASE / 'data/noticias.db', timeout=15)
    db.row_factory = sqlite3.Row
    return db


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

def instalar_manual(app, token, ler_json, whatsapp):
    lock = threading.Lock()
    with closing(dbopen()) as db, db:
        db.execute('''CREATE TABLE IF NOT EXISTS envios_manuais (id INTEGER PRIMARY KEY AUTOINCREMENT, link TEXT, grupo TEXT, status TEXT, data TEXT DEFAULT CURRENT_TIMESTAMP)''')
        db.execute('''CREATE TABLE IF NOT EXISTS manual_lotes (id INTEGER PRIMARY KEY AUTOINCREMENT, link TEXT NOT NULL, estado TEXT NOT NULL, cancelar INTEGER DEFAULT 0, inicio TEXT DEFAULT CURRENT_TIMESTAMP, fim TEXT)''')
        db.execute('''CREATE TABLE IF NOT EXISTS manual_destinos (lote INTEGER, grupo_id TEXT, nome TEXT, estado TEXT, PRIMARY KEY(lote,grupo_id))''')
        cols = {r[1] for r in db.execute('PRAGMA table_info(envios_manuais)')}
        for col, tipo in [('grupo_id','TEXT'),('lote','INTEGER')]:
            if col not in cols:
                db.execute(f'ALTER TABLE envios_manuais ADD COLUMN {col} {tipo}')
        db.execute("UPDATE envios_manuais SET status='REVISAR' WHERE status='PROCESSANDO'")
        db.execute("UPDATE manual_destinos SET estado='REVISAR' WHERE estado='PROCESSANDO'")
        db.execute("UPDATE manual_lotes SET estado='INTERROMPIDO', fim=CURRENT_TIMESTAMP WHERE estado='ATIVO'")

    def worker(lote, link):
        with controle_envios():
            worker_bloqueado(lote, link)

    def worker_bloqueado(lote, link):
        final = 'CONCLUIDO'
        try:
            config = dict(l.strip().split('=',1) for l in (BASE/'waha/.env').read_text().splitlines() if '=' in l and not l.strip().startswith('#'))
            chave = config['WAHA_API_KEY'].strip(chr(34)+chr(39))
            with closing(dbopen()) as db:
                destinos = db.execute('SELECT * FROM manual_destinos WHERE lote=? ORDER BY rowid',(lote,)).fetchall()
                def cancelado():
                    return bool(db.execute(
                        'SELECT cancelar FROM manual_lotes WHERE id=?',
                        (lote,)
                    ).fetchone()[0])

                if cancelado():
                    final = 'CANCELADO'
                    return

                app.logger.info('Preparando reportagem: %s', link)
                preparar_link(link)

                if not esperar(ESPERA_INICIAL, cancelado):
                    final = 'CANCELADO'
                    return

                tentativas = 0
                intervalo = 0

                disponiveis = grupos_disponiveis()

                for g in destinos:
                    if db.execute('SELECT cancelar FROM manual_lotes WHERE id=?',(lote,)).fetchone()[0]:
                        final = 'CANCELADO'; break
                    if g['grupo_id'] not in {x['id'] for x in ler_json('autorizados.json')}:
                        with db: db.execute("UPDATE manual_destinos SET estado='DESAUTORIZADO' WHERE lote=? AND grupo_id=?",(lote,g['grupo_id']))
                        continue
                    if not esperar(intervalo, cancelado):
                        final = 'CANCELADO'
                        break

                    if g['grupo_id'] not in disponiveis:
                        with db:
                            db.execute(
                                "UPDATE manual_destinos SET estado='INDISPONIVEL' WHERE lote=? AND grupo_id=?",
                                (lote, g['grupo_id'])
                            )
                        continue

                    if whatsapp() != 'WORKING':
                        final = 'DESCONECTADO'; break
                    with db:
                        db.execute("UPDATE manual_destinos SET estado='PROCESSANDO' WHERE lote=? AND grupo_id=?",(lote,g['grupo_id']))
                        envio = db.execute("INSERT INTO envios_manuais(link,grupo,status,grupo_id,lote) VALUES (?,?,'PROCESSANDO',?,?)",(link,g['nome'],g['grupo_id'],lote)).lastrowid
                    try:
                        payload = {'session':'default','chatId':g['grupo_id'],'text':link,'linkPreview':True,'linkPreviewHighQuality':True}
                        req = Request('http://localhost:3001/api/sendText',data=json.dumps(payload).encode(),headers={'Content-Type':'application/json','X-Api-Key':chave},method='POST')
                        with urlopen(req,timeout=90) as r:
                            estado = 'ACEITO' if 200 <= r.status < 300 else 'REVISAR'
                            if estado == 'ACEITO':
                                try:
                                    mid, ack, entrega = registrar_entrega(r)
                                    with db:
                                        db.execute(
                                            'UPDATE envios_manuais SET mensagem_id=?, ack=?, entrega=?, entrega_atualizada=CURRENT_TIMESTAMP WHERE id=?',
                                            (mid, ack, entrega, envio)
                                        )
                                except Exception:
                                    app.logger.exception(
                                        'Confirmação inicial indisponível'
                                    )
                    except Exception:
                        estado = 'REVISAR'
                    with db:
                        db.execute('UPDATE envios_manuais SET status=?, data=CURRENT_TIMESTAMP WHERE id=?',(estado,envio))
                        db.execute('UPDATE manual_destinos SET estado=? WHERE lote=? AND grupo_id=?',(estado,lote,g['grupo_id']))
                    tentativas += 1

                    intervalo = (
                        ESPERA_PRIMEIRO
                        if tentativas == 1
                        else ESPERA_DEMAIS
                    )

                    if estado == 'REVISAR':
                        final = 'REVISAR'; break
        except Exception:
            app.logger.exception('Falha no lote manual %s',lote)
            final = 'INTERROMPIDO'
        finally:
            with closing(dbopen()) as db, db:
                db.execute("UPDATE envios_manuais SET status='REVISAR' WHERE lote=? AND status='PROCESSANDO'",(lote,))
                db.execute("UPDATE manual_destinos SET estado='REVISAR' WHERE lote=? AND estado='PROCESSANDO'",(lote,))
                db.execute('UPDATE manual_lotes SET estado=?, fim=CURRENT_TIMESTAMP WHERE id=?',(final,lote))

    def check_token():
        if not hmac.compare_digest(request.form.get('token',''),token): abort(403)

    @app.route('/manual',methods=['GET','POST'])
    def manual():
        grupos = ler_json('autorizados.json')
        erro = ''
        if request.method == 'POST':
            check_token()
            link = request.form.get('link','').strip()
            try: u = urlsplit(link)
            except ValueError: abort(400)
            if u.scheme != 'https' or u.netloc != 'avozdospracas.com.br' or not u.path.startswith('/noticia/') or not u.path[len('/noticia/'):]:
                erro = 'Link inválido.'
            elif not grupos: erro = 'Nenhum grupo autorizado.'
            else:
                with lock, closing(dbopen()) as db:
                    if db.execute("SELECT 1 FROM manual_lotes WHERE estado='ATIVO'").fetchone():
                        erro = 'Já existe uma distribuição em andamento.'
                    elif whatsapp() != 'WORKING': erro = 'WhatsApp desconectado.'
                    else:
                        with db:
                            lote = db.execute("INSERT INTO manual_lotes(link,estado) VALUES (?,'ATIVO')",(link,)).lastrowid
                            db.executemany("INSERT OR IGNORE INTO manual_destinos VALUES (?,?,?,'PENDENTE')",[(lote,g['id'],g['nome']) for g in grupos])
                        threading.Thread(target=worker,args=(lote,link),daemon=True).start()
                        return redirect(url_for('manual'))
        with closing(dbopen()) as db:
            historico = db.execute("SELECT datetime(data,'localtime'),grupo,link,status FROM envios_manuais ORDER BY id DESC LIMIT 100").fetchall()
        return render_template_string(HTML_MANUAL,token=token,grupos=grupos,erro=erro,historico=historico)

    @app.get('/manual/status')
    def manual_status():
        with closing(dbopen()) as db:
            lote = db.execute('SELECT *, CAST((julianday(COALESCE(fim,CURRENT_TIMESTAMP))-julianday(inicio))*86400 AS INTEGER) AS segundos FROM manual_lotes ORDER BY id DESC LIMIT 1').fetchone()
            if not lote: return jsonify(lote=None)
            destinos = [dict(r) for r in db.execute('SELECT nome,estado FROM manual_destinos WHERE lote=? ORDER BY rowid',(lote['id'],))]
            return jsonify(lote=dict(lote),destinos=destinos)

    @app.post('/manual/cancelar')
    def manual_cancelar():
        check_token()
        with closing(dbopen()) as db, db:
            db.execute("UPDATE manual_lotes SET cancelar=1 WHERE id=? AND estado='ATIVO'",(request.form.get('lote',''),))
        return redirect(url_for('manual'))

HTML_MANUAL = '''<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Envio manual | A Voz dos Praças</title><style>
*{box-sizing:border-box}body{margin:0;background:#101714;color:#e8eee9;font-family:Arial,sans-serif}header{background:#19251e;padding:25px 35px;border-bottom:3px solid #ef6c32}main{max-width:1400px;margin:auto;padding:25px}.card{background:#19251e;padding:22px;border:1px solid #2e4034;border-radius:10px;margin-top:20px}input[type=url]{width:100%;padding:14px;background:#101714;color:white;border:1px solid #405548;border-radius:6px;margin:12px 0}button,a.botao{display:inline-block;background:#26382e;color:white;border:1px solid #405548;padding:12px 18px;border-radius:7px;cursor:pointer;text-decoration:none}button:disabled{opacity:.5;cursor:not-allowed}.enviar{background:#4c6446}.cancelar{background:#763a37}table{width:100%;border-collapse:collapse}td,th{padding:12px;text-align:left;border-bottom:1px solid #334239}a{color:#ef9a70}.verde{color:#73d99a}.erro{color:#ff9898}.scroll{overflow:auto}progress{width:100%;height:22px;accent-color:#73d99a}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:12px}.grid div{background:#101714;padding:14px;border-radius:8px}.grid strong{display:block;font-size:26px;margin-top:8px;color:#ef9a70}
</style></head><body><header><h2>A VOZ DOS PRAÇAS</h2><p>Central de distribuição automática de notícias</p></header><main><a href="/" class="botao">Voltar ao painel</a><section class="card"><h2>Envio manual de notícias</h2><p>Reenvie matérias antigas sem alterar a automação.</p><form method="POST" onsubmit="if(!confirm('Confirma o envio aos {{ grupos|length }} grupos autorizados?'))return false;document.getElementById('enviar').disabled=true;return true;"><input type="hidden" name="token" value="{{ token }}"><label for="link">Link da reportagem</label><input id="link" type="url" name="link" required placeholder="Cole o link da matéria"><p class="verde"><b>{{ grupos|length }} grupos autorizados</b></p><button id="enviar" class="enviar" type="submit" disabled>Enviar notícia aos grupos autorizados</button></form><p class="erro">{{ erro }}</p></section><section class="card" id="progresso" hidden><h2>Distribuição manual</h2><p id="situacao"></p><p id="materia" style="overflow-wrap:anywhere"></p><progress id="barra" max="100" value="0"></progress><p id="percentual"></p><div class="grid"><div>Aceitos<strong id="aceitos">0</strong></div><div>Pendentes<strong id="pendentes">0</strong></div><div>Em processamento<strong id="processando">0</strong></div><div>Para revisão<strong id="revisar">0</strong></div><div>Desautorizados<strong id="ignorados">0</strong></div></div><p id="atual"></p><form id="cancelar" method="POST" action="/manual/cancelar" onsubmit="return confirm('Interromper os envios restantes?')"><input type="hidden" name="token" value="{{ token }}"><input type="hidden" name="lote" id="lote"><button class="cancelar">Interromper distribuição</button></form><div class="scroll"><table><thead><tr><th>Grupo</th><th>Status</th></tr></thead><tbody id="destinos"></tbody></table></div></section><p id="conexao" class="erro"></p><section class="card scroll"><h2>Histórico de envios manuais</h2><p>Atualize a página para recarregar o histórico completo.</p><table><tr><th>Data</th><th>Grupo</th><th>Reportagem</th><th>Status</th></tr>{% for h in historico %}<tr><td>{{ h[0] }}</td><td>{{ h[1] }}</td><td><a href="{{ h[2] }}" target="_blank" rel="noopener noreferrer">Abrir matéria</a></td><td>{{ h[3] }}</td></tr>{% endfor %}</table></section></main><script>
const el=id=>document.getElementById(id);async function atualizar(){try{const r=await fetch('/manual/status',{cache:'no-store'});if(!r.ok)throw Error();const d=await r.json();el('conexao').textContent='';if(!d.lote){el('enviar').disabled=false;return;}const l=d.lote, a=d.destinos, count=s=>a.filter(x=>x.estado===s).length;const ativo=l.estado==='ATIVO';el('progresso').hidden=false;el('enviar').disabled=ativo;el('situacao').textContent=l.estado+' | '+Math.max(0,l.segundos)+' segundos'+(ativo&&l.cancelar?' | Cancelamento solicitado':'');el('materia').textContent=l.link;const pct=a.length?Math.round(100*(a.length-count('PENDENTE')-count('PROCESSANDO'))/a.length):0;el('barra').value=pct;el('percentual').textContent=pct+'% processados — '+a.length+' grupos';for(const [id,s] of Object.entries({aceitos:'ACEITO',pendentes:'PENDENTE',processando:'PROCESSANDO',revisar:'REVISAR',ignorados:'DESAUTORIZADO'}))el(id).textContent=count(s);el('atual').textContent=a.find(x=>x.estado==='PROCESSANDO')?.nome||'';el('cancelar').hidden=!ativo||!!l.cancelar;el('lote').value=l.id;const rows=a.map(x=>{const tr=document.createElement('tr');for(const v of [x.nome,x.estado]){const td=document.createElement('td');td.textContent=v;tr.append(td);}return tr;});el('destinos').replaceChildren(...rows);}catch(e){el('conexao').textContent='Não foi possível atualizar o progresso.';el('enviar').disabled=true;}finally{setTimeout(atualizar,2000);}}atualizar();
</script></body></html>'''

