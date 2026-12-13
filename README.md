# 🚌 OVapi Departures Proxy

Een lichte Docker-container die realtime OV-vertrektijden van **OVapi** (v0.ovapi.nl) uitleest, opschoont en via een lokaal HTTP-endpoint aanbiedt. Ontworpen voor gebruik met Home Assistant en andere tools die vaak willen pollen zonder OVapi te belasten.

> **Onofficieel project.** Los van OVapi zelf. OVapi is een semi-privé, niet-commercieel project — deze container gaat er netjes mee om (zie fair use hieronder).

## Features

- 🚌 Leest realtime vertrektijden (incl. vertraging) van OVapi
- ⚡ In-memory cache: Home Assistant mag vaak pollen, OVapi wordt met rust gelaten
- 🕐 Correcte tijdzone-afhandeling (Europe/Amsterdam, ook met containerklok op UTC)
- 🔍 Filteren op lijn en aantal vertrekken
- 🛡️ Fair use: pollinterval minimaal 60 s + identificerende User-Agent
- 💾 Bij een OVapi-storing wordt de laatste goede data geserveerd (`stale: true`)
- 🐢 Tijdens een storing verdubbelt het pollinterval per mislukte poging (maximaal 15 minuten) en staat alleen bij de eerste fout een traceback in de log
- 🚀 Na een (her)start wordt een mislukte eerste poll binnen 15 s opnieuw geprobeerd (max. 8×), zodat de container na een redeploy niet onnodig `unhealthy` wordt
- 🚶 Looptijd naar de halte (`WALK_MINUTES`): per vertrek `leave_in_minutes` en `reachable`
- ❌ Uitgevallen ritten apart zichtbaar in `cancelled` (de `departures`-lijst blijft alleen ritten die rijden)
- 🚏 Meerdere haltes/richtingen in één OVapi-request (`OVAPI_TPC=54460130,54460131`)
- ℹ️ `empty_reason` legt uit waarom er geen vertrekken zijn
- 📡 Optioneel MQTT-push met Home Assistant MQTT Discovery (sensoren verschijnen vanzelf)
- 🏠 Kant-en-klare Home Assistant REST-sensor en Lovelace-kaart
- 🐳 Docker Compose / Portainer ondersteuning

---

## TimingPointCode (TPC) bepalen

Elke halte-**richting** heeft bij OVapi een eigen TPC — de richtingkeuze zit dus in de TPC-keuze. Bepaal de juiste TPC met het meegeleverde script:

```bash
python scripts/find_tpc.py <TPC1> <TPC2> --line <lijn> --dest "<bestemming>"
```

Het script toont per TPC welke lijnen/bestemmingen er langskomen en meldt de match. Met `--save-fixture tests/fixtures/tpc_live.json` sla je meteen een echte respons op voor de testsuite. Tip: draai dit overdag; 's nachts kan de lijst leeg zijn.

Voorbeeld voor halte "Katwijk, Gemeentehuis": `54460130` = lijn 385 richting Den Haag CS, `54460131` = de tegenrichting.

---

## Installatie

`docker-compose.yml` is zelfstandig: alle environment variables staan inline en het gebruikt het kant-en-klare image van GHCR — er is geen `.env` nodig.

**Portainer:** ga naar **Stacks → Add stack → Web editor**, plak de inhoud van `docker-compose.yml`, pas de waarden aan en deploy.

**Zonder Portainer:**

```bash
docker compose up -d
curl http://localhost:8001/departures
```

**Updaten:** `docker compose pull && docker compose up -d` (de stack volgt `:latest`).

**Terugrollen:** zet in de compose tijdelijk een specifieke versietag (bv.
`image: ghcr.io/lucasplug/ovapi-departures-proxy:1.0.0`) of een image-digest
(`docker images --digests`), en draai `docker compose up -d`. Terug naar
nieuwste: tag weer op `:latest` zetten en opnieuw pullen.

**Lokaal ontwikkelen** (bouwt uit de broncode, leest `.env`):

```bash
cp .env.example .env
docker compose -f docker-compose.dev.yml up -d --build
```

De app luistert in de container standaard op `PORT=8000`; Compose publiceert die als hostpoort `8001`. De API is dus bereikbaar op `http://<docker-host>:8001`. Kies je een andere hostpoort, pas dan alleen het getal links in de `ports:`-mapping aan. Voor de ontwikkel-compose kun je `HOST_PORT` in `.env` wijzigen.

---

## Environment variables

Alle configuratie gaat via environment variables; intervallen zijn in **seconden**.

