import json
import os
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import anthropic
from urllib.parse import quote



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
            # Muunnos tukkuhinnaksi: snt/kWh (sis. ALV 25,5 %) -> €/MWh (ALV 0 %)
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
        max_tokens=3500,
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
    header_idx = full_text.find("# Energia-aamubriiffi")
    briefing = full_text[header_idx:] if header_idx != -1 else full_text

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


    print(f"Briiffi tallennettu: briefings/{date_iso}.md (stop_reason={response.stop_reason})")



if __name__ == "__main__":
    main()
