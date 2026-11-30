import os
import re
import secrets
import sqlite3
import sys
import time
from datetime import date, datetime, timedelta
from functools import wraps
from io import BytesIO
from urllib.parse import quote, urlparse

if not os.environ.get("TZ") and (
    os.environ.get("RENDER")
    or os.environ.get("PYTHONANYWHERE_DOMAIN")
    or os.environ.get("PYTHONANYWHERE_SITE")
):
    os.environ["TZ"] = "America/Sao_Paulo"
if os.environ.get("TZ") and hasattr(time, "tzset"):
    time.tzset()

import segno
from flask import (
    Flask,
    abort,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    send_from_directory,
    session,
    url_for,
)
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

from models.db import get_db, init_app as init_database


def get_bundle_dir():
    if getattr(sys, "frozen", False):
        return sys._MEIPASS
    return os.path.dirname(os.path.abspath(__file__))


def get_data_dir():
    env_dir = os.environ.get("DATA_DIR", "").strip()
    if env_dir:
        os.makedirs(env_dir, exist_ok=True)
        return env_dir
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


BASE_DIR = get_bundle_dir()
DATA_DIR = get_data_dir()

HORA_ABERTURA = 9 * 60
HORA_FECHAMENTO = 19 * 60
SLOT_MINUTOS = 30
STATUS_VALIDOS = ("agendado", "concluido", "cancelado", "faltou")
STATUS_LABELS = {
    "agendado": "Agendado",
    "concluido": "Concluído",
    "cancelado": "Cancelado",
    "faltou": "Faltou",
}

app = Flask(
    __name__,
    template_folder=os.path.join(BASE_DIR, "templates"),
    static_folder=os.path.join(BASE_DIR, "static"),
)
if (
    os.environ.get("TRUST_PROXY") == "1"
    or os.environ.get("RENDER")
    or os.environ.get("PYTHONANYWHERE_DOMAIN")
    or os.environ.get("PYTHONANYWHERE_SITE")
):
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)


def carregar_secret_key():
    """Usa SECRET_KEY do ambiente ou gera uma chave aleatória persistida em .secret_key."""
    chave = os.environ.get("SECRET_KEY")
    if chave:
        return chave
    caminho = os.path.join(DATA_DIR, ".secret_key")
    try:
        with open(caminho, "r", encoding="utf-8") as arq:
            chave = arq.read().strip()
    except OSError:
        chave = ""
    if not chave:
        chave = secrets.token_hex(32)
        try:
            with open(caminho, "w", encoding="utf-8") as arq:
                arq.write(chave)
            if os.name == "posix":
                os.chmod(caminho, 0o600)
        except OSError:
            pass
    return chave


app.config["SECRET_KEY"] = carregar_secret_key()
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
if os.environ.get("SESSION_COOKIE_SECURE") == "1":
    app.config["SESSION_COOKIE_SECURE"] = True
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024
app.config["DATABASE"] = os.environ.get("DATABASE_PATH", "").strip() or os.path.join(DATA_DIR, "barbearia.db")
init_database(app)


