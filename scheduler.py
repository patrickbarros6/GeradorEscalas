
import random
import pandas as pd
from datetime import date, datetime
import calendar
import sqlite3
from pathlib import Path

REQUIREMENTS = {"kitchen_per_sunday": 2, "cleaning_per_sunday": 4, "serving_per_sunday": 2}
MIN_GAP_DAYS_DEFAULT = 14
RANDOM_SEED = 42

def get_conn(db_path):
    return sqlite3.connect(db_path, detect_types=sqlite3.PARSE_DECLTYPES)

def ensure_schema(db_path):
    conn = get_conn(db_path)
    cur = conn.cursor()
    cur.executescript("""
    CREATE TABLE IF NOT EXISTS members (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT UNIQUE NOT NULL,
        kitchen_eligible INTEGER NOT NULL DEFAULT 0,
        active INTEGER NOT NULL DEFAULT 1,
        phone TEXT -- WhatsApp (E.164), opcional
    );
    CREATE TABLE IF NOT EXISTS calendar (
        date TEXT PRIMARY KEY,
        include INTEGER NOT NULL DEFAULT 1,
        note TEXT
    );
    CREATE TABLE IF NOT EXISTS unavailability (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        member_id INTEGER NOT NULL,
        date TEXT NOT NULL,
        role TEXT, -- 'kitchen' | 'cleaning' | 'serving' | NULL
        note TEXT,
        FOREIGN KEY(member_id) REFERENCES members(id)
    );
    CREATE TABLE IF NOT EXISTS history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        member_id INTEGER NOT NULL,
        date TEXT NOT NULL,
        role TEXT NOT NULL, -- 'kitchen' | 'cleaning' | 'serving'
        FOREIGN KEY(member_id) REFERENCES members(id)
    );
    CREATE TABLE IF NOT EXISTS survey_campaigns (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        year INTEGER NOT NULL,
        month INTEGER NOT NULL,
        created_at TEXT NOT NULL,
        message_template TEXT
    );
    CREATE TABLE IF NOT EXISTS survey_invites (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        campaign_id INTEGER NOT NULL,
        member_id INTEGER NOT NULL,
        token TEXT UNIQUE NOT NULL,
        sent_at TEXT,
        responded_at TEXT,
        last_reminder_at TEXT,
        reminders_sent INTEGER NOT NULL DEFAULT 0,
        available_all INTEGER NOT NULL DEFAULT 0,
        FOREIGN KEY (campaign_id) REFERENCES survey_campaigns(id),
        FOREIGN KEY (member_id) REFERENCES members(id)
    );
    CREATE INDEX IF NOT EXISTS idx_invites_token ON survey_invites(token);
    """)

    # Adiciona coluna phone se ainda não existir
    cur.execute("PRAGMA table_info(members)")
    cols = [r[1] for r in cur.fetchall()]
    if "phone" not in cols:
        try:
            cur.execute("ALTER TABLE members ADD COLUMN phone TEXT")
        except Exception:
            pass
        conn.commit()
        conn.close()

def _get_sundays(year:int, month:int):
    c = calendar.Calendar(firstweekday=calendar.SUNDAY)
    return [d for week in c.monthdatescalendar(year, month) for d in week if d.month == month and d.weekday() == 6]

def fetch_members(conn):
    df = pd.read_sql_query("SELECT * FROM members WHERE active=1 ORDER BY name", conn)
    return df

def fetch_unavailability(conn):
    df = pd.read_sql_query("SELECT * FROM unavailability", conn)
    if not df.empty:
        df["date"] = pd.to_datetime(df["date"]).dt.date
    return df

def fetch_history(conn):
    df = pd.read_sql_query("SELECT * FROM history", conn)
    if not df.empty:
        df["date"] = pd.to_datetime(df["date"]).dt.date
    return df

def fetch_calendar(conn, year, month):
    df = pd.read_sql_query("SELECT * FROM calendar", conn)
    if df.empty:
        return pd.DataFrame(columns=["date","include","note"])
    df["date"] = pd.to_datetime(df["date"]).dt.date
    return df[(df["date"].apply(lambda d: d.year==year and d.month==month))]

def _build_stats(members_df, history_df):
    # stats per member_id
    ids = set(members_df["id"].tolist())
    stats = {i: {"total":0, "kitchen":0, "cleaning":0, "serving":0, "last_date":None, "last_role":None} for i in ids}
    for _, r in history_df.sort_values("date").iterrows():
        mid = int(r["member_id"])
        role = str(r["role"]).lower().strip()
        if mid not in stats:
            stats[mid] = {"total":0, "kitchen":0, "cleaning":0, "serving":0, "last_date":None, "last_role":None}
        stats[mid]["total"] += 1
        if role in ("kitchen","cleaning","serving"):
            stats[mid][role] += 1
            d = r["date"]
            last_d = stats[mid]["last_date"]
            if (last_d is None) or (d > last_d):
                stats[mid]["last_date"] = d
                stats[mid]["last_role"] = role
    return stats