| Variabele | Omschrijving | Standaard |
|------------|--------------|-----------|
| `OVAPI_TPC` | TimingPointCode van je halte-richting; meerdere comma-separated (één OVapi-request voor allemaal) | *(verplicht)* |
| `WALK_MINUTES` | Looptijd naar de halte in minuten (0–120); voegt `leave_in_minutes` en `reachable` toe | `0` *(uit)* |
| `POLL_INTERVAL_SECONDS` | Pollinterval richting OVapi; minimum 60 (lager wordt geclampt). Bij aanhoudende fouten loopt dit op tot maximaal 15 minuten | `180` |
| `USER_AGENT` | Identificerende User-Agent richting OVapi | projectnaam + repo-URL |
| `PORT` | Interne poort van de HTTP-API in de container | `8000` |
| `HOST_PORT` | Hostpoort in `docker-compose.dev.yml`; pas voor productie de linkerkant van `ports:` aan | `8001` |
| `LINE_FILTER` | Alleen deze lijnen tonen, comma-separated (bv. `385`) | *(leeg = alles)* |
| `LIMIT` | Maximum aantal vertrekken (bv. `4`) | `0` *(onbeperkt)* |
| `TZ` | Tijdzone van de container (parsing is sowieso Europe/Amsterdam) | `Europe/Amsterdam` |
| `OVAPI_BASE_URL` | Basis-URL van OVapi (zie noot hieronder) | `http://v0.ovapi.nl` |

### MQTT (optioneel)

MQTT staat uit zolang `MQTT_HOST` leeg is; de HTTP-API werkt altijd.

| Variabele | Omschrijving | Standaard |
|------------|--------------|-----------|
| `MQTT_HOST` | Hostname/IP van de MQTT-broker; zet dit om MQTT-push aan te zetten | *(leeg = uit)* |
| `MQTT_PORT` | Poort van de broker | `1883` |
| `MQTT_USER` / `MQTT_PASSWORD` | Inloggegevens van de broker | *(leeg)* |
| `MQTT_TOPIC_BASE` | Basis-topic | `ovapi` |
| `MQTT_PUBLISH_INTERVAL_SECONDS` | Hoe vaak de status opnieuw gepubliceerd wordt (minimaal 15) | `60` |
| `HA_DISCOVERY` | Home Assistant MQTT Discovery-configs publiceren | `true` |
| `HA_DISCOVERY_PREFIX` | Discovery-prefix van Home Assistant | `homeassistant` |

Dit gaat **niet** extra naar OVapi: er wordt alleen vanuit de cache gepubliceerd (minutes_until loopt dus elke minuut mee).

> **Waarom HTTP en geen HTTPS?** `v0.ovapi.nl` serveert een TLS-certificaat dat alleen voor `de.ovapi.nl` is uitgegeven, waardoor HTTPS-certificaatvalidatie faalt (geverifieerd juli 2026). De data is openbare reisinformatie; vrijwel alle OVapi-integraties gebruiken daarom HTTP. Mocht OVapi dit ooit fixen, zet dan `OVAPI_BASE_URL=https://v0.ovapi.nl`.
>
> Compose forceert bewust geen externe DNS-server. Bij `Temporary failure in name resolution` zit het probleem in de DNS-configuratie van de Docker-host of Docker-daemon; herstel die configuratie en test daarna opnieuw.

---

## Endpoints

### `GET /departures`

Query-parameters (optioneel): `?line=385` (overschrijft `LINE_FILTER`), `?limit=4` (overschrijft `LIMIT`), `?walk=6` (overschrijft `WALK_MINUTES`) en `?stop=54460131` (alleen deze halte, als `OVAPI_TPC` er meerdere bevat; een onbekende halte geeft `404`).

Het antwoord is bewust een **object** met top-level keys (geen kale array), zodat Home Assistant er met `json_attributes` attributen uit kan lezen:

```json
{
  "stop_name": "Katwijk, Gemeentehuis",
  "updated": "2026-07-12T16:50:12+02:00",
  "age_seconds": 42,
  "stale": false,
  "departures": [
    {
      "line": "385",
      "destination": "Den Haag CS",
      "transport_type": "BUS",
      "planned": "2026-07-12T16:58:00+02:00",
      "expected": "2026-07-12T16:59:30+02:00",
      "delay_minutes": 2,
      "minutes_until": 9,
      "stop": "54460130",
      "stop_name": "Katwijk, Gemeentehuis"
    }
  ],
  "cancelled": [
    {
      "line": "385",
      "destination": "Den Haag CS",
      "planned": "2026-07-12T17:28:00+02:00",
      "stop": "54460130"
    }
  ],
  "empty_reason": null
}
```

Met `WALK_MINUTES` (of `?walk=`) krijgt elk vertrek ook `leave_in_minutes` (over hoeveel minuten je de deur uit moet; negatief = te laat) en `reachable` (`true` als je hem lopend nog haalt), en staat `walk_minutes` in het antwoord.

