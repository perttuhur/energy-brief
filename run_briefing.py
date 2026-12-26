import html
import json
import os
import re
import smtplib
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote, quote_plus
from zoneinfo import ZoneInfo

import anthropic
import markdown

# Kuinka monta tuntia taaksepäin uutisia haetaan (maanantaisin automaattisesti 72 h)
DEFAULT_LOOKBACK_HOURS = 48
MAX_ITEMS_PER_FEED = 8
MAX_TOTAL_ITEMS = 40


def google_news_rss(query: str, lang: str = "fi") -> str:
    """Rakentaa Google News RSS -hakulinkin suomeksi tai englanniksi."""
    encoded = quote_plus(query)
    if lang == "fi":
        return f"https://news.google.com/rss/search?q={encoded}&hl=fi&gl=FI&ceid=FI:fi"
    return f"https://news.google.com/rss/search?q={encoded}&hl=en&gl=US&ceid=US:en"


def get_rss_feeds() -> list[tuple[str, str]]:
    """Lista kaikista seurattavista RSS-syötteistä."""
    return [
        (
            "Fingrid (virallinen RSS)",
            "https://www.fingrid.fi/api/rss/news?language=fi",
        ),
        (
            "Viranomaiset & kantaverkko (FI)",
            google_news_rss(
                "site:energiavirasto.fi OR site:tem.fi OR site:gasgrid.fi OR site:fingrid.fi/ajankohtaista when:3d",
                lang="fi",
            ),
        ),
        (
            "Sähkömarkkinat & investoinnit (FI)",
            google_news_rss(
                "(sähkömarkkina OR reservimarkkina OR akkuvarasto OR sähkökattila OR datakeskus OR tuulivoima OR vetytalous OR kantaverkko OR pörssisähkö) when:2d",
                lang="fi",
            ),
        ),
        (
            "Yhtiöt & markkinaoptimointi (FI/Nordics)",
            google_news_rss(
                '(Fortum OR Helen OR Kemijoki OR "Merus Power" OR Cactos OR "Capalo AI" OR Vattenfall OR Statkraft OR Sympower OR Fingrid OR Energiavirasto) (energia OR sähkö OR akku OR investointi OR PPA OR reservi) when:2d',
                lang="fi",
            ),
        ),
        (
            "Pohjoismaat & sähköverkot (EN)",
            google_news_rss(
                '("Nord Pool" OR "Fingrid" OR "Svenska kraftnät" OR "Statnett" OR "Nordic power" OR ("BESS" AND (Finland OR Sweden OR Norway))) when:2d',
                lang="en",
            ),
        ),
        (
            "EU-regulaatio & markkinasäännöt (EN)",
            google_news_rss(
                '("ENTSO-E" OR "ACER" OR "European Commission") ("electricity market" OR "energy storage" OR "balancing" OR "power grid" OR "hydrogen") when:2d',
                lang="en",
            ),
        ),
        (
            "Energy-Storage.News",
            "https://www.energy-storage.news/feed/",
        ),
    ]



def clean_html(raw: str, max_len: int = 240) -> str:
    """Poistaa HTML-tagit ja lyhentää tiivistelmän tokenien säästämiseksi."""
    text = html.unescape(raw or "")
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        text = text[: max_len - 1].rstrip() + "…"
    return text


