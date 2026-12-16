# Home Control Center (Home Assistant / HACS Integration)

Home Assistant custom integration voor **Home Control Center** wanddisplays (ESP32-P4). Beheer schermprofielen per kamer (HA Area), standaard mediaspeler, top widgets en eenmalige koppelcodes rechtstreeks vanuit de Home Assistant-UI.

## Installatie via HACS

1. Open in Home Assistant **HACS → menu rechtsboven (`⋮`) → Aangepaste repositories (Custom repositories)**.
2. Plak de URL van deze GitHub-repository en kies categorie **Integratie (Integration)** → **Toevoegen**.
3. Zoek **Home Control Center**, klik op **Downloaden** en **herstart Home Assistant**.
4. Ga naar **Instellingen → Apparaten en diensten → Integratie toevoegen → Home Control Center**.

## Configuratie

Klik bij **Home Control Center** op **Configureren**:
- **Scherm toevoegen**: kies een naam, **Kamer / Ruimte** (HA Area), optionele **Standaard mediaspeler** en maximaal 8 **Top widgets** (bijv. temperatuur en luchtvochtigheid).
- **Eenmalige koppelcode aanmaken**: genereert een code (`XXXX-XXXX`, 5 minuten geldig) voor de eerste-opstartwizard op het scherm.
- **Koppeling intrekken / opnieuw koppelen**: trekt het schermtoken in zodat een scherm opnieuw gekoppeld kan worden.

## API-contract voor het scherm

Alle antwoorden bevatten `Cache-Control: no-store`.

| Endpoint | Methode | Auth | Doel |
|---|---|---|---|
| `/api/home_control_center/pair/session` | `POST` | JSON `{"code": "..."}` | Wisselt koppelcode om voor tijdelijke sessie en ongekoppelde schermen. |
| `/api/home_control_center/pair/claim` | `POST` | JSON `{"session": "...", "profile_id": "..."}` | Koppelt gekozen profiel en geeft een per-scherm token terug (SHA-256 hash opgeslagen in HA). |
| `/api/home_control_center/dashboard` | `GET` | Header `X-Home-Control-Token` | Retourneert `name`, `area`, `media_player` (`title`, `artist`, `volume`), `widgets`, `lights`, `switches` en `devices` uit de toegewezen HA Area. |
| `/api/home_control_center/action` | `POST` | Header `X-Home-Control-Token` | Voert een toegestane actie uit (`light`/`switch` toggle/aan/uit binnen dezelfde Area, of `media_play_pause`/`volume_up`/`volume_down`/`volume_set` op de gekoppelde mediaspeler) en retourneert het bijgewerkte dashboard. |

## Tests draaien

```sh
python3 -m unittest discover -s tests -v
```
