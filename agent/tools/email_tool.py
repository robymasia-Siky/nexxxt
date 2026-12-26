from __future__ import annotations

import email
import imaplib
import os
import smtplib
from email.header import decode_header
from email.message import EmailMessage
from typing import Any

PRESETS: dict[str, dict[str, Any]] = {
    "gmail.com": {"smtp": ("smtp.gmail.com", 465), "imap": ("imap.gmail.com", 993)},
    "outlook.com": {"smtp": ("smtp.office365.com", 587), "imap": ("outlook.office365.com", 993)},
    "hotmail.com": {"smtp": ("smtp.office365.com", 587), "imap": ("outlook.office365.com", 993)},
    "yahoo.com": {"smtp": ("smtp.mail.yahoo.com", 465), "imap": ("imap.mail.yahoo.com", 993)},
    "icloud.com": {"smtp": ("smtp.mail.me.com", 587), "imap": ("imap.mail.me.com", 993)},
}


def _get_email_settings() -> dict[str, Any] | str:
    addr = os.getenv("EMAIL_ADDRESS", "").strip()
    pwd = os.getenv("EMAIL_PASSWORD", "").strip()
    if not addr or not pwd:
        return (
            "Email non configurata. Imposta EMAIL_ADDRESS e EMAIL_PASSWORD (App Password) "
            "nel file .env della cartella qwen4."
        )
    domain = addr.split("@")[-1].lower() if "@" in addr else ""
    preset = PRESETS.get(domain, {})
    smtp_host = os.getenv("EMAIL_SMTP_HOST") or (preset.get("smtp", ("", 0))[0])
    smtp_port = int(os.getenv("EMAIL_SMTP_PORT") or (preset.get("smtp", ("", 465))[1]))
    imap_host = os.getenv("EMAIL_IMAP_HOST") or (preset.get("imap", ("", 0))[0])
    imap_port = int(os.getenv("EMAIL_IMAP_PORT") or (preset.get("imap", ("", 993))[1]))
    if not smtp_host or not imap_host:
        return "Host SMTP/IMAP mancanti. Configura EMAIL_SMTP_HOST e EMAIL_IMAP_HOST nel file .env."
    return {
        "address": addr,
        "password": pwd,
        "smtp_host": smtp_host,
        "smtp_port": smtp_port,
        "imap_host": imap_host,
        "imap_port": imap_port,
    }


def _decode_str(raw: str | None) -> str:
    if not raw:
        return ""
    parts = decode_header(raw)
    out: list[str] = []
    for content, enc in parts:
        if isinstance(content, bytes):
            out.append(content.decode(enc or "utf-8", errors="replace"))
        else:
            out.append(content)
    return "".join(out)


def send_email(to: str, subject: str, body: str, cc: str | None = None) -> str:
    """Send an email using the user's configured SMTP account."""
    cfg = _get_email_settings()
    if isinstance(cfg, str):
        return cfg

    msg = EmailMessage()
    msg["From"] = cfg["address"]
    msg["To"] = to
    msg["Subject"] = subject
    if cc:
        msg["Cc"] = cc
    msg.set_content(body)

    try:
        if cfg["smtp_port"] == 465:
            with smtplib.SMTP_SSL(cfg["smtp_host"], cfg["smtp_port"], timeout=20) as server:
                server.login(cfg["address"], cfg["password"])
                server.send_message(msg)
        else:
            with smtplib.SMTP(cfg["smtp_host"], cfg["smtp_port"], timeout=20) as server:
                server.starttls()
                server.login(cfg["address"], cfg["password"])
                server.send_message(msg)
        return f"Email inviata con successo a {to} (oggetto: '{subject}')."
    except Exception as exc:
        return f"Errore invio email: {exc}"


def list_emails(limit: int = 5, unread_only: bool = False) -> str:
    """List recent emails from INBOX via IMAP."""
    cfg = _get_email_settings()
    if isinstance(cfg, str):
        return cfg

    try:
        with imaplib.IMAP4_SSL(cfg["imap_host"], cfg["imap_port"]) as mail:
            mail.login(cfg["address"], cfg["password"])
            mail.select("INBOX")
            criterion = "UNSEEN" if unread_only else "ALL"
            status, data = mail.search(None, criterion)
            if status != "OK" or not data or not data[0]:
                return "Nessuna email trovata."
            ids = data[0].split()[-max(1, min(limit, 20)) :]
            lines: list[str] = []
            for eid in reversed(ids):
                _, msg_data = mail.fetch(eid, "(RFC822.HEADER)")
                raw = msg_data[0][1] if msg_data and isinstance(msg_data[0], tuple) else b""
                parsed = email.message_from_bytes(raw)
                subj = _decode_str(parsed.get("Subject"))
                sender = _decode_str(parsed.get("From"))
                date = parsed.get("Date", "")
                lines.append(f"ID {eid.decode()} | {date} | Da: {sender} | Oggetto: {subj}")
            return "\n".join(lines)
    except Exception as exc:
        return f"Errore lettura inbox: {exc}"


def read_email(email_id: str) -> str:
    """Read the full text of a specific email by ID."""
    cfg = _get_email_settings()
    if isinstance(cfg, str):
        return cfg

    try:
        with imaplib.IMAP4_SSL(cfg["imap_host"], cfg["imap_port"]) as mail:
            mail.login(cfg["address"], cfg["password"])
            mail.select("INBOX")
            _, msg_data = mail.fetch(email_id.encode(), "(RFC822)")
            if not msg_data or not isinstance(msg_data[0], tuple):
                return f"Email ID {email_id} non trovata."
            parsed = email.message_from_bytes(msg_data[0][1])
            subj = _decode_str(parsed.get("Subject"))
            sender = _decode_str(parsed.get("From"))
            body = ""
            if parsed.is_multipart():
                for part in parsed.walk():
                    if part.get_content_type() == "text/plain" and "attachment" not in str(part.get("Content-Disposition", "")):
                        payload = part.get_payload(decode=True)
                        if payload:
                            body = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
                            break
            else:
                payload = parsed.get_payload(decode=True)
                if payload:
                    body = payload.decode(parsed.get_content_charset() or "utf-8", errors="replace")
            return f"Da: {sender}\nOggetto: {subj}\n\n{body[:6000]}"
    except Exception as exc:
        return f"Errore lettura email {email_id}: {exc}"


def get_email_schemas() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": "send_email",
                "description": "Send an email via the user's configured SMTP account in .env.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "to": {"type": "string", "description": "Recipient email address."},
                        "subject": {"type": "string", "description": "Email subject."},
                        "body": {"type": "string", "description": "Plain-text email body."},
                        "cc": {"type": "string", "description": "Optional CC email address."},
                    },
                    "required": ["to", "subject", "body"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "list_emails",
                "description": "List recent emails from the user's inbox via IMAP.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "limit": {"type": "integer", "description": "Max emails to return (default 5)."},
                        "unread_only": {"type": "boolean", "description": "Only show unread emails."},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "read_email",
                "description": "Read the full content of an email by ID.",
                "parameters": {
                    "type": "object",
                    "properties": {"email_id": {"type": "string", "description": "Email ID from list_emails."}},
                    "required": ["email_id"],
                },
            },
        },
    ]