def _within_gap(s, sunday_date, gap_days):
    last = s.get("last_date")
    if last is None:
        return True
    return (sunday_date - last).days >= gap_days

def _is_unavailable(member_id, role, date_obj, unavail_any, unavail_role):
    if member_id in unavail_any and date_obj in unavail_any[member_id]:
        return True
    if (member_id, role) in unavail_role and date_obj in unavail_role[(member_id, role)]:
        return True
    return False

def _score(mid, role, stats, sunday_date, recent_days_window=28):
    s = stats.get(mid, {"total":0, "kitchen":0, "cleaning":0, "serving":0, "last_date":None, "last_role":None})
    base = s["total"]
    role_bias = 0.2 * s.get(role, 0)
    recent_pen = 0.0
    if s["last_date"] is not None:
        delta = (sunday_date - s["last_date"]).days
        if 0 <= delta <= recent_days_window:
            recent_pen = 2.0 * (1 - delta / recent_days_window)
    same_role_pen = 0.5 if s["last_role"] == role else 0.0
    return base + role_bias + recent_pen + same_role_pen

def _pick(candidates, k, role, stats, sunday_date, picked_today, unavail_any, unavail_role, min_gap_days, monthly_cap=None, max_per_month=None):
    gap = min_gap_days
    rnd = random.Random(RANDOM_SEED + hash(str(sunday_date)) + hash(role))
    while True:
        filtered = []
        for mid in candidates:
            if mid in picked_today:
                continue
            if _is_unavailable(mid, role, sunday_date, unavail_any, unavail_role):
                continue
            # monthly cap filter
            if (max_per_month is not None) and (monthly_cap is not None) and (monthly_cap.get(mid, 0) >= max_per_month):
                continue
                continue
            s = stats.get(mid, {})
            if _within_gap(s, sunday_date, gap):
                filtered.append(mid)
        if len(filtered) >= k or gap == 0:
            break
        gap = max(0, gap - 7)

    if len(filtered) < k:
        raise RuntimeError(f"Sem candidatos suficientes para {role} em {sunday_date}. Faltam {k - len(filtered)}.")

    rnd.shuffle(filtered)
    scored = [( _score(mid, role, stats, sunday_date), mid) for mid in filtered]
    scored.sort(key=lambda x: x[0])
    return [mid for _, mid in scored[:k]]

def _build_unavailability_maps(unavail_df):
    any_role = {}
    role_specific = {}
    for _, r in unavail_df.iterrows():
        mid = int(r["member_id"])
        d = r["date"]
        rl = str(r.get("role","") or "").strip().lower()
        if rl:
            role_specific.setdefault((mid, rl), set()).add(d)
        else:
            any_role.setdefault(mid, set()).add(d)
    return any_role, role_specific

def get_target_dates(conn, year, month, use_calendar=False, selected_dates=None, skip_dates=None):
    selected_dates = selected_dates or []
    skip_dates = set(skip_dates or [])
    if use_calendar:
        cdf = fetch_calendar(conn, year, month)
        if not cdf.empty:
            chosen = [d for d, inc in zip(cdf["date"], cdf["include"]) if bool(inc)]
            return [d for d in chosen if d not in skip_dates]
    if selected_dates:
        return [d for d in selected_dates if d.year==year and d.month==month and d not in skip_dates]
    # default: all Sundays
    sundays = _get_sundays(year, month)
    return [d for d in sundays if d not in skip_dates]

