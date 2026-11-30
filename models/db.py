import sqlite3
from datetime import date
from werkzeug.security import generate_password_hash

from flask import current_app, g

SCHEMA_TABLES = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS clientes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nome TEXT NOT NULL,
    telefone TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    senha_hash TEXT NOT NULL DEFAULT '',
    observacoes TEXT NOT NULL DEFAULT '',
    criado_em TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS servicos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nome TEXT NOT NULL,
    duracao_minutos INTEGER NOT NULL,
    preco REAL NOT NULL,
    ativo INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS barbeiros (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nome TEXT NOT NULL,
    especialidade TEXT NOT NULL DEFAULT '',
    telefone TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    senha_hash TEXT NOT NULL DEFAULT '',
    ativo INTEGER NOT NULL DEFAULT 1,
    is_superadmin INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS agendamentos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cliente_id INTEGER NOT NULL,
    servico_id INTEGER NOT NULL,
    barbeiro_id INTEGER NOT NULL,
    data TEXT NOT NULL,
    hora TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'agendado'
        CHECK (status IN ('agendado', 'concluido', 'cancelado', 'faltou')),
    observacoes TEXT NOT NULL DEFAULT '',
    criado_em TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    FOREIGN KEY (cliente_id) REFERENCES clientes(id),
    FOREIGN KEY (servico_id) REFERENCES servicos(id),
    FOREIGN KEY (barbeiro_id) REFERENCES barbeiros(id)
);

CREATE TABLE IF NOT EXISTS bloqueios_agenda (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    barbeiro_id INTEGER NOT NULL,
    data TEXT NOT NULL,
    hora_inicio TEXT NOT NULL DEFAULT '',
    hora_fim TEXT NOT NULL DEFAULT '',
    dia_inteiro INTEGER NOT NULL DEFAULT 0,
    motivo TEXT NOT NULL DEFAULT '',
    criado_em TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    FOREIGN KEY (barbeiro_id) REFERENCES barbeiros(id)
);

CREATE TABLE IF NOT EXISTS configuracoes (
    chave TEXT PRIMARY KEY,
    valor TEXT NOT NULL DEFAULT ''
);
"""

SCHEMA_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_clientes_nome ON clientes(nome);
CREATE INDEX IF NOT EXISTS idx_clientes_telefone ON clientes(telefone);
CREATE INDEX IF NOT EXISTS idx_clientes_email ON clientes(email);
CREATE INDEX IF NOT EXISTS idx_barbeiros_email ON barbeiros(email);
CREATE INDEX IF NOT EXISTS idx_agendamentos_dia ON agendamentos(data, barbeiro_id);
CREATE INDEX IF NOT EXISTS idx_agendamentos_cliente ON agendamentos(cliente_id);
CREATE INDEX IF NOT EXISTS idx_bloqueios_dia ON bloqueios_agenda(data, barbeiro_id);
"""


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"], timeout=15.0)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def close_db(_error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def migrate_schema(db):
    # Garante que colunas novas existam caso o banco barbearia.db já tenha sido criado anteriormente
    cursor = db.cursor()
    
    # Verificação para tabela clientes
    cursor.execute("PRAGMA table_info(clientes)")
    colunas_clientes = [col[1] for col in cursor.fetchall()]
    if "senha_hash" not in colunas_clientes:
        cursor.execute("ALTER TABLE clientes ADD COLUMN senha_hash TEXT NOT NULL DEFAULT ''")
    if "email" not in colunas_clientes:
        cursor.execute("ALTER TABLE clientes ADD COLUMN email TEXT NOT NULL DEFAULT ''")

    # Verificação para tabela barbeiros
    cursor.execute("PRAGMA table_info(barbeiros)")
    colunas_barbeiros = [col[1] for col in cursor.fetchall()]
    if "senha_hash" not in colunas_barbeiros:
        cursor.execute("ALTER TABLE barbeiros ADD COLUMN senha_hash TEXT NOT NULL DEFAULT ''")
    if "telefone" not in colunas_barbeiros:
        cursor.execute("ALTER TABLE barbeiros ADD COLUMN telefone TEXT NOT NULL DEFAULT ''")
    if "email" not in colunas_barbeiros:
        cursor.execute("ALTER TABLE barbeiros ADD COLUMN email TEXT NOT NULL DEFAULT ''")
    if "is_superadmin" not in colunas_barbeiros:
        cursor.execute("ALTER TABLE barbeiros ADD COLUMN is_superadmin INTEGER NOT NULL DEFAULT 0")


