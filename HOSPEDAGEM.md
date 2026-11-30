# Guia de Hospedagem na Nuvem e Geração do QR Code

Este projeto já está preparado para publicar na nuvem com **SQLite persistente** e gerar o **QR Code definitivo** para os clientes dentro do próprio painel.

> **Importante antes de abrir ao público:** entre como barbeiro e administrador e altere as senhas padrão (`123456`) em **Alterar Senha** / **Equipe**.

---

## Opção A — PythonAnywhere (Plano Grátis)

Ideal para começar sem custo mensal, com HTTPS automático (`https://seuusuario.pythonanywhere.com`) e SQLite persistente no disco.

1. Crie uma conta gratuita (Beginner) em [pythonanywhere.com](https://www.pythonanywhere.com/).
2. Envie os arquivos do projeto (ou faça `git clone` no console **Bash**). Não envie `.venv/`, `barbearia.db` local nem `.secret_key` se quiser iniciar limpo — ou suba o `barbearia.db` atual caso queira manter os dados já cadastrados.
3. No console **Bash**, crie o ambiente virtual e instale as dependências:
   ```bash
   cd ~/barbearia
   mkvirtualenv --python=/usr/bin/python3.13 barbearia-env
   pip install -r requirements.txt
   ```
4. Na aba **Web**:
   - Clique em **Add a new web app** → **Manual configuration** → **Python 3.13**.
   - Em **Virtualenv**, informe o caminho `/home/SEU_USUARIO/.virtualenvs/barbearia-env`.
   - Em **Code → Source code**, informe `/home/SEU_USUARIO/barbearia`.
   - Clique no link **WSGI configuration file** e substitua o conteúdo por:
     ```python
     import os
     import sys
     import time

     project_home = '/home/SEU_USUARIO/barbearia'
     if project_home not in sys.path:
         sys.path.insert(0, project_home)

     os.environ['TZ'] = 'America/Sao_Paulo'
     if hasattr(time, 'tzset'):
         time.tzset()
     os.environ['TRUST_PROXY'] = '1'
     os.environ['SESSION_COOKIE_SECURE'] = '1'
     # Opcional: defina uma chave fixa segura
     # os.environ['SECRET_KEY'] = 'troque-por-uma-chave-aleatoria-longa'

     from wsgi import application
     ```
5. Clique no botão verde **Reload** no topo da aba **Web** e acesse `https://SEU_USUARIO.pythonanywhere.com`.

*(Lembrete do plano gratuito: entre no painel do PythonAnywhere a cada 3 meses e clique em "Run until 3 months from today" para o site não expirar.)*

---

## Opção B — Render (Plano Starter com Disco Persistente)

Ideal para rodar em produção contínua com domínio próprio e backups automáticos no disco persistente `/opt/data`.

> **Atenção:** não use o plano **Free** do Render com SQLite, pois o disco gratuito é apagado a cada reinício. O arquivo `render.yaml` deste projeto já está configurado com `plan: starter`, `numInstances: 1` e disco persistente de `1 GB` montado em `/opt/data`.

1. Crie um repositório no GitHub e envie os arquivos (o `.gitignore` já evita enviar `.venv/`, `.secret_key` e bancos locais).
2. Acesse [dashboard.render.com](https://dashboard.render.com/), clique em **New +** → **Blueprint**.
3. Conecte o repositório: o Render lerá o arquivo `render.yaml` automaticamente, criando o Web Service com `gunicorn wsgi:application`, `DATA_DIR=/opt/data` e o disco persistente `barbearia-data`.
4. Conclua o deploy e acesse a URL gerada (ex.: `https://barbearia-tripodi.onrender.com`).

*(Caso já tenha dados no seu `barbearia.db` local e queira importá-los após o deploy, faça login como Administrador do Sistema no painel, vá em **Backups → Importar Arquivo de Backup (.db)** e clique em **Restaurar**.)*

---

## Gerar o QR Code para os Clientes

1. Acesse o aplicativo **pelo endereço público publicado** (ex.: `https://seuusuario.pythonanywhere.com` ou `https://barbearia-tripodi.onrender.com`).
2. Faça login como barbeiro/administrador.
3. No menu lateral, clique em **QR Code**.
4. Confira se o link exibido usa `https://...` (sem `127.0.0.1` ou `localhost`). Caso queira forçar um endereço ou escolher se o QR Code abre a página inicial (`/`), `/login` ou `/cadastro`, salve no formulário ao lado.
5. Clique em **Baixar PNG** (para WhatsApp/redes), **Baixar SVG** (para gráfica/adesivo) ou **Imprimir cartaz para balcão**.
6. Teste apontando a câmera de um celular no **4G/5G** antes de imprimir em quantidade.