def generate_schedule(db_path, year, month, use_calendar=False, selected_dates=None, skip_dates=None,
                      min_gap_days=MIN_GAP_DAYS_DEFAULT, requirements=None, seed=RANDOM_SEED, max_per_month=None):
    random.seed(seed)
    conn = get_conn(db_path)
    members = fetch_members(conn)
    if members.empty:
        raise RuntimeError("Nenhum membro ativo cadastrado.")
    # pools
    kitchen_ids = members[members["kitchen_eligible"]==1]["id"].tolist()
    service_ids = members["id"].tolist()
    if len(kitchen_ids) == 0:
        raise RuntimeError("Nenhum membro elegível para cozinha (KitchenPeople).")
    unavail = fetch_unavailability(conn)
    hist = fetch_history(conn)
    dates = get_target_dates(conn, year, month, use_calendar, selected_dates, skip_dates)
    if not dates:
        raise RuntimeError("Nenhuma data alvo definida para gerar.")

    any_unavail, role_unavail = _build_unavailability_maps(unavail)
    stats = _build_stats(members, hist)
    monthly_cap = {}

    req = requirements or REQUIREMENTS
    records = []
    for d in sorted(dates):
        picked = set()

        # kitchen
        kuch = _pick(kitchen_ids, req["kitchen_per_sunday"], "kitchen", stats, d, picked, any_unavail, role_unavail, min_gap_days, monthly_cap, max_per_month)
        for mid in kuch:
            picked.add(mid)
            rec = {"date": d, "role":"kitchen", "member_id": mid}
            records.append(rec)
            # update stats
            s = stats.setdefault(mid, {"total":0,"kitchen":0,"cleaning":0,"serving":0,"last_date":None,"last_role":None})
            s["total"]+=1; s["kitchen"]+=1; s["last_date"]=d; s["last_role"]="kitchen"; monthly_cap[mid] = monthly_cap.get(mid,0)+1

        # cleaning
        clean = _pick(service_ids, req["cleaning_per_sunday"], "cleaning", stats, d, picked, any_unavail, role_unavail, min_gap_days, monthly_cap, max_per_month)
        for mid in clean:
            picked.add(mid)
            rec = {"date": d, "role":"cleaning", "member_id": mid}
            records.append(rec)
            s = stats.setdefault(mid, {"total":0,"kitchen":0,"cleaning":0,"serving":0,"last_date":None,"last_role":None})
            s["total"]+=1; s["cleaning"]+=1; s["last_date"]=d; s["last_role"]= "cleaning"; monthly_cap[mid] = monthly_cap.get(mid,0)+1

        # serving
        serv_candidates = [mid for mid in service_ids if mid not in picked]
        serv = _pick(serv_candidates, req["serving_per_sunday"], "serving", stats, d, picked, any_unavail, role_unavail, min_gap_days, monthly_cap, max_per_month)
        for mid in serv:
            picked.add(mid)
            rec = {"date": d, "role":"serving", "member_id": mid}
            records.append(rec)
            s = stats.setdefault(mid, {"total":0,"kitchen":0,"cleaning":0,"serving":0,"last_date":None,"last_role":None})
            s["total"]+=1; s["serving"]+=1; s["last_date"]=d; s["last_role"]="serving"; monthly_cap[mid] = monthly_cap.get(mid,0)+1

    # build output dataframes
    df = pd.DataFrame(records)
    name_map = members.set_index("id")["name"].to_dict()
    df["name"] = df["member_id"].map(name_map)
    df = df[["date","role","name","member_id"]].sort_values(["date","role","name"]).reset_index(drop=True)

    # pivot
    summary_rows = []
    for d, g in df.groupby("date"):
        row = {"date": d}
        for idx, n in enumerate(g[g["role"]=="kitchen"]["name"].tolist(), start=1):
            row[f"Kitchen{idx}"] = n
        for idx, n in enumerate(g[g["role"]=="cleaning"]["name"].tolist(), start=1):
            row[f"Cleaning{idx}"] = n
        for idx, n in enumerate(g[g["role"]=="serving"]["name"].tolist(), start=1):
            row[f"Serving{idx}"] = n
        summary_rows.append(row)
    piv = pd.DataFrame(summary_rows).sort_values("date").reset_index(drop=True)

    # summary per person
    if df.empty:
        summary = pd.DataFrame(columns=["name","total","kitchen","cleaning","serving","last_date","last_role"])
    else:
        g = df.groupby(["name","role"]).size().unstack(fill_value=0)
        g["total"] = g.sum(axis=1)
        # últimas
        last = df.sort_values("date").groupby("name").tail(1)[["name","date","role"]].set_index("name")
        g["last_date"] = last["date"]
        g["last_role"] = last["role"]
        for c in ["kitchen","cleaning","serving"]:
            if c not in g.columns: g[c] = 0
        summary = g.reset_index()[["name","total","kitchen","cleaning","serving","last_date","last_role"]]

    conn.close()
    return df, piv, summary

def export_excel(output_path, detail_df, pivot_df, summary_df):
    import xlsxwriter
    with pd.ExcelWriter(output_path, engine="xlsxwriter") as writer:
        pivot_df.to_excel(writer, sheet_name="Escala", index=False)
        detail_df.to_excel(writer, sheet_name="Detalhe", index=False)
        summary_df.to_excel(writer, sheet_name="Resumo", index=False)
    return str(output_path)
