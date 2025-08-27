# Frontend (Streamlit) — Escala da Igreja

Interface web simples em **Python/Streamlit** para cadastrar membros, marcar calendário/indisponibilidades e **gerar a escala** com regras justas.

## Como rodar

```bash
python -m venv .venv
# Windows
. .venv/Scripts/activate
# macOS/Linux
source .venv/bin/activate

pip install -r requirements.txt
streamlit run streamlit_app.py
```

Isso criará um arquivo `church.db` (SQLite) na mesma pasta para armazenar cadastros, calendário, indisponibilidades e histórico.

## Fluxo sugerido
1. Aba **Cadastros** → cadastre os **40 membros** (Ativo=1). Marque **Elegível Cozinha** para os **12** que cozinham.
2. Aba **Calendário & Indisponibilidades** → marque os domingos com culto e registre ausências.
3. Aba **Gerar Escala** → escolha ano/mês, defina o **intervalo mínimo de dias** (padrão 14) e gere a escala.
4. **Baixe o Excel** com abas *Escala*, *Detalhe* e *Resumo*.

## Observações
- Ninguém pega **2 funções no mesmo domingo**.
- Indisponibilidades são **regra dura**.
- O algoritmo tenta distribuir de forma justa e incentivar **alternância** entre *limpeza* e *servir*.
- Ajuste fácil: mude `MIN_GAP_DAYS_DEFAULT` e `REQUIREMENTS` em `scheduler.py`.
