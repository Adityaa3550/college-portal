"""Sends email. In development, messages are written to var/outbox instead of being sent."""
import json
import logging
import smtplib
import ssl
import time
import urllib.request
from email.message import EmailMessage

from ..config import ROOT, get_settings
from ..models import User

log = logging.getLogger("portal.mail")
BREVO = "https://api.brevo.com/v3/smtp/email"
OUTBOX = ROOT / "var" / "outbox"

_TEXT = {
    "verify": ("Finish setting up your account",
               "Use this link to choose a password and finish signing up. It works once, for 24 hours."),
    "invite": ("You've been invited as an admin",
               "Use this link to choose a password and open the admin panel. It works once, for 3 days."),
    "reset": ("Reset your password",
              "Use this link to choose a new password. It works once, for 30 minutes."),
    "exists": ("You already have an account",
               "Someone, probably you, tried to sign up with this email. You already have an account, "
               "so you can sign in here, or use 'Forgot password' on the same page."),
}


def _send_brevo(address: str, subject: str, body: str) -> None:
    """Sends over HTTPS, for hosts that block the usual email ports."""
    s = get_settings()
    data = {"sender": {"name": s.portal_name, "email": s.mail_from}, "to": [{"email": address}],
            "subject": subject, "textContent": body}
    request = urllib.request.Request(BREVO, json.dumps(data).encode(), {
        "api-key": s.brevo_api_key, "content-type": "application/json", "accept": "application/json"})
    with urllib.request.urlopen(request, timeout=15):
        pass


def _send(address: str, subject: str, body: str, kind: str) -> None:
    s = get_settings()
    if s.brevo_api_key:
        try:
            _send_brevo(address, " ".join(subject.split()), body)
        except OSError:  # includes refusals such as a wrong key
            log.exception("Could not send %s email", kind)
        return
    msg = EmailMessage()
    msg["Subject"] = " ".join(subject.split())
    msg["From"] = s.mail_from or "portal@localhost"
    msg["To"] = address
    msg.set_content(body)
    if not s.smtp_host:
        OUTBOX.mkdir(parents=True, exist_ok=True)
        target = OUTBOX / f"{time.time_ns()}-{kind}.txt"
        target.write_text(msg.as_string(), encoding="utf-8")
        log.warning("Development mail saved to %s", target)
        return
    try:
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=15) as smtp:
            smtp.starttls(context=ssl.create_default_context())
            if s.smtp_username:
                smtp.login(s.smtp_username, s.smtp_password)
            smtp.send_message(msg)
    except (OSError, smtplib.SMTPException):
        log.exception("Could not send %s email", kind)


def send_account_email(user_name: str, address: str, kind: str, path: str) -> None:
    s = get_settings()
    subject, body = _TEXT[kind]
    _send(address, f"{subject} - {s.portal_name}",
          f"Hello {user_name},\n\n{body}\n\n{s.base_url}{path}\n\n"
          f"If you did not ask for this, you can ignore this email.\n\n{s.portal_name}\n", kind)


def send_seat_email(name: str, address: str, event_title: str, path: str) -> None:
    _send(address, f"You have a seat: {event_title}",
          f"Hello {name},\n\nA seat opened up and you're off the waitlist for {event_title}.\n\n"
          f"{get_settings().base_url}{path}\n\n{get_settings().portal_name}\n", "seat")


def notify_seats(background, event, moved) -> None:
    """Emails everyone who just moved off the waitlist, after the response is sent."""
    for r in moved:
        if r.participant.email:
            background.add_task(send_seat_email, r.participant.full_name, r.participant.email,
                                event.title, f"/events/{event.slug}")


def queue(background, user: User, kind: str, path: str) -> None:
    background.add_task(send_account_email, user.full_name, user.email, kind, path)
