
import streamlit as st
import pandas as pd
import sqlite3
from datetime import date, datetime
from pathlib import Path
from scheduler import ensure_schema, get_conn, fetch_members, fetch_unavailability, fetch_history, fetch_calendar, generate_schedule, export_excel, _get_sundays, REQUIREMENTS

st.set_page_config(page_title="Escala da Igreja", page_icon="🗓️", layout="wide")

DB_PATH = str(Path("church.db").absolute())
ensure_schema(DB_PATH)

st.title("🗓️ Escala da Igreja — Cozinha / Limpeza / Servir")

tabs = st.tabs(["Cadastros", "Calendário & Indisponibilidades", "Gerar Escala", "Histórico", "Relatórios", "Campanhas (WhatsApp)"])

with tabs[0]:
    st.subheader("Cadastros de Membros")
    conn = get_conn(DB_PATH)

    # Mostrar e editar membros
    members_df = fetch_members(conn)
    st.caption("Marque 'Elegível Cozinha' para os 12 que podem cozinhar. 'Ativo' controla quem participa do pool.")
    # Bring full members table (including inactive) for editing
    full_df = pd.read_sql_query("SELECT * FROM members ORDER BY name", conn)
    full_df.rename(columns={"kitchen_eligible":"Elegível_Cozinha","active":"Ativo","name":"Nome","id":"ID","phone":"WhatsApp"}, inplace=True)
    edited = st.data_editor(full_df, num_rows="dynamic", use_container_width=True, key="members_editor")
    if st.button("💾 Salvar alterações", type="primary"):
        # Validate & write back
        to_write = edited.rename(columns={"Elegível_Cozinha":"kitchen_eligible","Ativo":"active","Nome":"name","ID":"id","WhatsApp":"phone"}).copy()
        # Coerce types
        to_write["kitchen_eligible"] = to_write["kitchen_eligible"].fillna(0).astype(int)
        to_write["active"] = to_write["active"].fillna(1).astype(int)
        # Upsert
        cur = conn.cursor()
        cur.execute("DELETE FROM members")
        for _, r in to_write.iterrows():
            cur.execute("INSERT INTO members(id,name,kitchen_eligible,active,phone) VALUES(?,?,?,?,?)",
                        (int(r["id"]) if pd.notna(r["id"]) else None, str(r["name"]), int(r["kitchen_eligible"]), int(r["active"]), (str(r["phone"]) if not pd.isna(r.get("phone", "")) else None)) )
        conn.commit()
        st.success("Membros atualizados!")

    st.divider()
    st.subheader("Importar / Exportar")
    up = st.file_uploader("Importar lista de membros (CSV com colunas: name,kitchen_eligible,active,phone?)", type=["csv"])
    if up:
        imp = pd.read_csv(up)
        imp["kitchen_eligible"] = imp["kitchen_eligible"].fillna(0).astype(int)
        imp["active"] = imp["active"].fillna(1).astype(int)
        cur = conn.cursor()
        cur.execute("DELETE FROM members")
        for _, r in imp.iterrows():
            cur.execute("INSERT INTO members(name,kitchen_eligible,active) VALUES(?,?,?)",
                        (str(r["name"]), int(r["kitchen_eligible"]), int(r["active"])) )
        conn.commit()
        st.success("Importação concluída! Recarregue a página para ver a tabela.")
    if st.button("Exportar membros (CSV)"):
        exp = pd.read_sql_query("SELECT name,kitchen_eligible,active,phone FROM members ORDER BY name", conn)
        st.download_button("Baixar CSV", exp.to_csv(index=False).encode("utf-8"), file_name="members_export.csv", mime="text/csv")
    conn.close()

