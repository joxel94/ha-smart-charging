# Entwicklungsstand

Stand 22.12.2026, Version 2.1.0. „In HA“ heißt: Home Assistant 2026.12.3 in Docker mit virtuellen Geräten.

| Bereich | Implementiert | Unit-getestet | In HA getestet | An Hardware geprüft |
|---|---|---|---|---|
| PV-Regelung, Stromraster, PV-Anteil | ja | ja | ja | nein |
| Start und Phasenwahl mit Messwert und Prognose | ja | ja | Start ja, Umschaltentscheidung nur simuliert | nein |
| Zurück auf 1P nach Ladeende, Phasenwahl vor dem Start | ja | ja | ja, virtuelles Schütz | nein |
| Dauerhaft laden (1× / immer), Ladelimit | ja | ja | ja | nein |
| Energiefluss | ja | ja | ja | nein |
| Ladeplan-Dialog mit Zeilen, Vorschau, Markierung für jetzt und Abfahrt | ja | ja | ja, Desktop und Handy | entfällt |
| Mindestladung pro Fahrzeug, auch im Ladeplan | ja | ja | ja, virtuelle Wallbox | nein |
| Automatischer PV-Anteil (höchster Anteil ohne Netzladefenster) | ja | ja | Anzeige und Berechnung, nicht über einen ganzen Tag | nein |
| Ladepläne, Sommerzeit, Netzstart | ja | ja | Berechnung ja, Netzladen bis zum Ziel nur simuliert | nein |
| Endzeitregler 15/16 A | ja | ja | nur simuliert | nein |
| Fahrzeuge und Gäste | ja | ja | ja | nein |
| Forecast.Solar | ja | ja | mit nachgebildetem Dienst | nein, kein echter Abruf |
| Verbrauchsprognose aus Sensor | ja | ja | ja, virtueller Sensor | HA Power Predictor nicht geprüft |
| Befehle, Bestätigung, Wiederholung | ja | ja | ja | nein |
| Shelly-TopAC-Adapter | ja | – | Erkennung mit nachgebildeten Entitäten | **nein** |
| Phasenumschaltung | ja | ja | ja, virtuelles Schütz | **nein** |
| Sicherheitssperre über Neustart | ja | ja | im Test Lab | nein |
| Migration v1.x | ja | ja | nein | v1.x-Format nicht bekannt |
| Karte, Dialoge | ja | – | ja, Chrome, 320 bis 1400 px, hell/dunkel | – |
| Test Lab | ja | ja | ja | entfällt |

## Woher das Wissen über den TopAC stammt

Die öffentliche Shelly-Dokumentation nennt das Gerät nicht. Grundlage ist der Quellcode der Shelly-Integration in Home Assistant 2026.12.3 mit den Rollen `start_charging` (Schalter), `current_limit` (Zahl, Grenzen vom Gerät), `work_state` (Status), `energy_charge`, `time_charge` und `phase_info`.

## Offene Hardwarefragen

- Übernimmt die Wallbox Stromänderungen während des Ladens, und wie schnell?
- Setzt sie `start_charging` beim Ende oder Abstecken selbst zurück? Der Konfliktschutz geht davon aus.
- Wird ein neuer Strom auch bei gestopptem Laden zurückgemeldet?
- Setzt `energy_charge` je Ladevorgang auf null zurück?
- Wie oft meldet sie Leistung bei konstantem Wert? Ab 90 s gilt der Wert als veraltet. Meldet sie 0 W nach Ladeende nicht regelmäßig, bleibt das Zurückschalten auf eine Phase aus.
- Verträgt sie das externe Schalten von L2/L3? Herstellerfreigabe fehlt.
- Schütztyp, Hilfskontakt, elektrische Verriegelung und Abnahme.

## Architektur

- `core/` enthält die gesamte Regelung ohne Home-Assistant-Importe. `run_cycle` ist der einzige Weg von Messwerten zu Befehlen.
- `adapters/entity_adapter.py` liest nur, `adapters/command_sink.py` ist die einzige Stelle, die schreibt, und prüft die Freigabe ein zweites Mal.
- Das Test Lab verwendet dieselbe `Engine` mit eigenem `DryRunCommandSink`. Ein Test prüft, dass es weder Adapter noch Dienstaufrufe enthält.
- `core/settings.py` beschreibt jede Einstellung einmal. Backend, Karte und Test Lab lesen dieselbe Liste.

## Tests

```sh
docker build -t hasc-test -f docker/Dockerfile.test docker
PARTS="tests/unit/test_parts.py tests/unit/test_engine.py tests/unit/test_lab.py tests/integration" tests/fast.sh
cd tests/ui && npm ci         # einmalig, nutzt das installierte Chrome
tests/ui/run.sh ui.mjs        # Layout und Bedienung gegen die Docker-Instanz
tests/ui/run.sh e2e.mjs       # Regelkette mit virtueller Wallbox, startet HA neu
tests/ui/run.sh e2e.mjs long  # zusätzlich Phasenwechsel während der Ladung (rund 10 min)
```

`run.sh` sichert Pläne, Einstellungen und Eingaben der Testinstanz und stellt sie danach wieder her.

`tests/integration` startet das echte Home Assistant, weil `pytest-homeassistant-custom-component` noch nicht zu 2026.12 passt.

Letzter Lauf am 22.12.2026: 250 Unit-Tests, 15 HA-Integrationstests, Ruff, Mypy, Hassfest (2 Integrationen, 0 ungültig), `ui.mjs` und `e2e.mjs` ohne Fehler. Die HACS-Prüfung lief noch nicht, sie braucht ein GitHub-Repository.

Die Inbetriebnahme in der Testinstanz ist mit Platzhaltern für die virtuelle Wallbox ausgefüllt und belegt nichts über echte Hardware.

## Vor einer Veröffentlichung

- `OWNER` in beiden `manifest.json` durch das echte GitHub-Konto ersetzen.
- Lizenz bestätigen (derzeit MIT).
- Die GitHub-Workflows sind geschrieben, aber noch nie gelaufen.
