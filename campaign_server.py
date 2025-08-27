#uvicorn campaign_server:app --reload --port 8000
import os
import uuid
import calendar
import sqlite3
from datetime import datetime, date
from typing import List, Optional
from pathlib import Path

from fastapi import FastAPI, Request, Form, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from twilio.rest import Client

# ---------------- Config / Env ----------------
DB_PATH = os.getenv("DB_PATH", "church.db")
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "http://localhost:8000")

# Twilio: prefer Account SID + Auth Token; fallback to API Key/Secret + Account SID
TWILIO_ACCOUNT_SID = os.getenv("TWILIO_ACCOUNT_SID")  # AC...
TWILIO_AUTH_TOKEN = os.getenv("TWILIO_AUTH_TOKEN")
TWILIO_API_KEY_SID = os.getenv("TWILIO_API_KEY_SID")  # SK...
TWILIO_API_KEY_SECRET = os.getenv("TWILIO_API_KEY_SECRET")
TWILIO_WHATSAPP_FROM = os.getenv("TWILIO_WHATSAPP_FROM")  # e.g. 'whatsapp:+14155238886' (sandbox)

# ---------------- Helpers ----------------
def conn():
    return sqlite3.connect(DB_PATH)

def get_sundays(year:int, month:int):
    cal = calendar.Calendar(firstweekday=calendar.SUNDAY)
    return [d for w in cal.monthdatescalendar(year, month) for d in w if d.month == month and d.weekday() == 6]

def build_twilio_client() -> Client:
    if TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN:
        return Client(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN)
    if TWILIO_API_KEY_SID and TWILIO_API_KEY_SECRET and TWILIO_ACCOUNT_SID:
        return Client(username=TWILIO_API_KEY_SID, password=TWILIO_API_KEY_SECRET, account_sid=TWILIO_ACCOUNT_SID)
    raise RuntimeError("Configure Twilio: use AC+TOKEN or SK/SECRET + AC via env vars.")

# ---------------- App / Templates ----------------
app = FastAPI(title="Betânia Scheduler — Campaigns")
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))

@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    return templates.TemplateResponse("home.html", {"request": request})

# ---------------- Endpoints ----------------
@app.post("/campaigns")
def create_campaign(year: int, month: int):
    """Create a campaign and send WhatsApp messages with RSVP link to all active members with phone."""
    if not TWILIO_WHATSAPP_FROM:
        raise HTTPException(status_code=500, detail="TWILIO_WHATSAPP_FROM not set.")
    cl = build_twilio_client()

    c = conn(); cur = c.cursor()
    cur.execute("INSERT INTO survey_campaigns(year,month,created_at,message_template) VALUES(?,?,?,?)",
                (year, month, datetime.utcnow().isoformat(), None))
    campaign_id = cur.lastrowid

    members = cur.execute("SELECT id,name,phone FROM members WHERE active=1 ORDER BY name").fetchall()
    sundays = get_sundays(year, month)
    dates_txt = ", ".join([d.isoformat() for d in sundays])

    sent = 0; skipped = 0
    for member_id, name, phone in members:
        if not phone:
            skipped += 1
            continue
        token = str(uuid.uuid4())
        cur.execute("INSERT INTO survey_invites(campaign_id,member_id,token,sent_at) VALUES(?,?,?,?)",
                    (campaign_id, member_id, token, datetime.utcnow().isoformat()))
        link = f"{PUBLIC_BASE_URL}/rsvp/{token}"
        body = (
            f"Olá {name}, tudo bem? Aqui é o automatizador de escalas da Betânia.\n"
            f"Estamos atualizando a base antes de gerar as escalas do mês {month:02d}/{year}.\n\n"
            f"Domingos do mês: {dates_txt}\n\n"
            f"⚠️ Pode nos dizer em quais datas você NÃO poderá servir? "
            f"Clique para responder: {link}\n\n"
            f"Se puder em todas, marque 'Posso em qualquer data'. Obrigado! 🙏"
        )
        try:
            to = phone if str(phone).startswith("whatsapp:") else f"whatsapp:{phone}"
            cl.messages.create(from_=TWILIO_WHATSAPP_FROM, to=to, body=body)
            sent += 1
        except Exception as e:
            # continue sending to other members even if one fails
            print("Erro ao enviar para", phone, e)

    c.commit(); c.close()
    return {"campaign_id": campaign_id, "sent": sent, "skipped_no_phone": skipped, "sundays": [d.isoformat() for d in sundays]}

