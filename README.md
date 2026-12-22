# HA Smart Charging

PV-Überschussladen und Ladepläne für eine Wallbox in Home Assistant, ausgelegt auf den Shelly TopAC Portable EV Charger 11 kW. Dazu gehört ein getrenntes **Test Lab**, das dieselbe Regelung ohne jede Hardware simuliert.

> Die Software ist an virtuellen Geräten getestet, **nicht an einer echten Wallbox**. Sie startet deshalb im Beobachtungsmodus und sendet erst nach dokumentierter Inbetriebnahme Befehle.

![Hauptkarte](docs/card.png)

## Installation

1. Den Ordner `custom_components/ha_smart_charging` nach `/config/custom_components/` kopieren oder das Repository in HACS als benutzerdefiniertes Repository (Integration) hinzufügen.
2. Home Assistant neu starten.
3. **Einstellungen → Geräte & Dienste → Integration hinzufügen → HA Smart Charging**.
4. Karte ins Dashboard legen: `type: custom:ha-smart-charging-card`. Die JavaScript-Ressource lädt die Integration selbst.

HACS installiert pro Repository nur eine Integration. Das Test Lab deshalb bei Bedarf von Hand kopieren (`custom_components/ha_smart_charging_test_lab`). Es braucht die Produktivintegration im selben Ordner, weil es deren Regelung verwendet.

## Entitäten zuordnen

Mit dem Adapter **Shelly TopAC** genügt die Auswahl des Shelly-Geräts. Die Entitäten werden über ihre Rolle erkannt, nicht über ihren Namen. **Allgemeine Entitäten** funktioniert mit jeder Wallbox, die sich über Schalter und Zahl steuern lässt.

| Feld | Bedeutung |
|---|---|
| Netzleistung | Pflicht. Bezug positiv, Einspeisung negativ. Alternativ Bezug und Einspeisung getrennt |
| Ladefreigabe, Sollstrom, Ladezustand, Ladeleistung | Pflicht. Sie dienen auch als Rückmeldung |
| Session-Energie | Empfohlen. Ohne sie wird die Energie aus der Leistung geschätzt |
| PV-Leistung | Optional. Jede Quelle nur einmal, auch das Balkonkraftwerk |
| PV-Prognose | Forecast.Solar oder ein Sensor mit Zeitreihe in den Attributen |
| Verbrauchsprognose | Zum Beispiel HA Power Predictor. Sie darf das Autoladen nicht enthalten |

Der Netzsensor muss mindestens alle 90 s einen Wert melden (einstellbar), sonst pausiert das PV-Laden.

## Inbetriebnahme

1. Im Beobachtungsmodus prüfen, ob Messwerte und berechnete Befehle plausibel sind (Karte → **Befehle**).
2. Stromgrenzen, Ladestopp und Rückmeldungen an der Wallbox prüfen.
3. Karte → **Einstellungen → Ladepunkt → Inbetriebnahme dokumentieren**, dann **Wallbox steuern** einschalten.

Ändern sich Firmware, Adapter oder Zuordnung, erlischt die Freigabe automatisch.

### Phasenumschaltung

L2/L3 schaltet ein externes Schütz über einen eigenen Shelly. Voraussetzungen sind Herstellerfreigabe, Prüfung durch eine Elektrofachkraft, eine unabhängige elektrische Verriegelung und eine echte Schützrückmeldung. Die Software verlangt dafür drei verschiedene Entitäten und eine dokumentierte Abnahme. **Sie ersetzt keine Schutzeinrichtung.** Ohne Freigabe bleibt die Stromregelung mit fester Phasenzahl nutzbar.

Bei Unstimmigkeiten sperrt die Integration das Laden dauerhaft, auch über Neustarts hinweg, bis die Sperre nach Prüfung quittiert wird.

## Betriebsarten

- **Aus**: keine Ladefreigabe.
- **Smart**: PV-Überschuss, und Netzstrom nur, wenn ein Ladeplan ihn braucht, dann so spät wie möglich.
- **Schnell**: maximal zulässiger Strom.
- **Dauerhaft laden**: Übersteuerung bis zu einer Endzeit oder Energiemenge, danach wieder Smart.

**Mindest-PV-Anteil:** Bei 100 % lädt das Auto nur mit Überschuss. Darunter darf Netzstrom bis zum nächsten Ladeschritt ergänzen. Bei 0 % lädt es in Smart immer mindestens mit Minimalstrom.

Alle Aktionen gibt es auch als Home-Assistant-Dienste, etwa `ha_smart_charging.set_mode`, `save_plan` oder `start_guest`.

![Ladeplan](docs/plan.png)

Prognose und Begründung stehen unter **Warum?**:

![Warum lädt mein Auto so?](docs/why.png)

## Test Lab

![Test Lab](docs/testlab.png)

Integration **HA Smart Charging Test Lab** hinzufügen und die Karte `type: custom:ha-smart-charging-test-lab-card` anlegen, am besten in einer Panel-Ansicht. Dort lassen sich Uhrzeit, Messwerte, Prognosen, Wallbox, Fahrzeug, Schütz und Fehler einstellen, Szenarien abspielen und Protokolle exportieren. Befehle erscheinen als „würde gesendet“. Das Test Lab hat keinen Zugriff auf Entitäten oder Geräte.

## Testinstanz in Docker

```powershell
docker compose up -d
```

```powershell
node docker/setup.mjs
```

Danach läuft Home Assistant 2026.12.3 auf <http://localhost:8123>, nur von diesem Rechner erreichbar. Benutzer und Passwort stehen in `docker/test-user.json`. Nur für diese Testinstanz verwenden. Wallbox, PV, Haus und Auto sind virtuelle Helfer. Nach Änderungen an Python-Dateien `docker compose restart` ausführen.

## Upgrade von v1.x

Gespeicherte Daten werden beim ersten Start umgewandelt, die Originaldaten bleiben zusätzlich erhalten. Die Betriebsart steht danach auf Aus. Ein echtes v1.x-Datenformat lag bei der Entwicklung nicht vor, deshalb nach dem Upgrade Fahrzeuge und Pläne prüfen.

## Bekannte Grenzen

- Kein Test an echter Hardware, siehe [DEVELOPMENT.md](DEVELOPMENT.md).
- Ein Ladepunkt je Eintrag, das Fahrzeug wird von Hand gewählt.
- Zwischen zwei Phasenwechseln liegen mindestens 15 Minuten (einstellbar ab 5). Das gilt auch, wenn die Phasenzahl von Hand gewählt wird.
- Prognosen und Fertigstellungszeiten sind Schätzungen, keine Zusagen.