`cancelled` bevat komende ritten die OVapi als uitgevallen meldt. Die staan bewust **niet** in `departures`, zodat `departures[0]` altijd de eerstvolgende bus is die echt rijdt.

Een lege `departures`-lijst (bv. 's nachts) is een geldige respons, geen fout. `empty_reason` zegt dan waarom: `no_data` (nog geen enkele OVapi-respons), `stale` (OVapi faalt nu, data kan verouderd zijn) of `no_upcoming_departures` (OVapi meldt niets). Let op: OVapi kijkt maar ongeveer 1–1,5 uur vooruit, dus `no_upcoming_departures` betekent niet betrouwbaar dat er vandaag niets meer rijdt. `stale: true` betekent: de laatste OVapi-poll mislukte, dit is de laatst bekende goede data. Met `age_seconds` (leeftijd van de cache) zie je het verschil tussen één mislukte poll en data die al uren oud is.

### `GET /stops`

De geconfigureerde haltes met hun naam (zodra OVapi die heeft gemeld):

```json
{"stops": [{"tpc": "54460130", "stop_name": "Katwijk, Gemeentehuis"}]}
```

### `GET /health`

Geeft altijd `200` zolang de webserver draait, met `status: "ok"` of `"degraded"`, plus `age_seconds`, `consecutive_failures` en `last_error` in de body. Dit is de liveness- en diagnose-endpoint; een storing bij OVapi veroorzaakt geen container-restartloop.

### `GET /ready`

Geeft `503` totdat minimaal één OVapi-respons succesvol is opgehaald en gecachet. Daarna geeft deze endpoint `200`, ook als een latere poll mislukt en de laatste goede data met `stale: true` wordt geserveerd. De Docker `HEALTHCHECK` gebruikt deze endpoint, zodat `healthy` werkelijk betekent dat de proxy bruikbare data heeft ontvangen.

---

## Home Assistant

Home Assistant bereikt de container via het IP of de hostnaam van je Docker-host: `http://<docker-host>:8001`. Draait HA op een andere machine, VM of container? Zorg dan dat de poort openstaat in de firewall van de Docker-host en dat het netwerkverkeer tussen beide is toegestaan. Test liveness met `curl http://<docker-host>:8001/health` en echte datagereedheid met `curl http://<docker-host>:8001/ready`.

### REST-sensor (`configuration.yaml`)

State = minuten tot het eerstvolgende vertrek; een lege lijst geeft `unknown`. `scan_interval` mag kort: HA leest alleen de cache van de container, niet OVapi.

```yaml
sensor:
  - platform: rest
    name: "Bus 385 naar Den Haag CS"
    resource: http://<docker-host>:8001/departures
    scan_interval: 60
    unit_of_measurement: "min"
    value_template: >-
      {% if value_json.departures %}
        {{ value_json.departures[0].minutes_until }}
      {% else %}
        {{ none }}
      {% endif %}
    json_attributes:
      - departures
      - stop_name
      - stale
      - updated
```

### MQTT Discovery (alternatief voor de REST-sensor)

Met `MQTT_HOST` ingesteld en de MQTT-integratie actief in Home Assistant verschijnt per halte automatisch een apparaat **OV <haltenaam>** met de sensoren *Volgende vertrek* (tijdstempel), *Minuten tot vertrek*, *Volgende lijn* en *Vertraging*. De volledige status (alle vertrekken, `cancelled`, `empty_reason`) staat retained op `ovapi/<tpc>/state` en als attributen op de sensoren. `ovapi/status` is `online`/`offline` (met Last Will), zodat de sensoren `unavailable` worden als de proxy wegvalt.

### Lovelace-kaart (markdown, geen custom card nodig)

```yaml
type: markdown
title: 🚌 385 → Den Haag CS
content: >-
  {% set d = state_attr('sensor.bus_385_naar_den_haag_cs', 'departures') %}
  {% if d %}
  {% for dep in d %}
  **{{ dep.line }}** naar {{ dep.destination }} — over **{{ dep.minutes_until }} min**
  ({{ as_timestamp(dep.expected) | timestamp_custom('%H:%M') }}{% if dep.delay_minutes > 0 %}, +{{ dep.delay_minutes }} min vertraging{% endif %})

  {% endfor %}
  {% else %}
  _Geen vertrekken bekend (nachtpauze of geen data)._
  {% endif %}
  {% if state_attr('sensor.bus_385_naar_den_haag_cs', 'stale') %}

  ⚠️ _Data is mogelijk verouderd (OVapi tijdelijk niet bereikbaar)._
  {% endif %}
```

### Losse Home Assistant-sensoren voor dashboardvelden

Wil je de busdata tonen zoals losse dashboardvelden (bijvoorbeeld net als
CPU/RAM-kolommen), maak dan aparte template-sensoren op basis van het
`departures`-attribuut van de REST-sensor. Onderstaand voorbeeld maakt velden
voor de eerstvolgende bus en de bus daarna:

```yaml
template:
  - sensor:
      - name: "Bus 385 eerstvolgende minuten"
        unique_id: bus_385_eerstvolgende_minuten
        icon: mdi:bus-clock
        unit_of_measurement: "min"
        availability: >-
          {% set d = state_attr('sensor.bus_385_naar_den_haag_cs', 'departures') %}
          {{ d is sequence and d | count > 0 }}
        state: >-
          {{ state_attr('sensor.bus_385_naar_den_haag_cs', 'departures')[0].minutes_until }}

      - name: "Bus 385 eerstvolgende tijd"
        unique_id: bus_385_eerstvolgende_tijd
        icon: mdi:clock-outline
        availability: >-
          {% set d = state_attr('sensor.bus_385_naar_den_haag_cs', 'departures') %}
          {{ d is sequence and d | count > 0 }}
        state: >-
          {{ as_timestamp(state_attr('sensor.bus_385_naar_den_haag_cs', 'departures')[0].expected) | timestamp_custom('%H:%M') }}

      - name: "Bus 385 eerstvolgende vertraging"
        unique_id: bus_385_eerstvolgende_vertraging
        icon: mdi:timer-alert-outline
        unit_of_measurement: "min"
        availability: >-
          {% set d = state_attr('sensor.bus_385_naar_den_haag_cs', 'departures') %}
          {{ d is sequence and d | count > 0 }}
        state: >-
          {{ state_attr('sensor.bus_385_naar_den_haag_cs', 'departures')[0].delay_minutes }}

      - name: "Bus 385 tweede minuten"
        unique_id: bus_385_tweede_minuten
        icon: mdi:bus-clock
        unit_of_measurement: "min"
        availability: >-
          {% set d = state_attr('sensor.bus_385_naar_den_haag_cs', 'departures') %}
          {{ d is sequence and d | count > 1 }}
        state: >-
          {{ state_attr('sensor.bus_385_naar_den_haag_cs', 'departures')[1].minutes_until }}

      - name: "Bus 385 tweede tijd"
        unique_id: bus_385_tweede_tijd
        icon: mdi:clock-outline
        availability: >-
          {% set d = state_attr('sensor.bus_385_naar_den_haag_cs', 'departures') %}
          {{ d is sequence and d | count > 1 }}
        state: >-
          {{ as_timestamp(state_attr('sensor.bus_385_naar_den_haag_cs', 'departures')[1].expected) | timestamp_custom('%H:%M') }}

      - name: "Bus 385 tweede vertraging"
        unique_id: bus_385_tweede_vertraging
        icon: mdi:timer-alert-outline
        unit_of_measurement: "min"
        availability: >-
          {% set d = state_attr('sensor.bus_385_naar_den_haag_cs', 'departures') %}
          {{ d is sequence and d | count > 1 }}
        state: >-
          {{ state_attr('sensor.bus_385_naar_den_haag_cs', 'departures')[1].delay_minutes }}
```

Daarna kun je in Lovelace elk veld apart gebruiken, bijvoorbeeld
`sensor.bus_385_eerstvolgende_minuten`, `sensor.bus_385_eerstvolgende_tijd`,
`sensor.bus_385_eerstvolgende_vertraging`, en dezelfde drie voor
`sensor.bus_385_tweede_*`. Als er geen tweede bus bekend is, blijven de tweede
sensoren `unavailable` in plaats van een tekstwaarde zoals "Geen tweede bus".

Alternatief: met [flex-table-card](https://github.com/custom-cards/flex-table-card) (via HACS) kun je de `departures`-attribuutlijst als nette tabel tonen.

---

## Ontwikkelen & testen

```bash
pip install -r requirements-dev.txt
pytest
```

De tests draaien volledig zonder netwerk, tegen `tests/fixtures/tpc_sample.json` (zelfde formaat als een echte `/tpc/<TPC>`-respons). Getest worden o.a. parsing, sortering, filtering op lijn, vertragingsberekening, readiness, de lege-lijst-case en UTC↔NL-tijdzonegedrag inclusief de herhaalde wintertijd-uur. Een met `scripts/find_tpc.py --save-fixture` opgenomen live-capture (`tests/fixtures/tpc_live.json`, buiten git) wordt automatisch extra gevalideerd.

---

## Licentie

[MIT](LICENSE). Onofficieel project; niet gelieerd aan OVapi of vervoerders.
