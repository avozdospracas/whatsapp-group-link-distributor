from integracao_waha import consultar
from integracao_waha import grupos_disponiveis, listar_grupos_publicaveis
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
        colunas_lotes = {r[1] for r in db.execute('PRAGMA table_info(manual_lotes)')}
        if 'erro' not in colunas_lotes:
            db.execute('ALTER TABLE manual_lotes ADD COLUMN erro TEXT')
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
            if (BASE / 'data/envios.suspensos').exists():
                final = 'SUSPENSO'
                return
            config = dict(l.strip().split('=',1) for l in (BASE/'waha/.env').read_text().splitlines() if '=' in l and not l.strip().startswith('#'))
            chave = config['WAHA_API_KEY'].strip(chr(34)+chr(39))
            with closing(dbopen()) as db:
                destinos = db.execute('SELECT * FROM manual_destinos WHERE lote=? AND estado=CHAR(80,69,78,68,69,78,84,69) ORDER BY rowid',(lote,)).fetchall()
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
                publicaveis = listar_grupos_publicaveis()
                comunidades = {
                    g["JID"]
                    for g in consultar(
                        "/api/default/groups?exclude=participants",
                        timeout=60
                    )
                    if g.get("JID") and g.get("IsParent") is True
                }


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

                    if g['grupo_id'] in comunidades:
                        with db:
                            db.execute(
                                "UPDATE manual_destinos SET estado='COMUNIDADE' WHERE lote=? AND grupo_id=?",
                                (lote, g['grupo_id'])
                            )
                        continue

                    if g['grupo_id'] not in publicaveis:
                        with db:
                            db.execute(
                                "UPDATE manual_destinos SET estado='SEM_PERMISSAO' WHERE lote=? AND grupo_id=?",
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
                    except Exception as erro:
                        estado = 'REVISAR'
                        app.logger.error('Falha no envio manual: %s', erro)
                        with db:
                            db.execute(
                                'UPDATE manual_lotes SET erro=? WHERE id=?',
                                ('Falha na solicitação ao WAHA: ' + type(erro).__name__ + ' | HTTP ' + str(getattr(erro, 'code', 'não informado')), lote)
                            )
                        (BASE / 'data/envios.suspensos').touch()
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

    @app.get('/manual/lotes')
    def manual_lotes():
        with closing(dbopen()) as db:
            return jsonify([
                dict(r) for r in db.execute(
                    "SELECT id,link,estado,inicio FROM manual_lotes ORDER BY id DESC"
                )
            ])

    @app.get('/manual/status')
    def manual_status():
        with closing(dbopen()) as db:
            lote = db.execute('SELECT *, CAST((julianday(COALESCE(fim,CURRENT_TIMESTAMP))-julianday(inicio))*86400 AS INTEGER) AS segundos FROM manual_lotes WHERE id=COALESCE(?,(SELECT MAX(id) FROM manual_lotes))', (request.args.get('lote', type=int),)).fetchone()
            if not lote: return jsonify(lote=None)
            destinos = [dict(r) for r in db.execute('SELECT grupo_id,nome,estado FROM manual_destinos WHERE lote=? ORDER BY rowid',(lote['id'],))]
            return jsonify(lote=dict(lote),destinos=destinos)

    @app.post('/manual/revisar')
    def manual_revisar():
        check_token()
        lote = request.form.get('lote', '')
        grupo = request.form.get('grupo', '')
        acao = request.form.get('acao', '')

        if acao not in ('confirmar', 'falha'):
            abort(400)

        estado = 'ACEITO' if acao == 'confirmar' else 'FALHA'

        with lock, closing(dbopen()) as db, db:
            if db.execute(
                "SELECT 1 FROM manual_lotes WHERE estado='ATIVO'"
            ).fetchone():
                abort(409)

            cursor = db.execute(
                "UPDATE manual_destinos SET estado=? WHERE lote=? AND grupo_id=? AND estado='REVISAR'",
                (estado, lote, grupo)
            )

            if cursor.rowcount != 1:
                abort(409)

            db.execute(
                "UPDATE envios_manuais SET status=?, entrega=?, entrega_atualizada=CURRENT_TIMESTAMP WHERE lote=? AND grupo_id=? AND status='REVISAR'",
                (estado, 'CONFIRMADO_MANUALMENTE' if acao == 'confirmar' else 'FALHA_VERIFICADA', lote, grupo)
            )

        return redirect(url_for('manual'))

    @app.post('/manual/retomar')
    def manual_retomar():
        check_token()
        lote = request.form.get('lote', '')
        with lock, closing(dbopen()) as db:
            registro = db.execute(
                "SELECT * FROM manual_lotes WHERE id=?",
                (lote,)
            ).fetchone()

            if not registro:
                abort(404)

            if registro['estado'] not in (
                'REVISAR', 'INTERROMPIDO', 'DESCONECTADO',
                'SUSPENSO', 'CANCELADO'
            ):
                abort(409)

            if (BASE / 'data/envios.suspensos').exists():
                return 'Distribuicao bloqueada para revisao.', 409

            if db.execute(
                "SELECT 1 FROM manual_lotes WHERE estado='ATIVO'"
            ).fetchone():
                abort(409)

            if db.execute(
                "SELECT 1 FROM manual_destinos WHERE lote=? AND estado IN ('REVISAR','PROCESSANDO')",
                (lote,)
            ).fetchone():
                return 'Confira os envios nao confirmados antes de retomar.', 409

            if not db.execute(
                "SELECT 1 FROM manual_destinos WHERE lote=? AND estado='PENDENTE'",
                (lote,)
            ).fetchone():
                abort(409)

            if whatsapp() != 'WORKING':
                abort(409)

            with db:
                db.execute(
                    "UPDATE manual_lotes SET estado='ATIVO', cancelar=0, fim=NULL, erro=NULL WHERE id=?",
                    (lote,)
                )

            threading.Thread(
                target=worker,
                args=(int(lote), registro['link']),
                daemon=True
            ).start()

        return redirect(url_for('manual'))

    @app.post('/manual/cancelar')
    def manual_cancelar():
        check_token()
        with closing(dbopen()) as db, db:
            db.execute("UPDATE manual_lotes SET cancelar=1 WHERE id=? AND estado='ATIVO'",(request.form.get('lote',''),))
        return redirect(url_for('manual'))

HTML_MANUAL = '''<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Envio manual | A Voz dos Praças</title><style>
*{box-sizing:border-box}body{margin:0;background:#101714;color:#e8eee9;font-family:Arial,sans-serif}header{background:#19251e;padding:25px 35px;border-bottom:3px solid #ef6c32}main{max-width:1400px;margin:auto;padding:25px}.card{background:#19251e;padding:22px;border:1px solid #2e4034;border-radius:10px;margin-top:20px}input[type=url]{width:100%;padding:14px;background:#101714;color:white;border:1px solid #405548;border-radius:6px;margin:12px 0}button,a.botao{display:inline-block;background:#26382e;color:white;border:1px solid #405548;padding:12px 18px;border-radius:7px;cursor:pointer;text-decoration:none}button:disabled{opacity:.5;cursor:not-allowed}.enviar{background:#4c6446}.cancelar{background:#763a37}table{width:100%;border-collapse:collapse}td,th{padding:12px;text-align:left;border-bottom:1px solid #334239}a{color:#ef9a70}.verde{color:#73d99a}.erro{color:#ff9898}.scroll{overflow:auto}progress{width:100%;height:22px;accent-color:#73d99a}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:12px}.grid div{background:#101714;padding:14px;border-radius:8px}.grid strong{display:block;font-size:26px;margin-top:8px;color:#ef9a70}
</style></head><body><header><h2>A VOZ DOS PRAÇAS</h2><p>Central de distribuição automática de notícias</p></header><main><a href="/" class="botao">Voltar ao painel</a><section class="card"><h2>Envio manual de notícias</h2><p>Reenvie matérias antigas sem alterar a automação.</p><form method="POST" onsubmit="if(!confirm('Confirma o envio aos {{ grupos|length }} grupos autorizados?'))return false;document.getElementById('enviar').disabled=true;return true;"><input type="hidden" name="token" value="{{ token }}"><label for="link">Link da reportagem</label><input id="link" type="url" name="link" required placeholder="Cole o link da matéria"><p class="verde"><b>{{ grupos|length }} grupos autorizados</b></p><button id="enviar" class="enviar" type="submit" disabled>Enviar notícia aos grupos autorizados</button></form><p class="erro">{{ erro }}</p></section><section class="card" id="progresso" hidden><h2>Distribuição manual</h2>
    <label for="selecionar_lote">Histórico de distribuições</label>
    <select id="selecionar_lote" style="width:100%;padding:12px;margin:12px 0;background:#101714;color:white;border:1px solid #405548"></select><p id="situacao"></p><p id="motivo" class="erro"></p><p id="materia" style="overflow-wrap:anywhere"></p><progress id="barra" max="100" value="0"></progress><p id="percentual"></p><div class="grid"><div>Aceitos<strong id="aceitos">0</strong></div><div>Pendentes<strong id="pendentes">0</strong></div><div>Em processamento<strong id="processando">0</strong></div><div>Para revisão<strong id="revisar">0</strong></div><div>Desautorizados<strong id="ignorados">0</strong></div>
<div>Falhas<strong id="falhas">0</strong></div>
<div>Indisponíveis<strong id="indisponiveis">0</strong></div>
<div>Sem permissão<strong id="sem_permissao">0</strong></div>
<div>Comunidades<strong id="comunidades">0</strong></div>
</div><p id="atual"></p><form id="cancelar" method="POST" action="/manual/cancelar" onsubmit="return confirm('Interromper os envios restantes?')"><input type="hidden" name="token" value="{{ token }}"><input type="hidden" name="lote" id="lote"><button class="cancelar">Interromper distribuição</button></form><form id="retomar" method="POST" action="/manual/retomar" hidden>
    <input type="hidden" name="token" value="{{ token }}">
    <input type="hidden" name="lote" id="lote_retomar">
    <button class="enviar">Retomar distribuição</button>
    </form><div class="scroll"><table><thead><tr><th>Grupo</th><th>Status</th><th>Revisão</th></tr></thead><tbody id="destinos"></tbody></table></div></section><p id="conexao" class="erro"></p><section class="card scroll"><h2>Histórico de envios manuais</h2><p>Atualize a página para recarregar o histórico completo.</p><table><tr><th>Data</th><th>Grupo</th><th>Reportagem</th><th>Status</th></tr>{% for h in historico %}<tr><td>{{ h[0] }}</td><td>{{ h[1] }}</td><td><a href="{{ h[2] }}" target="_blank" rel="noopener noreferrer">Abrir matéria</a></td><td>{{ h[3] }}</td></tr>{% endfor %}</table></section></main><script>
const el=id=>document.getElementById(id);async function atualizar(){
    const seletor=el('selecionar_lote');
    if(!seletor.options.length){
        try{
            const lotes=await fetch('/manual/lotes').then(r=>r.json());
            for(const l of lotes){
                const op=document.createElement('option');
                op.value=l.id;
                op.textContent='Lote '+l.id+' | '+l.estado+' | '+l.link.split('/').pop();
                seletor.append(op);
            }
        }catch(e){}
    }
    try{const r=await fetch('/manual/status?lote='+encodeURIComponent(el('selecionar_lote').value),{cache:'no-store'});if(!r.ok)throw Error();const d=await r.json();el('conexao').textContent='';if(!d.lote){el('enviar').disabled=false;return;}const l=d.lote, a=d.destinos, count=s=>a.filter(x=>x.estado===s).length;const ativo=l.estado==='ATIVO';el('progresso').hidden=false;el('enviar').disabled=ativo;el('situacao').textContent=(l.estado==='REVISAR'&&count('REVISAR')===0?'REVISÃO CONCLUÍDA':l.estado)+' | '+Math.max(0,l.segundos)+' segundos'+(ativo&&l.cancelar?' | Cancelamento solicitado':'');el('motivo').textContent=l.erro||(l.estado==='REVISAR'&&count('REVISAR')>0?'Envio não confirmado. Confira a mensagem no WhatsApp antes de qualquer novo envio.':l.estado==='SUSPENSO'?'Distribuição suspensa. Verifique a situação da automação.':'');el('materia').textContent=l.link;const pct=a.length?Math.round(100*(a.length-count('PENDENTE')-count('PROCESSANDO'))/a.length):0;el('barra').value=pct;el('percentual').textContent=pct+'% processados — '+a.length+' grupos';for(const [id,s] of Object.entries({aceitos:'ACEITO',pendentes:'PENDENTE',processando:'PROCESSANDO',revisar:'REVISAR',ignorados:'DESAUTORIZADO',
falhas:'FALHA',
indisponiveis:'INDISPONIVEL',
sem_permissao:'SEM_PERMISSAO',
comunidades:'COMUNIDADE'}))el(id).textContent=count(s);el('atual').textContent=a.find(x=>x.estado==='PROCESSANDO')?.nome||'';el('cancelar').hidden=!ativo||!!l.cancelar;el('lote').value=l.id;
    el('lote_retomar').value=l.id;
    el('retomar').hidden=ativo||l.estado==='SUBSTITUIDO'||count('PENDENTE')===0;
    const rows=a.map(x=>{const tr=document.createElement('tr');for(const v of [x.nome,x.estado]){const td=document.createElement('td');td.textContent=v;tr.append(td);}
    const td=document.createElement('td');
    if(x.estado==='REVISAR'&&!ativo){
        for(const [acao,nome] of [
            ['confirmar','Confirmar envio'],
            ['falha','Registrar falha']
        ]){
            const f=document.createElement('form');
            f.method='POST';
            f.action='/manual/revisar';
            f.style.display='inline-block';
            f.style.margin='4px';
            for(const [k,v] of Object.entries({
                token:document.querySelector('input[name="token"]').value,
                lote:l.id,
                grupo:x.grupo_id,
                acao:acao
            })){
                const i=document.createElement('input');
                i.type='hidden';
                i.name=k;
                i.value=v;
                f.append(i);
            }
            const b=document.createElement('button');
            b.textContent=nome;
            f.append(b);
            f.onsubmit=()=>confirm('Confirma esta revisão?');
            td.append(f);
        }
    }
    tr.append(td);
    return tr;});el('destinos').replaceChildren(...rows);}catch(e){el('conexao').textContent='Não foi possível atualizar o progresso.';el('enviar').disabled=true;}finally{setTimeout(atualizar,2000);}}atualizar();
</script></body></html>'''

