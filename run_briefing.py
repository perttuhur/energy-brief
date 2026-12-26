import json
import os
import re
import smtplib
import urllib.request
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

import anthropic
import markdown


def fetch_fi_spot_summary(now_fi: datetime) -> str:
    """Hakee kuluvan päivän FI spot-varttihinnat (Nord Pool) Pörssisähkö.net v2 API:sta."""
    url = "https://api.porssisahko.net/v2/latest-prices.json"
    req = urllib.request.Request(url, headers={"User-Agent": "energy-brief-bot/1.0"})

    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        return f"Spot-hintojen API-haku epäonnistui ({exc})."

    tz_fi = ZoneInfo("Europe/Helsinki")
    today_date = now_fi.date()
    today_slots = []

    for item in data.get("prices", []):
        start_fi = datetime.fromisoformat(
            item["startDate"].replace("Z", "+00:00")
        ).astimezone(tz_fi)
        if start_fi.date() == today_date:
            price_snt_vat = float(item["price"])
            price_eur_mwh = (price_snt_vat / 1.255) * 10.0
            today_slots.append(
                {
                    "time": start_fi.strftime("%H:%M"),
                    "snt_vat": price_snt_vat,
                    "eur_mwh": price_eur_mwh,
                }
            )

    if not today_slots:
        return "Kuluvan päivän spot-hintoja ei löytynyt rajapinnasta."

    avg_mwh = sum(s["eur_mwh"] for s in today_slots) / len(today_slots)
    avg_snt = sum(s["snt_vat"] for s in today_slots) / len(today_slots)
    min_slot = min(today_slots, key=lambda s: s["eur_mwh"])
    max_slot = max(today_slots, key=lambda s: s["eur_mwh"])
    neg_count = sum(1 for s in today_slots if s["eur_mwh"] < 0)

    return (
        f"Vahvistettu FI Day-Ahead spot-data ({now_fi.strftime('%d.%m.%Y')}, "
        f"lähde: https://porssisahko.net/api, {len(today_slots)} varttia):\n"
        f"- Keskihinta: {avg_mwh:.2f} €/MWh ALV 0 % ({avg_snt:.2f} snt/kWh sis. ALV 25,5 %)\n"
        f"- Halvin vartti ({min_slot['time']}): {min_slot['eur_mwh']:.2f} €/MWh "
        f"({min_slot['snt_vat']:.2f} snt/kWh)\n"
        f"- Kallein vartti ({max_slot['time']}): {max_slot['eur_mwh']:.2f} €/MWh "
        f"({max_slot['snt_vat']:.2f} snt/kWh)\n"
        f"- Negatiivisia vartteja: {neg_count} kpl"
    )


def style_callouts(html_body: str) -> str:
    """Muuntaa GitHubin [!TIP] ja [!NOTE] -lohkot tyylitellyiksi korostuslaatikoiksi."""
    html_body = re.sub(
        r"<blockquote>\s*<p>\[!TIP\]</p>\s*(.*?)</blockquote>",
        r'<div class="callout callout-tip">\1</div>',
        html_body,
        flags=re.DOTALL,
    )
    html_body = re.sub(
        r"<blockquote>\s*<p>\[!NOTE\]</p>\s*(.*?)</blockquote>",
        r'<div class="callout callout-note">\1</div>',
        html_body,
        flags=re.DOTALL,
    )
    html_body = re.sub(
        r"<blockquote>\s*<p>\[!TIP\]\s*(?:<br\s*/?>)?\s*(.*?)</blockquote>",
        r'<div class="callout callout-tip"><p>\1</div>',
        html_body,
        flags=re.DOTALL,
    )
    html_body = re.sub(
        r"<blockquote>\s*<p>\[!NOTE\]\s*(?:<br\s*/?>)?\s*(.*?)</blockquote>",
        r'<div class="callout callout-note"><p>\1</div>',
        html_body,
        flags=re.DOTALL,
    )
    return html_body


