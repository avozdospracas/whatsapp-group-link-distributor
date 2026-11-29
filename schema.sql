CREATE TABLE IF NOT EXISTS config (
    chave TEXT PRIMARY KEY,
    valor TEXT
);

CREATE TABLE IF NOT EXISTS noticias (
    id TEXT PRIMARY KEY,
    titulo TEXT,
    link TEXT,
    publicado TEXT
);

CREATE TABLE IF NOT EXISTS envios (
    noticia_id TEXT,
    grupo_id TEXT,
    status TEXT,
    data TEXT DEFAULT CURRENT_TIMESTAMP,
    mensagem_id TEXT,
    ack INTEGER,
    entrega TEXT,
    entrega_atualizada TEXT,
    PRIMARY KEY (noticia_id, grupo_id)
);

CREATE TABLE IF NOT EXISTS envios_manuais (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    link TEXT,
    grupo TEXT,
    status TEXT,
    data TEXT DEFAULT CURRENT_TIMESTAMP,
    grupo_id TEXT,
    lote INTEGER,
    mensagem_id TEXT,
    ack INTEGER,
    entrega TEXT,
    entrega_atualizada TEXT
);

CREATE TABLE IF NOT EXISTS manual_destinos (
    lote INTEGER,
    grupo_id TEXT,
    nome TEXT,
    estado TEXT,
    PRIMARY KEY (lote, grupo_id)
);

CREATE TABLE IF NOT EXISTS manual_lotes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    link TEXT NOT NULL,
    estado TEXT NOT NULL,
    cancelar INTEGER DEFAULT 0,
    inicio TEXT DEFAULT CURRENT_TIMESTAMP,
    fim TEXT
);
