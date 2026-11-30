# Corte Fino — agenda da barbearia

Aplicativo web em **Python + Flask + SQLite3** para agendamento e controle de clientes da barbearia **Corte Fino**.

## O que o sistema faz

- **Dashboard** com totais do dia, próximos horários e atalhos
- **Agenda** por dia (09:00–19:00, slots de 30 min), por barbeiro
- **Agendamentos** com status: agendado, concluído, cancelado, faltou
- **Conflito de horário** no mesmo barbeiro (considera a duração do serviço)
- **Clientes** com CRUD, busca por nome/telefone e histórico
- **Serviços** (nome, duração, preço) e **equipe** de barbeiros

Os dados ficam no arquivo `barbearia.db` (criado na primeira execução, com serviços, 2 barbeiros e alguns exemplos).

## Como executar

No Windows, no diretório do projeto (`D:\barbearia`):

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python app.py
```

Ou com o Flask CLI:

```powershell
$env:FLASK_APP = "app.py"
flask run
```

Abra [http://127.0.0.1:5000](http://127.0.0.1:5000).

## Hospedagem na nuvem e QR Code

Para publicar na internet (**PythonAnywhere grátis** ou **Render com disco persistente**) e gerar o QR Code dos clientes pelo painel (`/qrcode`), siga o guia [HOSPEDAGEM.md](HOSPEDAGEM.md).

A chave secreta da sessão é gerada automaticamente na primeira execução e salva em `.secret_key` (ao lado do `barbearia.db`). Não compartilhe esse arquivo. Se preferir, defina uma chave própria:

```powershell
$env:SECRET_KEY = "uma-chave-longa-e-aleatoria"
```

Backups (menu do Administrador) usam a API de backup do SQLite, validam o arquivo antes de restaurar e salvam automaticamente o estado atual (`backup_barbearia_pre_restauracao_*.db`) antes de sobrescrever o banco.

## Estrutura

```
app.py              # rotas, validação, CSRF e regras da agenda
models/db.py        # SQLite, schema e seed
templates/          # páginas Jinja (identidade visual do protótipo)
static/css/style.css
barbearia.db        # gerado automaticamente
requirements.txt
```

O protótipo estático original permanece em `dist/` e o arquivo `corte-fino-barbearia.zip` não é alterado.
