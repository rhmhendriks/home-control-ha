# Home Control Center (Home Assistant / HACS Integration)

> [!CAUTION]
> **ALPHA SOFTWARE — USE AT YOUR OWN RISK / GEBRUIK OP EIGEN RISICO**
>
> Deze integratie verkeert in een **vroege alpha-fase** en wordt actief ontwikkeld. Configuraties, API's en scherminstellingen kunnen nog veranderen.
> De software wordt geleverd zoals deze is (*"AS IS"*), zonder enige garantie. De auteur is **niet verantwoordelijk of aansprakelijk** voor eventuele problemen, uitval, foutieve metingen of schade aan apparaten of je Home Assistant-installatie.
>
> *This integration is in early **Alpha** and provided "AS IS" without warranty of any kind. Use at your own risk.*

Home Assistant custom integration voor **Home Control Center** wanddisplays (zie firmware-repository **[home-control](https://github.com/rhmhendriks/home-control)**). Volledig generiek opgezet op basis van je eigen Home Assistant Areas, Energy Dashboard, Recorder-statistieken en Media-integraties.

## Functies

- **Eigen zijmenu-pagina (`Home Control`)** in Home Assistant met live visuele **HomeWizard-rustscherm editor** (4 layouts, grote energie-cirkel met doel en groene teruglevering, optionele zonne-productie sub-cirkel met stippellijn, tot 5 extra cirkels + 3 balkjes, en bidirectionele schermstand/helderheid/timeout-synchronisatie).
- **Kamergebonden startscherm**: haalt automatisch lampen (met dim/Kelvin/RGB-mogelijkheden), schakelaars, scènes, apparaten en top widgets op uit de gekozen HA Area.
- **HA Energy Dashboard & Recorder**: berekent automatisch dag-/week-/maand-/jaar-totalen, koolstofarm aandeel, dag-delta's voor cumulatieve meters en ontdekt je energiemeters.
- **Media & Cover Art**: Radio Browser (per land + zoeken + favorieten met logo's), Spotify (Spotify Connect & Spotcast) en server-side RGB565 cover-art proxy.
- **Draadloze Firmware-updates (OTA)**: controleert automatisch GitHub Releases van `rhmhendriks/home-control`, verifieert de SHA-256 checksum en levert de firmware lokaal over je thuisnetwerk aan het wandpaneel (met lokale `.bin`-upload als fallback).

## Installatie via HACS

1. Open in Home Assistant **HACS → menu rechtsboven (`⋮`) → Aangepaste repositories (Custom repositories)**.
2. Plak `https://github.com/rhmhendriks/home-control-ha` en kies categorie **Integratie (Integration)** → **Toevoegen**.
3. Zoek **Home Control Center**, klik op **Downloaden** en **herstart Home Assistant**.
4. Ga naar **Instellingen → Apparaten en diensten → Integratie toevoegen → Home Control Center**.
5. Open links in het zijmenu **Home Control** om je eerste scherm aan te maken en een koppelcode te genereren.

## Tests draaien

```sh
python3 -m unittest discover -s tests -v
```
