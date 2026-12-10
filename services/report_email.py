"""Monthly QuickChart report email builder and delivery service.

Syllabus topics: FUNCTIONS, DICTIONARIES, EXCEPTIONS, FILE I/O
* Renders an HTML + plain-text monthly summary embedding the QuickChart URL.
* Delivers via Resend (HTTPS API) or SMTP when configured in environment
  variables; otherwise writes a preview HTML file to ``data/processed/`` so
  the feature works cleanly in demos without email credentials.
"""
from datetime import datetime
from email.message import EmailMessage
import html
import os
import smtplib

import requests

import config
from errors import EmailServiceError

RESEND_API_URL = "https://api.resend.com/emails"


def delivery_mode():
    """Return active delivery mode: 'resend', 'smtp', or 'preview'."""
    if config.RESEND_API_KEY:
        return "resend"
    if config.SMTP_HOST:
        return "smtp"
    return "preview"


def _fmt_money(amount, currency="₱"):
    val = float(amount)
    sign = "-" if val < 0 else ""
    return f"{sign}{currency}{abs(val):,.2f}"


def render_monthly_report_email(user, month, month_name, data, chart_url=None,
                                chart_error=None, currency="₱"):
    """Build subject, HTML body, and plain-text body for a monthly report email."""
    totals = data["totals"]
    breakdown = data["breakdown"]
    alerts = data["alerts"]
    shares = data["groups"]["shares"]
    name = user.display_name()

    subject = f"Monthly Budget Report · {month_name} ({name})"

    if chart_url:
        chart_block = (
            f'<p style="margin:16px 0;">'
            f'<img src="{html.escape(chart_url, quote=True)}" '
            f'alt="Spending by category for {html.escape(month_name)}" '
            f'style="max-width:100%;height:auto;border:1px solid #dfe2e6;border-radius:8px;">'
            f"</p>"
            f'<p style="font-size:12px;color:#5c5f66;">Shareable QuickChart link: '
            f'<a href="{html.escape(chart_url, quote=True)}">{html.escape(chart_url)}</a></p>'
        )
    elif chart_error:
        chart_block = (
            f'<p style="padding:10px 12px;background:#fff5db;border:1px solid #f1dc9e;border-radius:8px;'
            f'color:#9a6200;font-size:13px;">Chart image unavailable ({html.escape(chart_error)}). '
            f"Summary totals are included below.</p>"
        )
    else:
        chart_block = '<p style="color:#5c5f66;font-size:13px;">No expenses recorded for this month yet.</p>'

    if alerts:
        alert_items = "".join(
            f"<li><strong>{html.escape(a['category'])}</strong>: {a['percent']}% used "
            f"({_fmt_money(a['spent'], currency)} of {_fmt_money(a['limit'], currency)})</li>"
            for a in alerts
        )
        alert_block = f"<h3>Budget alerts</h3><ul>{alert_items}</ul>"
    else:
        alert_block = "<p>All budgets are within limits.</p>"

    cat_rows = "".join(
        f"<tr><td style='padding:6px 8px;border-bottom:1px solid #eee;'>{html.escape(cat)}</td>"
        f"<td style='padding:6px 8px;border-bottom:1px solid #eee;text-align:right;'>"
        f"{html.escape(_fmt_money(amt, currency))}</td></tr>"
        for cat, amt in breakdown.items()
    ) or "<tr><td colspan='2' style='padding:6px 8px;color:#5c5f66;'>No expenses recorded.</td></tr>"

    share_rows = "".join(
        f"<li><strong>{html.escape(s['name'])}</strong>: {html.escape(_fmt_money(s['total'], currency))} "
        f"({s['share']}% of income · target {s['target']}%)</li>"
        if s["share"] is not None
        else f"<li><strong>{html.escape(s['name'])}</strong>: {html.escape(_fmt_money(s['total'], currency))}</li>"
        for s in shares
    )

    savings_text = f"{totals['savings_rate']}%" if totals["savings_rate"] is not None else "—"
    html_body = f"""<!doctype html>
<html>
<body style="margin:0;padding:20px;background:#f6f7f9;font-family:system-ui,-apple-system,Segoe UI,Roboto,Arial,sans-serif;color:#191919;">
  <div style="max-width:640px;margin:0 auto;background:#ffffff;border:1px solid #dfe2e6;border-radius:12px;padding:24px;">
    <p style="margin:0 0 4px;font-size:12px;color:#5c5f66;text-transform:uppercase;letter-spacing:.05em;">Personal Budget &amp; Expense Analyzer</p>
    <h1 style="margin:0 0 8px;font-size:22px;">{html.escape(month_name)} Report</h1>
    <p style="margin:0 0 16px;color:#5c5f66;">Prepared for {html.escape(name)} (@{html.escape(user.username)})</p>
    <table style="width:100%;border-collapse:collapse;margin-bottom:16px;">
      <tr>
        <td style="padding:10px;background:#f6f7f9;border-radius:8px;"><strong>Income</strong><br>{html.escape(_fmt_money(totals['income'], currency))}</td>
        <td style="width:8px;"></td>
        <td style="padding:10px;background:#f6f7f9;border-radius:8px;"><strong>Expenses</strong><br>{html.escape(_fmt_money(totals['expense'], currency))}</td>
        <td style="width:8px;"></td>
        <td style="padding:10px;background:#f6f7f9;border-radius:8px;"><strong>Net ({html.escape(savings_text)} saved)</strong><br>{html.escape(_fmt_money(totals['net'], currency))}</td>
      </tr>
    </table>
    {chart_block}
    {alert_block}
    <h3>Spending by category</h3>
    <table style="width:100%;border-collapse:collapse;">{cat_rows}</table>
    <h3>50/30/20 Needs, wants &amp; savings</h3>
    <ul>{share_rows}</ul>
  </div>
</body>
</html>"""

    lines = [
        f"Personal Budget & Expense Analyzer - {month_name} ({month})",
        f"Prepared for: {name} (@{user.username})",
        "",
        f"Income:   {_fmt_money(totals['income'], currency)}",
        f"Expenses: {_fmt_money(totals['expense'], currency)}",
        f"Net:      {_fmt_money(totals['net'], currency)} (Saved: {savings_text})",
        "",
    ]
    if chart_url:
        lines.append(f"QuickChart image: {chart_url}")
    elif chart_error:
        lines.append(f"Chart unavailable: {chart_error}")
    if breakdown:
        lines += ["", "Spending by category:"]
        lines += [f"  - {cat}: {_fmt_money(amt, currency)}" for cat, amt in breakdown.items()]
    if alerts:
        lines += ["", "Budget alerts:"]
        lines += [f"  - {a['category']}: {a['percent']}% used" for a in alerts]

    return {"subject": subject, "html": html_body, "text": "\n".join(lines)}


