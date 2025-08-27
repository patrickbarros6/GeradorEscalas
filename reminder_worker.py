
import os
from datetime import datetime, timedelta
import sqlite3
from twilio.rest import Client

DB_PATH = os.getenv("DB_PATH", "church.db")
BASE_URL = os.getenv("PUBLIC_BASE_URL", "http://localhost:8000")
TWILIO_SID = os.getenv("TWILIO_ACCOUNT_SID")
TWILIO_TOKEN = os.getenv("TWILIO_AUTH_TOKEN")
TWILIO_FROM = os.getenv("TWILIO_WHATSAPP_FROM")  # 'whatsapp:+14155238886'

def conn():
    return sqlite3.connect(DB_PATH)

def send_reminders(max_days=7):
    if not (TWILIO_SID and TWILIO_TOKEN and TWILIO_FROM):
        raise RuntimeError("Configure TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN e TWILIO_WHATSAPP_FROM")
    cl = Client(TWILIO_SID, TWILIO_TOKEN)
    c = conn(); cur = c.cursor()
    now = datetime.utcnow()
    # pick invites no response yet, reminders_sent < max_days, and last_reminder_at older than ~24h
    invs = cur.execute("""
        SELECT si.id, si.token, m.name, m.phone, sc.year, sc.month, si.reminders_sent, si.last_reminder_at
        FROM survey_invites si
        JOIN survey_campaigns sc ON sc.id = si.campaign_id
        JOIN members m ON m.id = si.member_id
        WHERE si.responded_at IS NULL
          AND si.reminders_sent < ?
    """, (max_days,)).fetchall()

    sent = 0
    for inv_id, token, name, phone, year, month, rs, last_at in invs:
        if not phone:
            continue
        if last_at:
            try:
                last_dt = datetime.fromisoformat(last_at)
                if (now - last_dt) < timedelta(days=1):
                    continue
            except Exception:
                pass
        link = f"{BASE_URL}/rsvp/{token}"
        msg = (f"Olá {name}! Só lembrando de preencher sua disponibilidade para {month:02d}/{year}. "
               f"Leva 30 segundos: {link}")
        try:
            cl.messages.create(from_=TWILIO_FROM, to=f"whatsapp:{phone}" if not phone.startswith("whatsapp:") else phone, body=msg)
            cur.execute("UPDATE survey_invites SET reminders_sent=reminders_sent+1, last_reminder_at=? WHERE id=?",
                        (now.isoformat(), inv_id))
            sent += 1
        except Exception as e:
            print("Erro ao enviar reminder para", phone, e)
    c.commit(); c.close()
    return sent

if __name__ == "__main__":
    n = send_reminders()
    print("Reminders enviados:", n)