with tabs[1]:
    st.subheader("Calendário de Domingos")
    conn = get_conn(DB_PATH)
    col1, col2, col3 = st.columns(3)
    with col1:
        year = st.number_input("Ano", value=date.today().year, step=1, key="cal_year")
    with col2:
        month = st.number_input("Mês", value=date.today().month, step=1, min_value=1, max_value=12, key="cal_month")
    sundays = _get_sundays(int(year), int(month))
    cal = fetch_calendar(conn, int(year), int(month))
    cur = conn.cursor()

    # Build editable DataFrame for current month
    existing = {d: bool(inc) for d, inc in zip(cal["date"], cal["include"])} if not cal.empty else {}
    rows = []
    for d in sundays:
        rows.append({"date": d, "include": existing.get(d, True), "note": ""})
    cal_edit = pd.DataFrame(rows)
    cal_edit["date"] = cal_edit["date"].astype(str)
    st.caption("Marque 'include' para as datas com culto.")
    cal_res = st.data_editor(cal_edit, use_container_width=True)
    if st.button("💾 Salvar calendário desse mês", type="primary"):
        # delete entries of this month then insert
        month_start = f"{int(year):04d}-{int(month):02d}-01"
        month_end = f"{int(year):04d}-{int(month):02d}-31"
        cur.execute("DELETE FROM calendar WHERE date BETWEEN ? AND ?", (month_start, month_end))
        for _, r in cal_res.iterrows():
            cur.execute("INSERT OR REPLACE INTO calendar(date, include, note) VALUES(?,?,?)",
                        (str(r["date"]), int(bool(r["include"])), str(r.get("note",""))))
        conn.commit()
        st.success("Calendário salvo!")

    st.divider()
    st.subheader("Indisponibilidades")
    st.caption("Registre ausências por pessoa/data; 'role' opcional (kitchen/cleaning/serving).")

    # Load data
    unav = fetch_unavailability(conn)
    people = pd.read_sql_query("SELECT id,name FROM members ORDER BY name", conn)
    id_to_name = dict(zip(people["id"], people["name"]))
    name_to_id = {v:k for k,v in id_to_name.items()}

    # --- Add new unavailability (form with searchable selectbox) ---
    with st.form(key="add_unav_form"):
        st.write("**Adicionar indisponibilidade**")
        if people.empty:
            st.info("Cadastre membros primeiro na aba 'Cadastros'.")
            add_submit = st.form_submit_button("Adicionar", disabled=True)
        else:
            # Selectbox allows searching by typing; label includes both name and ID
            member_id = st.selectbox(
                "Pessoa",
                options=people["id"].tolist(),
                format_func=lambda i: f"{id_to_name.get(i, 'Desconhecido')}  (ID #{i})",
                key="unav_member"
            )
            date_sel = st.date_input("Data", value=date.today(), key="unav_date")
            role_sel = st.selectbox("Função (opcional)", options=["", "kitchen", "cleaning", "serving"],
                                    format_func=lambda x: "Qualquer" if x=="" else x.capitalize(), key="unav_role")
            note = st.text_input("Observação", key="unav_note", placeholder="Opcional")
            add_submit = st.form_submit_button("➕ Adicionar")
            if add_submit:
                cur = conn.cursor()
                cur.execute(
                    "INSERT INTO unavailability(member_id, date, role, note) VALUES(?,?,?,?)",
                    (int(member_id), str(date_sel), (role_sel or None) if role_sel != "" else None, note)
                )
                conn.commit()
                st.success("Indisponibilidade adicionada!")

    # Refresh after add
    unav = fetch_unavailability(conn)
    if not unav.empty:
        unav["name"] = unav["member_id"].map(id_to_name)
        unav_display = unav[["id","name","date","role","note"]].sort_values(["date","name"]).reset_index(drop=True)
    else:
        unav_display = pd.DataFrame(columns=["id","name","date","role","note"])

    st.write("**Lista de indisponibilidades**")
    # Add a 'delete' checkbox per row
    if not unav_display.empty:
        unav_display["Excluir"] = False
        edited = st.data_editor(
            unav_display,
            use_container_width=True,
            column_config={
                "role": st.column_config.SelectboxColumn("role", options=["","kitchen","cleaning","serving"], help="Vazio = indisponível para qualquer função"),
                "date": st.column_config.DateColumn("date", format="YYYY-MM-DD"),
                "Excluir": st.column_config.CheckboxColumn("Excluir"),
            },
            disabled=["id","name"],  # prevent changing id/name directly
            key="unav_table"
        )
        colA, colB = st.columns([1,1])
        with colA:
            if st.button("💾 Salvar edições", type="primary", key="save_unav_edits"):
                # Overwrite table based on edited
                cur = conn.cursor()
                cur.execute("DELETE FROM unavailability")
                for _, r in edited.iterrows():
                    mid = name_to_id.get(r["name"])
                    if not mid:
                        continue
                    cur.execute(
                        "INSERT INTO unavailability(id, member_id, date, role, note) VALUES(?,?,?,?,?)",
                        (int(r["id"]) if pd.notna(r["id"]) else None, int(mid), str(r["date"]), (str(r["role"]).lower().strip() or None), str(r.get("note","")))
                    )
                conn.commit()
                st.success("Indisponibilidades salvas!")
        with colB:
            if st.button("🗑️ Excluir selecionadas", key="delete_unav"):
                ids_to_del = edited.loc[edited["Excluir"]==True, "id"].dropna().astype(int).tolist()
                if ids_to_del:
                    cur = conn.cursor()
                    cur.executemany("DELETE FROM unavailability WHERE id=?", [(i,) for i in ids_to_del])
                    conn.commit()
                    st.success(f"Excluídas {len(ids_to_del)} indisponibilidades.")
                else:
                    st.info("Nenhuma linha marcada para excluir.")
    else:
        st.info("Nenhuma indisponibilidade registrada. Use o formulário acima para adicionar.")

    conn.close()