@app.after_request
def aplicar_cabecalhos_seguranca(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return response


def minutos_para_hora(minutos):
    return f"{minutos // 60:02d}:{minutos % 60:02d}"


def hora_para_minutos(hora):
    partes = hora.split(":")
    if len(partes) != 2:
        raise ValueError("Horário inválido")
    horas, mins = int(partes[0]), int(partes[1])
    if mins not in (0, 30) or not (0 <= horas <= 23):
        raise ValueError("Horário inválido")
    return horas * 60 + mins


def slots_do_dia():
    return [minutos_para_hora(m) for m in range(HORA_ABERTURA, HORA_FECHAMENTO, SLOT_MINUTOS)]


def iniciais(nome):
    partes = [p for p in (nome or "").split() if p]
    if not partes:
        return "?"
    if len(partes) == 1:
        return partes[0][:2].upper()
    return (partes[0][0] + partes[-1][0]).upper()


def moeda(valor):
    return f"R$ {float(valor):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def data_extenso(iso):
    dt = datetime.strptime(iso, "%Y-%m-%d")
    texto = dt.strftime("%A, %d de %B de %Y")
    mapa = {
        "Monday": "Segunda-feira",
        "Tuesday": "Terça-feira",
        "Wednesday": "Quarta-feira",
        "Thursday": "Quinta-feira",
        "Friday": "Sexta-feira",
        "Saturday": "Sábado",
        "Sunday": "Domingo",
        "January": "janeiro",
        "February": "fevereiro",
        "March": "março",
        "April": "abril",
        "May": "maio",
        "June": "junho",
        "July": "julho",
        "August": "agosto",
        "September": "setembro",
        "October": "outubro",
        "November": "novembro",
        "December": "dezembro",
    }
    for en, pt in mapa.items():
        texto = texto.replace(en, pt)
    return texto


def parse_data(valor, padrao=None):
    if not valor:
        return padrao or date.today().isoformat()
    try:
        datetime.strptime(valor, "%Y-%m-%d")
        return valor
    except ValueError:
        return padrao or date.today().isoformat()


def normalizar_telefone(valor):
    return re.sub(r"\D+", "", valor or "")


def destino_seguro(url, padrao):
    """Aceita apenas caminhos internos (ex.: /agenda), evitando redirecionamento para outros sites."""
    if url and url.startswith("/") and not url.startswith("//") and "\\" not in url:
        return url
    return padrao


def validar_email(valor):
    if not valor:
        return True
    return bool(re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", valor))


def obter_feriado(dt_ou_str):
    """
    Retorna a descrição do feriado caso a data seja um feriado nacional, estadual (SP) ou municipal (Bauru),
    ou None caso contrário.
    """
    if isinstance(dt_ou_str, str):
        try:
            dt = datetime.strptime(dt_ou_str, "%Y-%m-%d").date()
        except (TypeError, ValueError):
            return None
    elif isinstance(dt_ou_str, (date, datetime)):
        dt = dt_ou_str if isinstance(dt_ou_str, date) else dt_ou_str.date()
    else:
        return None

    ano = dt.year
    dia_mes = (dt.month, dt.day)

    feriados_fixos = {
        (1, 1): "Confraternização Universal (Ano Novo)",
        (4, 21): "Tiradentes",
        (5, 1): "Dia do Trabalhador",
        (7, 9): "Revolução Constitucionalista",
        (8, 6): "Aniversário de Bauru",
        (9, 7): "Independência do Brasil",
        (10, 12): "Nossa Senhora Aparecida",
        (11, 2): "Finados",
        (11, 15): "Proclamação da República",
        (11, 20): "Dia da Consciência Negra",
        (12, 25): "Natal",
    }

    if dia_mes in feriados_fixos:
        return feriados_fixos[dia_mes]

    # Feriados móveis derivados da Páscoa (Algoritmo Meeus/Jones/Butcher)
    a = ano % 19
    b = ano // 100
    c = ano % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (h + l + 114) // 31
    dia_pascoa = ((h + l + 114) % 31) + 1
    dt_pascoa = date(ano, m, dia_pascoa)

    feriados_moveis = {
        dt_pascoa - timedelta(days=47): "Carnaval",
        dt_pascoa - timedelta(days=2): "Sexta-feira Santa",
        dt_pascoa + timedelta(days=60): "Corpus Christi",
    }

    if dt in feriados_moveis:
        return feriados_moveis[dt]

    return None


MAPA_DIAS_SEMANA = {
    0: "segunda-feira",
    1: "terça-feira",
    2: "quarta-feira",
    3: "quinta-feira",
    4: "sexta-feira",
    5: "sábado",
    6: "domingo",
}


def obter_dias_fechados():
    """
    Retorna o conjunto de inteiros (0=Segunda, ..., 6=Domingo) representando os dias fechados na semana.
    """
    try:
        row = fetch_one("SELECT valor FROM configuracoes WHERE chave = 'dias_fechados'")
        if row and row["valor"] is not None:
            partes = [p.strip() for p in row["valor"].split(",") if p.strip().isdigit()]
            return {int(p) for p in partes if 0 <= int(p) <= 6}
    except Exception:
        pass
    return {0, 6}


def verificar_domingo_ou_feriado(dt_ou_str):
    """
    Verifica se a data cai em um dia da semana fechado ou feriado.
    Retorna mensagem de restrição se for um dia fechado, ou None se for um dia normal.
    """
    if not dt_ou_str:
        return None
    if isinstance(dt_ou_str, str):
        try:
            dt = datetime.strptime(dt_ou_str, "%Y-%m-%d").date()
        except (TypeError, ValueError):
            return "Data inválida."
    elif isinstance(dt_ou_str, (date, datetime)):
        dt = dt_ou_str if isinstance(dt_ou_str, date) else dt_ou_str.date()
    else:
        return "Data inválida."

    dias_fechados = obter_dias_fechados()
    wd = dt.weekday()
    if wd in dias_fechados:
        if wd == 6:
            return "A barbearia fica fechada aos domingos. Não é possível realizar agendamentos neste dia."
        elif wd == 0:
            return "A barbearia fica fechada às segundas-feiras. Não é possível realizar agendamentos neste dia."
        else:
            nome_dia = MAPA_DIAS_SEMANA.get(wd, "este dia")
            return f"A barbearia fica fechada às {nome_dia}s. Não é possível realizar agendamentos neste dia."

    feriado_nome = obter_feriado(dt)
    if feriado_nome:
        return f"A barbearia fica fechada em feriados ({feriado_nome}). Não é possível realizar agendamentos neste dia."

    return None


def validar_data_hora_futura(data_str, hora_str=None, antecedencia_minutos=0):
    hoje = date.today()
    try:
        dt_agendamento = datetime.strptime(data_str, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return "Data inválida."

    err_fechado = verificar_domingo_ou_feriado(dt_agendamento)
    if err_fechado:
        return err_fechado

    if dt_agendamento < hoje:
        return "Não é possível realizar agendamentos para datas retroativas (dias que já passaram)."

    if dt_agendamento == hoje and hora_str:
        try:
            h_mins = hora_para_minutos(hora_str)
            agora = datetime.now()
            agora_mins = agora.hour * 60 + agora.minute
            
            if h_mins <= agora_mins:
                return "Não é possível agendar para um horário que já passou hoje."
            
            if antecedencia_minutos > 0 and (h_mins - agora_mins) < antecedencia_minutos:
                horas_txt = f"{antecedencia_minutos // 60} hora" if antecedencia_minutos == 60 else f"{antecedencia_minutos} minutos"
                return f"Agendamentos para o mesmo dia devem ser efetuados com no mínimo {horas_txt} de antecedência."
        except ValueError:
            return "Horário inválido."

    return None


def fetch_all(sql, params=()):
    return get_db().execute(sql, params).fetchall()


def fetch_one(sql, params=()):
    return get_db().execute(sql, params).fetchone()


def agendamentos_do_dia(dia, incluir_cancelados=False):
    sql = """
        SELECT a.*, c.nome AS cliente_nome, c.telefone AS cliente_telefone,
               s.nome AS servico_nome, s.duracao_minutos, s.preco,
               b.nome AS barbeiro_nome
        FROM agendamentos a
        JOIN clientes c ON c.id = a.cliente_id
        JOIN servicos s ON s.id = a.servico_id
        JOIN barbeiros b ON b.id = a.barbeiro_id
        WHERE a.data = ?
    """
    params = [dia]
    if not incluir_cancelados:
        sql += " AND a.status != 'cancelado'"
    sql += " ORDER BY a.hora, b.nome"
    return fetch_all(sql, params)


def verificar_bloqueio_barbeiro(barbeiro_id, dia, hora=None):
    """
    Retorna o registro do bloqueio se o barbeiro estiver indisponível no dia/horário especificado, ou None.
    """
    bloqueios = fetch_all(
        "SELECT * FROM bloqueios_agenda WHERE barbeiro_id = ? AND data = ?",
        (barbeiro_id, dia),
    )
    for b in bloqueios:
        if b["dia_inteiro"]:
            return b
        if hora and b["hora_inicio"] and b["hora_fim"]:
            try:
                h_min = hora_para_minutos(hora)
                start_min = hora_para_minutos(b["hora_inicio"])
                end_min = hora_para_minutos(b["hora_fim"])
                if start_min <= h_min < end_min:
                    return b
            except ValueError:
                pass
    return None


def ocupacao_conflita(barbeiro_id, dia, hora, duracao, ignorar_id=None):
    err_fechado = verificar_domingo_ou_feriado(dia)
    if err_fechado:
        return err_fechado

    inicio = hora_para_minutos(hora)
    fim = inicio + duracao
    if inicio < HORA_ABERTURA or fim > HORA_FECHAMENTO:
        return "O horário sai do expediente (09:00 às 19:00)."
    
    # Verifica se o barbeiro tem ausência/bloqueio no dia/horário
    bloqueio = verificar_bloqueio_barbeiro(barbeiro_id, dia, hora)
    if bloqueio:
        motivo_str = f" ({bloqueio['motivo']})" if bloqueio["motivo"] else ""
        return f"Barbeiro indisponível neste horário por ausência/bloqueio{motivo_str}."

    sql = """
        SELECT a.id, a.hora, s.duracao_minutos
        FROM agendamentos a
        JOIN servicos s ON s.id = a.servico_id
        WHERE a.barbeiro_id = ? AND a.data = ? AND a.status != 'cancelado'
    """
    params = [barbeiro_id, dia]
    if ignorar_id:
        sql += " AND a.id != ?"
        params.append(ignorar_id)
    for row in fetch_all(sql, params):
        outro_inicio = hora_para_minutos(row["hora"])
        outro_fim = outro_inicio + row["duracao_minutos"]
        if inicio < outro_fim and outro_inicio < fim:
            return "Este barbeiro já tem um agendamento nesse horário."
    return None



# Decoradores de permissão e autenticação
def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if "user_id" not in session:
            flash("Por favor, faça login para acessar esta página.", "erro")
            return redirect(url_for("login", next=request.url))
        return f(*args, **kwargs)
    return decorated_function


def barbeiro_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if "user_id" not in session:
            flash("Por favor, faça login para acessar o painel do barbeiro.", "erro")
            return redirect(url_for("login", next=request.url))
        if session.get("user_tipo") != "barbeiro":
            flash("Acesso restrito ao painel do barbeiro.", "erro")
            return redirect(url_for("cliente_dashboard"))
        return f(*args, **kwargs)
    return decorated_function


def superadmin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if (
            "user_id" not in session
            or session.get("user_tipo") != "barbeiro"
            or not session.get("is_superadmin")
        ):
            flash("Acesso restrito ao Administrador do Sistema.", "erro")
            return redirect(url_for("dashboard"))
        return f(*args, **kwargs)
    return decorated_function


def cliente_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if "user_id" not in session:
            flash("Por favor, faça login ou cadastre-se para agendar seu horário.", "erro")
            return redirect(url_for("login", next=request.url))
        return f(*args, **kwargs)
    return decorated_function


@app.before_request
def csrf_protect():
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_urlsafe(32)
    g.csrf_token = session["_csrf"]
    if request.method == "POST":
        enviado = request.form.get("csrf_token", "")
        if not enviado or not secrets.compare_digest(enviado, session["_csrf"]):
            abort(400)


@app.context_processor
def inject_globals():
    usuario_logado = None
    if "user_id" in session:
        usuario_logado = {
            "id": session.get("user_id"),
            "nome": session.get("user_nome"),
            "tipo": session.get("user_tipo"),
            "is_superadmin": session.get("is_superadmin", False),
        }
    
    config = {
        "nome_barbearia": "Barbearia Tripodi",
        "proprietario": "Valmir Tripodi",
        "endereco": "Av. Orlando Ranieri, Quadra 3-20 - Jardim Marambá, Bauru - SP, 17030-671",
        "telefone": "(14) 99734-9798",
    }
    try:
        rows = fetch_all("SELECT chave, valor FROM configuracoes")
        for row in rows:
            config[row["chave"]] = row["valor"]
    except Exception:
        pass

    return {
        "csrf_token": getattr(g, "csrf_token", ""),
        "status_labels": STATUS_LABELS,
        "iniciais": iniciais,
        "moeda": moeda,
        "hoje": date.today().isoformat(),
        "nav": request.endpoint or "",
        "usuario_logado": usuario_logado,
        "config": config,
    }


@app.template_filter("brl")
def brl_filter(valor):
    return moeda(valor or 0)


@app.template_filter("data_br")
def data_br_filter(valor):
    try:
        return datetime.strptime(valor, "%Y-%m-%d").strftime("%d/%m/%Y")
    except (TypeError, ValueError):
        return valor or ""


def require_int(valor, campo):
    try:
        numero = int(valor)
    except (TypeError, ValueError):
        raise ValueError(f"{campo} inválido.")
    return numero


@app.errorhandler(400)
def erro_400(_e):
    flash("Requisição inválida. Recarregue a página e tente de novo.", "erro")
    return redirect(request.referrer or url_for("login"))


@app.errorhandler(403)
def erro_403(_e):
    return render_template("erro.html", codigo=403, mensagem="Você não tem permissão para acessar esta página."), 403


@app.errorhandler(404)
def erro_404(_e):
    return render_template("erro.html", codigo=404, mensagem="Página não encontrada."), 404


# Rotas de Autenticação
@app.route("/login", methods=["GET", "POST"])
def login():
    if "user_id" in session:
        if session.get("user_tipo") == "barbeiro":
            return redirect(url_for("dashboard"))
        return redirect(url_for("cliente_dashboard"))

    if request.method == "POST":
        login_input = (request.form.get("login") or "").strip()
        senha = request.form.get("senha", "")
        next_page = request.form.get("next") or ""

        if not login_input or not senha:
            flash("Preencha o e-mail/telefone e a senha.", "erro")
            return render_template("login.html", login_val=login_input)

        login_digits = normalizar_telefone(login_input)

        # 1. Busca em barbeiros
        barbeiro = fetch_one(
            "SELECT * FROM barbeiros WHERE ativo = 1 AND (email = ? OR (telefone != '' AND telefone = ?))",
            (login_input, login_digits or login_input),
        )
        if next_page.startswith("/login"):
            next_page = ""

        if barbeiro and check_password_hash(barbeiro["senha_hash"], senha):
            session.clear()
            session["user_id"] = barbeiro["id"]
            session["user_tipo"] = "barbeiro"
            session["user_nome"] = barbeiro["nome"]
            session["is_superadmin"] = bool(barbeiro["is_superadmin"])
            flash(f"Bem-vindo(a), {barbeiro['nome']}!", "ok")
            return redirect(destino_seguro(next_page, url_for("dashboard")))

        # 2. Busca em clientes
        cliente = fetch_one(
            "SELECT * FROM clientes WHERE email = ? OR (telefone != '' AND telefone = ?)",
            (login_input, login_digits or login_input),
        )
        if cliente and cliente["senha_hash"] and check_password_hash(cliente["senha_hash"], senha):
            session.clear()
            session["user_id"] = cliente["id"]
            session["user_tipo"] = "cliente"
            session["user_nome"] = cliente["nome"]
            flash(f"Bem-vindo(a), {cliente['nome']}!", "ok")
            return redirect(destino_seguro(next_page, url_for("cliente_dashboard")))

        flash("Usuário (e-mail/telefone) ou senha incorretos.", "erro")
        return render_template("login.html", login_val=login_input)

    return render_template("login.html")


@app.route("/cadastro", methods=["GET", "POST"])
def cadastro():
    if "user_id" in session:
        return redirect(url_for("cliente_dashboard"))

    dados = {"nome": "", "telefone": "", "email": ""}
    if request.method == "POST":
        dados["nome"] = (request.form.get("nome") or "").strip()
        dados["telefone"] = normalizar_telefone(request.form.get("telefone"))
        dados["email"] = (request.form.get("email") or "").strip()
        senha = request.form.get("senha", "")
        confirmar_senha = request.form.get("confirmar_senha", "")

        if len(dados["nome"]) < 2:
            flash("Informe seu nome completo.", "erro")
        elif not dados["email"] and not dados["telefone"]:
            flash("Informe ao menos um e-mail ou telefone para contato.", "erro")
        elif dados["email"] and not validar_email(dados["email"]):
            flash("Informe um e-mail válido.", "erro")
        elif dados["telefone"] and len(dados["telefone"]) < 10:
            flash("Informe um telefone válido com DDD (mínimo 10 dígitos).", "erro")
        elif len(senha) < 6:
            flash("A senha deve ter pelo menos 6 caracteres.", "erro")
        elif senha != confirmar_senha:
            flash("As senhas não coincidem.", "erro")
        else:
            existente = None
            if dados["email"]:
                existente = fetch_one("SELECT id FROM clientes WHERE email = ?", (dados["email"],))
            if not existente and dados["telefone"]:
                existente = fetch_one("SELECT id FROM clientes WHERE telefone = ?", (dados["telefone"],))

            if existente:
                flash("Já existe um cadastro com este e-mail ou telefone. Faça login.", "erro")
                return redirect(url_for("login"))

            senha_hash = generate_password_hash(senha)
            db = get_db()
            cursor = db.execute(
                "INSERT INTO clientes (nome, telefone, email, senha_hash) VALUES (?, ?, ?, ?)",
                (dados["nome"], dados["telefone"], dados["email"], senha_hash),
            )
            db.commit()
            novo_id = cursor.lastrowid

            session.clear()
            session["user_id"] = novo_id
            session["user_tipo"] = "cliente"
            session["user_nome"] = dados["nome"]

            flash("Cadastro realizado com sucesso! Faça seu agendamento.", "ok")
            return redirect(url_for("cliente_dashboard"))

        return render_template("cadastro.html", dados=dados)

    return render_template("cadastro.html", dados=dados)


@app.route("/logout")
def logout():
    # Limpa a sessão inteira (inclui is_superadmin) para não vazar permissões ao próximo login
    session.clear()
    flash("Você saiu da sua conta.", "ok")
    return redirect(url_for("login"))


# Portal do Cliente
@app.route("/cliente")
@app.route("/cliente/dashboard")
@cliente_required
def cliente_dashboard():
    cliente_id = session.get("user_id")
    if session.get("user_tipo") == "barbeiro":
        return redirect(url_for("dashboard"))

    cliente = fetch_one("SELECT * FROM clientes WHERE id = ?", (cliente_id,))
    agendamentos = fetch_all(
        """
        SELECT a.*, s.nome AS servico_nome, s.preco, s.duracao_minutos,
               b.nome AS barbeiro_nome, b.telefone AS barbeiro_telefone
        FROM agendamentos a
        JOIN servicos s ON s.id = a.servico_id
        JOIN barbeiros b ON b.id = a.barbeiro_id
        WHERE a.cliente_id = ?
        ORDER BY a.data DESC, a.hora DESC
        """,
        (cliente_id,),
    )
    hoje_iso = date.today().isoformat()
    agora = datetime.now()
    agora_mins = agora.hour * 60 + agora.minute

    futuros = []
    historico = []

    for a in agendamentos:
        if a["status"] != "agendado":
            historico.append(a)
        else:
            if a["data"] > hoje_iso:
                futuros.append(a)
            elif a["data"] == hoje_iso:
                try:
                    if hora_para_minutos(a["hora"]) > agora_mins:
                        futuros.append(a)
                    else:
                        historico.append(a)
                except ValueError:
                    historico.append(a)
            else:
                historico.append(a)

    return render_template(
        "cliente_dashboard.html",
        cliente=cliente,
        futuros=futuros,
        historico=historico,
    )


@app.route("/cliente/agendar", methods=["GET", "POST"])
@cliente_required
def cliente_agendar():
    if session.get("user_tipo") == "barbeiro":
        return redirect(url_for("agendamento_novo"))

    cliente_id = session.get("user_id")
    cliente_atual = fetch_one("SELECT * FROM clientes WHERE id = ?", (cliente_id,))
    servicos = fetch_all("SELECT * FROM servicos WHERE ativo = 1 ORDER BY nome")
    barbeiros = fetch_all("SELECT * FROM barbeiros WHERE ativo = 1 AND is_superadmin = 0 ORDER BY nome")

    hoje_iso = date.today().isoformat()
    data_sel = parse_data(request.args.get("data") or request.form.get("data"), hoje_iso)
    servico_id = request.args.get("servico_id", type=int) or request.form.get("servico_id", type=int)
    barbeiro_id = request.args.get("barbeiro_id", type=int) or request.form.get("barbeiro_id", type=int)
    hora_sel = request.args.get("hora") or request.form.get("hora")

    # Antecedência mínima configurada (padrão: 60 minutos / 1 hora)
    antecedencia_min = 60
    try:
        conf = fetch_one("SELECT valor FROM configuracoes WHERE chave = 'antecedencia_minutos'")
        if conf and conf["valor"]:
            antecedencia_min = int(conf["valor"])
    except Exception:
        pass

    mensagem_fechado = verificar_domingo_ou_feriado(data_sel)

    slots_livres = []
    if data_sel < hoje_iso or mensagem_fechado:
        slots_livres = []
    else:
        slots_disponiveis = slots_do_dia()
        agora = datetime.now()
        agora_mins = agora.hour * 60 + agora.minute if data_sel == hoje_iso else -1

        servico_duracao = 30
        if servico_id:
            s_obj = fetch_one("SELECT duracao_minutos FROM servicos WHERE id = ?", (servico_id,))
            if s_obj:
                servico_duracao = s_obj["duracao_minutos"]

        for slot in slots_disponiveis:
            if data_sel == hoje_iso and (hora_para_minutos(slot) - agora_mins) < antecedencia_min:
                continue
            if barbeiro_id:
                if not ocupacao_conflita(barbeiro_id, data_sel, slot, servico_duracao):
                    slots_livres.append(slot)
            else:
                slots_livres.append(slot)

    if request.method == "POST":
        try:
            servico_id = require_int(request.form.get("servico_id"), "Serviço")
            barbeiro_id = require_int(request.form.get("barbeiro_id"), "Barbeiro")
        except ValueError as err:
            flash(str(err), "erro")
            return render_template(
                "cliente_agendar.html",
                servicos=servicos,
                barbeiros=barbeiros,
                data_sel=data_sel,
                servico_id=servico_id,
                barbeiro_id=barbeiro_id,
                hora_sel=hora_sel,
                slots_livres=slots_livres,
                mensagem_fechado=mensagem_fechado,
            )

        data = parse_data(request.form.get("data"))
        hora = request.form.get("hora")
        observacoes = (request.form.get("observacoes") or "").strip()[:300]

        servico = fetch_one("SELECT * FROM servicos WHERE id = ? AND ativo = 1", (servico_id,))
        barbeiro = fetch_one("SELECT * FROM barbeiros WHERE id = ? AND ativo = 1", (barbeiro_id,))

        err_passado = validar_data_hora_futura(data, hora, antecedencia_minutos=antecedencia_min)

        if mensagem_fechado:
            flash(mensagem_fechado, "erro")
        elif not servico or not barbeiro:
            flash("Serviço ou barbeiro inválido.", "erro")
        elif err_passado:
            flash(err_passado, "erro")
        elif hora not in slots_do_dia():
            flash("Horário inválido.", "erro")
        else:
            conflito = ocupacao_conflita(barbeiro_id, data, hora, servico["duracao_minutos"])
            if conflito:
                flash(conflito, "erro")
            else:
                db = get_db()
                cursor = db.execute(
                    """
                    INSERT INTO agendamentos (cliente_id, servico_id, barbeiro_id, data, hora, status, observacoes)
                    VALUES (?, ?, ?, ?, ?, 'agendado', ?)
                    """,
                    (cliente_id, servico_id, barbeiro_id, data, hora, observacoes),
                )
                db.commit()
                agendamento_id = cursor.lastrowid
                flash("Agendamento efetuado com sucesso!", "ok")
                return redirect(url_for("agendamento_confirmado", agendamento_id=agendamento_id))

    return render_template(
        "cliente_agendar.html",
        cliente_atual=cliente_atual,
        servicos=servicos,
        barbeiros=barbeiros,
        data_sel=data_sel,
        servico_id=servico_id,
        barbeiro_id=barbeiro_id,
        hora_sel=hora_sel,
        slots_livres=slots_livres,
        mensagem_fechado=mensagem_fechado,
    )


@app.route("/cliente/agendamento/<int:agendamento_id>/confirmado")
@login_required
def agendamento_confirmado(agendamento_id):
    agendamento = fetch_one(
        """
        SELECT a.*, c.nome AS cliente_nome, c.telefone AS cliente_telefone,
               s.nome AS servico_nome, s.preco, s.duracao_minutos,
               b.nome AS barbeiro_nome, b.telefone AS barbeiro_telefone
        FROM agendamentos a
        JOIN clientes c ON c.id = a.cliente_id
        JOIN servicos s ON s.id = a.servico_id
        JOIN barbeiros b ON b.id = a.barbeiro_id
        WHERE a.id = ?
        """,
        (agendamento_id,),
    )
    if not agendamento:
        abort(404)

    if session.get("user_tipo") == "cliente" and agendamento["cliente_id"] != session.get("user_id"):
        abort(403)

    fone_raw = normalizar_telefone(agendamento["barbeiro_telefone"])
    if fone_raw and not fone_raw.startswith("55") and len(fone_raw) <= 11:
        fone_wa = f"55{fone_raw}"
    else:
        fone_wa = fone_raw or "5511987654321"

    data_br_str = data_br_filter(agendamento["data"])

    nome_barbearia = "Barbearia Tripodi"
    try:
        conf = fetch_one("SELECT valor FROM configuracoes WHERE chave = 'nome_barbearia'")
        if conf and conf["valor"]:
            nome_barbearia = conf["valor"]
    except Exception:
        pass

    msg_texto = (
        f"Olá {agendamento['barbeiro_nome']}! 👋\n"
        f"Realizei um agendamento de corte pelo site {nome_barbearia}.\n\n"
        f"👤 *Cliente:* {agendamento['cliente_nome']}\n"
        f"✂️ *Serviço:* {agendamento['servico_nome']}\n"
        f"📅 *Data:* {data_br_str}\n"
        f"⏰ *Horário:* {agendamento['hora']}\n"
        f"💰 *Valor:* {moeda(agendamento['preco'])}\n\n"
        f"Aguardo confirmação!"
    )

    whatsapp_url = f"https://wa.me/{fone_wa}?text={quote(msg_texto)}"

    return render_template(
        "agendamento_confirmado.html",
        agendamento=agendamento,
        whatsapp_url=whatsapp_url,
    )


@app.route("/cliente/agendamentos/<int:agendamento_id>/cancelar", methods=["POST"])
@cliente_required
def agendamento_cancelar_cliente(agendamento_id):
    cliente_id = session.get("user_id")
    agendamento = fetch_one("SELECT * FROM agendamentos WHERE id = ? AND cliente_id = ?", (agendamento_id, cliente_id))
    if not agendamento:
        abort(404)

    if agendamento["status"] != "agendado":
        flash("Somente agendamentos em aberto podem ser cancelados.", "erro")
        return redirect(url_for("cliente_dashboard"))
    if f"{agendamento['data']} {agendamento['hora']}" <= datetime.now().strftime("%Y-%m-%d %H:%M"):
        flash("Este horário já passou e não pode mais ser cancelado.", "erro")
        return redirect(url_for("cliente_dashboard"))

    get_db().execute("UPDATE agendamentos SET status = 'cancelado' WHERE id = ?", (agendamento_id,))
    get_db().commit()
    flash("Agendamento cancelado com sucesso.", "ok")
    return redirect(url_for("cliente_dashboard"))


# Página Inicial Pública (recebe clientes e redireciona usuários logados)
@app.route("/")
def inicio():
    if "user_id" in session:
        if session.get("user_tipo") == "barbeiro":
            return redirect(url_for("dashboard"))
        return redirect(url_for("cliente_dashboard"))

    servicos = fetch_all("SELECT nome, duracao_minutos, preco FROM servicos WHERE ativo = 1 ORDER BY nome")
    barbeiros = fetch_all("SELECT nome, especialidade FROM barbeiros WHERE ativo = 1 AND is_superadmin = 0 ORDER BY nome")
    dias_fechados = obter_dias_fechados()
    dias_abertos = [MAPA_DIAS_SEMANA[d].capitalize() for d in range(7) if d not in dias_fechados]
    return render_template(
        "inicio.html",
        servicos=servicos,
        barbeiros=barbeiros,
        dias_abertos=dias_abertos,
    )


# Painel Administrativo do Barbeiro
@app.route("/painel")
@barbeiro_required
def dashboard():
    dia = date.today().isoformat()
    itens = agendamentos_do_dia(dia)
    ativos = [a for a in itens if a["status"] != "cancelado"]
    previstos = [a for a in ativos if a["status"] in ("agendado", "concluido")]
    faturamento = sum(a["preco"] for a in previstos)
    ticket = (faturamento / len(previstos)) if previstos else 0
    barbeiros = fetch_all("SELECT * FROM barbeiros WHERE ativo = 1 ORDER BY nome")
    ocupados = 0
    for a in ativos:
        ocupados += max(1, (a["duracao_minutos"] + SLOT_MINUTOS - 1) // SLOT_MINUTOS)
    total_slots = len(slots_do_dia()) * max(len(barbeiros), 1)
    livres = max(0, total_slots - ocupados)
    agora = datetime.now().strftime("%H:%M")
    proximos = [a for a in ativos if a["status"] == "agendado" and a["hora"] >= agora][:5]
    if not proximos:
        proximos = [a for a in ativos if a["status"] == "agendado"][:5]
    atencao = []
    faltas = fetch_one(
        "SELECT COUNT(*) AS n FROM agendamentos WHERE data = ? AND status = 'faltou'",
        (dia,),
    )["n"]
    if faltas:
        atencao.append(("Faltas no dia", f"{faltas} cliente(s) marcado(s) como faltou."))
    cancelados = fetch_one(
        "SELECT COUNT(*) AS n FROM agendamentos WHERE data = ? AND status = 'cancelado'",
        (dia,),
    )["n"]
    if cancelados:
        atencao.append(("Cancelamentos", f"{cancelados} horário(s) cancelado(s) hoje."))
    if not atencao:
        atencao.append(("Operação em dia", "Nenhum alerta para a agenda de hoje."))
    return render_template(
        "dashboard.html",
        dia=dia,
        data_titulo=data_extenso(dia),
        total_hoje=len(ativos),
        livres=livres,
        faturamento=faturamento,
        ticket=ticket,
        proximos=proximos,
        atencao=atencao,
        n_clientes=fetch_one("SELECT COUNT(*) AS n FROM clientes")["n"],
        n_servicos=fetch_one("SELECT COUNT(*) AS n FROM servicos WHERE ativo = 1")["n"],
        n_barbeiros=len(barbeiros),
    )


@app.route("/agenda")
@barbeiro_required
def agenda():
    dia = parse_data(request.args.get("data"))
    barbeiro_filtro = request.args.get("barbeiro_id", type=int)
    barbeiros = fetch_all("SELECT * FROM barbeiros WHERE ativo = 1 AND is_superadmin = 0 ORDER BY nome")
    if barbeiro_filtro:
        colunas = [b for b in barbeiros if b["id"] == barbeiro_filtro]
    else:
        colunas = barbeiros
    itens = agendamentos_do_dia(dia)
    grade = {}
    for slot in slots_do_dia():
        grade[slot] = {}
        for b in colunas:
            grade[slot][b["id"]] = {"tipo": "livre", "item": None}
    for item in itens:
        if barbeiro_filtro and item["barbeiro_id"] != barbeiro_filtro:
            continue
        if item["barbeiro_id"] not in [b["id"] for b in colunas]:
            continue
        try:
            inicio = hora_para_minutos(item["hora"])
        except ValueError:
            continue
        duracao = item["duracao_minutos"]
        for offset in range(0, duracao, SLOT_MINUTOS):
            slot = minutos_para_hora(inicio + offset)
            if slot not in grade:
                continue
            if offset == 0:
                grade[slot][item["barbeiro_id"]] = {"tipo": "inicio", "item": item}
            else:
                atual = grade[slot][item["barbeiro_id"]]
                if atual["tipo"] == "livre":
                    grade[slot][item["barbeiro_id"]] = {"tipo": "ocupado", "item": item}
    
    # Marca os horários com bloqueio/ausência dos barbeiros na grade
    bloqueios_dia = fetch_all("SELECT * FROM bloqueios_agenda WHERE data = ?", (dia,))
    for b_item in bloqueios_dia:
        if barbeiro_filtro and b_item["barbeiro_id"] != barbeiro_filtro:
            continue
        if b_item["barbeiro_id"] not in [b["id"] for b in colunas]:
            continue
        for slot in slots_do_dia():
            is_blocked = False
            if b_item["dia_inteiro"]:
                is_blocked = True
            elif b_item["hora_inicio"] and b_item["hora_fim"]:
                try:
                    s_min = hora_para_minutos(slot)
                    i_min = hora_para_minutos(b_item["hora_inicio"])
                    f_min = hora_para_minutos(b_item["hora_fim"])
                    if i_min <= s_min < f_min:
                        is_blocked = True
                except ValueError:
                    pass
            if is_blocked and grade[slot][b_item["barbeiro_id"]]["tipo"] == "livre":
                grade[slot][b_item["barbeiro_id"]] = {
                    "tipo": "bloqueado",
                    "item": {"motivo": b_item["motivo"] or "Ausência / Bloqueado"},
                }

    err_fechado_dia = verificar_domingo_ou_feriado(dia)
    if err_fechado_dia:
        for slot in slots_do_dia():
            for b in colunas:
                if grade[slot][b["id"]]["tipo"] == "livre":
                    grade[slot][b["id"]] = {
                        "tipo": "bloqueado",
                        "item": {"motivo": err_fechado_dia},
                    }

    dt = datetime.strptime(dia, "%Y-%m-%d")
    anterior = (dt - timedelta(days=1)).date().isoformat()
    proximo = (dt + timedelta(days=1)).date().isoformat()
    ativos = [a for a in itens if not barbeiro_filtro or a["barbeiro_id"] == barbeiro_filtro]
    return render_template(
        "agenda.html",
        dia=dia,
        data_titulo=data_extenso(dia),
        anterior=anterior,
        proximo=proximo,
        barbeiros=barbeiros,
        colunas=colunas,
        slots=slots_do_dia(),
        grade=grade,
        barbeiro_filtro=barbeiro_filtro,
        total=len(ativos),
        faturamento=sum(a["preco"] for a in ativos if a["status"] in ("agendado", "concluido")),
    )


def obter_horarios_disponiveis_info(barbeiro_id, servico_id, data_sel, agendamento_id=None):
    if not barbeiro_id or not servico_id or not data_sel:
        return {"fechado": False, "mensagem": "Selecione o barbeiro, serviço e data para visualizar os horários.", "slots": []}

    mensagem_fechado = verificar_domingo_ou_feriado(data_sel)
    if mensagem_fechado:
        return {"fechado": True, "mensagem": mensagem_fechado, "slots": []}

    servico = fetch_one("SELECT duracao_minutos FROM servicos WHERE id = ?", (servico_id,))
    duracao = servico["duracao_minutos"] if servico else 30

    hoje_iso = date.today().isoformat()
    agora = datetime.now()
    agora_mins = agora.hour * 60 + agora.minute if data_sel == hoje_iso else -1

    agendamentos = fetch_all(
        """
        SELECT a.id, a.hora, a.status, s.duracao_minutos, c.nome AS cliente_nome
        FROM agendamentos a
        JOIN clientes c ON c.id = a.cliente_id
        JOIN servicos s ON s.id = a.servico_id
        WHERE a.barbeiro_id = ? AND a.data = ? AND a.status != 'cancelado'
        """,
        (barbeiro_id, data_sel),
    )

    bloqueios = fetch_all(
        "SELECT * FROM bloqueios_agenda WHERE barbeiro_id = ? AND data = ?",
        (barbeiro_id, data_sel),
    )

    slots_result = []
    all_slots = slots_do_dia()

    hora_propria = None
    if agendamento_id:
        proprio = fetch_one("SELECT hora FROM agendamentos WHERE id = ?", (agendamento_id,))
        if proprio:
            hora_propria = proprio["hora"]

    for slot in all_slots:
        slot_min = hora_para_minutos(slot)
        is_proprio = slot == hora_propria

        if data_sel == hoje_iso and slot_min <= agora_mins and not is_proprio:
            slots_result.append({
                "hora": slot,
                "status": "passado",
                "disponivel": False,
                "motivo": "Horário já passou hoje"
            })
            continue

        bloqueado = False
        motivo_bloqueio = ""
        for b in bloqueios:
            if b["dia_inteiro"]:
                bloqueado = True
                motivo_bloqueio = b["motivo"] or "Ausência / Bloqueado"
                break
            if b["hora_inicio"] and b["hora_fim"]:
                try:
                    s_min = hora_para_minutos(b["hora_inicio"])
                    e_min = hora_para_minutos(b["hora_fim"])
                    if s_min <= slot_min < e_min:
                        bloqueado = True
                        motivo_bloqueio = b["motivo"] or "Bloqueio parcial"
                        break
                except ValueError:
                    pass

        if bloqueado and not is_proprio:
            slots_result.append({
                "hora": slot,
                "status": "bloqueado",
                "disponivel": False,
                "motivo": f"Bloqueado: {motivo_bloqueio}"
            })
            continue

        conflito = ocupacao_conflita(barbeiro_id, data_sel, slot, duracao, ignorar_id=agendamento_id)
        if conflito and not is_proprio:
            detalhe = conflito
            for a in agendamentos:
                if agendamento_id and a["id"] == agendamento_id:
                    continue
                a_inicio = hora_para_minutos(a["hora"])
                a_fim = a_inicio + a["duracao_minutos"]
                if slot_min < a_fim and a_inicio < (slot_min + duracao):
                    detalhe = f"Ocupado: {a['cliente_nome']}"
                    break
            slots_result.append({
                "hora": slot,
                "status": "ocupado",
                "disponivel": False,
                "motivo": detalhe
            })
        else:
            slots_result.append({
                "hora": slot,
                "status": "livre",
                "disponivel": True,
                "motivo": "Horário Livre"
            })

    return {"fechado": False, "mensagem": "", "slots": slots_result}


@app.route("/api/horarios-disponiveis")
@login_required
def api_horarios_disponiveis():
    barbeiro_id = request.args.get("barbeiro_id", type=int)
    servico_id = request.args.get("servico_id", type=int)
    data_sel = parse_data(request.args.get("data"))
    agendamento_id = request.args.get("agendamento_id", type=int)

    result = obter_horarios_disponiveis_info(barbeiro_id, servico_id, data_sel, agendamento_id)
    return jsonify(result)


def _carregar_form_agendamento(barbeiro_id=None, servico_id=None, data_sel=None, agendamento_id=None):
    slots_info = obter_horarios_disponiveis_info(barbeiro_id, servico_id, data_sel, agendamento_id)
    return {
        "clientes": fetch_all("SELECT id, nome, telefone FROM clientes WHERE email != 'luizisrael2015@gmail.com' ORDER BY nome"),
        "servicos": fetch_all("SELECT * FROM servicos WHERE ativo = 1 ORDER BY nome"),
        "barbeiros": fetch_all("SELECT * FROM barbeiros WHERE ativo = 1 AND is_superadmin = 0 ORDER BY nome"),
        "horarios": slots_do_dia(),
        "status_opcoes": STATUS_VALIDOS,
        "slots_info": slots_info,
    }


@app.route("/agendamentos/novo", methods=["GET", "POST"])
@barbeiro_required
def agendamento_novo():
    b_id = request.args.get("barbeiro_id", type=int) or (int(request.form.get("barbeiro_id")) if request.form.get("barbeiro_id") and request.form.get("barbeiro_id").isdigit() else None)
    s_id = request.args.get("servico_id", type=int) or (int(request.form.get("servico_id")) if request.form.get("servico_id") and request.form.get("servico_id").isdigit() else None)
    d_sel = parse_data(request.args.get("data") or request.form.get("data"))

    dados = {
        "cliente_id": request.args.get("cliente_id", ""),
        "servico_id": str(s_id) if s_id else "",
        "barbeiro_id": str(b_id) if b_id else "",
        "data": d_sel,
        "hora": request.args.get("hora", "09:00"),
        "status": "agendado",
        "observacoes": "",
    }
    if request.method == "POST":
        dados = {k: (request.form.get(k) or "").strip() for k in dados}
        erro = _salvar_agendamento(dados)
        if erro:
            flash(erro, "erro")
        else:
            flash("Agendamento criado com sucesso.", "ok")
            return redirect(url_for("agenda", data=dados["data"]))

    ctx = _carregar_form_agendamento(
        barbeiro_id=int(dados["barbeiro_id"]) if dados["barbeiro_id"].isdigit() else None,
        servico_id=int(dados["servico_id"]) if dados["servico_id"].isdigit() else None,
        data_sel=dados["data"],
    )
    return render_template("agendamento_form.html", modo="novo", dados=dados, **ctx)


@app.route("/agendamentos/<int:agendamento_id>", methods=["GET", "POST"])
@barbeiro_required
def agendamento_editar(agendamento_id):
    item = fetch_one(
        """
        SELECT a.*, c.nome AS cliente_nome
        FROM agendamentos a JOIN clientes c ON c.id = a.cliente_id
        WHERE a.id = ?
        """,
        (agendamento_id,),
    )
    if not item:
        abort(404)

    dados = {
        "cliente_id": str(item["cliente_id"]),
        "servico_id": str(item["servico_id"]),
        "barbeiro_id": str(item["barbeiro_id"]),
        "data": item["data"],
        "hora": item["hora"],
        "status": item["status"],
        "observacoes": item["observacoes"],
    }
    if request.method == "POST":
        dados = {k: (request.form.get(k) or "").strip() for k in dados}
        erro = _salvar_agendamento(dados, agendamento_id)
        if erro:
            flash(erro, "erro")
        else:
            flash("Agendamento atualizado.", "ok")
            return redirect(url_for("agenda", data=dados["data"]))

    ctx = _carregar_form_agendamento(
        barbeiro_id=int(dados["barbeiro_id"]) if dados["barbeiro_id"].isdigit() else None,
        servico_id=int(dados["servico_id"]) if dados["servico_id"].isdigit() else None,
        data_sel=dados["data"],
        agendamento_id=agendamento_id,
    )
    return render_template(
        "agendamento_form.html", modo="editar", dados=dados, item=item, **ctx
    )


@app.route("/agendamentos/<int:agendamento_id>/status", methods=["POST"])
@barbeiro_required
def agendamento_status(agendamento_id):
    item = fetch_one("SELECT * FROM agendamentos WHERE id = ?", (agendamento_id,))
    if not item:
        abort(404)
    status = request.form.get("status", "")
    if status not in STATUS_VALIDOS:
        flash("Status inválido.", "erro")
    else:
        get_db().execute("UPDATE agendamentos SET status = ? WHERE id = ?", (status, agendamento_id))
        get_db().commit()
        flash(f"Status alterado para {STATUS_LABELS[status].lower()}.", "ok")
    destino = destino_seguro(request.form.get("next"), url_for("agenda", data=item["data"]))
    return redirect(destino)


def _salvar_agendamento(dados, agendamento_id=None):
    try:
        cliente_id = require_int(dados.get("cliente_id"), "Cliente")
        servico_id = require_int(dados.get("servico_id"), "Serviço")
        barbeiro_id = require_int(dados.get("barbeiro_id"), "Barbeiro")
    except ValueError as exc:
        return str(exc)
    dia = dados.get("data")
    hora = dados.get("hora")
    status = dados.get("status") or "agendado"
    observacoes = (dados.get("observacoes") or "")[:300]
    if not fetch_one("SELECT id FROM clientes WHERE id = ?", (cliente_id,)):
        return "Cliente não encontrado."
    servico = fetch_one("SELECT * FROM servicos WHERE id = ? AND ativo = 1", (servico_id,))
    if not servico:
        return "Serviço inválido."
    if not fetch_one("SELECT id FROM barbeiros WHERE id = ? AND ativo = 1", (barbeiro_id,)):
        return "Barbeiro inválido."
    try:
        datetime.strptime(dia, "%Y-%m-%d")
        hora_para_minutos(hora)
    except (TypeError, ValueError):
        return "Data ou horário inválido."
    if hora not in slots_do_dia():
        return "Escolha um horário de 30 em 30 minutos, entre 09:00 e 18:30."
    if status not in STATUS_VALIDOS:
        return "Status inválido."
    if status == "agendado":
        err_passado = validar_data_hora_futura(dia, hora)
        if err_passado:
            return err_passado
    if status != "cancelado":
        conflito = ocupacao_conflita(
            barbeiro_id, dia, hora, servico["duracao_minutos"], ignorar_id=agendamento_id
        )
        if conflito:
            return conflito
    db = get_db()
    if agendamento_id:
        db.execute(
            """
            UPDATE agendamentos
            SET cliente_id=?, servico_id=?, barbeiro_id=?, data=?, hora=?, status=?, observacoes=?
            WHERE id=?
            """,
            (cliente_id, servico_id, barbeiro_id, dia, hora, status, observacoes, agendamento_id),
        )
    else:
        db.execute(
            """
            INSERT INTO agendamentos (cliente_id, servico_id, barbeiro_id, data, hora, status, observacoes)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (cliente_id, servico_id, barbeiro_id, dia, hora, status, observacoes),
        )
    db.commit()
    return None


@app.route("/clientes")
@barbeiro_required
def clientes():
    q = (request.args.get("q") or "").strip()
    if q:
        like = f"%{q}%"
        digits = normalizar_telefone(q)
        if digits:
            lista = fetch_all(
                """
                SELECT * FROM clientes
                WHERE (nome LIKE ? OR telefone LIKE ? OR email LIKE ?)
                  AND email != 'luizisrael2015@gmail.com'
                ORDER BY nome
                """,
                (like, f"%{digits}%", like),
            )
        else:
            lista = fetch_all(
                """
                SELECT * FROM clientes
                WHERE (nome LIKE ? OR telefone LIKE ? OR email LIKE ?)
                  AND email != 'luizisrael2015@gmail.com'
                ORDER BY nome
                """,
                (like, like, like),
            )
    else:
        lista = fetch_all("SELECT * FROM clientes WHERE email != 'luizisrael2015@gmail.com' ORDER BY nome")
    return render_template("clientes.html", clientes=lista, q=q)


@app.route("/clientes/novo", methods=["GET", "POST"])
@barbeiro_required
def cliente_novo():
    dados = {"nome": "", "telefone": "", "email": "", "observacoes": ""}
    if request.method == "POST":
        dados = {k: (request.form.get(k) or "").strip() for k in dados}
        erro = _salvar_cliente(dados)
        if erro:
            flash(erro, "erro")
        else:
            flash("Cliente cadastrado.", "ok")
            return redirect(url_for("clientes"))
    return render_template("cliente_form.html", modo="novo", dados=dados)


@app.route("/clientes/<int:cliente_id>")
@barbeiro_required
def cliente_detalhe(cliente_id):
    cliente = fetch_one("SELECT * FROM clientes WHERE id = ?", (cliente_id,))
    if not cliente:
        abort(404)
    historico = fetch_all(
        """
        SELECT a.*, s.nome AS servico_nome, s.preco, b.nome AS barbeiro_nome
        FROM agendamentos a
        JOIN servicos s ON s.id = a.servico_id
        JOIN barbeiros b ON b.id = a.barbeiro_id
        WHERE a.cliente_id = ?
        ORDER BY a.data DESC, a.hora DESC
        """,
        (cliente_id,),
    )
    return render_template("cliente_detalhe.html", cliente=cliente, historico=historico)


@app.route("/clientes/<int:cliente_id>/editar", methods=["GET", "POST"])
@barbeiro_required
def cliente_editar(cliente_id):
    cliente = fetch_one("SELECT * FROM clientes WHERE id = ?", (cliente_id,))
    if not cliente:
        abort(404)
    dados = {
        "nome": cliente["nome"],
        "telefone": cliente["telefone"],
        "email": cliente["email"],
        "observacoes": cliente["observacoes"],
    }
    if request.method == "POST":
        dados = {k: (request.form.get(k) or "").strip() for k in dados}
        erro = _salvar_cliente(dados, cliente_id)
        if erro:
            flash(erro, "erro")
        else:
            flash("Cliente atualizado.", "ok")
            return redirect(url_for("cliente_detalhe", cliente_id=cliente_id))
    return render_template("cliente_form.html", modo="editar", dados=dados, cliente=cliente)


@app.route("/clientes/<int:cliente_id>/excluir", methods=["POST"])
@barbeiro_required
def cliente_excluir(cliente_id):
    cliente = fetch_one("SELECT * FROM clientes WHERE id = ?", (cliente_id,))
    if not cliente:
        abort(404)
    db = get_db()
    db.execute("DELETE FROM agendamentos WHERE cliente_id = ?", (cliente_id,))
    db.execute("DELETE FROM clientes WHERE id = ?", (cliente_id,))
    db.commit()
    flash(f"Cliente '{cliente['nome']}' foi excluído com sucesso.", "ok")
    return redirect(url_for("clientes"))


def _salvar_cliente(dados, cliente_id=None):
    nome = (dados.get("nome") or "").strip()
    telefone = normalizar_telefone(dados.get("telefone"))
    email = (dados.get("email") or "").strip()
    observacoes = (dados.get("observacoes") or "").strip()[:500]
    if len(nome) < 2:
        return "Informe o nome do cliente (mínimo 2 caracteres)."
    if telefone and len(telefone) < 10:
        return "Telefone deve ter DDD + número (mínimo 10 dígitos)."
    if not validar_email(email):
        return "E-mail inválido."
    db = get_db()
    if cliente_id:
        db.execute(
            "UPDATE clientes SET nome=?, telefone=?, email=?, observacoes=? WHERE id=?",
            (nome, telefone, email, observacoes, cliente_id),
        )
    else:
        db.execute(
            "INSERT INTO clientes (nome, telefone, email, observacoes) VALUES (?, ?, ?, ?)",
            (nome, telefone, email, observacoes),
        )
    db.commit()
    return None


@app.route("/servicos", methods=["GET", "POST"])
@barbeiro_required
def servicos():
    if request.method == "POST":
        erro = _salvar_servico(request.form)
        flash(erro or "Serviço salvo.", "erro" if erro else "ok")
        return redirect(url_for("servicos"))
    lista = fetch_all("SELECT * FROM servicos ORDER BY ativo DESC, nome")
    return render_template("servicos.html", servicos=lista, editar=None)


@app.route("/servicos/<int:servico_id>/editar", methods=["GET", "POST"])
@barbeiro_required
def servico_editar(servico_id):
    item = fetch_one("SELECT * FROM servicos WHERE id = ?", (servico_id,))
    if not item:
        abort(404)
    if request.method == "POST":
        erro = _salvar_servico(request.form, servico_id)
        flash(erro or "Serviço atualizado.", "erro" if erro else "ok")
        if not erro:
            return redirect(url_for("servicos"))
    lista = fetch_all("SELECT * FROM servicos ORDER BY ativo DESC, nome")
    return render_template("servicos.html", servicos=lista, editar=item)


@app.route("/servicos/<int:servico_id>/excluir", methods=["POST"])
@barbeiro_required
def servico_excluir(servico_id):
    n = fetch_one("SELECT COUNT(*) AS n FROM agendamentos WHERE servico_id = ?", (servico_id,))["n"]
    if n:
        get_db().execute("UPDATE servicos SET ativo = 0 WHERE id = ?", (servico_id,))
        get_db().commit()
        flash("Serviço desativado porque já foi usado em agendamentos.", "ok")
    else:
        get_db().execute("DELETE FROM servicos WHERE id = ?", (servico_id,))
        get_db().commit()
        flash("Serviço excluído.", "ok")
    return redirect(url_for("servicos"))


def _salvar_servico(form, servico_id=None):
    nome = (form.get("nome") or "").strip()
    try:
        duracao = int(form.get("duracao_minutos") or 0)
        preco = float((form.get("preco") or "0").replace(",", "."))
    except ValueError:
        return "Duração e preço devem ser numéricos."
    if len(nome) < 2:
        return "Informe o nome do serviço."
    if duracao < 15 or duracao > 240:
        return "Duração deve ficar entre 15 e 240 minutos."
    if preco <= 0 or preco > 10000:
        return "Informe um preço válido."
    ativo = 1 if servico_id is None or form.get("ativo", "1") == "1" else 0
    db = get_db()
    if servico_id:
        db.execute(
            "UPDATE servicos SET nome=?, duracao_minutos=?, preco=?, ativo=? WHERE id=?",
            (nome, duracao, preco, ativo, servico_id),
        )
    else:
        db.execute(
            "INSERT INTO servicos (nome, duracao_minutos, preco, ativo) VALUES (?, ?, ?, 1)",
            (nome, duracao, preco),
        )
    db.commit()
    return None


@app.route("/equipe", methods=["GET", "POST"])
@superadmin_required
def equipe():
    if request.method == "POST":
        erro = _salvar_barbeiro(request.form)
        flash(erro or "Usuário cadastrado com sucesso.", "erro" if erro else "ok")
        return redirect(url_for("equipe"))
    lista = fetch_all("SELECT * FROM barbeiros ORDER BY is_superadmin DESC, ativo DESC, nome")
    return render_template("equipe.html", barbeiros=lista, editar=None)


@app.route("/equipe/<int:barbeiro_id>/editar", methods=["GET", "POST"])
@superadmin_required
def barbeiro_editar(barbeiro_id):
    item = fetch_one("SELECT * FROM barbeiros WHERE id = ?", (barbeiro_id,))
    if not item:
        abort(404)
    if request.method == "POST":
        erro = _salvar_barbeiro(request.form, barbeiro_id)
        flash(erro or "Usuário atualizado com sucesso.", "erro" if erro else "ok")
        if not erro:
            return redirect(url_for("equipe"))
    lista = fetch_all("SELECT * FROM barbeiros ORDER BY is_superadmin DESC, ativo DESC, nome")
    return render_template("equipe.html", barbeiros=lista, editar=item)


@app.route("/equipe/<int:barbeiro_id>/excluir", methods=["POST"])
@superadmin_required
def barbeiro_excluir(barbeiro_id):
    db = get_db()
    barbeiro_alvo = fetch_one("SELECT * FROM barbeiros WHERE id = ?", (barbeiro_id,))
    if not barbeiro_alvo:
        abort(404)

    if barbeiro_alvo["is_superadmin"]:
        n_superadmins = fetch_one("SELECT COUNT(*) AS n FROM barbeiros WHERE is_superadmin = 1 AND id != ?", (barbeiro_id,))["n"]
        if n_superadmins < 1:
            flash("Não é possível excluir o único Administrador do Sistema.", "erro")
            return redirect(url_for("equipe"))

    ativos = fetch_one("SELECT COUNT(*) AS n FROM barbeiros WHERE ativo = 1 AND id != ?", (barbeiro_id,))["n"]
    if barbeiro_alvo["ativo"] and ativos < 1:
        flash("Não é possível excluir o único usuário ativo da equipe.", "erro")
        return redirect(url_for("equipe"))

    outro_barbeiro = fetch_one("SELECT id FROM barbeiros WHERE ativo = 1 AND id != ?", (barbeiro_id,))
    if outro_barbeiro:
        db.execute("UPDATE agendamentos SET barbeiro_id = ? WHERE barbeiro_id = ?", (outro_barbeiro["id"], barbeiro_id))
    else:
        db.execute("DELETE FROM agendamentos WHERE barbeiro_id = ?", (barbeiro_id,))

    db.execute("DELETE FROM bloqueios_agenda WHERE barbeiro_id = ?", (barbeiro_id,))
    db.execute("DELETE FROM barbeiros WHERE id = ?", (barbeiro_id,))
    db.commit()

    flash(f"Usuário '{barbeiro_alvo['nome']}' foi excluído com sucesso.", "ok")
    return redirect(url_for("equipe"))


def _salvar_barbeiro(form, barbeiro_id=None):
    nome = (form.get("nome") or "").strip()
    especialidade = (form.get("especialidade") or "").strip()[:120]
    is_superadmin = 1 if form.get("is_superadmin") == "1" else 0
    
    db = get_db()
    barbeiro_atual = None
    if barbeiro_id:
        barbeiro_atual = fetch_one("SELECT * FROM barbeiros WHERE id = ?", (barbeiro_id,))

    raw_tel = form.get("telefone")
    if raw_tel is not None:
        telefone = normalizar_telefone(raw_tel)
    else:
        telefone = barbeiro_atual["telefone"] if barbeiro_atual else ""

    raw_email = form.get("email")
    if raw_email is not None:
        email = raw_email.strip()
    else:
        email = barbeiro_atual["email"] if barbeiro_atual else ""

    senha = form.get("senha", "")

    if len(nome) < 2:
        return "Informe o nome do usuário."
    if email and not validar_email(email):
        return "E-mail do usuário inválido."

    ativo = 1 if form.get("ativo", "1") == "1" else 0
    if barbeiro_id is None:
        ativo = 1

    if barbeiro_atual and barbeiro_atual["is_superadmin"] and not is_superadmin:
        outros_admins = fetch_one("SELECT COUNT(*) AS n FROM barbeiros WHERE is_superadmin = 1 AND id != ?", (barbeiro_id,))["n"]
        if outros_admins < 1:
            return "Não é possível remover a permissão do único Administrador do Sistema."

    if barbeiro_id:
        if senha:
            senha_hash = generate_password_hash(senha)
            db.execute(
                "UPDATE barbeiros SET nome=?, especialidade=?, telefone=?, email=?, senha_hash=?, ativo=?, is_superadmin=? WHERE id=?",
                (nome, especialidade, telefone, email, senha_hash, ativo, is_superadmin, barbeiro_id),
            )
        else:
            db.execute(
                "UPDATE barbeiros SET nome=?, especialidade=?, telefone=?, email=?, ativo=?, is_superadmin=? WHERE id=?",
                (nome, especialidade, telefone, email, ativo, is_superadmin, barbeiro_id),
            )
        if session.get("user_id") == barbeiro_id and session.get("user_tipo") == "barbeiro":
            session["user_nome"] = nome
            session["is_superadmin"] = bool(is_superadmin)
    else:
        senha_hash = generate_password_hash(senha or "123456")
        db.execute(
            "INSERT INTO barbeiros (nome, especialidade, telefone, email, senha_hash, ativo, is_superadmin) VALUES (?, ?, ?, ?, ?, 1, ?)",
            (nome, especialidade, telefone, email, senha_hash, is_superadmin),
        )
    db.commit()
    return None


# Gestão de Bloqueios e Ausências (Viagens, Doenças, Compromissos)
@app.route("/bloqueios", methods=["GET", "POST"])
@barbeiro_required
def bloqueios():
    barbeiros = fetch_all("SELECT * FROM barbeiros WHERE ativo = 1 ORDER BY nome")

    if request.method == "POST":
        barbeiro_id = request.form.get("barbeiro_id")
        data_inicio_str = parse_data(request.form.get("data_inicio"))
        data_fim_str = parse_data(request.form.get("data_fim"))
        dia_inteiro = 1 if request.form.get("dia_inteiro") == "1" else 0
        hora_inicio = request.form.get("hora_inicio", "09:00")
        hora_fim = request.form.get("hora_fim", "19:00")
        motivo = (request.form.get("motivo") or "").strip()[:200]

        horario_invalido = False
        if not dia_inteiro:
            try:
                horario_invalido = hora_para_minutos(hora_inicio) >= hora_para_minutos(hora_fim)
            except ValueError:
                horario_invalido = True

        if not barbeiro_id or (barbeiro_id != "todos" and not barbeiro_id.isdigit()):
            flash("Selecione o barbeiro.", "erro")
        elif horario_invalido:
            flash("O horário final do bloqueio deve ser depois do horário inicial.", "erro")
        else:
            try:
                dt_i = datetime.strptime(data_inicio_str, "%Y-%m-%d").date()
                dt_f = datetime.strptime(data_fim_str, "%Y-%m-%d").date()
            except ValueError:
                flash("Data inválida.", "erro")
                return redirect(url_for("bloqueios"))

            if dt_f < dt_i:
                flash("A data final não pode ser anterior à data inicial.", "erro")
                return redirect(url_for("bloqueios"))

            barbeiros_alvo = []
            if barbeiro_id == "todos":
                barbeiros_alvo = [b["id"] for b in barbeiros]
            else:
                barbeiros_alvo = [int(barbeiro_id)]

            db = get_db()
            curr = dt_i
            while curr <= dt_f:
                d_str = curr.isoformat()
                for b_id in barbeiros_alvo:
                    db.execute(
                        """
                        INSERT INTO bloqueios_agenda (barbeiro_id, data, hora_inicio, hora_fim, dia_inteiro, motivo)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (b_id, d_str, hora_inicio, hora_fim, dia_inteiro, motivo),
                    )
                curr += timedelta(days=1)

            db.commit()
            flash("Bloqueio / Ausência registrado com sucesso.", "ok")
            return redirect(url_for("bloqueios"))

    hoje_iso = date.today().isoformat()
    lista_bloqueios = fetch_all(
        """
        SELECT b.*, bar.nome AS barbeiro_nome
        FROM bloqueios_agenda b
        JOIN barbeiros bar ON bar.id = b.barbeiro_id
        WHERE b.data >= ?
        ORDER BY b.data ASC, b.hora_inicio ASC
        """,
        (hoje_iso,),
    )
    return render_template("bloqueios.html", barbeiros=barbeiros, bloqueios=lista_bloqueios, horarios=slots_do_dia())


@app.route("/bloqueios/<int:bloqueio_id>/excluir", methods=["POST"])
@barbeiro_required
def bloqueio_excluir(bloqueio_id):
    db = get_db()
    db.execute("DELETE FROM bloqueios_agenda WHERE id = ?", (bloqueio_id,))
    db.commit()
    flash("Bloqueio removido com sucesso.", "ok")
    return redirect(url_for("bloqueios"))


@app.route("/configuracoes", methods=["GET", "POST"])
@barbeiro_required
def configuracoes():
    db = get_db()
    if request.method == "POST":
        dias_abertos = request.form.getlist("dias_abertos")
        dias_abertos_set = {int(d) for d in dias_abertos if d.isdigit()}
        dias_fechados_set = {d for d in range(7) if d not in dias_abertos_set}
        dias_fechados_str = ",".join(str(d) for d in sorted(dias_fechados_set))

        nome_barbearia = (request.form.get("nome_barbearia") or "").strip()
        proprietario = (request.form.get("proprietario") or "").strip()
        endereco = (request.form.get("endereco") or "").strip()
        telefone = (request.form.get("telefone") or "").strip()
        antecedencia_minutos = (request.form.get("antecedencia_minutos") or "60").strip()
        if not antecedencia_minutos.isdigit() or int(antecedencia_minutos) > 24 * 60:
            flash("A antecedência mínima deve ser um número de minutos entre 0 e 1440.", "erro")
            return redirect(url_for("configuracoes"))

        novas_configs = {
            "dias_fechados": dias_fechados_str,
            "nome_barbearia": nome_barbearia or "Barbearia Tripodi",
            "proprietario": proprietario or "Valmir Tripodi",
            "endereco": endereco,
            "telefone": telefone,
            "antecedencia_minutos": antecedencia_minutos,
        }

        for k, v in novas_configs.items():
            db.execute("INSERT OR REPLACE INTO configuracoes (chave, valor) VALUES (?, ?)", (k, v))
        db.commit()

        flash("Configurações atualizadas com sucesso!", "ok")
        return redirect(url_for("configuracoes"))

    config_dict = {}
    rows = fetch_all("SELECT chave, valor FROM configuracoes")
    for r in rows:
        config_dict[r["chave"]] = r["valor"]

    dias_fechados = obter_dias_fechados()
    dias_abertos_atuais = [d for d in range(7) if d not in dias_fechados]

    dias_semana_lista = [
        {"id": 0, "nome": "Segunda-feira"},
        {"id": 1, "nome": "Terça-feira"},
        {"id": 2, "nome": "Quarta-feira"},
        {"id": 3, "nome": "Quinta-feira"},
        {"id": 4, "nome": "Sexta-feira"},
        {"id": 5, "nome": "Sábado"},
        {"id": 6, "nome": "Domingo"},
    ]

    return render_template(
        "configuracoes.html",
        config_dict=config_dict,
        dias_abertos_atuais=dias_abertos_atuais,
        dias_semana_lista=dias_semana_lista,
    )


QRCODE_DESTINOS_VALIDOS = {
    "/": "Página inicial da barbearia (recomendado)",
    "/login": "Tela de login (entrar na conta)",
    "/cadastro": "Tela de cadastro (novos clientes)",
}


def _validar_url_publica(url_raw):
    """Valida e normaliza a URL base pública (apenas http/https, sem query ou fragmentos)."""
    url = (url_raw or "").strip()
    if not url:
        return "", None
    if len(url) > 300 or any(ch.isspace() for ch in url):
        return None, "Informe um endereço válido (ex.: https://suabarbearia.onrender.com)."
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.username or parsed.password:
        return None, "O endereço deve começar com https:// ou http:// (ex.: https://suabarbearia.onrender.com)."
    if parsed.query or parsed.fragment:
        return None, "Informe apenas o endereço base do aplicativo, sem parâmetros na URL."
    base = f"{parsed.scheme}://{parsed.netloc}{parsed.path.rstrip('/')}"
    return base, None


def _obter_config_qrcode():
    url_salva = ""
    destino_salvo = "/"
    try:
        rows = fetch_all("SELECT chave, valor FROM configuracoes WHERE chave IN ('qrcode_url_base', 'qrcode_destino')")
        for row in rows:
            if row["chave"] == "qrcode_url_base":
                url_salva = (row["valor"] or "").strip()
            elif row["chave"] == "qrcode_destino":
                destino_salvo = (row["valor"] or "/").strip()
    except Exception:
        pass

    if destino_salvo not in QRCODE_DESTINOS_VALIDOS:
        destino_salvo = "/"

    url_validada, err = _validar_url_publica(url_salva)
    if url_validada and not err:
        url_base = url_validada
        usando_automatica = False
    else:
        url_base = request.url_root.rstrip("/")
        usando_automatica = True

    url_final = f"{url_base}{destino_salvo}"
    return {
        "url_salva": url_salva,
        "url_base": url_base,
        "destino": destino_salvo,
        "url_final": url_final,
        "usando_automatica": usando_automatica,
    }


@app.route("/qrcode", methods=["GET", "POST"])
@barbeiro_required
def qrcode_painel():
    if request.method == "POST":
        url_input = request.form.get("url_base", "")
        destino_input = (request.form.get("destino") or "/").strip()

        url_limpa, erro_url = _validar_url_publica(url_input)
        if erro_url:
            flash(erro_url, "erro")
            return redirect(url_for("qrcode_painel"))
        if destino_input not in QRCODE_DESTINOS_VALIDOS:
            flash("Página de destino inválida para o QR Code.", "erro")
            return redirect(url_for("qrcode_painel"))

        db = get_db()
        db.execute("INSERT OR REPLACE INTO configuracoes (chave, valor) VALUES ('qrcode_url_base', ?)", (url_limpa,))
        db.execute("INSERT OR REPLACE INTO configuracoes (chave, valor) VALUES ('qrcode_destino', ?)", (destino_input,))
        db.commit()
        flash("Configurações do QR Code salvas com sucesso!", "ok")
        return redirect(url_for("qrcode_painel"))

    cfg = _obter_config_qrcode()
    qr_obj = segno.make(cfg["url_final"], error="m")
    qr_svg_data_uri = qr_obj.svg_data_uri(scale=7, border=2)
    hostname_qr = (urlparse(cfg["url_base"]).hostname or "").lower()
    eh_local = hostname_qr in ("127.0.0.1", "localhost", "::1", "0.0.0.0")

    return render_template(
        "qrcode.html",
        qr_cfg=cfg,
        qr_svg_data_uri=qr_svg_data_uri,
        destinos_validos=QRCODE_DESTINOS_VALIDOS,
        eh_local=eh_local,
    )


@app.route("/qrcode/imagem")
@barbeiro_required
def qrcode_imagem():
    formato = (request.args.get("formato") or "png").strip().lower()
    if formato not in ("png", "svg"):
        abort(400)

    download = request.args.get("download") == "1"
    cfg = _obter_config_qrcode()
    qr_obj = segno.make(cfg["url_final"], error="m")
    buf = BytesIO()

    if formato == "png":
        qr_obj.save(buf, kind="png", scale=12, border=3)
        mimetype = "image/png"
        filename = "qrcode-barbearia.png"
    else:
        qr_obj.save(buf, kind="svg", scale=8, border=2)
        mimetype = "image/svg+xml"
        filename = "qrcode-barbearia.svg"

    buf.seek(0)
    return send_file(buf, mimetype=mimetype, as_attachment=download, download_name=filename)


@app.route("/alterar-senha", methods=["GET", "POST"])
@login_required
def alterar_senha():
    if request.method == "POST":
        senha_atual = request.form.get("senha_atual", "")
        nova_senha = request.form.get("nova_senha", "")
        confirmar_senha = request.form.get("confirmar_senha", "")

        if not senha_atual or not nova_senha or not confirmar_senha:
            flash("Preencha todos os campos do formulário.", "erro")
            return render_template("alterar_senha.html")

        if len(nova_senha) < 6:
            flash("A nova senha deve ter no mínimo 6 caracteres.", "erro")
            return render_template("alterar_senha.html")

        if nova_senha != confirmar_senha:
            flash("A confirmação da nova senha não confere.", "erro")
            return render_template("alterar_senha.html")

        db = get_db()
        user_id = session.get("user_id")
        user_tipo = session.get("user_tipo")

        if user_tipo == "barbeiro":
            usuario = fetch_one("SELECT * FROM barbeiros WHERE id = ?", (user_id,))
        else:
            usuario = fetch_one("SELECT * FROM clientes WHERE id = ?", (user_id,))

        if not usuario or not check_password_hash(usuario["senha_hash"], senha_atual):
            flash("Senha atual incorreta.", "erro")
            return render_template("alterar_senha.html")

        nova_hash = generate_password_hash(nova_senha)
        if user_tipo == "barbeiro":
            db.execute("UPDATE barbeiros SET senha_hash = ? WHERE id = ?", (nova_hash, user_id))
        else:
            db.execute("UPDATE clientes SET senha_hash = ? WHERE id = ?", (nova_hash, user_id))
        db.commit()

        flash("Sua senha foi alterada com sucesso!", "ok")
        if user_tipo == "barbeiro":
            return redirect(url_for("dashboard"))
        return redirect(url_for("cliente_dashboard"))

    return render_template("alterar_senha.html")


# Gerenciamento de Backups (Exclusivo Super Admin)
BACKUP_DIR = os.path.join(DATA_DIR, "backups")
MAX_BACKUPS = 10


def rotacionar_backups():
    os.makedirs(BACKUP_DIR, exist_ok=True)
    arquivos = [
        os.path.join(BACKUP_DIR, f)
        for f in os.listdir(BACKUP_DIR)
        if f.endswith(".db")
    ]
    arquivos.sort(key=os.path.getmtime)
    while len(arquivos) > MAX_BACKUPS:
        antigo = arquivos.pop(0)
        try:
            os.remove(antigo)
        except OSError:
            pass


def copiar_banco_sqlite(origem, destino):
    """Copia um banco SQLite de forma consistente (API de backup), mesmo com o banco em uso."""
    src = sqlite3.connect(origem)
    try:
        dst = sqlite3.connect(destino)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()


def arquivo_sqlite_valido(caminho):
    """Confere se o arquivo é um banco SQLite íntegro com as tabelas do sistema."""
    try:
        with open(caminho, "rb") as arq:
            if arq.read(16) != b"SQLite format 3\x00":
                return False
        con = sqlite3.connect(f"file:{caminho}?mode=ro", uri=True)
        try:
            if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                return False
            tabelas = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        finally:
            con.close()
        return {"clientes", "servicos", "barbeiros", "agendamentos"} <= tabelas
    except (OSError, sqlite3.Error):
        return False


_ultimo_backup_auto_verificado = None


def verificar_backup_automatico():
    global _ultimo_backup_auto_verificado
    agora = datetime.now()
    hoje_str = agora.strftime("%Y%m%d")
    # Verifica no máximo uma vez por dia, em vez de listar a pasta a cada requisição
    if _ultimo_backup_auto_verificado == hoje_str:
        return
    _ultimo_backup_auto_verificado = hoje_str

    # 0 = Segunda-feira, 6 = Domingo
    if agora.weekday() not in (0, 6):
        return

    os.makedirs(BACKUP_DIR, exist_ok=True)

    # Verifica se já existe backup gerado na data de hoje
    for f in os.listdir(BACKUP_DIR):
        if f.endswith(".db") and hoje_str in f:
            return

    db_path = app.config.get("DATABASE")
    if not db_path or not os.path.exists(db_path):
        return

    timestamp = agora.strftime("%Y%m%d_%H%M%S")
    filename = f"backup_barbearia_auto_{timestamp}.db"
    backup_dest = os.path.join(BACKUP_DIR, filename)

    try:
        copiar_banco_sqlite(db_path, backup_dest)
        rotacionar_backups()
    except Exception:
        pass


@app.before_request
def checagem_automatica_backups():
    verificar_backup_automatico()


def listar_backups():
    os.makedirs(BACKUP_DIR, exist_ok=True)
    lista = []
    for f in os.listdir(BACKUP_DIR):
        if f.endswith(".db"):
            caminho = os.path.join(BACKUP_DIR, f)
            mtime = os.path.getmtime(caminho)
            tamanho = os.path.getsize(caminho)
            dt = datetime.fromtimestamp(mtime).strftime("%d/%m/%Y %H:%M:%S")
            size_kb = f"{tamanho / 1024:.1f} KB" if tamanho < 1024 * 1024 else f"{tamanho / (1024 * 1024):.2f} MB"
            lista.append({
                "filename": f,
                "data_formatada": dt,
                "tamanho": size_kb,
                "mtime": mtime
            })
    lista.sort(key=lambda x: x["mtime"], reverse=True)
    return lista


@app.route("/admin/backups")
@superadmin_required
def admin_backups():
    backups = listar_backups()
    return render_template("admin_backups.html", backups=backups, total=len(backups), max_backups=MAX_BACKUPS)


@app.route("/admin/backups/criar", methods=["POST"])
@superadmin_required
def admin_backup_criar():
    db_path = app.config["DATABASE"]
    if not os.path.exists(db_path):
        flash("Banco de dados ativo não encontrado.", "erro")
        return redirect(url_for("admin_backups"))

    os.makedirs(BACKUP_DIR, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"backup_barbearia_{timestamp}.db"
    backup_dest = os.path.join(BACKUP_DIR, filename)

    try:
        copiar_banco_sqlite(db_path, backup_dest)
        rotacionar_backups()
        flash(f"Backup '{filename}' criado com sucesso!", "ok")
    except Exception as e:
        flash(f"Erro ao criar backup: {e}", "erro")

    return redirect(url_for("admin_backups"))


@app.route("/admin/backups/restaurar/<filename>", methods=["POST"])
@superadmin_required
def admin_backup_restaurar(filename):
    safe_name = secure_filename(filename)
    backup_src = os.path.join(BACKUP_DIR, safe_name)
    if not os.path.exists(backup_src):
        flash("Arquivo de backup não encontrado.", "erro")
        return redirect(url_for("admin_backups"))

    if not arquivo_sqlite_valido(backup_src):
        flash("O arquivo de backup está corrompido ou não é um banco válido do sistema.", "erro")
        return redirect(url_for("admin_backups"))

    db_path = app.config["DATABASE"]
    try:
        db_obj = g.pop("db", None)
        if db_obj is not None:
            db_obj.close()

        # Cópia de segurança do estado atual antes de sobrescrever
        os.makedirs(BACKUP_DIR, exist_ok=True)
        antes = f"backup_barbearia_pre_restauracao_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db"
        copiar_banco_sqlite(db_path, os.path.join(BACKUP_DIR, antes))

        copiar_banco_sqlite(backup_src, db_path)
        rotacionar_backups()
        flash(
            f"Banco de dados restaurado a partir de '{safe_name}'! "
            f"O estado anterior foi salvo em '{antes}'.",
            "ok",
        )
    except Exception as e:
        flash(f"Erro ao restaurar banco de dados: {e}", "erro")

    return redirect(url_for("admin_backups"))


@app.route("/admin/backups/download/<filename>")
@superadmin_required
def admin_backup_download(filename):
    safe_name = secure_filename(filename)
    return send_from_directory(BACKUP_DIR, safe_name, as_attachment=True)


@app.route("/admin/backups/upload", methods=["POST"])
@superadmin_required
def admin_backup_upload():
    file = request.files.get("arquivo_db")
    if not file or not file.filename:
        flash("Selecione um arquivo .db de backup para enviar.", "erro")
        return redirect(url_for("admin_backups"))

    safe_name = secure_filename(file.filename)
    if not safe_name.endswith(".db"):
        flash("Apenas arquivos com extensão .db são permitidos.", "erro")
        return redirect(url_for("admin_backups"))

    os.makedirs(BACKUP_DIR, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dest_filename = f"upload_{timestamp}_{safe_name}"
    dest_path = os.path.join(BACKUP_DIR, dest_filename)

    try:
        file.save(dest_path)
        if not arquivo_sqlite_valido(dest_path):
            os.remove(dest_path)
            flash("O arquivo enviado não é um backup válido do sistema.", "erro")
            return redirect(url_for("admin_backups"))
        rotacionar_backups()
        flash("Arquivo de backup enviado e salvo com sucesso!", "ok")
    except Exception as e:
        flash(f"Erro ao enviar arquivo de backup: {e}", "erro")

    return redirect(url_for("admin_backups"))


@app.route("/admin/backups/excluir/<filename>", methods=["POST"])
@superadmin_required
def admin_backup_excluir(filename):
    safe_name = secure_filename(filename)
    caminho = os.path.join(BACKUP_DIR, safe_name)
    if os.path.exists(caminho):
        try:
            os.remove(caminho)
            flash(f"Backup '{safe_name}' excluído.", "ok")
        except Exception as e:
            flash(f"Erro ao excluir backup: {e}", "erro")
    else:
        flash("Arquivo de backup não encontrado.", "erro")

    return redirect(url_for("admin_backups"))


if __name__ == "__main__":
    import threading
    import time
    import webbrowser

    def abrir_navegador():
        time.sleep(1.5)
        webbrowser.open("http://127.0.0.1:5000")

    threading.Thread(target=abrir_navegador, daemon=True).start()
    print("--------------------------------------------------")
    print(" Sistema Barbearia Tripodi rodando com sucesso! ")
    print(" Acesse no seu navegador: http://127.0.0.1:5000 ")
    print(" Para encerrar o sistema, feche esta janela. ")
    print("--------------------------------------------------")
    app.run(host="127.0.0.1", port=5000, debug=False)


