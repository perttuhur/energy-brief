import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import anthropic


def main() -> None:
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY puuttuu ympäristömuuttujista.")

    system_prompt = Path("prompt.txt").read_text(encoding="utf-8")

    # Suomen aika (EET/EEST)
    now_fi = datetime.now(ZoneInfo("Europe/Helsinki"))
    date_fi = now_fi.strftime("%d.%m.%Y")
    date_iso = now_fi.strftime("%Y-%m-%d")

    client = anthropic.Anthropic(api_key=api_key)

    # Tarkista tarvittaessa ajantasaisin Sonnet-mallin ID Anthropic Consolesta
    response = client.messages.create(
        model="claude-sonnet-4-5",
        max_tokens=3000,
        system=system_prompt,
        tools=[
            {
                "type": "web_search_20250305",
                "name": "web_search",
                "max_uses": 10,
            }
        ],
        messages=[
            {
                "role": "user",
                "content": (
                    f"Tänään on {date_fi}. Laadi tämän päivän energia-aamubriiffi "
                    "järjestelmäohjeen mukaisesti käyttäen verkkohakua tuoreimpien "
                    "viimeisen 24–48 tunnin uutisten etsimiseen."
                ),
            }
        ],
    )

    # Poimitaan vain varsinaiset tekstiosiot (ohitetaan työkalukutsujen raakadata)
    text_parts = [
        block.text.strip()
        for block in response.content
        if getattr(block, "type", None) == "text" and getattr(block, "text", "").strip()
    ]

    # Jos Claude tulosti lyhyen välilauseen ennen hakuja, otetaan varsinainen briiffi otsikosta alkaen
    full_text = "\n\n".join(text_parts)
    header_idx = full_text.find("# Energia-aamubriiffi")
    briefing = full_text[header_idx:] if header_idx != -1 else full_text

    # Tallennetaan arkistoon ja LATEST.md-tiedostoon
    out_dir = Path("briefings")
    out_dir.mkdir(exist_ok=True)
    (out_dir / f"{date_iso}.md").write_text(briefing + "\n", encoding="utf-8")
    Path("LATEST.md").write_text(briefing + "\n", encoding="utf-8")

    print(f"Briiffi tallennettu onnistuneesti: briefings/{date_iso}.md")


if __name__ == "__main__":
    main()
