# PTZ Control

Eigen webbediening voor PTZOptics-camera's, te bedienen met muis/touch, toetsenbord of een Xbox-controller.

![Hoofdscherm met drie camera's](docs/screenshots/hoofdscherm.png)

## Installeren en starten

**Eén bestand, één klik:** *Start PTZ Control* installeert waar nodig en start daarna de app. De eerste keer maakt hij de `.venv` (een paar minuten); na een update met gewijzigde `requirements.txt` werkt hij de packages vanzelf bij. Daarna opent de bediening in een eigen venster, zonder adresbalk en tabbladen (app-venster van Chrome of Edge; is geen van beide er, dan een gewoon tabblad in je standaardbrowser). Liever een gewoon tabblad: start met `--tab` of zet `PTZ_BROWSER=tab`.

| | Windows | Mac |
|---|---|---|
| Starten | dubbelklik **Start PTZ Control.bat**, daarna de snelkoppeling **PTZ Control** | dubbelklik **PTZ Control.app** (of *Start PTZ Control.command*) |
| In Dock / taakbalk | rechtsklik op **PTZ Control** in het Startmenu → *Aan taakbalk vastmaken* | sleep **PTZ Control.app** naar het Dock |
| Opnieuw installeren afdwingen | in cmd: `"Start PTZ Control.bat" /installeer` | in Terminal: `bash "Start PTZ Control.command" --installeer` |
| Snelkoppeling opnieuw maken | in cmd: `"Start PTZ Control.bat" /snelkoppeling` | |
| Vereist | Python 3.9+ (python.org, vink *Add python.exe to PATH* aan, of `winget install -e --id Python.Python.3.12`) | Python 3.9+ (python.org of `brew install python`) |

- **Mac – app-icoon:** *PTZ Control.app* moet in de map van PTZ Control blijven staan (hij start de starter uit die map). Sleep hem naar het Dock; dat maakt alleen een verwijzing. Draait de app al, dan opent een klik alleen de bediening (als app-venster). Anders opent Terminal met het logboek; dat venster sluiten = stoppen.
- **Mac:** meldt macOS "onbekende ontwikkelaar", rechtsklik → **Open** (eenmalig).
- **Windows – snelkoppeling:** de starter maakt bij de eerste keer de snelkoppeling **PTZ Control** met icoon in het Startmenu en op het bureaublad.
- **Windows:** vraagt de firewall om toegang, kies **Privénetwerken**, anders kunnen tablets de app niet bereiken.
  SmartScreen ("Windows heeft uw pc beschermd"): **Meer info → Toch uitvoeren**.
- **Windows met NVIDIA-videokaart:** het volgen gebruikt standaard de processor. Voor de GPU eenmalig:
  `.venv\Scripts\pip install torch --index-url https://download.pytorch.org/whl/cu124` (daarna rekent hij op `cuda`).
- Stoppen: sluit het venster van de starter.

Handmatig kan ook:
```
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python ptz_control.py --open     # poort 8080 (andere poort: --port 9000)
# Windows: .venv\Scripts\python.exe ptz_control.py --open
```
Open `http://localhost:8080`, of op een tablet `http://<ip-van-deze-pc>:8080` (het adres staat in de console). Is poort 8080 al bezet door een ander programma, dan kiest PTZ Control zelf de volgende vrije poort (8081, 8082, …), opent de bediening op dat adres en meldt het (melding en activiteitenlog). Een tweede start, ook via de Dock-app, vindt PTZ Control daar terug.
Voor de bediening zijn geen extra packages nodig, alleen Python 3.9 of nieuwer (volgen: zie hieronder). Instellingen komen in `cameras.json`.

## Eerste keer
Bij de eerste start (nog geen camera's) opent de **wizard**: camera's zoeken in het netwerk of zelf invullen (naam + IP), per camera **Testen** (krijgt de app beeld?), en daarna eventueel de presets ophalen die al in de camera's staan. Daarna volgt de rondleiding. Later opnieuw: **Menu → Instellingen → Camera's → Hulp bij instellen…**

![Wizard](docs/screenshots/wizard.png)

Of met de hand:
1. **Menu → Instellingen → Camera's** (menu rechtsboven): voeg je camera's toe (naam + IP). Gebruik HTTP-CGI; kies VISCA (TCP 5678) alleen als HTTP niet werkt.
   Vraagt een camera om in te loggen, klik dan op **Extra** bij die camera en vul *Gebruiker* en *Wachtwoord* in. Een ingevuld **wachtwoord** wordt na het opslaan nooit meer getoond (het veld zegt *opgeslagen*): leeg laten houdt het, iets nieuws typen vervangt het, de gebruikersnaam leegmaken haalt gebruiker en wachtwoord weg.
2. Je bestaande presets op de camera werken meteen. Rechtsklik, lang indrukken of ✎ op een tegel om een naam te geven
   en een **thumbnail** te maken van het huidige beeld.
3. **＋ Preset opslaan** → tik op een tegel: de huidige positie wordt opgeslagen en er wordt automatisch een thumbnail gemaakt.

## Rondleiding
De eerste keer dat je de bediening op een apparaat opent, start vanzelf een **rondleiding** die elke functie stap voor stap aanwijst
(presets, opslaan, laden, handbediening, volgen, Xbox-controller, sneltoetsen, YouTube en elk menu-item). Tijdens de rondleiding
reageren de camera's niet. Volgende: **→** of **Enter**, vorige: **←**, stoppen: **Esc**.
Later nog eens bekijken: **Menu → Hulp → Rondleiding**.

![Rondleiding](docs/screenshots/rondleiding.png)

## Meerdere camera's tegelijk
Met 2 of meer camera's opent de app in **Alle camera's**: elke camera een kolom met de laatst gekozen preset en alle presettegels.

De laatst gekozen preset van elke camera krijgt een markering op de tegel:
- **Indigo rand**: de camera staat op deze preset, maar is niet in beeld (zonder videomixer-koppeling zie je altijd deze). Geen tekst op de tegel.
- **LIVE** (rood): de camera staat op deze preset én is volgens de videomixer **in beeld** (*LIVE: naam* in de kolomkop).
- **Indigo stippelrand** (zelfde kleur als geselecteerd, maar gestippeld): na de preset is de camera bewogen met de pijlen, het toetsenbord, de controller of home, of door *persoon volgen*. Hij staat dus niet meer precies op de preset. Zoomen en scherpstellen tellen niet mee. Een preset kiezen of opslaan zet het weer gewoon. Dit is op alle schermen gelijk.
- **ONDERWEG…** (oranje) gaat voor alles: de camera beweegt nog naar de preset.

<img src="docs/screenshots/presetstatus.png" width="720" alt="Links in beeld (LIVE), Midden geselecteerd (indigo rand), Rechts aangepast (indigo stippelrand)">

Liever ook tekst bij de rand? Zet in **Menu → Instellingen → Weergave** de schakelaar **Labels** aan (per apparaat). Dan staat er **GESELECTEERD** of **AANGEPAST** op de tegel, en in de kolomkop *Geselecteerd: naam* of *Aangepast (was naam)*.

<img src="docs/screenshots/presetstatus-labels.png" width="720" alt="Zelfde scherm met Labels aan: GESELECTEERD en AANGEPAST op de tegels">

Klik op de kopregel van een kolom, of druk **Shift+1/2/3**, om te kiezen welke camera je bedient; je blijft in *Alle camera's*. Daarna roept **1–9** die preset op die camera op. Snel wisselen gaat dus zo: **Shift+1, 4** (camera 1 → preset 4), **Shift+2, 1** (camera 2 → preset 1). Werkt ook in volledig scherm. De toets per camera is instelbaar via **Menu → Instellingen → Sneltoetsen** (klik in het veld en druk bijv. F1 of Num 1; Backspace = terug naar Shift+N). Daar staat ook een overzicht van alle vaste toetsen. Een rood veld betekent dat de toets al in gebruik is.
Met de schakelaar **Remote control · Meewisselen** (rechtsboven) wisselen alle geopende schermen mee als ergens anders (of met de controller) een andere camera gekozen wordt. Uit = dit scherm blijft op zijn eigen camera; de Xbox-controller blijft gewoon werken. Het bolletje op de tegel is groen zolang de verbinding met de app goed is.

**Volledig scherm** (in het menu rechtsboven, of toets **F**) toont alle camera's over het hele scherm, zonder kopbalk en zijbalk; presets blijven klikbaar en de controller werkt gewoon. Sluiten met **Esc** of de knop **✕ Volledig scherm sluiten** rechtsboven in de presetbalk (die knoppen staan nooit over een tegel). Omdat het menu daar verborgen is, opent **?** een hulpvenster met alle ingestelde sneltoetsen, wat de muis doet (klik op een tegel = oproepen; potlood of rechtsklik = bewerken) en een knop *Sneltoetsen aanpassen* (werkt ook buiten volledig scherm; de toets is aan te passen bij Sneltoetsen).

![Hulpvenster (toets ?) op volledig scherm](docs/screenshots/hulp.png)
Op volledig scherm zijn er vier vensters: **camerabediening** (toets **C**), **Xbox-controller** (toets **X**), **YouTube** (toets **Y**) en **liederen** (toets **L**). Elke toets toont of verbergt zijn venster; **✕** in de titelbalk verbergt het ook. Alle vier zien er hetzelfde uit: titelbalk met badge en knoppen. Open vensters staan **altijd naast elkaar bovenaan**: tegen de bovenrand, even hoog als het hoogste venster, en de camera's schuiven eronder (nooit uit beeld; de inhoud van de bediening- en Xbox-kaart wordt zo nodig kleiner of groter geschaald). De presettegels worden op volledig scherm vanzelf **zo groot dat ze de ruimte tot de onderrand vullen** (nooit kleiner dan de ingestelde *Grootte*); er blijft dus geen leeg vlak tussen de vensters en de presets. Wat de presets niet kunnen gebruiken (de breedte is op), gaat naar de vensters. Onder de vensters staat een **schuifbalk**: sleep die omlaag voor grotere vensters (de presettegels worden dan kleiner) of omhoog voor grotere presets, tot *Presets op maximale grootte*. Elk scherm onthoudt de verdeling; **dubbelklik** op de schuifbalk zet hem weer op automatisch. De vensters (ook de livestream) volgen de schuif traploos: elke centimeter slepen is ook een centimeter kleiner of groter, zonder sprongen. De presets vullen steeds de ruimte tot de onderrand: worden de tegels zo breed als de kolom toelaat, dan worden de foto's op de tegels hoger (aan de zijkanten iets bijgesneden) in plaats van dat er een leeg vlak ontstaat.

![Volledig scherm: schuifbalk tussen vensters en presets](docs/screenshots/volledig-scherm-schuifbalk.png) Losmaken kan niet. **Van plek wisselen**: sleep een venster aan zijn titelbalk op een ander venster; het neemt die plek in en de vensters ertussen schuiven één plek op (elk scherm onthoudt de volgorde). Ingeklapt (pijltje) blijft van een venster alleen de titelbalk over. Buiten volledig scherm staan de bediening en de Xbox-controller gewoon in de zijbalk; daar klap je ze in en uit door op de titel te klikken, of met **C** en **X**. Elk scherm onthoudt welke vensters open zijn. Alle toetsen zijn aan te passen in **Sneltoetsen**. Het **volgkader** stel je op volledig scherm in via **Wie volgen?** in de kolomkop (muis erover, onderin **Kader…**).

![Volledig scherm](docs/screenshots/volledig-scherm.png)

![Volledig scherm: bediening, Xbox-controller en YouTube naast elkaar bovenaan](docs/screenshots/volledig-scherm-bediening.png)

![Volledig scherm: alle vier vensters naast elkaar, even hoog](docs/screenshots/volledig-scherm-bediening-boven.png)

![Volledig scherm: vensters van plek gewisseld (YouTube en liederen vooraan)](docs/screenshots/volledig-scherm-wisselen.png)

<img src="docs/screenshots/menu.png" width="560" alt="Menu met Instellingen open">

**Het menu** (rechtsboven) is kort gehouden. Bovenaan staat wat je tijdens de dienst gebruikt: *Volledig scherm*, *Activiteitenlog*, *OSD-menu camera* en *Oefenstand*. Het inrichten zit onder **Instellingen ▸** (Camera's, Videomixer, Liederen, Sneltoetsen, Toegang, Back-up, Presetaantal testen) en de uitleg onder **Hulp ▸** (Rondleiding, Op updates controleren). Met de muis gaat een submenu open als je erop wijst; op een tablet of telefoon tik je erop (op een smal scherm klapt het onder het item open). Daaronder staan bij *Weergave* twee schakelaars: licht/donker en tabletweergave.


## Tijdens de dienst
- **ONDERWEG…** op een tegel: de camera rijdt nog naar die preset. Het label verdwijnt zodra hij stilstaat; dan kun je veilig op de mixer overschakelen. (De app leest daarvoor de positie van de camera uit; lukt dat niet, dan staat het label er 3 seconden.)
- **● Camerastatus**: het bolletje bij elke camera (kolom en tabblad) is groen als de camera bereikbaar is en rood als hij niet reageert (welke camera, zie je in de foutbalk bovenaan). De app controleert dit elke 10 seconden en bij elk commando.
- **Uitleg bij de bediening**: houd de muis 2 seconden stil op een knop of schuif in de camerabediening of de Xbox-kaart (zoom, focus, AF, One-push, volgen, Kader…, de pijlen, de snelheden) en er verschijnt een korte uitleg met de sneltoets (zoals je die zelf hebt ingesteld). Bewegen, klikken of een toets laat hem verdwijnen. Op een aanraakscherm verschijnt hij niet.<br>
  <img src="docs/screenshots/tooltip.png" width="300" alt="Uitleg bij Zoom + na 2 seconden stilhouden">
- **Snelheid volgt de zoom**: met de pijlknoppen en de pijltjestoetsen draait de camera vanzelf langzamer naarmate hij verder is ingezoomd: uitgezoomd de ingestelde snelheid, helemaal ingezoomd ongeveer een kwart. Zo schiet een ingezoomd beeld niet weg. Onder *Snelheden* staat het huidige percentage van de bediende camera. Dit geldt niet voor de Xbox-controller (die heeft *Zachte beweging*) en niet voor persoon volgen. Kan de app de zoom niet uitlezen (geen VISCA), dan blijft de snelheid gewoon de ingestelde.
- **Acceleratie** (onder *Snelheden*): met de schuif trekt de camera met de pijlknoppen en pijltjestoetsen geleidelijk op in plaats van meteen op de ingestelde snelheid; 100% ≈ 1,5 seconde, *uit* = direct (standaard). Met het vinkje **Ook geleidelijk afremmen bij loslaten** remt hij bij loslaten ook in stapjes af. **Spatie** (stop), *Alles stoppen*, een preset kiezen of het venster verlaten stopt altijd direct. Elk scherm onthoudt zijn eigen stand. Voor de Xbox-controller is er *Zachte beweging*.
  <img src="docs/screenshots/snelheden.png" width="300" alt="Camerabediening met Snelheden open: acceleratie, afremmen en snelheid volgt de zoom">
- **Sneltoets op de tegel**: bij de camera die je bedient staat rechtsonder op tegel 1–9 de toets waarmee je die preset oproept.
- **Ongedaan maken**: heb je een preset overschreven, dan verschijnt onderin 10 seconden *Ongedaan maken*. De camera gaat dan terug naar de oude positie, slaat de preset daar opnieuw op en zet de oude foto terug. Dat kan als de app de oude positie kent: van presets die je met de app opslaat (of uitleest bij Back-up) onthoudt hij die vanzelf.

<img src="docs/screenshots/ongedaan-maken.png" width="560" alt="Ongedaan maken na overschrijven">

## Presets ordenen
- **Positie opslaan in het presetvenster**: *Huidige camerapositie hier opslaan* slaat meteen op, zonder vraag *Weet je het zeker?*, en sluit het venster (een naam of kleur die je net invulde wordt ook bewaard). Ongedaan maken kan nog 60 seconden via de melding.
- **Kleur**: geef een preset in het presetvenster (✎) een kleur; de tegel krijgt bovenaan een gekleurde streep. Handig per soort shot, bijv. blauw = totaal, oranje = spreker, paars = muziek.
- **Zoeken**: typ in *Zoek preset* een naam, nummer of kleur. Alleen de presets die passen blijven staan; **Esc** wist het.
- **Verslepen**: sleep een tegel met de muis naar een andere plek. Dat verandert alleen de volgorde op het scherm (per camera, voor alle schermen); het presetnummer in de camera blijft gelijk. **↺ Volgorde** zet alles terug op nummer.

## Presets laden van de camera
Staan er al presets in de camera's (bijv. gemaakt met het oude PTZOptics-programma of de afstandsbediening)? Klik op **Laden van camera**
boven het presetraster. De camera's kunnen geen lijst van hun presets geven, dus de app roept preset 1 t/m het gekozen nummer op,
wacht tot de camera stilstaat en maakt een **foto** voor de tegel. Presets waarbij de camera niet beweegt, worden als leeg
overgeslagen. De positie wordt meteen bewaard voor de back-up; bestaande presetnamen blijven staan. Geef de gevonden presets
daarna een naam met ✎. ⚠ De camera's bewegen hierbij: niet tijdens een dienst.

**Gereserveerde presets:** PTZOptics gebruikt 90 (home), 95 (OSD-menu) en 91–99 voor vaste functies. De app roept deze nooit op
en slaat er niets onder op (ook niet via de Xbox-controller). Gebruik 1–89 of 100–254. Het OSD-menu open je via
**Menu → OSD-menu camera** (zie hieronder).

## Presetaantal testen
Menu → Instellingen → **Presetaantal testen**. Test per camera hoeveel presets hij echt kan opslaan en oproepen (ca. 1 minuut per
camera; de camera's bewegen, dus niet tijdens een dienst). Bestaande presets worden daarna exact teruggezet en lege nummers
weer gewist. Het resultaat (bijv. "max. preset 254 · 244 bruikbaar") blijft bewaard en is later terug te zien.

## OSD-menu van de camera
Menu → **OSD-menu camera** bedient het menu van de camera zelf (belichting, kleur, beeld, enzovoort), net als met de
afstandsbediening. Kies de camera, klik **Menu openen** en navigeer met **▲▼◀▶**, **OK** en **↩ Terug**. Dat kan ook met het
toetsenbord (pijltjes, Enter = OK, Backspace = terug) of de Xbox-controller (D-pad of linker stick, A = OK, B = terug).
Waar je in het menu bent, zie je op de monitor van de videomixer (de app toont geen beeld van het menu).

- ⚠ **Het menu staat ook in de livestream.** Zet eerst op de videomixer een andere camera in beeld. Staat de camera
  *IN BEELD*, dan vraagt de app eerst of je het zeker weet.
- Zolang het menu open is, staat er **OSD-MENU** bij de camera (op alle schermen) en reageert die camera niet op presets,
  handbediening, volgen of back-uptaken: die commando's zouden anders door het menu lopen.
- **Venster sluiten = menu dicht** op de camera. Na 5 minuten zonder OSD-knop neemt de app aan dat het menu dicht is
  (bijv. dichtgedaan met de afstandsbediening). Wisselen van workspace of afsluiten sluit het menu ook.
- Werkt via VISCA (TCP-poort 5678), ook als de camera op HTTP-CGI staat.

<img src="docs/screenshots/osd-menu.png" width="560" alt="OSD-menu camera">

## Tegels instellen
Boven het presetraster: **Tegels − 12 +** bepaalt hoeveel presettegels je per camera ziet (90–99 worden overgeslagen),
**Grootte** de tegelgrootte (traploos: de tegels worden precies zo breed als de waarde naast de schuif, in *Alle camera's* iets kleiner; bij grote tegels kan rechts in een kolom wat ruimte overblijven; op volledig scherm worden ze zo nodig kleiner, zodat ze nooit onder de onderrand doorlopen). Het aantal tegels wordt automatisch opgeslagen en geldt op elk scherm; de grootte hoort bij het [gebruikersprofiel](#gebruikersprofielen). Staan er presets met een naam of
foto buiten beeld, dan zie je een melding; klik erop om ze te tonen.

## Back-up van presets en camera-instellingen
**Back-up** in het menu rechtsboven:

1. **Back-upbestand downloaden / terugzetten**: cameralijst, presetnamen, volg-instellingen, thumbnails en (als uitgelezen)
   presetposities en beeldinstellingen in één `.json`-bestand. Wachtwoorden alleen als je dat aanvinkt; zonder wachtwoorden houdt
   terugzetten de huidige wachtwoorden.
2. **Uit de camera's lezen**: per preset pan/tilt/zoom/focus en de beeldinstellingen (belichting, witbalans, kleur, scherpte,
   flip/mirror). ⚠ De camera's **rijden langs al hun presets**, niet doen tijdens een dienst. Daarna gaat elke camera terug naar de
   preset die LIVE stond.
3. **Naar de camera's terugzetten**: rijdt naar de bewaarde posities, slaat de presets opnieuw op en zet het beeld terug.
   Handig na een fabrieksreset of bij een vervangende camera (pas dan eerst het IP aan bij Camera's).

Tip: lees de camera's uit en download een back-up na elke wijziging aan de presets. Dit gaat via VISCA (TCP-poort 5678).

![Back-up](docs/screenshots/back-up.png)

## Automatische back-up
PTZ Control maakt **elke dag** en **altijd vóór een update** zelf een back-up van alle workspaces (camera's, presets, foto's, instellingen) op de computer waar de app draait. De laatste 10 blijven bewaard. Je vindt ze onderaan in **Menu → Instellingen → Back-up** (*4. Automatische back-ups*): per back-up **Terugzetten…** of **⬇** om te downloaden, en **Nu een back-up maken**.

<img src="docs/screenshots/automatische-back-up.png" width="720" alt="Automatische back-ups">

## Pincode en alleen kijken
Zonder pincode kan iedereen op het kerknetwerk de camera's bedienen. Met **Menu → Instellingen → Toegang (pincode)** stel je een pincode in (4–8 cijfers):
- Andere apparaten (telefoon, tablet, laptop) kunnen dan **alleen meekijken**: presets, *IN BEELD*, de livestream. Rechtsboven staat **Alleen kijken** en bovenin een gele balk. Tik je op een preset, dan vraagt de app de pincode.
- Na de pincode blijft dat apparaat ingelogd (half jaar). **Dit apparaat vergrendelen** en **Alle apparaten uitloggen** staan in hetzelfde venster.
- **Op de computer waar PTZ Control draait is nooit een pincode nodig**, zodat je jezelf niet kunt buitensluiten. Pincode vergeten? Daar kun je hem wijzigen of weghalen.
- Na 5 foute pogingen moet een apparaat een minuut wachten. De pincode wordt niet leesbaar opgeslagen.

<img src="docs/screenshots/toegang.png" width="560" alt="Toegang en pincode">

## Foutmelding op alle schermen
Valt er tijdens de dienst iets weg, dan verschijnt bovenaan op **alle schermen** een rode balk, ook op volledig scherm:

- een **camera niet bereikbaar** (gecontroleerd elke 10 seconden en bij elk commando);
- de **videomixer niet verbonden** (alleen als de koppeling aan staat);
- **geen verbinding met PTZ Control** zelf (bijvoorbeeld als de computer met PTZ Control uit of in slaap is).

Is alles weer in orde, dan wordt de balk even groen en verdwijnt hij. **Verbergen** haalt hem weg op dit scherm, tot er een nieuwe fout bij komt. **Bekijk log** opent het activiteitenlog.

<img src="docs/screenshots/foutmelding.png" width="720" alt="Foutmelding bovenaan">

## Oefenstand
Met **Menu → Oefenstand** oefen je zonder dat er iets beweegt in de kerk, handig voor nieuwe vrijwilligers. PTZ Control maakt een tijdelijke kopie van de huidige workspace (camera's, presets, foto's, knoppen) en bedient **nagebootste camera's** in plaats van de echte. Presets oproepen, handbediening, opslaan, ongedaan maken en de Xbox-controller werken zoals altijd; een nieuwe foto toont een getekend beeld met *OEFENEN* erin.

- Geldt voor **alle schermen** tegelijk: een oranje balk en rand laten zien dat je oefent.
- De **videomixer wordt losgekoppeld** (anders zou IN BEELD verwarren).
- Wat je verandert, wordt **niet bewaard**. Stoppen via de balk of het menu; daarna is alles weer zoals ervoor.
- Workspaces wisselen kan niet tijdens de oefenstand. Na een herstart van PTZ Control staat de oefenstand uit.
- **Niet tijdens een dienst gebruiken**: ook de schermen van anderen gaan dan naar de oefenstand.

<img src="docs/screenshots/oefenstand.png" width="720" alt="Oefenstand">

## Activiteitenlog
Met **Menu → Activiteitenlog** zie je achteraf wat er gebeurd is:

- **wie wat deed en vanaf welk apparaat**: presets oproepen en opslaan, handbediening, home, volgen, foto's, instellingen, back-ups, workspaces, pincode;
- **fouten**: camera niet bereikbaar (en weer terug), commando mislukt, videomixer weg, foute pincode, bediening geweigerd;
- **wat er gebeurde**: welke camera op de mixer in beeld stond, YouTube-stream live of afgelopen, back-up- en laadtaken klaar, nieuwe versie;
- **welke liederen er gezongen zijn** (soort *Liederen*), uit ProPresenter en de Voordienst app, zie [Liederen](#liederen-propresenter-en-voordienst-app).

Geef elk apparaat onderin het venster een **naam** (bijv. *iPad regie*); die komt dan in het log in plaats van alleen het IP-adres. Handbediening en herhalingen binnen een minuut worden samengevoegd (×3). Nieuwe fouten zie je als rood getal achter het menu-item. Filteren op soort of camera, zoeken en **Downloaden** als tekstbestand kan ook. Het log staat in `activiteit.log` in de instellingenmap (laatste 2000 regels, één log voor alle workspaces) en blijft bewaard na een herstart.

<img src="docs/screenshots/activiteitenlog.png" width="720" alt="Activiteitenlog">

## Statistiek
PTZ Control stuurt anonieme cijfers naar de makers, zodat zichtbaar wordt of het volgen per versie **beter wordt** en hoe vaak de app gebruikt wordt. In de losse app staat dit standaard **aan**; uitzetten kan onder **Menu → Instellingen → Statistiek** (dan blijft het uit, ook na een herstart). Het adres en het token zitten in de app en zijn nergens te zien of te wijzigen.

- **Eén keer per dag**: versie, Windows/Mac, aantal camera's, hoe lang de app aanstond en volgde, hoe vaak de app gestart is, hoeveel presets er opgeroepen en opgeslagen zijn, hoe vaak er gevolgd is (automatisch of op een aangeklikte persoon), welke functies aan staan, en per camera het **cameratype** (model en firmware, zoals de camera die zelf meldt; nooit de naam, het serienummer of het adres van de camera).
- **Fouten** (in hetzelfde dagelijkse seintje): hoe vaak er per soort iets misging (camera niet bereikbaar, commando mislukt, volgen, videomixer, liederen, …), fouten in de app zelf (alleen het soort fout en waar in de code, nooit de foutmelding) en hoe vaak de app stopte zonder *Afsluiten* (crash, of de computer werd uitgezet).
- **Per keer volgen** (per camera, na minstens 10 s, met het cameratype): hoe vaak de persoon buiten het kader of (bijna) uit beeld was, de gemiddelde afwijking, richtingwissels per minuut, persoonswissels, beelden per seconde, de gemeten draaisnelheid per stap en vertraging, en de afstelling. Dezelfde maten als de simulatie `volg_test.py`, maar dan in de kerk gemeten.
- **Het volledige meetlog**, ingepakt, 2 minuten nadat er niet meer gevolgd wordt (dus niet midden in een dienst).

Alles anoniem: een willekeurig installatie-ID, de camera's heten *Camera 1, 2, 3*. Nooit beelden, gezichten, cameranamen of -adressen, presetnamen of wachtwoorden. Zonder internet blijft alles klaarstaan (map `telemetrie` bij de instellingen) en gaat het later. Uit de broncode gaat er niets weg, tenzij `PTZ_STAT_URL` en `PTZ_STAT_TOKEN` gezet zijn; `PTZ_TELEMETRIE=0` zet het op een computer helemaal uit. De cijfers komen op een eigen overzichtspagina (een Cloudflare Worker in de aparte privé-repo `ptz-statistiek`).

<img src="docs/screenshots/statistiek.png" width="520" alt="Statistiek instellen">

## Probleem melden en idee voorstellen
Onder **Menu → Hulp** staan **Probleem melden…** en **Idee voorstellen…**. Er gaat alleen iets naar de makers als je zelf op **Versturen** klikt; dat kan ook als de statistiek uit staat.

- **Probleem melden**: het venster zegt bovenaan duidelijk dat je gegevens ter analyse verstuurt. Je beschrijft wat er misging en kiest wat er meegaat: het activiteitenlog van het laatste uur, het meetlog van het volgen en de instellingen. Onder *Bekijk wat er verstuurd wordt* zie je vooraf precies de inhoud.
- **Idee voorstellen**: kies waar het over gaat (presets, persoon volgen, Xbox-controller, volledig scherm, iets anders) en beschrijf je idee. Alleen je tekst gaat mee, je instellingen alleen als je dat aanvinkt.
- Na het versturen krijg je een **meldingsnummer** (bijv. *PTZ-7K3QX2*). Zonder internet blijft de melding klaarstaan en gaat hij later.

Namen gaan nooit mee: camera's worden *Camera 1, 2, 3*, andere apparaten *Apparaat 1*, presetnamen, workspaces en profielnamen worden weggelaten, IP-adressen worden *x.x.x.x*, liedtitels gaan niet mee en wachtwoorden of camera-adressen nooit. Alleen wat je zelf in het tekstveld typt, gaat letterlijk mee.

<img src="docs/screenshots/probleem-melden.png" width="420" alt="Probleem melden"> <img src="docs/screenshots/idee-voorstellen.png" width="420" alt="Idee voorstellen">

### Mijn meldingen: wat is ermee gedaan?
Onder **Menu → Hulp → Mijn meldingen** zie je de meldingen en ideeën die vanaf deze computer zijn verstuurd, met wat de makers ermee deden: **Nieuw**, **Bekeken**, **Gepland**, **Opgelost in v1.0.x** of **Afgesloten**, soms met een korte reactie. De app haalt dat elk uur op, en meteen als je het venster opent. Hij stuurt daarvoor alleen de meldingsnummers en het willekeurige installatienummer mee; andere computers kunnen jouw meldingen niet zien. Meldingen die je met een eerdere versie hebt verstuurd, komen er de eerste keer vanzelf bij. Met het prullenbakje (of *Afgehandelde verwijderen*) haal je meldingen uit de lijst; bij de makers blijven ze bestaan. Een groen getal in het menu betekent dat er een nieuwe status is.

Is je melding opgelost in een nieuwe versie, dan staat dat ook in de **updatemelding** rechtsonder (*Hierin opgelost: jouw melding PTZ-…*). Na het bijwerken zegt de app één keer *Je melding is opgelost in deze versie*.

<img src="docs/screenshots/mijn-meldingen.png" width="420" alt="Mijn meldingen"> <img src="docs/screenshots/update-opgelost.png" width="300" alt="Updatemelding met opgeloste melding"> <img src="docs/screenshots/melding-opgelost.png" width="300" alt="Melding opgelost na het bijwerken">


## Tabletweergave
Op een iPad of tablet (aanraakscherm) gaat de **tabletweergave** vanzelf aan: grote tegels van één camera en onderin een balk met grote knoppen om de camera te kiezen, met *IN BEELD* en het statusbolletje. Zelf automatisch/aan/uit: de schakelaar **Tablet** onder *Weergave* in het menu (per apparaat).

<img src="docs/screenshots/tablet.png" width="560" alt="Tabletweergave">

## Persoon volgen (alleen pan)
De app kan een spreker volgen die over het podium loopt. Alleen **pan** wordt bijgestuurd; tilt en zoom blijven zoals de preset ze zet.

Installeren op de pc waar de app draait:
```
pip install opencv-python numpy          # verplicht
pip install ultralytics                   # aanbevolen: nauwkeuriger (YOLO), liefst met een NVIDIA-GPU
```
Zonder `ultralytics` gebruikt de app **YOLOX-tiny** via OpenCV, als het modelbestand er is (`python3 packaging/haal_model.py` zet het in `models/`). De losse app heeft dit model al ingebouwd.
Beide herkennen ook een **half silhouet** (ingezoomd op het bovenlichaam). Alleen als er geen van beide is, valt hij terug op de oude OpenCV-detector, en die ziet alleen **hele** personen van top tot teen: ingezoomd blijft hij dan op *zoekt persoon* staan. Onder de volgknop staat welke detector gebruikt wordt.

Gebruik:
- **Wie volgen?** in de kolomkop: ga er met de muis overheen en erboven verschijnen de gezichten uit één beeld van die camera (geen live beeld), met rechts een klein beeld waarin de persoon die je aanwijst omkaderd is. **Klik op een gezicht** en de camera volgt die persoon; het venster zweeft boven de knop, dus de presets eronder blijven vrij. Op een tablet: tik op de knop en dan op een gezicht. Tijdens het volgen staat het gezicht op de knop (*Volgt persoon 2*); klik op de knop om te stoppen. Onderin het venster staat ook **Kader…**: zo stel je het volgkader in zonder de camerabediening, handig op volledig scherm.
  - Ernaast staat **gezicht herkend** (groen) zolang de app zijn gezicht ziet, of **op kleding** (geel) als het gezicht even niet te zien of te klein is: dan houdt hij hem vast aan zijn kleding en plek, tot het gezicht weer herkend wordt. Zo blijft de camera ook bij de goede persoon als twee mensen dezelfde kleding dragen.
  - *te klein* onder een gezicht = te ver weg om te herkennen (minder dan ~20 pixels breed); *geen gezicht* = hij staat met zijn rug naar de camera. Klikken kan dan nog steeds: hij volgt dan op kleding.
  - Het gezicht wordt **niet opgeslagen**: de vingerafdruk (128 getallen) staat alleen in het geheugen zolang je volgt en vervalt daarna. Er wordt geen lijst met gezichten bijgehouden.
  - Gezichten zoeken en herkennen gebeurt met **YuNet** en **SFace** (OpenCV Zoo) via OpenCV, zonder internet. De losse app heeft ze ingebouwd; met de Python-versie haalt `python3 packaging/haal_model.py` ze op in `models/`. Zonder die bestanden werkt *Wie volgen?* nog wel, maar dan op kleding.

<img src="docs/screenshots/wie-volgen.png" width="720" alt="Wie volgen? Gezichten boven de knop in de kolomkop">

- Toets **T** of **Persoon volgen** in de bediening zet volgen aan/uit op de grootste persoon in beeld. De status staat erbij: *volgt*, *zoekt persoon*, *gekozen persoon kwijt*, *grens links/rechts bereikt*, of in het rood een fout zoals *geen beeld van de camera*. Fouten tijdens het volgen komen ook in het activiteitenlog.
- In het preset-venster (✎): **Na oproepen automatisch volgen**. Bijv. "Preekstoel": camera gaat naar het shot en begint na 2,5 s te volgen.
- Handbediening, home of een andere preset op die camera zet volgen direct uit. Zoom en focus mogen tijdens het volgen.
- Bij meerdere mensen in beeld kiest hij de grootste (meestal de spreker vooraan) en blijft daarna bij diezelfde persoon. Hij herkent die persoon aan de **kleur van de kleding** (bovenlijf) en aan waar hij net stond, en onthoudt een paar beelden van hoe hij eruitziet. Loopt iemand anders voorbij of even voor de spreker langs, dan blijft hij bij de spreker; mensen in dezelfde kleur kleding zijn lastiger uit elkaar te houden.
- **Niet zomaar van persoon wisselen**: staat er nog iemand op de plek waar de gevolgde persoon net was, dan blijft de app bij hem, ook als iemand anders er even meer op lijkt. Pas als dat een seconde lang zo blijft, wisselt hij. Zo springt de camera niet heen en weer naar dezelfde spreker op een ledscherm.
- **Gebaren laten de camera niet draaien**: steekt de spreker een arm uit of wijst hij, dan wordt het kader rond hem aan één kant breder. De app herkent dat en blijft op zijn romp letten (zoals Churchfront Video sinds 22 november). Blijft hij langer dan 3 seconden zo breed, dan is hij echt groter in beeld (dichterbij gekomen, ingezoomd) en volgt de app dat.
- De camera **loopt mee**: de app meet hoe snel de persoon loopt en hoe snel de camera echt draait (uit de positie en zoom die de camera via VISCA, poort 5678, doorgeeft) en regelt de pan-snelheid daarop, in plaats van te wachten tot hij uit het kader is. Geeft de camera geen positie of geen zoom, dan volgt hij op schatting (staat onder de volgknop en in het venster **Kader…**); dat werkt, maar minder strak. Kunnen de camera's slecht tegen het vele uitlezen, dan zet de omgevingsvariabele `PTZ_TRACK_POLL=0` het uit (behalve bij een camera met pan-grenzen: die heeft de positie nodig; `PTZ_TRACK_LOG=0` zet het meetlog uit).
- **Kader…** onderin het venster *Wie volgen?* (muis erover in de kolomkop; op een tablet: tikken) opent het venster *Volgen instellen*. Alles in dit venster geldt **per camera**.
  - **Bovenaan**: kies de camera (*Links / Midden / Rechts*), zie of hij volgt (groen = volgt, rood = fout) en zet volgen met de grote knop **Volgen aan** / **Stop volgen** aan of uit.
  - **Links**: één foto van de camera (geen live beeld; *Nieuw beeld* haalt een nieuwe). Klik op een persoon om die te volgen, sleep de **oranje lijnen** (het kader) en de **witte lijn** (waar hij komt te staan). Met **Lijnen gekoppeld** (standaard aan, per scherm) loopt de andere oranje lijn even ver mee aan de andere kant van de witte lijn, en neemt de witte lijn het kader mee als je hem versleept; uit = elke lijn apart. Staat de persoon stil (helemaal) tussen de oranje lijnen, dan staat de camera ook stil. Loopt hij, komt hij buiten het kader of nadert hij de beeldrand, dan loopt de camera met hem mee en houdt hem op de witte lijn. De witte lijn staat standaard **precies in het midden** van het beeld (de dunne lijn met de driehoekjes). Sleep je hem weg, dan klikt hij vlak bij het midden vast; staat hij ernaast, dan wordt hij **blauw** met de tekst hoe ver hij uit het midden staat, en zet **Doel naar midden** hem terug.
  - **Onder de foto: Hoe ver mag de camera draaien?** Draai de camera met de **pijlen** (vasthouden) naar het verste punt links en klik **Grens links = hier**, daarna hetzelfde voor rechts. Bij een grens stopt de camera en mag de persoon uit beeld lopen. Handbediening en presets blijven vrij. Werkt alleen als de camera zijn positie via VISCA doorgeeft.
  - **Rechts, drie stappen**:
    1. **Wie volgen?** *Persoon 1, 2, …* (hetzelfde als klikken in de foto) of *Automatisch* (de grootste persoon). Gaat de gekozen persoon even uit beeld, dan stopt de camera en wacht hij tot dezelfde persoon terug is.
    2. **Waar in beeld?** Hoe breed het kader is; aanpassen met de oranje lijnen in de foto.
    3. **Hoe volgen?** **Rustig** (weinig bewegen), **Normaal** (aanbevolen) of **Strak** (altijd in beeld, maar onrustiger).
  - **Geavanceerd** (standaard dicht):
    - **Terughalen naar de witte lijn**: de grafiek laat zien hoe snel de camera de persoon terughaalt (naar rechts = verder van de witte lijn, omhoog = sneller). In het gele vlak blijft de camera stil. Sleep de punten voor een eigen curve (dan staat er *Eigen*; links en rechts blijven gelijk; pijltjestoetsen op een punt werken ook). **＋ Ankerpunt** of **dubbelklik** in de grafiek zet er een punt bij (tot 8), dubbelklik op een punt of Delete haalt het weg. Eronder staat wat je doet als hij slingert, de persoon uit beeld loopt of hij schokt bij stilstaan.

<img src="docs/screenshots/volgen-curve.png" width="420" alt="Geavanceerd: curve met ankerpunten">

    - **Volgsnelheid** (standaard 100%): hoe stevig de camera naar de persoon toe draait. Te onrustig: lager. Loopt hij achter: hoger.
    - **Vertraging beeld (begin)** (standaard 0,45 s): hoeveel het camerabeeld achterloopt; de app meet dat tijdens het volgen zelf en rekent ermee (anders stuurt hij op waar de persoon *was* en schiet hij voorbij).
    - **Meelopen vanaf** (standaard 12% van de beeldbreedte per seconde): beweegt de persoon een halve seconde lang sneller dan dit, dan telt het als lopen en loopt de camera mee. Hoger = rustiger bij wiegen, lager = eerder meelopen.
    - **Detecties per seconde** (standaard 8): meer = iets nauwkeuriger, maar kost meer rekenkracht.
    - **Standaard** zet de afstelling terug.
    - Tijdens het volgen staat boven de grafiek wat de app **gemeten** heeft: hoeveel het beeld achterloopt, hoe snel de camera echt draait (×1,00 = zoals aangenomen) en de beeldhoek. Staat er een gele regel **Volgt op schatting**, dan kan de app de positie of zoom van de camera niet lezen.
    - De app **onthoudt per camera** hoe snel hij per snelheidsstap draait, welke kant op en hoe breed het beeld bij een zoomstand echt is (in `cameras.json`). Na een herstart volgt hij dan meteen goed, in plaats van eerst voorzichtig opnieuw te meten. Achter de draaisnelheid staat dan *(onthouden)*. **Draaisnelheid opnieuw meten** vergeet dit, bijvoorbeeld na het vervangen of anders ophangen van een camera.
    - De **beeldhoek** begint als schatting uit de zoomstand (voor een 20x-lens) en wordt tijdens het volgen gemeten: als de camera draait, ziet de app hoeveel het beeld verschuift. Bij een camera met een andere lens klopt de schatting niet; een te smal geschatte beeldhoek liet de camera doorschieten en daarna te traag terugkomen.
    - **Meetlog** downloadt het meetlog (`volgen.csv` in de map met instellingen): per bekeken beeld wat de app zag en deed. Het opent in Excel direct in kolommen. Onder andere: `stap` (wat de regelaar wilde), `verstuurd` (wat echt naar de camera ging), `grens` (*links*/*rechts* als een pan-grens de camera tegenhield) en `detectie_ms` / `verwerking_ms` (hoe lang het zoeken naar personen en de rest per beeld duurden; zie je daar hoge waarden, dan is de pc te druk voor het ingestelde aantal detecties per seconde), en `gebaar` (1 als de app een uitgestoken arm negeerde). Daarnaast de ruwe metingen om snelheden en de beeldhoek na te rekenen: `x_ruw` (plek van de persoon zoals de detectie hem vond, zonder voorspelling), `personen` (hoeveel er in beeld waren), `keus` (*twijfel*: niet zeker wie het is, *wacht*: een wissel naar een ander tegengehouden, *wissel*: toch gewisseld), `beeld_leeftijd_ms` (hoe lang het beeld al binnen was), `commando_ms` (hoe lang de camera over een commando deed, alleen als er een commando ging), `pan_ruw` / `zoom_ruw` (de stand van de camera zoals hij die zelf meldt) en `pan_leeftijd_ms` (hoe oud die meting was). `sessie` koppelt de regels aan één keer volgen (zie [Statistiek](#statistiek)). `kader_links` / `kader_rechts` / `kader_doel` geven het ingestelde kader, en `uitsnede` hoe breed de strook rond de persoon was als de app alleen daar zocht (leeg = het hele beeld).
    - **Kopiëren naar andere camera's**: vink de andere camera's aan en kies wat mee moet: het **kader** en/of **hoe volgen + geavanceerd**. De app vraagt eerst of je het zeker weet. **Grenzen** en de **gekozen persoon** gaan nooit mee: die horen bij de plek en het moment van elke camera.

<img src="docs/screenshots/volgen-kopieren.png" width="420" alt="Kopiëren naar andere camera's">

<img src="docs/screenshots/volgen-instellen.png" width="720" alt="Volgen instellen: kader en persoon kiezen">
- Gaat er iets mis (bijvoorbeeld geen RTSP-beeld), dan wordt de knop **rood** met de reden; de volledige melding staat in de tooltip en in het activiteitenlog.
- De regelaar en het vasthouden van één persoon zijn overgezet van [Churchfront Video](https://github.com/Churchfront/churchfront-video) (Apache 2.0, zie `NOTICE`), aangepast voor PTZOptics-camera's en **alleen pan**. De losse app bevat `NOTICE` en de licentietekst (`LICENSE-Apache-2.0.txt`).
- Volgen kost alleen rekenkracht zolang het aan staat: de detector bekijkt hooguit **8 beelden per seconde** per camera (genoeg voor een lopende spreker; instelbaar per camera onder **Kader… → Afstelling**, of voor alle camera's met de omgevingsvariabele `PTZ_TRACK_FPS`). YOLO gebruikt de GPU van de Apple-chip, YOLOX in de losse app de processor.
- Camera's per camera (knop **Extra** naast de camera klapt ze uit, samen met gebruiker/wachtwoord): **Volg-stream** (standaard `rtsp://IP:554/2`, de lichte substream), **max. volgsnelheid** en **pan omgekeerd** voor een ondersteboven gemonteerde camera.

### Focus per preset (autofocus bewaren)

Bij het opslaan van een preset onthoudt de app of **autofocus** of **handmatige focus** aan stond (en de focusstand). Roep je de preset later op, dan zet de app dat weer zo: stond autofocus aan, dan gaat autofocus aan; was de focus handmatig, dan gaat autofocus vóór het oproepen uit zodat de camera de focus van de preset houdt (en klopt die na aankomst niet, dan zet de app de bewaarde stand terug). Dat werkt ook via sneltoetsen en de Xbox-controller, en de knoppen *AF auto* / *AF hand* tonen daarna de juiste stand.

**One-push** stelt één keer scherp en schakelt daarna zelf over op *AF hand*: de focus blijft dan staan (ook via de Xbox-knop voor one-push).

In het presetvenster (✎) kies je per preset bij **Focus bij oproepen**: *Zoals bij opslaan* (standaard, met tussen haakjes wat er bewaard is), *Altijd autofocus*, *Handmatige focus* of *Niet aanpassen*. Presets die je nog niet in deze app hebt opgeslagen (of een camera zonder VISCA) houden hun focus zoals hij is; sla de preset opnieuw op om de huidige stand te bewaren. Focus gaat via VISCA (poort 5678), zoals de AF-knoppen; lukt dat niet, dan gaat de preset gewoon door en zie je een melding.

![Preset bewerken](docs/screenshots/preset-bewerken.png)

![Camera's instellen](docs/screenshots/cameras.png)

## Gebruikersprofielen
Iedereen die bedient kan een eigen **profiel** hebben. Daarbij horen: de **knoppenindeling** en **sticks afstellen** van de Xbox-controller, de **snelheden** en **acceleratie** van de bediening, **Zachte beweging**, **Pan only**, **Gescheiden sticks**, **Tilt omkeren** en max. snelheid, en de weergave: **tegelgrootte**, **labels** op de tegels en **licht/donker**. Camera's, presets, de instellingen voor **persoon volgen** (kader, hoe volgen, grenzen; per camera), de videomixer, liederen en alle andere instellingen zijn voor iedereen gelijk.

Zijn er meerdere profielen, dan vraagt de app bij het opstarten **Wie bedient er vandaag?**. Tik op je naam en op *Doorgaan* (Esc = het laatst gebruikte profiel). Vink je *Niet meer vragen op dit scherm* aan (staat standaard uit), dan start dit scherm voortaan met het laatst gebruikte profiel. Rechtsboven in de kop staat een klein rondje met je initialen (je naam zie je als je de muis erop houdt): daar wissel je van profiel, maak je een **nieuw profiel**, bewerk je naam en kleur, of zet je *Vragen bij start* weer aan.

Een **nieuw profiel** krijgt een naam en een kleur (de avatar toont de initialen). Kies of het begint als **kopie** van het huidige profiel (zelfde knoppen, sticks, snelheden en weergave) of **leeg** (alles standaard). De profielen staan in `cameras.json` (per workspace, ook in de back-up), dus elk scherm kent dezelfde profielen en je instellingen gaan mee naar een ander scherm. Elk scherm onthoudt welk profiel het gebruikt. De bestaande knoppenprofielen zijn de gebruikersprofielen geworden, met dezelfde naam. Zolang je in zo'n bestaand profiel niets wijzigt, gebruikt elk scherm zijn eigen oude instellingen; bij de eerste wijziging worden die van dat scherm de instellingen van het profiel.

<img src="docs/screenshots/profiel-kiezen.png" width="460" alt="Wie bedient er vandaag?"> <img src="docs/screenshots/profiel-nieuw.png" width="380" alt="Nieuw profiel">

![Profiel wisselen in de kop](docs/screenshots/profiel-menu.png)

## Xbox-controller
Verbind de controller via Bluetooth of USB met de computer (of iPad/tablet) waarop de bediening open staat en druk op een knop.
De controllerstatus staat in de Xbox-kaart in de zijbalk (groen *Verbonden*). Het **Menu** rechtsboven bevat Sneltoetsen, Volledig scherm, Back-up, Camera's, Videomixer (MIDI), Presetaantal testen, OSD-menu camera, Oefenstand, Activiteitenlog, Toegang (pincode), Tabletweergave, thema, Rondleiding, Op updates controleren en afsluiten. Zachte beweging, tilt omkeren en max. snelheid staan in de zijbalk onder de camerabediening.

**Profiel:** de knoppenindeling hoort bij het gebruikersprofiel (zie [Gebruikersprofielen](#gebruikersprofielen)). Een ander profiel kies je met je avatar rechtsboven; *Knoppenindeling instellen…* toont voor welk profiel je de knoppen instelt.

**Welke camera de controller bestuurt** kies je in de Xbox-kaart bij **Bestuurt**: een knop per camera, **Cam 1**, **Cam 2**, … (zoveel als er camera's zijn; de naam zie je als je de muis erop houdt). Standaard staat er geen knop aan: de controller bedient de camera die je op het scherm kiest (tabblad, kolomkop, tegel, sneltoets of *Meewisselen*). Tik je op een camera, dan blijft de controller op die camera (nog een keer tikken = weer los), ook als je daarna op het scherm een andere camera kiest of een preset van een andere camera aanklikt. De **camerabediening springt mee** naar de camera die je aan de controller koppelt, en schermen met *Meewisselen* aan ook. Nog sneller tijdens de dienst: zet in **Menu → Instellingen → Weergave** de schakelaar **Xbox-knop** aan (per apparaat, standaard uit). Dan krijgt elke kolomkop een **controllerknopje** (tik = vast op die camera, nog een keer = weer meewisselen). Welke camera vast staat, zie je aan de indigo knop bij *Bestuurt* (en, met *Xbox-knop* aan, aan het indigo knopje in die kolomkop). De presetknoppen, home, volgen en *Alles stoppen* op de controller gaan dan ook naar die camera, en met D-pad ←/→ wissel je de controllercamera (de bediening gaat mee). Elk scherm onthoudt zijn eigen keuze.

**Welke camera de bediening bestuurt** (pijlen, zoom, focus, sneltoetsen 1–9) kies je op dezelfde manier: bovenaan de bediening staat ook **Bestuurt** met **Cam 1**, **Cam 2**, … Bij het opstarten staat **Automatisch** aan: de bediening volgt dan de camera van de Xbox-controller (staat de controller op meewisselen, dan de camera die je aanklikt: tegel, kolomkop, tabblad, sneltoets of *Meewisselen*). Tik je op een camera, dan blijft de bediening op die camera, ook als je een preset op een andere camera kiest; nog een keer tikken of **Automatisch** = weer automatisch. Geldt per scherm; na herstarten of herladen staat hij weer op Automatisch.

**Spreker volgen en tussendoor een shot opslaan**: zolang alleen het presetvenster (potlood of rechtsklik) of de vraag *Overschrijven?* open staat, blijven de sticks en triggers van de controller gewoon werken; de knoppen van de controller doen dan niets. Een shot opslaan op een andere camera in de opslaan-modus verandert de bediende camera niet, dus de controller blijft op de camera waarmee je volgt.

<img src="docs/screenshots/xbox-knop-kolomkop.png" width="600" alt="Kolomkoppen met het Xbox-knopje; indigo = de controller bestuurt vast deze camera">

**Gescheiden sticks**, **Pan only** en **Tilt omkeren** zijn knoppen in de Xbox-kaart: klik om ze aan of uit te zetten; aan = indigo met *AAN*. **Zachte beweging** is een schuif van *Uit* tot *Extra zacht* (0–100%).

<img src="docs/screenshots/xbox-kaart.png" width="300" alt="Xbox-kaart met Bestuurt: Vast: Midden en Gescheiden sticks aan (Pan only n.v.t.)">

**Zachte beweging** (standaard 50%): de camera trekt geleidelijk op en de stick reageert fijner rond het midden. Op 50% duurt het ongeveer 1 seconde tot topsnelheid, op 100% (*Extra zacht*) ongeveer 2 seconden en is de stick rond het midden nog fijner; op *Uit* gaat de camera direct op volle snelheid. Daartussen werkt het traploos. Stoppen gaat altijd direct. Elk scherm onthoudt zijn eigen stand; wie eerder zachte beweging uit had staan, begint op *Uit*.

**Gescheiden sticks** (knop in de Xbox-kaart, standaard uit): de **linker stick draait alleen links/rechts** (pan) en de **rechter stick alleen omhoog/omlaag** (tilt). Focus zit dan niet meer op de rechter stick. Zolang dit aan staat is *Pan only* uitgeschakeld (*n.v.t.*; je eigen stand komt terug als je Gescheiden sticks uitzet); *Tilt omkeren* werkt dan op de rechter stick. Geldt per scherm; in de knoppenindeling kun je er ook een controllerknop voor kiezen (*Gescheiden sticks aan/uit*). Het venster *Knoppenindeling* laat zien wat de sticks op dit moment doen.

**Pan only** (knop in de Xbox-kaart, indigo met *AAN* als hij actief is): de linker stick draait dan alleen links/rechts, voor alle camera's tegelijk; per ongeluk omhoog of omlaag duwen verandert de hoogte niet. Geldt per scherm, net als de andere Xbox-opties. In de knoppenindeling kun je er ook een controllerknop voor kiezen (*Pan only aan/uit*).

**Sticks afstellen…** (knop in de Xbox-kaart, naast *Knoppenindeling instellen…*): per stick (tabs *Linker stick* / *Rechter stick*) stel je in hoe hij reageert, zoals in de Xbox Accessories-app:
- **Dode zone** (0–40%, standaard 18%; rechter stick als focus 35%, met *Gescheiden sticks* (tilt) 18% zolang je hem niet zelf afstelt): zo ver kun je duwen zonder dat de camera beweegt. Handig als een stick niet precies in het midden terugveert en de camera gaat kruipen.
- **Maximaal** (50–100%): hoeveel van de topsnelheid je krijgt als je de stick helemaal duwt.
- **Curve**: *Direct* (recht evenredig, de standaard), *Geleidelijk* (fijner rond het midden; was tot v1.0.49 de standaard), *Vertraagd* (nog fijner rond het midden) of *Eigen*: sleep de twee punten in de grafiek (of gebruik de pijltjestoetsen op een punt).
Links zie je live waar de stick staat (de stippellijn is de dode zone), rechts de grafiek *stickbeweging → camerabeweging*. *Zachte beweging* werkt er nog bovenop (dunne lijn in de grafiek). De afstelling hoort bij het **actieve profiel** en geldt op alle schermen (per workspace, ook in de back-up): wissel je van profiel, dan wisselt de afstelling mee. Een nieuw profiel begint als kopie, ook van de sticks; een bestaand profiel dat je nog nooit hebt afgesteld gebruikt die van het standaardprofiel tot je hem aanpast. Zolang het venster open is, bestuurt de controller niets (een beweging die nog liep stopt meteen; dat geldt voor elk venster behalve het presetvenster en de vraag *Overschrijven?*). **Kopieer naar rechter/linker stick** zet de afstelling van de stick die je bekijkt (dode zone, maximum en curve) ook op de andere stick, na een bevestiging; dat hoeft niet, elke stick mag een eigen afstelling houden. *Standaard terugzetten* zet beide sticks terug (curve *Direct*). Een stick die je ooit zelf hebt afgesteld houdt zijn eigen curve.

<img src="docs/screenshots/sticks-afstellen.png" width="560" alt="Sticks afstellen">

Sticks en triggers hebben een vaste functie. De knoppen stel je per knop in via **Knoppenindeling instellen…** in de Xbox-kaart (druk in dat venster op een knop van de controller en de regel licht op); die indeling staat in `cameras.json` en geldt dus voor alle schermen. Standaard:

| Controller | Functie |
|---|---|
| Linker stick | Pan/tilt, snelheid naar hoe ver je duwt (indrukken = fijn-modus) |
| RT / LT | Zoom in / uit, snelheid naar hoe diep je drukt |
| Rechter stick ↑/↓ | Focus ver / dichtbij (indrukken = autofocus); met *Gescheiden sticks* = tilt |
| A · B · X · Y | Preset 1–4 · met LB (Shift) ingedrukt: 5–8 |
| ☰ Menu + A/B/X/Y | Huidige positie opslaan als preset (trilt ter bevestiging) |
| D-pad ←/→ | Vorige / volgende camera |
| D-pad ↑/↓ | Focus ver / dichtbij zolang je hem vasthoudt (zet autofocus uit) |
| RB | Persoon volgen aan/uit · View = alles stoppen |

Home heeft standaard geen controllerknop meer (wel toets **H** en het huisje in de bediening); wil je hem op de controller, kies dan *Home* bij een knop. Wie de knoppenindeling nooit heeft aangepast, krijgt deze nieuwe standaard vanzelf (vroeger was D-pad ↓ home); een eigen indeling of profiel blijft zoals het was.
Elke knop kan ook worden: een vaste camera, een andere preset, home, focus ver/dichtbij, volgen, autofocus, fijn-modus, Pan only, Gescheiden sticks, alles stoppen, of niets.
**Shift** telt bij presets een instelbaar getal op (standaard 4); **Opslaan** vasthouden + presetknop slaat de huidige positie op.

De bediening-pagina moet open en zichtbaar zijn (de browser geeft de controller alleen door aan het actieve tabblad).
Gaat het tabblad naar de achtergrond, dan stopt elke beweging automatisch.

![Knoppenindeling](docs/screenshots/knoppenindeling.png)

## YouTube-livestream bekijken
Klik op de **YouTube**-knop rechtsboven → *Kanaal instellen…* en vul het kanaal in (`@kerknaam`, een kanaal-id `UC…` of de link naar het kanaal). Weet je het kanaal-ID niet? De knop **Kanaal-ID opzoeken op YouTube** onder het veld opent youtube.com/account_advanced in een nieuw venster; daar staat het ID (`UC…`) als je ingelogd bent. Kopieer het en plak het in het veld. Een link naar één stream (`youtube.com/live/…`) mag ook, maar dan volgt hij alleen die ene stream.

<img src="docs/screenshots/youtube-kanaal.png" width="480" alt="YouTube-kanaal instellen met de knop Kanaal-ID opzoeken">
**Na het bijwerken van de app altijd PTZ Control opnieuw starten** (Terminal-venster sluiten, app weer openen), anders draait de server nog de oude versie.
De app kijkt daarna elke minuut of het kanaal live is. De knop rechtsboven wordt rood (**● LIVE**) zodra er een stream loopt,
en de stream verschijnt in een **klein venster** (standaard automatisch, zonder geluid).

- Het venster zoekt zelf een vrije plek naast of onder de presettegels en schuift mee als je het aantal tegels verandert. Is er op volledig scherm geen plek, dan houdt de app rechts een strook vrij en schuiven de tegels op.
- Zelf verplaatsen: sleep aan de titelbalk (dan blijft het daar staan; het vizier-icoon in de titelbalk zet het weer automatisch). Groter/kleiner: sleep het hoekje rechtsonder (of kies Klein/Middel/Groot in het YouTube-menu).
- Klik op de YouTube/LIVE-knop voor een keuzemenu: venster tonen/verbergen, automatisch plaatsen, grootte, geluid, automatisch openen, nu controleren, openen op YouTube en kanaal instellen. Toets **Y** toont/verbergt het venster direct.
- Positie, grootte, automatisch openen en geluid onthoudt elk apparaat zelf; het kanaal geldt voor alle schermen.
- Alleen kijken: de stream starten en stoppen gebeurt nog steeds buiten deze app. Let op: de stream loopt een paar seconden achter.
- Het kanaal kun je altijd wijzigen, ook terwijl er een stream loopt.

<img src="docs/screenshots/youtube-menu.png" width="560" alt="YouTube-menu">

## Videomixer (Roland V-1HD)
Sluit de V-1HD met een **USB-kabel** aan op de computer waar PTZ Control draait en open Menu → Instellingen → **Videomixer (MIDI)**.

- Vink **Koppeling met de videomixer aan** aan. Bovenin staat of de mixer gevonden is.
- Het venster toont beide rijen van de mixer (A en B, elk knop 1–4). Beide rijen kiezen uit dezelfde vier HDMI-ingangen, dus je kiest per ingang één keer welke camera erop zit. Druk je op de mixer op een knop, dan licht hij in het venster op; de gekozen ingang op de live rij is rood, net als op de mixer.
- De camera die op de mixer gekozen is, krijgt in de app een **rode rand** en **IN BEELD** (in de kolom en op het tabblad). Zo zie je meteen welke camera je niet moet verplaatsen.
- Alleen bij die camera wordt de laatst gekozen preset een rood **LIVE**; bij de andere camera's krijgt hij alleen een indigo rand.
- **Slot**: zet je een camera op slot (het **slotje** in de kolomkop, of *Slot* per ingang in dit venster), dan kan er **geen preset en geen home** worden gekozen zolang die camera in beeld is: niet met een klik op een tegel, niet met de toetsen 1–9 en niet met de presetknoppen van de Xbox-controller. **Bijsturen met de controller** (stick, zoom, focus) en het toetsenbord kan wel. De kolomkop en het tabblad krijgen dan een oranje **SLOT**; de tegels zelf zien er gewoon uit (een klik geeft alleen een melding). Zodra je op de mixer naar een andere camera schakelt, werkt alles weer. Presets *opslaan* kan op slot wel. Het slot geldt voor alle schermen (de server weigert de opdracht ook). Een slot kan alleen voor een camera die aan een ingang van de mixer hangt; anders is het slotje grijs.
- **Fader**: helemaal naar **A** (0) = rij A live, helemaal naar **B** (127) = rij B live, **ertussen = beide rijen live** (beide camera's krijgen IN BEELD, en een slot geldt dan voor allebei). In het venster staat *live* bij de rij(en) die live zijn. De app vraagt de faderstand elke halve seconde op bij de mixer; zolang de mixer nog geen stand heeft gegeven, geldt rij A als live.
- **Verkenning**: legt alles vast wat de mixer via MIDI stuurt. Start, druk op de knoppen van beide rijen en kies een memory, en klik **Log downloaden**. Handig als de koppeling niet klopt.
- Op de mixer: SETUP → MIDI → *MIDI OUT* op **OUT** (via USB stuurt hij altijd).

De koppeling geldt voor alle schermen en wordt per workspace en in de back-up bewaard. Nodig zijn de packages `mido` en `python-rtmidi` (installeert de starter vanzelf).

![Videomixer](docs/screenshots/videomixer.png)

![Camera in beeld en op slot](docs/screenshots/slot.png)

## Liederen (ProPresenter en Voordienst app)
Met Menu → Instellingen → **Liederen** ziet PTZ Control welke nummers er gezongen worden. Elk nummer komt in het **Activiteitenlog** (filter *Liederen*), met de plek in de playlist en het nummer uit de Voordienst app. De camera's bewegen hierdoor niet.

- **ProPresenter**: zet in ProPresenter *Instellingen → Netwerk* → **Netwerk inschakelen** aan. Vul in PTZ Control het IP-adres van die computer en de poort in (staan in hetzelfde ProPresenter-scherm; `127.0.0.1` als ProPresenter op dezelfde computer draait). PTZ Control kijkt elke 2 seconden welke presentatie op het scherm staat en welke playlist actief is. In het log: *Playlist: Zondag 10:00 (7 items): …* en per nummer *▶ Opwekking 733 – … (2 van 7 in Zondag 10:00, voordienst nr. 1)*. Hetzelfde nummer na een leeg scherm komt er niet twee keer in. Werkt met ProPresenter 7.9 en nieuwer; PTZ Control vraagt alleen informatie op en wijzigt niets in ProPresenter.
- **Voordienst app**: vul het **API-adres** van de liederen in (`https://…`) en het **API-token** dat je in de Voordienst app aanmaakt. PTZ Control stuurt het mee als `Authorization: Bearer <token>` en leest de lijst opnieuw met de ingestelde **ophaalfrequentie** (standaard elke 10 seconden, instelbaar van 2 tot 600). Het token wordt na het opslaan nooit meer getoond (ook niet aan andere schermen) en zit niet in een back-up zonder wachtwoorden; met **Wissen** haal je het weg. Bij een nieuwe of gewijzigde lijst komt *Liederen geladen: … (n liederen): …* in het log; een ongeldig of verlopen token geeft een fout (*HTTP 401*). Verwacht formaat:
  ```json
  {"titel": "Zondag 10 november",
   "liederen": ["Opwekking 733", "Psalm 42:1 en 3", "10.000 redenen"],
   "huidig": 2}
  ```
  **Huidig lied (groen)**: vul bij *veld voor het huidige lied* in welk veld de Voordienst app gebruikt. Dat mag een veld bovenaan zijn met het nummer of de naam (`"huidig": 2`, genest mag ook: `dienst.huidig`), of een vlag per lied (`{"titel": "Psalm 42", "status": "bezig"}` met veld `status`, of `"actief": true`; ook `ja`, `1`, `live` tellen). Leeg = automatisch (`huidig`, `actief`, `current`, `now` …). Verandert het veld, dan springt de groene markering bij de volgende keer ophalen naar het nieuwe lied (in het liederenvenster en het instellingenvenster) en komt er een *▶*-regel in het log. Het nummer telt alleen de liederen, niet de mededelingen of de preek.
  `liederen` mag ook `items`, `songs` of `nummers` heten, en de items mogen objecten zijn (`{"type": "lied", "titel": "…"}`; staan er ook andere soorten in, dan tellen alleen de liederen). `huidig` (nummer vanaf 1, of de naam) is optioneel. Een lijst met **diensten** werkt ook (`[{"service_type": "Zondagmorgen", "date": "2026-11-15T10:00:00", "songs": [{"title": "…", "position": 0, "type": "Praise"}, …]}, …]`): dan neemt PTZ Control de dienst van vandaag (anders de eerstvolgende, anders de laatste), zet de liederen op volgorde van `position` en toont *Zondagmorgen 15-11-2026 10:00* als titel. Soorten *Praise* en *Worship* tellen als lied. Één dienst als object werkt net zo. Staat er een blok `"live": {"position": 2, "song": {"title": "…"}}` in, dan is dat het lied dat nu gezongen wordt: het staat groen in het liederenvenster en komt als *▶*-regel in het log (op titel, anders op `position`). `"live": null` = niets live. Tekst met één lied per regel werkt ook, en zonder token mag het ook een `.json`/`.txt`-bestand op deze computer zijn.
- **Liederenvenster** (net als het YouTube-venster): zodra er iets gekoppeld is, staat in de kop een knop met een muzieknoot en het nummer dat nu op het scherm staat. Klik erop, of druk op **L**, voor een klein venster met de hele playlist; het nummer dat nu speelt is groen. Verslepen aan de titelbalk, groter maken met het hoekje rechtsonder; elk scherm onthoudt zijn eigen plek en of het venster open was. Met **⇄** wissel je tussen de playlist uit ProPresenter en de lijst uit de Voordienst app, met **⚙** open je de instellingen. Werkt ook op volledig scherm.
- Het instellingenvenster toont de playlist en de liederen uit de Voordienst app met het nummer dat nu op het scherm staat. **Nu controleren** leest beide meteen opnieuw; **In het log bekijken** opent het log met alleen de liederen.

De instellingen gelden voor alle schermen en worden per workspace en in de back-up bewaard.

<img src="docs/screenshots/liederenvenster.png" width="720" alt="Liederenvenster"> <img src="docs/screenshots/liederen.png" width="720" alt="Liederen: ProPresenter"> <img src="docs/screenshots/voordienst-app.png" width="720" alt="Liederen: Voordienst app">

## Licht of donker
De schakelaar onder *Weergave* in het menu (toont **Licht** of **Donker**) wisselt direct. De keuze hoort bij het [gebruikersprofiel](#gebruikersprofielen).

De vormgeving volgt de huisstijl van de Voordienst app: lichtgrijze achtergrond met witte kaarten, één hoofdkleur (indigo) voor selectie en knoppen, een donkere kopbalk en het lettertype Inter (zonder internet valt de app terug op het systeemlettertype). Rood = LIVE/fout, groen = in orde, amber = let op, oranje = onderweg/oefenstand.

De **zijbalk** met de camerabediening en de Xbox-controller is nooit hoger dan het scherm: hij blijft direct onder de kopbalk staan als je door de presets scrolt, zodat pijlen, zoom, focus en volgen altijd in beeld zijn. Past niet alles, dan scrolt de zijbalk zelf (bijvoorbeeld naar de Xbox-kaart). Tot 900 pixels breed staat de zijbalk rechts; op een smaller scherm komt hij onder de presets. In *alleen kijken* is er geen zijbalk en gebruiken de presets de hele breedte.

De app past zich aan elke schermgrootte aan. Passen de cameratabbladen niet naast de knoppen in de kopbalk, dan krijgen ze een eigen regel (en schuiven ze opzij als ze ook dan niet passen). Op een smal scherm tonen de knoppen in de kop alleen hun icoon (de uitleg staat erbij als je erop wijst) en staan de onderdelen onder elkaar:

<img src="docs/screenshots/telefoon.png" width="260" alt="Op een telefoon">

## Workspaces (per locatie)
Klik op **Standaard** (met het locatiepictogram) naast de titel. Een workspace is een aparte set camera's, presets, foto's, sneltoetsen, knoppenindeling en YouTube-kanaal, alsof het een aparte installatie is.
- *Nieuwe workspace…*: kies een naam en begin leeg of als kopie van een bestaande.
- Wisselen geldt voor alle schermen die met deze computer verbonden zijn (ze herladen vanzelf). Volgen stopt bij het wisselen.
- *Workspaces beheren…*: hernoemen, openen of verwijderen (verwijderen wist alles van die workspace; maak eerst een back-up als je het wilt bewaren).
- **Back-ups:** Menu → Instellingen → Back-up maakt een back-up van de workspace die nu open is (de naam staat in het bestand). Vink *alle workspaces* aan voor één bestand met alles. Bij terugzetten kies je: in de huidige workspace, of als nieuwe workspace. Een back-up van alle workspaces zet ze allemaal terug (workspaces die er niet in staan blijven staan).
- Direct in een bepaalde workspace starten: `python3 ptz_control.py --workspace "Kerk Zwolle"` (ook als extra argument achter `Start PTZ Control`).

## Sneltoetsen
Standaard: pijltjes = bewegen · Q/A = zoom · W/S = focus · 1–9 = preset · Shift+1–9 = camera kiezen · H = home · T = volgen · F = volledig scherm · C = camerabediening · X = Xbox-instellingen · Y = YouTube-venster · L = liederenvenster · Spatie = stop · Esc = volledig scherm/opslaan-modus verlaten.
**Alle toetsen zijn aan te passen** via Menu → Instellingen → Sneltoetsen (of de knop *Sneltoetsen aanpassen* in het hulpvenster, toets **?**): klik in een veld en druk de nieuwe toets of combinatie. Backspace = standaard, Delete = uitzetten. Esc blijft vast. De instelling geldt voor alle schermen.

![Sneltoetsen](docs/screenshots/sneltoetsen.png)

## Updates
PTZ Control kijkt zelf elke 6 uur (en kort na het starten) of er een nieuwe versie is. Is die er, dan verschijnt **rechtsonder** een melding met wat er nieuw is. Zelf kijken: **Menu → Hulp → Op updates controleren**.

- **Nu bijwerken** (versie via *Start PTZ Control* / git): de app haalt de nieuwe versie op (`git pull`), werkt zo nodig de packages bij en start zichzelf opnieuw. De bediening is dan ongeveer 10 seconden weg; open schermen verversen vanzelf. ⚠ Niet tijdens een dienst.
- **Map zonder git** (bijv. de code als ZIP van GitHub gedownload, of git staat niet op deze computer): **Nu bijwerken** stapt over op de **losse app**. Die wordt gedownload en komt in dezelfde map in plaats van de Dock-snelkoppeling `PTZ Control.app`, dus het Dock-icoon blijft werken. Op Windows komt `PTZ Control.exe` op de vaste plek `%LOCALAPPDATA%\Programs\PTZ Control` en wijst de snelkoppeling *PTZ Control* in Startmenu en op het bureaublad voortaan naar de .exe. Je instellingen, presets en foto's worden gekopieerd naar de vaste plek buiten de app (Mac: `~/Library/Application Support/PTZ Control`, Windows: `%APPDATA%\PTZ Control`); wat daar al stond, gaat naar een submap `voor-overstap-<datum>`. `cameras.json` in de oude map heet daarna `cameras.json.overgezet` (reservekopie). Vanaf dan werkt de losse app zichzelf bij.
- **Later** verbergt de melding voor die versie op dit apparaat. Op volledig scherm blijft de melding altijd weg.
- Lukt automatisch bijwerken niet (bijv. omdat er op deze computer bestanden zijn aangepast), dan zegt de melding dat; werk dan bij met `git pull` en start de app opnieuw.
- Wat er nieuw is komt uit de releasenotes: `docs/releasenotes/<versie>.md` als die er is (zie [`docs/releasenotes/README.md`](docs/releasenotes/README.md)), anders maakt de bouwstap ze uit de commitberichten sinds de vorige versie.
- **Losse app (.exe/.app):** ook die werkt zichzelf bij: **Nu bijwerken** downloadt de nieuwe versie van GitHub (Releases), sluit de app, zet de nieuwe ervoor in de plaats en start hem opnieuw. Op Windows gebeurt dat zonder hulpvenster: de app zet de nieuwe .exe zelf op zijn plek (de oude heet even `PTZ Control.exe.oud` en verdwijnt bij de volgende start) en de nieuwe versie start zodra de oude gestopt is. Mag de app zijn eigen map niet overschrijven (bijv. een .app die door een beheerder in *Programma's* is gezet), dan blijft de oude staan en opent Finder/Verkenner de gedownloade versie, zodat je hem zelf kunt vervangen.
- Uitzetten: start met de omgevingsvariabele `PTZ_UPDATE=0`.

<img src="docs/screenshots/update-melding.png" width="400" alt="Updatemelding rechtsonder">

## Tip
Geef de pc met deze app een vast IP-adres (DHCP-reservering), dan blijft het tabletadres hetzelfde.

## Losse app (zonder Python installeren)
Er is ook een kant-en-klare app: **`PTZ-Control-…-Windows.exe`** en **`PTZ-Control-…-macOS.zip`** (Mac met Apple-chip).
Download ze bij **Releases** op GitHub (of onder *Actions → Losse app bouwen → Artifacts*).

- **Windows:** dubbelklik op de .exe. De eerste keer: SmartScreen → *Meer informatie* → *Toch uitvoeren*, en bij de firewall *Privénetwerken* toestaan (anders kunnen andere schermen niet meedoen). Er verschijnt een camera-icoon in het systeemvak (rechtsonder, eventueel onder ^).
- **Windows – installeren:** draait de .exe nog niet vanaf de vaste plek (bijv. uit *Downloads*), dan vraagt hij één keer of hij geïnstalleerd mag worden. Bij **Ja** zet hij zichzelf in `%LOCALAPPDATA%\Programs\PTZ Control` (geen beheerdersrechten nodig), maakt hij een snelkoppeling **PTZ Control** in het Startmenu en op het bureaublad (kan aan de taakbalk) en start hij vanaf daar; het gedownloade bestand mag je daarna weggooien. Bij **Nee** draait hij vanaf de huidige plek; later alsnog installeren kan via het icoon in het systeemvak (*Installeren op deze computer…*). Zet hem niet in *Program Files*: daar kan hij zichzelf niet bijwerken. Draagbaar gebruik (een `cameras.json` naast de .exe) vraagt niets.
- **macOS:** pak de zip uit en zet **PTZ Control.app** in *Programma's*. De app is niet door Apple gecontroleerd: de eerste keer weigert macOS hem. Ga dan naar *Systeeminstellingen → Privacy en beveiliging* en klik bij PTZ Control op *Toch openen* (of in Terminal: `xattr -dr com.apple.quarantine "/Applications/PTZ Control.app"`). Sta daarna *Lokaal netwerk* toe, anders bereikt hij de camera's niet. De app heeft geen Dock-icoon maar een icoon in de **menubalk** (rechtsboven).
- Via het icoon: *Bediening openen*, het adres voor andere schermen, *Map met instellingen openen* en *Afsluiten*. Afsluiten kan ook in de bediening: Menu → **PTZ Control afsluiten**. Bij afsluiten (menu, icoon, Ctrl+C of het Terminal-/consolevenster sluiten) zet PTZ Control eerst camera's die nog bewegen of volgen stil en sluit een open OSD-menu; het app-venster van de bediening gaat daarna vanzelf dicht. Nog een keer op de app klikken terwijl hij draait opent alleen de bediening.
- **Instellingen en foto's** staan bij de losse app in een eigen map: Windows `%APPDATA%\PTZ Control`, Mac `~/Library/Application Support/PTZ Control`. Overstappen vanaf de Python-versie: maak daar een **Back-up** (met wachtwoorden) en zet die terug in de app, of kopieer `cameras.json` en de map `thumbs` naar die map.
- **Persoon volgen** werkt in de losse app met de ingebouwde YOLOX-detector (via OpenCV, zonder torch); die herkent ook een half silhouet. De Python-versie (`Start PTZ Control`) gebruikt YOLOv8 op de Apple-chip.
- Een nieuwe versie maken: GitHub → *Actions* → **Losse app bouwen** → *Run workflow* → vink **Release maken** aan en vul de versie in (bv. `1.1.0`). GitHub maakt dan zelf de tag, bouwt beide apps en zet ze bij Releases. Zonder vinkje wordt alleen gebouwd (downloads onder *Artifacts*).

## Screenshots bijwerken
De afbeeldingen in deze README zijn gemaakt met nagemaakte demodata; opnieuw maken: zie [`docs/tools/README.md`](docs/tools/README.md).
