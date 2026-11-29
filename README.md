# WhatsApp Group Link Distributor

Sistema de distribuição automática e manual de links
para grupos de WhatsApp.

Originalmente desenvolvido para o portal A Voz dos Praças.

## Interface do sistema

<img width="1536" height="1024" alt="e2751559-8921-47c2-bc92-441969c921a6" src="https://github.com/user-attachments/assets/9e6e36e5-4cd8-4f30-a5af-a2214f8d89b9" />

## Funcionalidades

- Painel web de gerenciamento.
- Distribuição automática de novas publicações.
- Distribuição manual de links.
- Seleção de grupos autorizados.
- Atualização dos grupos de WhatsApp.
- Controle de envios simultâneos.
- Acompanhamento do progresso das distribuições.
- Cancelamento de distribuições manuais.
- Pausa e retomada da automação.
- Histórico de envios.
- Registro inicial de confirmações de entrega.
- Preparação antecipada das imagens dos links.
- Intervalos entre os envios.
- Backups automáticos.
- Inicialização automática com systemd.

## Tecnologias

- Python
- Flask
- SQLite
- Docker
- WAHA (GOWS)
- Sanity CMS
- systemd
- Linux / WSL2

## Configuracao original

- Monitoramento: 10 minutos.
- Preparacao inicial: 30 segundos.
- Intervalo apos o primeiro envio: 15 segundos.
- Intervalo entre os demais envios: 1 segundo.
- Painel local: http://localhost:8080

## Privacidade

Credenciais, sessoes do WhatsApp, grupos, bancos de dados,
logs e backups nao integram o repositorio.

Utilize exclusivamente grupos que autorizaram o recebimento
das publicacoes e respeite os termos de uso do WhatsApp.

## Autor

Cabo Vitorio - A Voz dos Pracas

https://avozdospracas.com.br

## Status

Versao operacional em ambiente Linux/WSL2.
Documentacao de instalacao em desenvolvimento.

## Instalação

### Requisitos

- Linux ou Windows com WSL2.
- Python 3 e módulo venv.
- Docker e Docker Compose.
- Git.
- Conta do WhatsApp.

### Preparação do ambiente

Clone o repositório:

    git clone https://github.com/avozdospracas/whatsapp-group-link-distributor.git

    cd whatsapp-group-link-distributor

Execute o instalador:

    bash install.sh

### Configuração

Edite o arquivo waha/.env e substitua todas as
credenciais de exemplo por valores seguros.

Configure o portal de origem:

    python3 configurar_portal.py

A distribuição automática atualmente utiliza o Sanity CMS
e endereços de publicações com a estrutura /noticia/.

### Inicialização do WAHA

    docker compose up -d

Acesse:

    http://localhost:3001

Configure a sessão default e conecte o WhatsApp.

### Painel de controle

    .venv/bin/python painel.py

Acesse:

    http://localhost:8080

Atualize a lista de grupos e selecione somente aqueles
que autorizaram o recebimento das publicações.

### Automação

A automação pode ser executada com:

    .venv/bin/python automacao.py

ATENÇÃO: antes de autorizar grupos e iniciar a automação,
é necessário cadastrar as publicações anteriores no banco
de dados, evitando a distribuição de matérias antigas.

### Inicialização automática

O diretório systemd contém modelos dos serviços
de automação, painel e backup.

Substitua @PROJECT_DIR@ e @USER@ pelos valores
correspondentes ao ambiente de instalação.

## Limitações atuais

- Integração automática com Sanity CMS.
- Dependência do WAHA e do motor GOWS.
- A geração da prévia dos links depende do WhatsApp.
- A confirmação inicial não garante a entrega definitiva.
- Instalação independente ainda em fase de validação.

## Uso responsável

Não utilize este projeto para spam ou distribuição
de mensagens sem autorização dos destinatários.

## Melhorias no gerenciamento de distribuicoes

- Motor GOWS, sem dependencia do Chromium.
- Identificacao de grupos restritos a administradores.
- Identificacao das estruturas principais de comunidades.
- Filtro de destinos indisponiveis.
- Historico individual das distribuicoes manuais.
- Retomada de lotes interrompidos.
- Revisao individual de envios nao confirmados.
- Protecao contra retomada de lotes substituidos.
- Indicadores detalhados de distribuicao.
- Separacao entre pausa voluntaria e suspensao de seguranca.
- Solicitacao de imagens de alta qualidade nas previas.
- Preservacao do historico e das autorizacoes.

### Seguranca operacional

O sistema respeita as permissoes de publicacao dos grupos.
Falhas desconhecidas suspendem os envios para revisao.
A retomada preserva os registros anteriores e evita repetir
envios ja aceitos dentro do mesmo lote.

O gerenciamento integral das suspensoes pelo painel
permanece em desenvolvimento.
