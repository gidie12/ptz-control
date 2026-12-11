# Statistiek van PTZ Control (Cloudflare Worker)

Je eigen overzichtspagina met:

- hoeveel installaties van PTZ Control actief zijn en hoe vaak ze gebruikt worden (per week, per versie);
- **of het volgen beter wordt**: per versie, per week en per camera hoe vaak de persoon buiten het kader of uit beeld
  was, de afwijking, richtingwissels en persoonswissels;
- de volledige **meetlogs** van het volgen (om te downloaden en naar Claude te sturen voor een analyse).

PTZ Control stuurt dit vanzelf zodra het adres en token in de release zijn ingebouwd (stap 8). In de app is alleen
*uitzetten* mogelijk (Menu → Instellingen → Statistiek); adres en token zijn daar niet te zien. Er gaan nooit beelden, gezichten, cameranamen of -adressen, presetnamen, wachtwoorden of IP-adressen mee.

![Overzichtspagina](../../docs/screenshots/statistiek-overzicht.png)

## Kosten

Gratis binnen de gratis laag van Cloudflare: Workers (100.000 verzoeken per dag), D1 (5 GB) en R2 (10 GB, ca.
2–3 MB per dienst met volgen). Voor R2 vraagt Cloudflare wel eenmalig een betaalmethode, ook als je binnen de
gratis laag blijft.

## Neerzetten (eenmalig, ca. 15 minuten)

Je hebt nodig: een Cloudflare-account, je domein in Cloudflare (DNS via Cloudflare) en Node.js 18 of nieuwer op je
computer. Alle opdrachten in deze map (`cloudflare/statistiek`).

1. **Inloggen en installeren**
   ```bash
   cd cloudflare/statistiek
   npm install
   npx wrangler login
   ```
2. **Database aanmaken**
   ```bash
   npx wrangler d1 create ptz-statistiek
   ```
   Kopieer het `database_id` uit de uitvoer naar `wrangler.toml` (vervang `VUL-HIER-HET-ID-IN`). Dan de tabellen:
   ```bash
   npx wrangler d1 execute ptz-statistiek --remote --file=schema.sql
   ```
3. **Opslag voor de meetlogs aanmaken** (R2; zet R2 eerst aan in het Cloudflare-dashboard onder *R2*)
   ```bash
   npx wrangler r2 bucket create ptz-meetlogs
   ```
4. **Twee geheimen instellen**
   ```bash
   npx wrangler secret put INGEST_TOKEN     # token voor PTZ Control: lang en willekeurig
   npx wrangler secret put VIEW_PASSWORD    # wachtwoord voor de overzichtspagina
   ```
   Een goed token maken: `node -e "console.log(require('crypto').randomBytes(24).toString('hex'))"`.
5. **Neerzetten**
   ```bash
   npx wrangler deploy
   ```
   Je krijgt een adres als `https://ptz-statistiek.<jouw-naam>.workers.dev`. Dat werkt meteen.
6. **Eigen adres (optioneel)**: Cloudflare-dashboard → *Workers & Pages* → `ptz-statistiek` → *Settings* →
   *Domains & Routes* → *Add* → *Custom domain*, bijv. `statistiek.jouwdomein.nl`.
7. **Proberen vanuit de broncode**: start PTZ Control met de omgevingsvariabelen `PTZ_STAT_URL` (het adres uit stap 5
   of 6) en `PTZ_STAT_TOKEN` (het `INGEST_TOKEN`). Op de overzichtspagina (log in met een willekeurige gebruikersnaam en
   het `VIEW_PASSWORD`) staat de installatie er dan binnen een minuut bij.
8. **Standaard aan in de losse app** (releases): zet in GitHub bij de repo onder *Settings → Secrets and variables →
   Actions* twee *repository secrets*: `PTZ_STAT_URL` (het adres uit stap 5 of 6) en `PTZ_STAT_TOKEN` (het
   `INGEST_TOKEN`). De bouw-workflow bakt ze dan in de app (`statistiek.json`, token licht versleuteld). Elke nieuwe
   installatie van die release stuurt daarna vanzelf statistiek, zonder dat iemand iets hoeft in te vullen; uitzetten
   kan onder Instellingen → Statistiek. Zonder secrets stuurt de app niets.

   Let op: het token zit in de app en iedereen die de app uit elkaar haalt kan het vinden. Het geeft alleen recht om
   statistiek te **sturen** (niet om iets te lezen); het ergste wat iemand ermee kan is nepcijfers sturen, en dat
   beperken de dagelijkse grenzen hieronder. Dan maak je een
   nieuw token (`wrangler secret put INGEST_TOKEN` + het secret in GitHub) en breng je een nieuwe release uit.

**Extra beveiliging (optioneel):** zet in het dashboard *Zero Trust → Access* een applicatie op je eigen adres met
alleen jouw e-mailadres, en sluit het pad `/v1/` uit (daar komt PTZ Control binnen, met het token).

## Wat er binnenkomt