def init_db():
    db = get_db()
    db.executescript(SCHEMA_TABLES)
    migrate_schema(db)
    db.executescript(SCHEMA_INDEXES)
    seed_if_empty(db)
    atualizar_senhas_padrao(db)
    db.commit()



def init_app(app):
    app.teardown_appcontext(close_db)
    with app.app_context():
        init_db()


def atualizar_senhas_padrao(db):
    default_hash = generate_password_hash("123456")
    
    # Valmir Tripodi (Proprietário)
    valmir = db.execute("SELECT id FROM barbeiros WHERE nome LIKE '%Valmir%' OR email = 'valmir@barbeariatripodi.com.br'").fetchone()
    if not valmir:
        db.execute(
            "INSERT INTO barbeiros (nome, especialidade, telefone, email, senha_hash, ativo, is_superadmin) VALUES (?, ?, ?, ?, ?, 1, 0)",
            ("Valmir Tripodi", "Proprietário & Master Barber", "14997349798", "valmir@barbeariatripodi.com.br", default_hash)
        )
    else:
        db.execute(
            "UPDATE barbeiros SET email = 'valmir@barbeariatripodi.com.br', telefone = '14997349798', is_superadmin = 0 WHERE id = ?",
            (valmir["id"],)
        )

    # Luiz Carlos Ferreira (Administrador do Sistema - Super Admin)
    luiz = db.execute("SELECT id FROM barbeiros WHERE email = 'luizisrael2015@gmail.com' OR nome LIKE '%Luiz Carlos Ferreira%'").fetchone()
    if not luiz:
        db.execute(
            "INSERT INTO barbeiros (nome, especialidade, telefone, email, senha_hash, ativo, is_superadmin) VALUES (?, ?, ?, ?, ?, 1, 1)",
            ("Luiz Carlos Ferreira", "Administrador do Sistema", "14991033911", "luizisrael2015@gmail.com", default_hash)
        )
    else:
        db.execute(
            "UPDATE barbeiros SET email = 'luizisrael2015@gmail.com', telefone = '14991033911', ativo = 1, is_superadmin = 1 WHERE id = ?",
            (luiz["id"],)
        )

    # Remove o Administrador do Sistema da tabela de clientes para que não apareça no cadastro de clientes
    db.execute("DELETE FROM agendamentos WHERE cliente_id IN (SELECT id FROM clientes WHERE email = 'luizisrael2015@gmail.com' OR telefone = '14991033911')")
    db.execute("DELETE FROM clientes WHERE email = 'luizisrael2015@gmail.com' OR telefone = '14991033911'")

    # Configurações do estabelecimento
    config_padrao = [
        ("nome_barbearia", "Barbearia Tripodi"),
        ("proprietario", "Valmir Tripodi"),
        ("endereco", "Av. Orlando Ranieri, Quadra 3-20 - Jardim Marambá, Bauru - SP, 17030-671"),
        ("telefone", "(14) 99734-9798"),
        ("antecedencia_minutos", "60"),
        ("dias_fechados", "0,6"),
    ]
    for chave, valor in config_padrao:
        db.execute("INSERT OR IGNORE INTO configuracoes (chave, valor) VALUES (?, ?)", (chave, valor))

    # Atualiza barbeiros sem senha
    db.execute(
        "UPDATE barbeiros SET senha_hash = ? WHERE senha_hash = '' OR senha_hash IS NULL",
        (default_hash,)
    )
    
    # Atualiza clientes sem senha
    db.execute(
        "UPDATE clientes SET senha_hash = ? WHERE (senha_hash = '' OR senha_hash IS NULL)",
        (default_hash,)
    )