def build_html_page(briefing_md: str, date_fi: str) -> str:
    """Rakentaa vihreäteemaisen HTML-uutiskirjeen sekä verkkosivua että sähköpostia varten."""
    # Poistetaan Markdownin H1-otsikko, koska se näytetään HTML-yläpalkissa
    body_md = re.sub(r"^#\s+.*?\n+", "", briefing_md.strip(), count=1)
    body_html = markdown.markdown(body_md, extensions=["tables", "fenced_code"])
    body_html = style_callouts(body_html)

    return f"""<!DOCTYPE html>
<html lang="fi">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Energia-aamubriiffi – {date_fi}</title>
  <style>
    body {{
      margin: 0;
      padding: 24px 12px;
      background-color: #f0f5f2;
      color: #1f2937;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      line-height: 1.65;
    }}
    .container {{
      max-width: 720px;
      margin: 0 auto;
      background: #ffffff;
      border-radius: 14px;
      overflow: hidden;
      box-shadow: 0 8px 28px rgba(15, 118, 110, 0.08);
      border: 1px solid #d9e8e0;
    }}
    .header {{
      background: linear-gradient(135deg, #065f46 0%, #0f766e 100%);
      color: #ffffff;
      padding: 28px 32px;
    }}
    .badge {{
      display: inline-block;
      background: rgba(255, 255, 255, 0.18);
      color: #ecfdf5;
      font-size: 12px;
      font-weight: 600;
      letter-spacing: 0.04em;
      text-transform: uppercase;
      padding: 4px 10px;
      border-radius: 999px;
      margin-bottom: 10px;
    }}
    .header h1 {{
      margin: 0;
      font-size: 24px;
      line-height: 1.25;
      color: #ffffff;
    }}
    .content {{
      padding: 28px 32px;
    }}
    h2 {{
      color: #065f46;
      font-size: 18px;
      margin-top: 28px;
      margin-bottom: 12px;
      padding-bottom: 6px;
      border-bottom: 2px solid #d1fae5;
    }}
    p {{
      margin: 0 0 12px 0;
    }}
    ul {{
      margin: 0 0 16px 0;
      padding-left: 20px;
    }}
    li {{
      margin-bottom: 8px;
    }}
    a {{
      color: #0f766e;
      text-decoration: none;
      font-weight: 500;
    }}
    a:hover {{
      text-decoration: underline;
    }}
    hr {{
      border: 0;
      border-top: 1px solid #e5e7eb;
      margin: 24px 0;
    }}
    .callout {{
      padding: 16px 20px;
      border-radius: 10px;
      margin: 18px 0;
    }}
    .callout-tip {{
      background-color: #ecfdf5;
      border-left: 4px solid #10b981;
      color: #064e3b;
    }}
    .callout-note {{
      background-color: #f0f9ff;
      border-left: 4px solid #0284c7;
      color: #0c4a6e;
    }}
    .callout p:last-child, .callout ul:last-child {{
      margin-bottom: 0;
    }}
    table {{
      width: 100%;
      border-collapse: collapse;
      margin: 16px 0;
      font-size: 14px;
      border-radius: 8px;
      overflow: hidden;
    }}
    th {{
      background-color: #065f46;
      color: #ffffff;
      text-align: left;
      padding: 10px 12px;
      font-weight: 600;
    }}
    td {{
      padding: 10px 12px;
      border-bottom: 1px solid #e5e7eb;
    }}
    tr:nth-child(even) td {{
      background-color: #f8faf9;
    }}
    .footer {{
      background-color: #f8faf9;
      border-top: 1px solid #e5e7eb;
      padding: 16px 32px;
      font-size: 12px;
      color: #6b7280;
      text-align: center;
    }}
  </style>
</head>
<body>
  <div class="container">
    <div class="header">
      <div class="badge">Nordics &amp; FI &bull; Tuta + Ener</div>
      <h1>⚡ Energia-aamubriiffi – {date_fi}</h1>
    </div>
    <div class="content">
      {body_html}
    </div>
    <div class="footer">
      Automaattinen markkinakatsaus &bull; Päivitetty {date_fi}
    </div>
  </div>
</body>
</html>
"""