def _save_preview_file(to_email, html_body, outbox_dir):
    folder = outbox_dir or config.DATA_PROCESSED_DIR
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    safe_name = f"report-email-{stamp}.html"
    path = os.path.join(folder, safe_name)
    try:
        os.makedirs(folder, exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(f"<!-- Recipient: {html.escape(to_email)} -->\n{html_body}")
        return path
    except OSError:
        return None


def send_report_email(to_email, subject, html_body, text_body, outbox_dir=None):
    """Send via Resend or SMTP when configured, or save an HTML preview otherwise."""
    mode = delivery_mode()
    if mode == "resend":
        try:
            response = requests.post(
                RESEND_API_URL,
                headers={"Authorization": f"Bearer {config.RESEND_API_KEY}"},
                json={
                    "from": config.REPORT_EMAIL_FROM,
                    "to": [to_email],
                    "subject": subject,
                    "html": html_body,
                    "text": text_body,
                },
                timeout=config.API_TIMEOUT_SECONDS,
            )
            response.raise_for_status()
            payload = response.json()
        except requests.RequestException as exc:
            raise EmailServiceError(f"Email service unavailable: {exc}") from exc
        except ValueError as exc:
            raise EmailServiceError("Email service returned an unexpected response.") from exc
        return {
            "mode": "resend",
            "sent": True,
            "to": to_email,
            "message_id": payload.get("id"),
            "preview_path": None,
        }

    if mode == "smtp":
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = config.REPORT_EMAIL_FROM or config.SMTP_USER
        msg["To"] = to_email
        msg.set_content(text_body)
        msg.add_alternative(html_body, subtype="html")
        try:
            if config.SMTP_PORT == 465:
                with smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PORT, timeout=10) as server:
                    if config.SMTP_USER:
                        server.login(config.SMTP_USER, config.SMTP_PASSWORD)
                    server.send_message(msg)
            else:
                with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=10) as server:
                    server.ehlo()
                    if server.has_extn("starttls"):
                        server.starttls()
                    if config.SMTP_USER:
                        server.login(config.SMTP_USER, config.SMTP_PASSWORD)
                    server.send_message(msg)
        except (smtplib.SMTPException, OSError) as exc:
            raise EmailServiceError(f"SMTP delivery failed: {exc}") from exc
        return {
            "mode": "smtp",
            "sent": True,
            "to": to_email,
            "message_id": None,
            "preview_path": None,
        }

    saved_path = _save_preview_file(to_email, html_body, outbox_dir=outbox_dir)
    return {
        "mode": "preview",
        "sent": False,
        "to": to_email,
        "message_id": None,
        "preview_path": saved_path,
    }