with tabs[2]:
    st.subheader("Gerar Escala")
    col1, col2, col3 = st.columns(3)
    with col1:
        gy = st.number_input("Ano", value=date.today().year, step=1, key="gen_year")
    with col2:
        gm = st.number_input("Mês", value=date.today().month, step=1, min_value=1, max_value=12, key="gen_month")
    with col3:
        gap = st.number_input("Intervalo mínimo entre serviços (dias)", value=14, step=1, min_value=0, key="min_gap")
    cap_one = st.checkbox("Limitar a no máx. 1 função por mês por pessoa", value=True, key="cap_one")
    use_cal = st.checkbox("Usar calendário da aba Calendar (--use-calendar)", key="use_calendar")

    # Manual selection (if not use_cal)
    manual_dates = []
    if not use_cal:
        st.caption("Selecione manualmente (se não usar o calendário):")
        sundays2 = _get_sundays(int(gy), int(gm))
        cols = st.columns(len(sundays2) if len(sundays2)>0 else 1)
        for i, d in enumerate(sundays2):
            with cols[i]:
                if st.checkbox(d.strftime("%Y-%m-%d"), value=True, key=f"date_{d.isoformat()}"):
                    manual_dates.append(d)

    if st.button("🚀 Gerar Escala", type="primary"):
        try:
            detail, piv, summary = generate_schedule(DB_PATH, int(gy), int(gm),
                                                     use_calendar=use_cal,
                                                     selected_dates=manual_dates,
                                                     min_gap_days=int(gap),
                                                     max_per_month=(1 if cap_one else None))
            st.success("Escala gerada com sucesso!")
            st.write("**Resumo (por domingo):**")
            st.dataframe(piv, use_container_width=True)
            st.write("**Detalhe:**")
            st.dataframe(detail, use_container_width=True)
            st.write("**Resumo por pessoa:**")
            st.dataframe(summary, use_container_width=True)

            out_path = Path(f"schedule_{int(gy)}_{int(gm):02d}.xlsx")
            export_excel(out_path, detail, piv, summary)
            with open(out_path, "rb") as f:
                st.download_button("📥 Baixar Excel", f, file_name=out_path.name, mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        except Exception as e:
            st.error(str(e))

with tabs[3]:
    st.subheader("Histórico")
    conn = get_conn(DB_PATH)
    hist = fetch_history(conn)
    if hist.empty:
        st.info("Sem histórico registrado ainda. Você pode registrar manualmente aqui para melhorar a justiça futura.")
    # Join names
    people = pd.read_sql_query("SELECT id,name FROM members ORDER BY name", conn)
    id_to_name = dict(zip(people["id"], people["name"]))
    if not hist.empty:
        hist["name"] = hist["member_id"].map(id_to_name)
        hist_display = hist[["id","name","date","role"]]
    else:
        hist_display = pd.DataFrame(columns=["id","name","date","role"])
    edited_hist = st.data_editor(hist_display, num_rows="dynamic", use_container_width=True)
    if st.button("💾 Salvar histórico", type="primary"):
        cur = conn.cursor()
        cur.execute("DELETE FROM history")
        for _, r in edited_hist.iterrows():
            n = str(r.get("name","")).strip()
            if not n:
                continue
            mid = None
            for k,v in id_to_name.items():
                if v == n:
                    mid = k; break
            if not mid:
                continue
            cur.execute("INSERT INTO history(id, member_id, date, role) VALUES(?,?,?,?)",
                        (int(r["id"]) if pd.notna(r.get("id", None)) else None,
                         int(mid),
                         str(r.get("date","")),
                         str(r.get("role","")).lower().strip()))
        conn.commit()
        st.success("Histórico atualizado!")
    conn.close()

st.caption("© 2025 — Ferramenta de escala para igrejas. ")



with tabs[4]:
    st.subheader("Relatórios / Carga por pessoa")
    conn = get_conn(DB_PATH)

    # Quick presets
    preset = st.selectbox(
        "Intervalo rápido",
        ["Personalizado", "Mês atual", "Último mês", "Trimestre atual", "Último trimestre", "Ano atual (YTD)"],
        index=0,
        key="rep_preset"
    )

    def month_range(y, m):
        import calendar as _cal
        from datetime import date as _date
        last_day = _cal.monthrange(y, m)[1]
        return _date(y, m, 1), _date(y, m, last_day)

    def quarter_of(dt):
        return (dt.month - 1)//3 + 1

    from datetime import date as _date, timedelta as _td
    today = _date.today()

    if preset == "Mês atual":
        start_date, end_date = month_range(today.year, today.month)
    elif preset == "Último mês":
        prev_year = today.year if today.month > 1 else today.year - 1
        prev_month = today.month - 1 if today.month > 1 else 12
        start_date, end_date = month_range(prev_year, prev_month)
    elif preset == "Trimestre atual":
        q = quarter_of(today)
        start_month = 3*(q-1)+1
        start_date, end_date = month_range(today.year, start_month)
        # end at end of quarter
        end_date = month_range(today.year, start_month+2)[1]
    elif preset == "Último trimestre":
        q = quarter_of(today) - 1
        yr = today.year
        if q == 0:
            q = 4; yr -= 1
        start_month = 3*(q-1)+1
        start_date, end_date = month_range(yr, start_month)
        end_date = month_range(yr, start_month+2)[1]
    elif preset == "Ano atual (YTD)":
        start_date, end_date = _date(today.year,1,1), today
    else:
        colA, colB = st.columns([1,1])
        with colA:
            start_date = st.date_input("Início", value=_date(today.year, 1, 1), key="rep_start")
        with colB:
            end_date = st.date_input("Fim", value=today, key="rep_end")

    roles_sel = st.multiselect("Papéis", options=["kitchen","cleaning","serving"], default=["kitchen","cleaning","serving"], key="rep_roles")
    tol = st.number_input("Tolerância para alerta (nº de serviços)", min_value=0, value=1, step=1, help="Quanto a pessoa pode ficar acima/abaixo do esperado antes de alertar.", key="rep_tol")

    # Data
    members = pd.read_sql_query("SELECT id,name,active,kitchen_eligible FROM members ORDER BY name", conn)
    hist = fetch_history(conn)
    if not hist.empty:
        hist = hist[(hist["date"]>=pd.to_datetime(start_date).date()) & (hist["date"]<=pd.to_datetime(end_date).date())]
        if roles_sel:
            hist = hist[hist["role"].isin(roles_sel)]
    else:
        hist = pd.DataFrame(columns=["id","member_id","date","role"])

    # Determine Sundays in range (prefer calendar include=1 if available)
    cal = pd.read_sql_query("SELECT date, include FROM calendar WHERE date BETWEEN ? AND ?", conn, params=(str(start_date), str(end_date)))
    if not cal.empty and cal["include"].sum() > 0:
        cal["date"] = pd.to_datetime(cal["date"]).dt.date
        sundays = [d for d, inc in zip(cal["date"], cal["include"]) if bool(inc)]
    else:
        # fallback: all Sundays in range
        rng = pd.date_range(start=start_date, end=end_date, freq="W-SUN")
        sundays = [d.date() for d in rng]

    num_sundays = len(sundays)

    # Slot counts per role for the selected period
    k_slots = (REQUIREMENTS["kitchen_per_sunday"] * num_sundays) if "kitchen" in roles_sel else 0
    c_slots = (REQUIREMENTS["cleaning_per_sunday"] * num_sundays) if "cleaning" in roles_sel else 0
    s_slots = (REQUIREMENTS["serving_per_sunday"] * num_sundays) if "serving" in roles_sel else 0

    # Eligible counts
    active = members[members["active"]==1]
    n_active = len(active)
    n_kitch = len(active[active["kitchen_eligible"]==1])

    # Build expected per-person
    expected_map = {}
    for _, r in active.iterrows():
        exp = 0.0
        if k_slots > 0 and n_kitch > 0 and r["kitchen_eligible"]==1:
            exp += k_slots / n_kitch
        if (c_slots + s_slots) > 0 and n_active > 0:
            exp += (c_slots + s_slots) / n_active
        expected_map[int(r["id"])] = exp

    # Actual counts per person in period
    actual = hist.groupby("member_id").size().to_dict() if not hist.empty else {}
    rows = []
    for _, r in active.iterrows():
        mid = int(r["id"])
        act = int(actual.get(mid, 0))
        exp = float(expected_map.get(mid, 0.0))
        diff = act - exp
        rows.append({"name": r["name"], "actual": act, "expected": round(exp,2), "diff": round(diff,2)})

    rep = pd.DataFrame(rows).sort_values(["actual","name"], ascending=[False, True]).reset_index(drop=True)

    st.write("**Carga por pessoa (período selecionado)**")
    st.dataframe(rep, use_container_width=True)

    # Alerts
    over = rep[rep["diff"] > tol].sort_values("diff", ascending=False)
    under = rep[rep["diff"] < -tol].sort_values("diff")

    col1, col2 = st.columns(2)
    with col1:
        st.write("🔺 **Acima do esperado**")
        if over.empty:
            st.success("Sem alertas de excesso.")
        else:
            st.dataframe(over[["name","actual","expected","diff"]], use_container_width=True)
    with col2:
        st.write("🔻 **Abaixo do esperado**")
        if under.empty:
            st.success("Sem alertas de baixa carga.")
        else:
            st.dataframe(under[["name","actual","expected","diff"]], use_container_width=True)

    # Visualization (difference)
    st.write("**Diferença (real - esperado)**")
    viz = rep.set_index("name")[["diff"]]
    st.bar_chart(viz)

    # Ranking por função
    st.markdown("---")
    st.subheader("Ranking por função")
    def role_rank(role_code, display_name, slots, eligible_series):
        if role_code not in roles_sel:
            return
        # expected per person for this role only
        elig_ids = set(eligible_series.index.tolist())
        role_hist = hist[hist["role"]==role_code] if not hist.empty else pd.DataFrame(columns=hist.columns)
        counts = role_hist.groupby("member_id").size().to_dict() if not role_hist.empty else {}
        rows = []
        denom = len(elig_ids) if len(elig_ids)>0 else 1
        exp_per = (slots/denom) if slots>0 else 0.0
        for _, r in active.iterrows():
            mid = int(r["id"])
            if mid in elig_ids:
                act = int(counts.get(mid, 0))
                rows.append({"name": r["name"], "actual": act, "expected": round(exp_per,2), "diff": round(act-exp_per,2)})
        if rows:
            df_role = pd.DataFrame(rows).sort_values(["actual","name"], ascending=[False, True]).reset_index(drop=True)
            st.write(f"**{display_name}** — {slots} vagas no período · {len(elig_ids)} elegíveis")
            st.dataframe(df_role, use_container_width=True)
        else:
            st.info(f"Sem dados para {display_name}.")

    colA, colB, colC = st.columns(3)
    with colA:
        role_rank("kitchen", "Cozinha", k_slots, active[active["kitchen_eligible"]==1].set_index("id")["name"])
    with colB:
        role_rank("cleaning", "Limpeza", c_slots, active.set_index("id")["name"])
    with colC:
        role_rank("serving", "Servir", s_slots, active.set_index("id")["name"])

    # Export
    st.download_button("📥 Baixar CSV do relatório (geral)", rep.to_csv(index=False).encode("utf-8"),
                       file_name=f"relatorio_{start_date}_{end_date}.csv",
                       mime="text/csv")

    conn.close()

with tabs[5]:
    import os
    import requests
    from datetime import date as _date
    from scheduler import get_conn
    st.subheader("Campanhas (WhatsApp) — Pesquisa de Disponibilidade")

    base_url = st.text_input("Base URL do servidor de campanhas (FastAPI)",
                             value=os.getenv("PUBLIC_BASE_URL", "http://localhost:8000"),
                             key="camp_base_url")
    col1, col2, col3 = st.columns(3)
    with col1:
        camp_year = st.number_input("Ano", value=_date.today().year, step=1, key="camp_year")
    with col2:
        camp_month = st.number_input("Mês", value=_date.today().month, min_value=1, max_value=12, step=1, key="camp_month")
    with col3:
        st.caption("Envie mensagens com link para o formulário com checkboxes dos domingos.")
        if st.button("📨 Criar campanha e enviar", type="primary", key="btn_create_campaign"):
            try:
                resp = requests.post(f"{base_url}/campaigns", params={"year": int(camp_year), "month": int(camp_month)})
                if resp.status_code == 200:
                    data = resp.json()
                    st.session_state["last_campaign_id"] = data.get("campaign_id")
                    st.success(f"Campanha {data.get('campaign_id')} criada! Enviados: {data.get('sent')}, sem telefone: {data.get('skipped_no_phone')}.")
                    st.write("Domingos:", ", ".join(data.get("sundays", [])))
                else:
                    st.error(f"Erro ao criar campanha: {resp.status_code} — {resp.text}")
            except Exception as e:
                st.error(f"Falha na requisição: {e}")

    st.markdown("---")
    st.subheader("Status da Campanha")
    colA, colB = st.columns([2,1])
    with colA:
        campaign_id = st.text_input("ID da campanha", value=str(st.session_state.get("last_campaign_id", "")), key="camp_id_input")
    with colB:
        if st.button("🔄 Atualizar status", key="btn_refresh_status"):
            st.session_state["refresh_campaign"] = True

    if st.session_state.get("refresh_campaign", False) and campaign_id:
        try:
            r = requests.get(f"{base_url}/admin/campaigns/{int(campaign_id)}", timeout=10)
            if r.status_code == 200:
                inv = r.json()
                import pandas as pd
                df_inv = pd.DataFrame(inv)
                if not df_inv.empty:
                    df_inv["respondido?"] = df_inv["responded_at"].notna()
                    st.dataframe(df_inv, use_container_width=True)
                    total = len(df_inv)
                    responded = int(df_inv["respondido?"].sum())
                    st.write(f"**Respondidos:** {responded}/{total} · **Pendentes:** {total-responded}")
                else:
                    st.info("Nenhum convite encontrado para este ID.")
            else:
                st.error(f"Erro no servidor: {r.status_code} — {r.text}")
        except Exception as e:
            st.error(f"Falha ao buscar status: {e}")
        finally:
            st.session_state["refresh_campaign"] = False

    st.markdown("---")
    st.subheader("Indisponibilidades do mês (atualizadas)")
    st.caption("Mostra o que já foi gravado no banco pela pesquisa de WhatsApp / formulário.")
    if st.button("📥 Recarregar indisponibilidades do mês", key="btn_reload_unav"):
        st.session_state["reload_unav"] = True

    if st.session_state.get("reload_unav", True):
        from datetime import datetime as _dt
        # Compute month range
        y, m = int(camp_year), int(camp_month)
        import calendar as _cal
        last_day = _cal.monthrange(y, m)[1]
        start_s = f"{y:04d}-{m:02d}-01"
        end_s = f"{y:04d}-{m:02d}-{last_day:02d}"

        conn = get_conn(DB_PATH)
        import pandas as pd
        q = """
            SELECT u.id, u.member_id, u.date, u.role, u.note, m.name
            FROM unavailability u
            JOIN members m ON m.id = u.member_id
            WHERE u.date BETWEEN ? AND ?
            ORDER BY u.date, m.name
        """
        df = pd.read_sql_query(q, conn, params=(start_s, end_s))
        conn.close()
        if df.empty:
            st.info("Nenhuma indisponibilidade lançada para este mês (ainda).")
        else:
            st.dataframe(df, use_container_width=True)
        st.session_state["reload_unav"] = False

    st.markdown("> Dica: agende o `reminder_worker.py` para rodar 1x por dia e lembrar quem não respondeu (até 7 dias).")