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


def _send_gmail(address: str, subject: str, body: str) -> None:
    """Sends through the owner's Google script (docs/gmail-sender.gs), for hosts that block the usual email ports."""
    s = get_settings()
    data = {"key": s.gmail_script_key, "to": address, "subject": subject, "body": body, "name": s.portal_name}
    request = urllib.request.Request(s.gmail_script_url, json.dumps(data).encode(), {"content-type": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as reply:
        answer = reply.read(2000).decode("utf-8", "replace").strip()
    if answer != "sent":  # Google answers 200 even when the script fails or asks for a sign-in
        raise OSError("The Google script has a different key" if answer == "wrong key" else
                      "The Google script did not send it. Check that it is deployed with access for Anyone, "
                      "and that today's limit is not used up")


def _send(address: str, subject: str, body: str, kind: str) -> bool:
    s = get_settings()
    if not s.emails:
        return False
    if s.gmail_script_url:
        try:
            _send_gmail(address, " ".join(subject.split()), body)
            return True
        except OSError:  # includes refusals and timeouts
            log.exception("Could not send %s email", kind)
            return False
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
        return True
    try:
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=15) as smtp:
            smtp.starttls(context=ssl.create_default_context())
            if s.smtp_username:
                smtp.login(s.smtp_username, s.smtp_password)
            smtp.send_message(msg)
        return True
    except (OSError, smtplib.SMTPException):
        log.exception("Could not send %s email", kind)
        return False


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


def send_test(address: str) -> bool:
    return _send(address, f"Test email - {get_settings().portal_name}",
                 "Email is working. Sign-up and password links will arrive like this one.\n", "test")