@app.get("/rsvp/{token}", response_class=HTMLResponse)
def rsvp_form(token: str, request: Request):
    c = conn(); cur = c.cursor()
    inv = cur.execute("SELECT id,campaign_id,member_id,responded_at FROM survey_invites WHERE token=?", (token,)).fetchone()
    if not inv:
        c.close()
        raise HTTPException(status_code=404, detail="Convite não encontrado.")

    invite_id, camp_id, member_id, responded_at = inv
    if responded_at:
        c.close()
        return templates.TemplateResponse("thanks.html", {"request": request, "already": True})

    year, month = cur.execute("SELECT year,month FROM survey_campaigns WHERE id=?", (camp_id,)).fetchone()
    (name,) = cur.execute("SELECT name FROM members WHERE id=?", (member_id,)).fetchone()
    c.close()
    sundays = get_sundays(year, month)
    return templates.TemplateResponse("rsvp.html", {"request": request, "token": token, "name": name, "year": year, "month": month, "sundays": sundays})

@app.post("/rsvp/{token}")
async def rsvp_submit(token: str,
                available_all: Optional[str] = Form(None),
                unavail_dates: Optional[List[str]] = Form(None),
                request: Request = None):
    c = conn(); cur = c.cursor()
    inv = cur.execute("SELECT id,campaign_id,member_id,responded_at FROM survey_invites WHERE token=?", (token,)).fetchone()
    if not inv:
        c.close()
        raise HTTPException(status_code=404, detail="Convite não encontrado.")

    invite_id, camp_id, member_id, responded_at = inv
    if responded_at:
        c.close()
        return RedirectResponse(url=f"/rsvp/{token}", status_code=303)

    if available_all == "on":
        cur.execute("UPDATE survey_invites SET available_all=1, responded_at=? WHERE id=?",
                    (datetime.utcnow().isoformat(), invite_id))
    else:
        dates = unavail_dates or []
        form = await request.form() if request is not None else {}
        for ds in dates:
            note = form.get(f"reason_{ds}", "") if hasattr(form, "get") else ""
            cur.execute("INSERT INTO unavailability(member_id,date,role,note) VALUES(?,?,?,?)",
                        (member_id, ds, None, note))
        cur.execute("UPDATE survey_invites SET responded_at=? WHERE id=?",
                    (datetime.utcnow().isoformat(), invite_id))

    c.commit(); c.close()
    return RedirectResponse(url="/thanks", status_code=303)

@app.get("/thanks", response_class=HTMLResponse)
def thanks(request: Request):
    return templates.TemplateResponse("thanks.html", {"request": request, "already": False})

@app.get("/admin/campaigns/{campaign_id}", response_class=JSONResponse)
def admin_campaign_status(campaign_id: int):
    c = conn(); cur = c.cursor()
    inv = cur.execute("""
        SELECT si.id, si.member_id, si.sent_at, si.responded_at, si.reminders_sent, si.last_reminder_at, si.available_all
        FROM survey_invites si
        WHERE si.campaign_id=?
    """, (campaign_id,)).fetchall()
    members = {mid: name for (mid, name) in c.execute("SELECT id,name FROM members").fetchall()}
    c.close()
    data = [{
        "invite_id": invite_id,
        "member": members.get(member_id, member_id),
        "sent_at": sent_at,
        "responded_at": responded_at,
        "reminders_sent": reminders_sent,
        "last_reminder_at": last_reminder_at,
        "available_all": bool(available_all),
    } for (invite_id, member_id, sent_at, responded_at, reminders_sent, last_reminder_at, available_all) in inv]
    return data
