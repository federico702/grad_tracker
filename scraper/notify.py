"""Alerts for new roles: a GitHub issue (GitHub emails you about it) and, optionally, SMTP email."""
from __future__ import annotations

import os
import smtplib
from email.mime.text import MIMEText

import requests


def digest(new_rows: list[dict], opened: list[dict]) -> tuple[str, str]:
    n = len(new_rows)
    title = f"{n} new graduate role{'s' if n != 1 else ''}" if n else "Programme pages changed"
    lines = []
    for r in sorted(new_rows, key=lambda r: (r["firm"], r["title"])):
        extra = f" · deadline {r['deadline']}" if r.get("deadline") and r["deadline"] != "rolling" else ""
        lines.append(f"- **{r['firm']}**: [{r['title']}]({r['url']}) · {r['loc'] or 'Europe'}{extra}")
    if opened:
        lines.append("\n**Programme pages now showing as open**")
        lines += [f"- **{w['firm']}**: [{w['label']}]({w['url']})" for w in opened]
    site = os.environ.get("SITE_URL", "")
    if site:
        lines.append(f"\nFull tracker: {site}")
    return title, "\n".join(lines)


def github_issue(title: str, body: str) -> None:
    repo, token = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_TOKEN")
    if not (repo and token):
        return
    r = requests.post(f"https://api.github.com/repos/{repo}/issues",
                      headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
                      json={"title": title, "body": body, "labels": ["new-roles"]}, timeout=30)
    print("issue:", r.status_code)


def email(title: str, body: str) -> None:
    host, user, pw, to = (os.environ.get(k) for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASS", "ALERT_TO"))
    if not (host and user and pw and to):
        return
    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"], msg["From"], msg["To"] = f"[grad-tracker] {title}", user, to
    with smtplib.SMTP(host, int(os.environ.get("SMTP_PORT", "587")), timeout=30) as s:
        s.starttls()
        s.login(user, pw)
        s.sendmail(user, [x.strip() for x in to.split(",")], msg.as_string())
    print("email sent")
