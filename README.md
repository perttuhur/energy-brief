# ⚡ Nordic & FI Energy Market Brief

Automaattinen aamubriiffi Suomen ja Pohjoismaiden sähkömarkkinoista, sääntelystä, energiainvestoinneista ja markkinaoptimoinnista.

👉 **[Lue päivän tuorein briiffi tästä (GitHub Pages)](https://perttuhur.github.io/energy-brief/)**

---

## Mitä järjestelmä tekee?

Skripti ajetaan automaattisesti joka aamu klo 07:00 (EET) GitHub Actionsissa. Se kokoaa, suodattaa ja syntetisoi päivän olennaisimman energia-alan markkinadatan ja uutisvirran yhteen tiiviiseen katsaukseen:

1. **Sähkömarkkinat & järjestelmätilanne:** Päivän vahvistetut FI Day-Ahead -varttihinnat (keskihinta, huippu, pohja, negatiiviset vartit) sekä hintaprofiilin analyysi.
2. **Energiainvestoinnit & teknologia:** BESS-hankkeet, datakeskukset, tuuli- ja aurinkovoima, vetytalous ja kaukolämmön sähköistys.
3. **Lainsäädäntö & regulaatio:** Fingridin, Energiaviraston, TEM:n, ACERin ja EU:n keskeiset linjaukset.
4. **Yritysten liikkeet & markkinaoptimointi:** PPA-sopimukset, aggregaattorit, VPP-ratkaisut ja yritysjärjestelyt.
5. **Kaupallis-tekninen & strateginen näkökulma:** Tiivis analyysi uutisten vaikutuksesta kannattavuuslogiikkaan ja arvonluontiin.

## Arkkitehtuuri ja kustannusoptimointi

* **Automaatio:** GitHub Actions (`cron: "0 5 * * *"`).
* **Datan haku (ilmainen):**
  * **Spot-hinnat:** [Pörssisähkö.net v2 API](https://porssisahko.net/api) (Nord Pool FI 15 min -hinnat).
  * **Uutiset & tiedotteet:** Pythonin XML-jäsentimellä kuratoidut RSS-syötteet (Fingrid, Energiavirasto, TEM, Gasgrid, Energy-Storage.News sekä kohdennetut Google News RSS -haut).
* **Synteesi:** Yksi yksittäinen kutsu Anthropic API:iin (`claude-sonnet-4-6`) ilman kalliita verkkohakusilmukoita. RSS-esikäsittely ja tiukat suojakaiteet (lähdepakko, hiljaisen päivän sääntö, aikarajaus) pitävät kustannuksen muutamassa sentissä per ajo.
* **Jakelu:** Python generoi kerralla Markdown-arkiston (`briefings/` & `LATEST.md`), responsiivisen HTML-verkkosivun (`docs/index.html`) ja lähettää saman katsauksen suoraan sähköpostiin Gmail SMTP:n kautta.

## Repositorion rakenne

* `run_briefing.py` – Datan haku, RSS-suodatus, Claude API -kutsu, HTML-generointi ja SMTP-lähetys.
* `prompt.txt` – Analyytikkoroolin ohjeistus, Markdown-rakenne ja hallusinaatioita estävät suojakaiteet.
* `.github/workflows/daily_briefing.yml` – Päivittäinen ajastus ja automaattinen julkaisu.
* `docs/index.html` – GitHub Pages -verkkosivun lähdetiedosto (päivittyy automaattisesti).
* `briefings/` – Päiväkohtainen Markdown-arkisto.

*Huom: Kaikki API-avaimet ja sähköpostitunnukset on tallennettu GitHub Actions Secrets -hallintaan.*