def send_email(subject: str, html_content: str, plain_text: str) -> None:
    """Lähettää briiffin Gmailin SMTP-palvelimen kautta, jos salaisuudet on määritetty."""
    user = os.environ.get("EMAIL_USER")
    password = os.environ.get("EMAIL_PASS")
    recipient = os.environ.get("EMAIL_TO") or user

    if not user or not password:
        print("EMAIL_USER tai EMAIL_PASS puuttuu – ohitetaan sähköpostilähetys.")
        return

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = f"Energia-aamubriiffi <{user}>"
    msg["To"] = recipient
    msg.attach(MIMEText(plain_text, "plain", "utf-8"))
    msg.attach(MIMEText(html_content, "html", "utf-8"))

    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20) as server:
        server.login(user, password)
        server.sendmail(user, recipient, msg.as_string())

    print(f"Sähköposti lähetetty onnistuneesti osoitteeseen {recipient}.")


def main() -> None:
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY puuttuu ympäristömuuttujista.")

    system_prompt = Path("prompt.txt").read_text(encoding="utf-8")

    now_fi = datetime.now(ZoneInfo("Europe/Helsinki"))
    date_fi = now_fi.strftime("%d.%m.%Y")
    date_iso = now_fi.strftime("%Y-%m-%d")

    spot_summary = fetch_fi_spot_summary(now_fi)

    client = anthropic.Anthropic(api_key=api_key)

    response = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=5000,
        system=system_prompt,
        tools=[
            {
                "type": "web_search_20250305",
                "name": "web_search",
                "max_uses": 8,
            }
        ],
        messages=[
            {
                "role": "user",
                "content": (
                    f"Tänään on {date_fi}. Laadi tämän päivän energia-aamubriiffi "
                    "järjestelmäohjeen mukaisesti käyttäen verkkohakua tuoreimpien "
                    "viimeisen 24–48 tunnin uutisten etsimiseen.\n\n"
                    "Hyödynnä osiossa 2 seuraavaa suoraan rajapinnasta haettua "
                    "vahvistettua markkinadataa (mainitse lähteeksi Pörssisähkö.net / "
                    "Nord Pool ja käytä annettua URL:ia):\n\n"
                    f"{spot_summary}"
                ),
            }
        ],
    )

    text_parts = [
        block.text.strip()
        for block in response.content
        if getattr(block, "type", None) == "text" and getattr(block, "text", "").strip()
    ]

    full_text = "\n\n".join(text_parts)
    header_idx = full_text.find("# ⚡ Energia-aamubriiffi")
    if header_idx == -1:
        header_idx = full_text.find("# Energia-aamubriiffi")
    briefing = full_text[header_idx:] if header_idx != -1 else full_text

    # 1. Tallenna Markdown-tiedostot
    badge_row = (
        f"![Päivämäärä](https://img.shields.io/badge/Briiffi-{quote(date_fi)}-2ea44f?style=for-the-badge) "
        f"![Markkina](https://img.shields.io/badge/Fokus-Nordics_%26_FI-1f6feb?style=for-the-badge) "
        f"![Sektori](https://img.shields.io/badge/Tuta_%2B_Ener-Energiamurros-2ea44f?style=for-the-badge)\n\n"
    )
    final_md = badge_row + briefing + "\n"

    out_dir = Path("briefings")
    out_dir.mkdir(exist_ok=True)
    (out_dir / f"{date_iso}.md").write_text(final_md, encoding="utf-8")
    Path("LATEST.md").write_text(final_md, encoding="utf-8")

    # 2. Tallenna HTML-verkkosivu (GitHub Pages: /docs)
    html_page = build_html_page(briefing, date_fi)
    docs_dir = Path("docs")
    docs_dir.mkdir(exist_ok=True)
    (docs_dir / "index.html").write_text(html_page, encoding="utf-8")

    # 3. Lähetä sähköposti
    send_email(
        subject=f"⚡ Energia-aamubriiffi – {date_fi}",
        html_content=html_page,
        plain_text=briefing,
    )

    print(f"Briiffi valmis: briefings/{date_iso}.md & docs/index.html (stop_reason={response.stop_reason})")


if __name__ == "__main__":
    main()
