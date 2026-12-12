"""Render matches as a Markdown digest, and optionally email it."""

from __future__ import annotations

import os
import smtplib
from datetime import date
from email.message import EmailMessage

from .models import Match
from .profile import Profile

ICON = {"go": "GO", "review": "REVIEW", "no-go": "NO-GO"}


def render(matches: list[Match], profile: Profile, limit: int = 25) -> str:
    lines = [f"# Tender digest for {profile.name}", f"_{date.today().isoformat()} - {len(matches)} matches_", ""]
    if not matches:
        lines.append("No new matching notices.")
    for m in matches[:limit]:
        n = m.notice
        lines.append(f"## [{ICON[m.verdict]}] {n.title}")
        meta = [f"score {m.score:.0%}", n.buyer, n.country]
        if n.deadline:
            meta.append(f"deadline {n.deadline.isoformat()}")
        if n.value_eur:
            meta.append(f"est. EUR {n.value_eur:,.0f}")
        lines.append(" | ".join(x for x in meta if x))
        for r in m.reasons:
            lines.append(f"- {r}")
        if n.url:
            lines.append(f"- {n.url}")
        lines.append("")
    return "\n".join(lines)


def send_email(body: str, subject: str, to: str) -> None:
    """Send via SMTP using SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_FROM."""
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = os.environ.get("SMTP_FROM", os.environ.get("SMTP_USER", "tendermatch@localhost"))
    msg["To"] = to
    msg.set_content(body)
    host = os.environ["SMTP_HOST"]
    port = int(os.environ.get("SMTP_PORT", "587"))
    with smtplib.SMTP(host, port, timeout=30) as smtp:
        smtp.starttls()
        if os.environ.get("SMTP_USER"):
            smtp.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
        smtp.send_message(msg)