def seed_if_empty(db):
    default_hash = generate_password_hash("123456")

    # Configurações da barbearia
    n_configs = db.execute("SELECT COUNT(*) FROM configuracoes").fetchone()[0]
    if n_configs == 0:
        db.executemany(
            "INSERT INTO configuracoes (chave, valor) VALUES (?, ?)",
            [
                ("nome_barbearia", "Barbearia Tripodi"),
                ("proprietario", "Valmir Tripodi"),
                ("endereco", "Av. Orlando Ranieri, Quadra 3-20 - Jardim Marambá, Bauru - SP, 17030-671"),
                ("telefone", "(14) 99734-9798"),
                ("antecedencia_minutos", "60"),
            ],
        )
    
    n_servicos = db.execute("SELECT COUNT(*) FROM servicos").fetchone()[0]
    if n_servicos == 0:
        db.executemany(
            "INSERT INTO servicos (nome, duracao_minutos, preco, ativo) VALUES (?, ?, ?, 1)",
            [
                ("Corte social", 30, 40.0),
                ("Corte degradê", 45, 45.0),
                ("Barba", 30, 30.0),
                ("Corte + barba", 60, 65.0),
                ("Corte infantil", 30, 35.0),
                ("Combo completo", 90, 90.0),
            ],
        )

    n_barbeiros = db.execute("SELECT COUNT(*) FROM barbeiros").fetchone()[0]
    if n_barbeiros == 0:
        db.executemany(
            "INSERT INTO barbeiros (nome, especialidade, telefone, email, senha_hash, ativo) VALUES (?, ?, ?, ?, ?, 1)",
            [
                ("Valmir Tripodi", "Proprietário & Master Barber", "14997349798", "valmir@barbeariatripodi.com.br", default_hash),
                ("Diego Ferreira", "Cortes clássicos e sociais", "5511987654321", "diego@barbearia.com", default_hash),
                ("Matheus Silva", "Degradê, barba e combos", "5511976543210", "matheus@barbearia.com", default_hash),
            ],
        )

    n_clientes = db.execute("SELECT COUNT(*) FROM clientes").fetchone()[0]
    if n_clientes == 0:
        db.executemany(
            "INSERT INTO clientes (nome, telefone, email, senha_hash, observacoes) VALUES (?, ?, ?, ?, ?)",
            [
                ("João Pedro", "11987654321", "joao@email.com", default_hash, "Prefere degradê médio"),
                ("Lucas Martins", "11976543210", "lucas@email.com", default_hash, "Cliente frequente às terças"),
                ("André Souza", "11965432109", "andre@email.com", default_hash, ""),
            ],
        )

    n_agendamentos = db.execute("SELECT COUNT(*) FROM agendamentos").fetchone()[0]
    if n_agendamentos == 0:
        hoje = date.today().isoformat()
        clientes_rows = db.execute("SELECT id, nome FROM clientes").fetchall()
        servicos_rows = db.execute("SELECT id, nome FROM servicos").fetchall()
        barbeiros_rows = db.execute("SELECT id, nome FROM barbeiros WHERE is_superadmin = 0").fetchall()
        
        if clientes_rows and servicos_rows and barbeiros_rows:
            c_id = clientes_rows[0]["id"]
            s_id = servicos_rows[0]["id"]
            b_id = barbeiros_rows[0]["id"]
            db.execute(
                """
                INSERT INTO agendamentos (cliente_id, servico_id, barbeiro_id, data, hora, status)
                VALUES (?, ?, ?, ?, '09:00', 'agendado')
                """,
                (c_id, s_id, b_id, hoje),
            )