def parse_date(date_str: str | None) -> datetime | None:
    """Jäsentää RSS (RFC 2822) ja Atom (ISO 8601) -aikaleimat UTC-aikaan."""
    if not date_str:
        return None
    date_str = date_str.strip()
    try:
        dt = parsedate_to_datetime(date_str)
        return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        pass
    try:
        dt = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def fetch_rss_news(now_fi: datetime) -> str:
    """Hakee ja suodattaa tuoreimmat uutiset kaikista RSS-syötteistä."""
    lookback_hours = 72 if now_fi.weekday() == 0 else DEFAULT_LOOKBACK_HOURS
    cutoff_utc = now_fi.astimezone(timezone.utc) - timedelta(hours=lookback_hours)
    tz_fi = ZoneInfo("Europe/Helsinki")

    items = []
    seen_keys = set()

    for category, feed_url in get_rss_feeds():
        try:
            req = urllib.request.Request(
                feed_url,
                headers={"User-Agent": "Mozilla/5.0 (compatible; energy-brief-bot/2.0)"},
            )
            with urllib.request.urlopen(req, timeout=12) as resp:
                xml_bytes = resp.read()
            root = ET.fromstring(xml_bytes)
        except Exception as exc:
            print(f"[RSS varoitus] Syöte '{category}' epäonnistui: {exc}")
            continue

        # RSS 2.0 (<item>) tai Atom (<entry>)
        entries = root.findall(".//item")
        is_atom = False
        if not entries:
            entries = root.findall(".//{http://www.w3.org/2005/Atom}entry")
            is_atom = True

        added_from_feed = 0
        for entry in entries:
            if added_from_feed >= MAX_ITEMS_PER_FEED:
                break

            if is_atom:
                ns = "{http://www.w3.org/2005/Atom}"
                title = (entry.findtext(f"{ns}title") or "").strip()
                link_el = entry.find(f"{ns}link")
                link = link_el.attrib.get("href", "").strip() if link_el is not None else ""
                pub_raw = entry.findtext(f"{ns}published") or entry.findtext(f"{ns}updated")
                summary = clean_html(entry.findtext(f"{ns}summary") or "")
                publisher = category
            else:
                title = (entry.findtext("title") or "").strip()
                link = (entry.findtext("link") or "").strip()
                pub_raw = entry.findtext("pubDate")
                summary = clean_html(entry.findtext("description") or "")
                source_el = entry.find("source")
                publisher = (source_el.text.strip() if source_el is not None and source_el.text else category)

            if not title or not link:
                continue

            pub_dt = parse_date(pub_raw)
            if pub_dt and pub_dt < cutoff_utc:
                continue

            # Poistetaan duplikaatit otsikon alun perusteella
            dedup_key = re.sub(r"\W+", "", title.lower())[:55]
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)

            date_str = pub_dt.astimezone(tz_fi).strftime("%d.%m.%Y") if pub_dt else "Päiväys tarkistettava"

            # Google News -otsikoissa on usein " - Lähde" lopussa; siivotaan se
            clean_title = re.sub(r"\s+-\s+[^-]+$", "", title).strip() if "news.google.com" in feed_url else title

            items.append(
                {
                    "category": category,
                    "publisher": publisher,
                    "date": date_str,
                    "sort_dt": pub_dt or now_fi.astimezone(timezone.utc),
                    "title": clean_title,
                    "link": link,
                    "summary": summary,
                }
            )
            added_from_feed += 1

    # Järjestetään uusimmat ensin ja rajataan kokonaismäärä
    items.sort(key=lambda x: x["sort_dt"], reverse=True)
    items = items[:MAX_TOTAL_ITEMS]

    print(f"RSS-haku valmis: {len(items)} tuoretta uutista viimeiseltä {lookback_hours} tunnilta.")

    if not items:
        return f"RSS-syötteistä ei löytynyt yhtään uutista viimeiseltä {lookback_hours} tunnilta."

    lines = [f"Haetut tuoreet uutiset (viimeiset {lookback_hours} h, yhteensä {len(items)} kpl):"]
    for i, it in enumerate(items, 1):
        entry_line = f"{i}. [{it['date']} | {it['publisher']}] {it['title']}\n   URL: {it['link']}"
        if it["summary"] and it["summary"].lower() != it["title"].lower():
            entry_line += f"\n   Tiivistelmä: {it['summary']}"
        lines.append(entry_line)

    return "\n".join(lines)


def fetch_fi_spot_summary(now_fi: datetime) -> str:
    """Hakee kuluvan päivän FI spot-varttihinnat (Nord Pool) Pörssisähkö.net v2 API:sta."""
    url = "https://api.porssisahko.net/v2/latest-prices.json"
    req = urllib.request.Request(url, headers={"User-Agent": "energy-brief-bot/2.0"})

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
      <div class="badge">Nordics &amp; FI &bull; Energy Market Brief</div>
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
    rss_news = fetch_rss_news(now_fi)

    client = anthropic.Anthropic(api_key=api_key)

    # Yksi kevyt API-kutsu ilman web_search-työkalua
    response = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=4000,
        system=system_prompt,
        messages=[
            {
                "role": "user",
                "content": (
                    f"Tänään on {date_fi}. Laadi tämän päivän energia-aamubriiffi "
                    "järjestelmäohjeen mukaisesti.\n\n"
                    "TÄRKEÄÄ: Käytä tietolähteinä AINOASTAAN alla olevaa suoraan "
                    "rajapinnoista ja RSS-syötteistä haettua tuoretta aineistoa. "
                    "Älä keksi uutisia tai linkkejä tämän aineiston ulkopuolelta. "
                    "Jos jossain kategoriassa ei ole alla olevassa aineistossa "
                    "merkittäviä Pohjoismaihin vaikuttavia uutisia, noudata "
                    "hiljaisen päivän sääntöä (*Ei merkittäviä uutisia tänään.*).\n\n"
                    "=== 1. VAHVISTETTU SPOT-MARKKINADATA ===\n"
                    f"{spot_summary}\n\n"
                    "=== 2. TUOREET UUTISET JA TIEDOTTEET (RSS) ===\n"
                    f"{rss_news}"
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

    usage = response.usage
    print(
        f"Briiffi valmis: briefings/{date_iso}.md & docs/index.html "
        f"(stop_reason={response.stop_reason}, input_tokens={usage.input_tokens}, "
        f"output_tokens={usage.output_tokens})"
    )


if __name__ == "__main__":
    main()
