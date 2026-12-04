"""Sends alerts by Gmail (SMTP with an app password), with the chart shown in the email."""
import smtplib
from email.message import EmailMessage


def send_email(user: str, app_password: str, to: str, subject: str, html: str, image_path: str | None = None) -> None:
    msg = EmailMessage()
    msg["From"] = f"Analysis Bot <{user}>"
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content("Open this email in HTML view to see the chart.")
    body = html.replace("\n", "<br>")
    if image_path:
        body += '<br><br><img src="cid:chart" style="max-width:100%">'
    msg.add_alternative(f"<div style='font-family:sans-serif;font-size:15px'>{body}</div>", subtype="html")
    if image_path:
        with open(image_path, "rb") as f:
            msg.get_payload()[1].add_related(f.read(), "image", "png", cid="<chart>")
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as s:
        s.login(user, app_password)
        s.send_message(msg)
