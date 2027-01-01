# Entwicklungsstand

Stand 01.01.2027, Version 2.7.1. „In HA“ heißt: Home Assistant 2026.12.3 in Docker mit virtuellen Geräten.

| Bereich | Implementiert | Unit-getestet | In HA getestet | An Hardware geprüft |
|---|---|---|---|---|
| PV-Regelung, Stromraster, PV-Anteil | ja | ja | ja | nein |
| Start und Phasenwahl mit Messwert und Prognose | ja | ja | Start ja, Umschaltentscheidung nur im Unit-Test | nein |
| Zurück auf 1P nach Ladeende, Phasenwahl vor dem Start | ja | ja | ja, virtuelles Schütz | nein |
| Dauerhaft laden (1× / immer), Ladelimit | ja | ja | ja | nein |
| Energiefluss | ja | ja | ja | nein |
| Ladeplan-Dialog mit Zeilen, Vorschau, Markierung für jetzt und Abfahrt | ja | ja | ja, Desktop und Handy | entfällt |
| Mindestladung pro Fahrzeug, auch im Ladeplan | ja | ja | ja, virtuelle Wallbox | nein |
| Geladene Energie nach PV und Netz (Tag, Monat, gesamt) | ja | ja | ja | nein |
| Automatischer PV-Anteil (höchster Anteil ohne Netzladefenster) | ja | ja | Anzeige und Berechnung, nicht über einen ganzen Tag | nein |
| Countdown der laufenden Wartezeiten, Uhrzeit für das Ladelimit | ja | ja | ja | nein |
| Ladepläne, Sommerzeit, Netzstart | ja | ja | Berechnung ja, Netzladen bis zum Ziel nur im Unit-Test | nein |
| Endzeitregler 15/16 A | ja | ja | nur im Unit-Test | nein |
| Eigene Entitäten als Eingang ausgeschlossen | ja | – | ja, Integrationstest | entfällt |
| Fahrzeuge und Gäste | ja | ja | ja | nein |
| Forecast.Solar | ja | ja | mit nachgebildetem Dienst | nein, kein echter Abruf |
| Verbrauchsprognose aus Sensor | ja | ja | ja, virtueller Sensor | HA Power Predictor nicht geprüft |
| Befehle, Bestätigung, Wiederholung | ja | ja | ja | nein |
| Shelly-TopAC-Adapter | ja | – | Erkennung mit nachgebildeten Entitäten | **nein** |
| Phasenumschaltung | ja | ja | ja, virtuelles Schütz | einmal beobachtet (24.12.2026, Version 2.6.1: 1P → 3P → 1P) |
| Phasenumschaltung im Handbetrieb testen, dann aktivieren | ja | ja | ja, virtuelles Schütz | nein |
| Einstellungen sofort speichern | ja | – | ja | entfällt |
| Neuladen während Ladung und Phasenwechsel, Stopp beim Deaktivieren und Löschen | ja | ja | ja, Integrationstest | nein |
| Sicherheitssperre über Neustart | ja | ja | einmal beobachtet (Neustart im Phasenwechsel) | nein |
| Schützstellung aus den Spannungen L2/L3 der Wallbox | ja | ja | ja, virtuelles Schütz | einmal beobachtet (24.12.2026) |
| Regelung mit einem Knopf aktivieren und ausschalten | ja | – | ja | nein |
| Handbetrieb (Laden, Sollstrom, Phasen) | ja | ja | ja, virtuelle Wallbox und virtuelles Schütz | **nein** |
| Migration v1.x | ja | ja | nein | v1.x-Format nicht bekannt |
| Karte, Dialoge | ja | – | ja, Chrome, 320 bis 1400 px, hell/dunkel | – |

## Woher das Wissen über den TopAC stammt

Die öffentliche Shelly-Dokumentation nennt das Gerät nicht. Grundlage ist der Quellcode der Shelly-Integration in Home Assistant 2026.12.3 mit den Rollen `start_charging` (Schalter), `current_limit` (Zahl, Grenzen vom Gerät), `work_state` (Status), `energy_charge`, `time_charge` und `phase_info`.

## Offene Hardwarefragen

- Übernimmt die Wallbox Stromänderungen während des Ladens, und wie schnell?
- Setzt sie `start_charging` beim Ende oder Abstecken selbst zurück? Der Konfliktschutz geht davon aus.
- Wird ein neuer Strom auch bei gestopptem Laden zurückgemeldet?
- Setzt `energy_charge` je Ladevorgang auf null zurück?
- Wie oft meldet sie Leistung bei konstantem Wert? Ab 90 s gilt der Wert als veraltet. Meldet sie 0 W nach Ladeende nicht regelmäßig, bleibt das Zurückschalten auf eine Phase aus.
- Verträgt sie das externe Schalten von L2/L3? Von Shelly nicht bestätigt, die Software verlangt dafür keinen Nachweis.
- Wie oft meldet sie die Spannungen L2/L3, und wie schnell nach dem Schalten? Ohne Hilfskontakt hängt die Phasenumschaltung davon ab.
- Schütztyp, Hilfskontakt (optional) und elektrische Verriegelung (optional).

## Architektur

- `core/` enthält die gesamte Regelung ohne Home-Assistant-Importe. `run_cycle` ist der einzige Weg von Messwerten zu Befehlen.
- `adapters/entity_adapter.py` liest nur, `adapters/command_sink.py` ist die einzige Stelle, die schreibt, und prüft die Freigabe ein zweites Mal.
- `core/settings.py` beschreibt jede Einstellung einmal. Backend und Karte lesen dieselbe Liste.

## Tests

```sh
docker build -t hasc-test -f docker/Dockerfile.test docker
tests/fast.sh
cd tests/ui && npm ci         # einmalig, nutzt das installierte Chrome
tests/ui/run.sh ui.mjs        # Layout und Bedienung gegen die Docker-Instanz
tests/ui/run.sh e2e.mjs       # Regelkette mit virtueller Wallbox, startet HA neu
```

`run.sh` sichert Pläne, Einstellungen und Eingaben der Testinstanz und stellt sie danach wieder her.

`tests/integration` startet das echte Home Assistant, weil `pytest-homeassistant-custom-component` noch nicht zu 2026.12 passt.

Letzter Lauf am 01.01.2027: 168 Unit-Tests, 26 HA-Integrationstests, Ruff, Mypy, Hassfest, `ui.mjs` und `e2e.mjs` ohne Fehler.

Die Inbetriebnahme in der Testinstanz ist mit Platzhaltern für die virtuelle Wallbox ausgefüllt und belegt nichts über echte Hardware.

## Offen

- Lizenz bestätigen (derzeit MIT).
- HACS-Prüfung: Es fehlen nur die Themen (Topics) im GitHub-Repository.
