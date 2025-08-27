
# Automação WhatsApp — Pesquisa de Disponibilidade

Este módulo adiciona:
- **Telefone (WhatsApp)** para cada membro.
- **Campanhas** de pesquisa por WhatsApp com link personalizado para um formulário com **checkboxes** dos domingos do mês e campo de **motivo** por data.
- **Lembretes diários** por até 7 dias para quem não respondeu.
- Armazenamento das respostas em `survey_invites` e das indisponibilidades em `unavailability` (um registro por data, role vazio).

## Componentes

- `campaign_server.py` — API/servidor **FastAPI** que:
  - `POST /campaigns?year=YYYY&month=MM`: cria a campanha e envia mensagens via **Twilio WhatsApp** para todos os membros ativos com telefone.
  - `GET /rsvp/{token}`: formulário com **checkboxes** dos domingos e motivos por data.
  - `POST /rsvp/{token}`: grava indisponibilidades e marca o convite como respondido.
  - `GET /admin/campaigns/{id}`: status JSON dos convites (enviado, respondido, lembretes, etc.).

- `templates/` — HTML do formulário/agradecimento.

- `reminder_worker.py` — script que envia **lembretes diários** por até 7 dias aos não respondentes.

## Requisitos e variáveis de ambiente

Crie um virtualenv e instale:

```bash
pip install fastapi uvicorn jinja2 twilio
```

Configure as variáveis:

```
DB_PATH=church.db
PUBLIC_BASE_URL=https://seu-dominio-ou-ngrok.app        # link que vai na mensagem
TWILIO_ACCOUNT_SID=...
TWILIO_AUTH_TOKEN=...
TWILIO_WHATSAPP_FROM=whatsapp:+14155238886              # remetente WhatsApp
```

## Rodando o servidor

```bash
uvicorn campaign_server:app --reload --port 8000
```

Criar campanha (exemplo para Outubro/2025):

```bash
curl -X POST "http://localhost:8000/campaigns?year=2025&month=10"
```

## Enviando lembretes

Execute diariamente (cron ou agendador de sua escolha):

```bash
python reminder_worker.py
```

> O script envia um lembrete por dia, até 7 dias, apenas para quem não respondeu.

## Como os dados entram no scheduler

As respostas do formulário geram registros em `unavailability (member_id, date, role=NULL, note="")`.  
Depois é só gerar a escala no app (usando **--use-calendar** se desejar) que a indisponibilidade será respeitada.

## Observações

- **Checkboxes no WhatsApp:** a mensagem enviada contém **link** para um formulário web com checkboxes. O WhatsApp em si não tem **múltipla seleção nativa** (apenas botões/lista de **uma** escolha). Há a opção de **WhatsApp Flows** (Meta Cloud API) para formulários dentro do app, mas requer configuração adicional. Este projeto prioriza simplicidade e privacidade, usando um formulário web leve.
- Telefones devem estar no formato **E.164** (ex.: `+55DDDNUMERO`). Você pode salvar `+55...` direto na coluna `phone`.