| Wat | Wanneer | Waar |
|---|---|---|
| Seintje: versie, Windows/Mac, soort installatie, aantal camera's, minuten aan, minuten volgen, aantal opgeroepen presets, welke functies aan staan | 1× per dag | D1 `pings` |
| Samenvatting per keer volgen (per camera): buiten het kader, uit beeld, afwijking, richtingwissels/min, persoonswissels, beelden/s, beeldhoek, gemeten draaisnelheid per stap en vertraging, de afstelling | als volgen stopt (na ≥ 10 s volgen) | D1 `sessies` |
| Meetlog van het volgen (`volgen.csv`, ingepakt; cameranaam → *Camera n*) | 2 minuten nadat er niet meer gevolgd wordt | R2 `ptz-meetlogs`, lijst in D1 `meetlogs` |

Alles heeft een willekeurig installatie-ID dat PTZ Control één keer zelf verzint. De Worker slaat geen IP-adressen op.

## Grenzen per installatie (tegen misbruik van het token)

Het token zit in de app, dus iemand zou er nepcijfers mee kunnen sturen. Daarom weigert de Worker (HTTP 429) wat
boven een ruime dagelijkse grens uitkomt; normaal gebruik blijft daar ver onder.

| Per installatie per dag | Grens | Normaal |
|---|---|---|
| Seintjes | 5 | 1 |
| Volgsessies | 50 | ~20 op een drukke zondag |
| Meetlogs | 50 bestanden, 200 MB | 1–3, 2–3 MB |
| Nieuwe installaties (in totaal) | 5 | 0–1 |

Aanpassen zonder de code te wijzigen: zet in `wrangler.toml` bijvoorbeeld

```toml
[vars]
LIMIT_SESSIE = "100"      # ook: LIMIT_PING, LIMIT_MEETLOG, LIMIT_MEETLOG_MB, LIMIT_NIEUW
```

en draai `npx wrangler deploy`. Weigert de Worker iets, dan bewaart PTZ Control het en probeert het later opnieuw;
op de overzichtspagina staat hoeveel verzoeken er de laatste 7 dagen geweigerd zijn. Gebeurt dat vaak zonder dat jij
iets bijzonders deed, maak dan een nieuw token.

## Opslag en oude gegevens verwijderen

Op de overzichtspagina staat een kaart **Opslag**: hoe groot de database (D1) en de meetlogs (R2) zijn, tegenover het
gratis deel van Cloudflare (5 GB en 10 GB), en hoeveel seintjes, volgsessies en meetlogs erin staan.

Daaronder **Oude gegevens verwijderen**: kies *ouder dan* (30 dagen, 90 dagen, 180 dagen, 1 jaar of alles) en wat weg
mag (meetlogs, volgsessies, seintjes) en klik twee keer op **Verwijderen** (de tweede klik is de bevestiging). Meetlogs
worden uit R2 én uit de lijst gehaald. Dit kan niet ongedaan worden gemaakt. Tip: laat de volgsessies staan, die zijn
klein en tonen of volgen per versie beter wordt; de meetlogs nemen de ruimte in.

Bijwerken na een nieuwe versie van deze map: `git pull`, dan in `cloudflare/statistiek` opnieuw `npx wrangler deploy`.

## Adressen

| Adres | Wat | Beveiliging |
|---|---|---|
| `/` | overzichtspagina | `VIEW_PASSWORD` |
| `/api/overzicht` | cijfers voor de pagina (JSON) | `VIEW_PASSWORD` |
| `/api/sessies.csv` | alle volgsessies (puntkomma's, opent in Excel) | `VIEW_PASSWORD` |
| `/bestand/<key>` | meetlog downloaden (`.csv.gz`) | `VIEW_PASSWORD` |
| `POST /api/opruimen` | oude gegevens verwijderen (`{dagen, meetlogs, sessies, pings}`) | `VIEW_PASSWORD` + kop `X-PTZ-Opruimen: 1` |
| `POST /v1/ping`, `/v1/sessie`, `/v1/meetlog` | van PTZ Control | `Authorization: Bearer <INGEST_TOKEN>` |

## Bijwerken en testen

- Nieuwe versie van de Worker: `npx wrangler deploy`. Een gewijzigd `schema.sql` opnieuw uitvoeren (stap 2) kan
  altijd: alles is `IF NOT EXISTS`.
- Test zonder Cloudflare (D1 nagebootst met `node:sqlite`, Node 22.5+): `node test/test.mjs`. Zit ook in
  `docs/tools/controle.sh`.
- Lokaal proberen: maak `.dev.vars` met `INGEST_TOKEN=…` en `VIEW_PASSWORD=…`,
  `npx wrangler d1 execute ptz-statistiek --local --file=schema.sql` en `npx wrangler dev`. Start PTZ Control dan met
  `PTZ_STAT_URL=http://127.0.0.1:8787` en `PTZ_STAT_TOKEN=…` (http mag alleen voor deze computer).
- Opruimen: oude meetlogs kun je in het dashboard onder *R2* verwijderen, of met een *lifecycle rule* op de bucket
  automatisch na bijv. 180 dagen.
