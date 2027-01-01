# HA Smart Charging

PV-Überschussladen und Ladepläne für eine Wallbox in Home Assistant, ausgelegt auf den Shelly TopAC Portable EV Charger 11 kW.

> Die Software ist an virtuellen Geräten getestet, **nicht an einer echten Wallbox**. Sie sendet erst Befehle, wenn du die Regelung aktivierst.

![Hauptkarte](docs/card.png)

## Installation

Ausführliche Anleitung für ein laufendes System: [docs/INSTALLATION.md](docs/INSTALLATION.md)

1. Den Ordner `custom_components/ha_smart_charging` nach `/config/custom_components/` kopieren oder das Repository im Marketplace (früher HACS) als benutzerdefiniertes Repository (Integration) hinzufügen.
2. Home Assistant neu starten.
3. **Einstellungen → Geräte & Dienste → Integration hinzufügen → HA Smart Charging**.
4. Karte ins Dashboard legen: `type: custom:ha-smart-charging-card`. Die JavaScript-Ressource lädt die Integration selbst.

## Entitäten zuordnen

Mit dem Adapter **Shelly TopAC** genügt die Auswahl des Shelly-Geräts. Die Entitäten werden über ihre Rolle erkannt, nicht über ihren Namen. **Allgemeine Entitäten** funktioniert mit jeder Wallbox, die sich über Schalter und Zahl steuern lässt.

| Feld | Bedeutung |
|---|---|
| Netzleistung | Pflicht. Bezug positiv, Einspeisung negativ. Alternativ Bezug und Einspeisung getrennt |
| Ladefreigabe, Sollstrom, Ladezustand, Ladeleistung | Pflicht. Sie dienen auch als Rückmeldung |
| Session-Energie | Empfohlen. Ohne sie wird die Energie aus der Leistung geschätzt |
| Fahrzeug verbunden | Optional. Ohne Angabe gilt der Zustand der Wallbox |
| PV-Leistung | Optional. Jede Quelle nur einmal, auch das Balkonkraftwerk |
| PV-Prognose | Forecast.Solar oder ein Sensor mit Zeitreihe in den Attributen |
| Verbrauchsprognose | Zum Beispiel HA Power Predictor. Sie darf das Autoladen nicht enthalten |

Entitäten dieser Integration stehen nicht zur Auswahl, weil sie nur ihr eigenes Ergebnis wiederholen würden.

Der Netzsensor muss mindestens alle 90 s einen Wert melden (einstellbar), sonst pausiert das PV-Laden.

## Inbetriebnahme

1. Prüfen, ob Messwerte und berechnete Befehle plausibel sind (Karte → **Warum?** → **Befehle ansehen**). Gesendet wird noch nichts.
2. Stromgrenzen, Ladestopp und Rückmeldungen an der Wallbox prüfen, am einfachsten mit dem Handbetrieb.
3. Auf der Karte **Regelung aktivieren** drücken und die drei Prüfungen bestätigen. Ab dann wird die Wallbox geregelt.

Unter **Einstellungen → Inbetriebnahme** schaltet derselbe Knopf die Regelung wieder aus.

Ändern sich Firmware, Adapter oder Zuordnung, schaltet sich die Regelung ab, bis du sie erneut aktivierst.

### Handbetrieb

Unter **Einstellungen → Inbetriebnahme → Handbetrieb** lassen sich Laden, Sollstrom und Phasen einzeln testen, auch bevor die Regelung aktiviert ist. Die Tabelle zeigt Soll, Ist und Bestätigung, darunter stehen Leistung, Spannung und Strom je Phase.

- Der Handbetrieb sendet **echte Befehle**. Andere Steuerungen wie evcc vorher abschalten. Nur Administratoren können ihn starten.
- Der Sollstrom lässt sich ohne Laden testen. Laden braucht ein verbundenes Auto. Das Ladelimit der Karte gilt hier nicht.
- Stromgrenzen, Netzgrenze und Sicherheitssperre gelten weiter. Phasen schaltet er mit demselben sicheren Ablauf wie die Regelung und mindestens 1 Minute Abstand. Voraussetzung ist ein zugeordnetes Schütz mit Rückmeldung.
- Er endet mit **Handbetrieb beenden**, bei Wahl von Aus, Smart oder Schnell, bei einem Fahrzeugwechsel, nach einem Neustart oder nach 15 Minuten ohne Eingabe. Dabei wird das Laden gestoppt. Das Schütz bleibt in seiner Stellung, bis die Regelung es wieder steuert.

### Wartezeiten und Ladelimit

- **Als Nächstes** zählt jede laufende Wartezeit herunter, das nächste Ereignis zuerst: Start und Pause beim PV-Laden, Phasenwechsel, Mindestabstände, Bestätigungen der Wallbox. „Spätestens“ heißt, dass es auch früher weitergehen kann.
- **Nach einem Wechsel** von Betriebsart, Dauerhaft laden oder Phasenwahl darf die Phasenzahl einmal ohne die langen Wartezeiten wechseln. Es bleiben die kurze Pause von 1 Minute zwischen zwei Schaltungen, die Prüfung, ob sich der Wechsel lohnt, und die ganze Schrittkette mit Ladestopp und Rückmeldung.
- **Bis zum Ladelimit** zeigt die voraussichtliche Uhrzeit, wenn alles so bleibt. Die Rechnung nutzt Betriebsart, Dauerhaft laden, Ladeplan, PV-Prognose und die gemessene Ladeleistung. Tage nach dem Ende der Prognose werden wie der Vortag angenommen. Für Gäste und ohne Ladestand gibt es keine Angabe.

### Phasenumschaltung

L2/L3 schaltet ein externes Schütz über einen eigenen Shelly. Die Verdrahtung gehört in die Hand einer Elektrofachkraft. Voraussetzung ist eine Rückmeldung der Schützstellung. Sie kommt von einem Hilfskontakt oder, wenn keiner zugeordnet ist, aus den Spannungen L2 und L3 der Wallbox: ab 180 V auf beiden gilt 3-phasig, bis 50 V auf beiden 1-phasig, alles andere sperrt. Die Spannungen dürfen nicht älter als das maximale Messwertalter sein und müssen nach dem Schalten neu gemessen sein. Ein Hilfskontakt ist die bessere Wahl, weil sich beide Signale dann gegenseitig prüfen. Eine unabhängige elektrische Verriegelung ist optional und empfohlen: Ist sie zugeordnet, muss sie jeden Wechsel freigeben. Ohne sie schützt nur die Software vor dem Schalten unter Last, indem sie vorher den Ladestopp prüft. **Sie ersetzt keine Schutzeinrichtung.** Shelly hat das externe Schalten von L2/L3 nicht bestätigt, die Nutzung liegt in eigener Verantwortung. Ohne Phasenumschaltung bleibt die Stromregelung mit fester Phasenzahl nutzbar.

So aktivierst du sie unter **Einstellungen → Inbetriebnahme**:

1. **Handbetrieb starten** und einmal auf 3-phasig und einmal auf 1-phasig schalten. Jede Stellung, die richtig zurückgemeldet wurde, bekommt einen Haken.
2. **Phasenumschaltung aktivieren** drücken. Erst danach schaltet die Regelung selbst um.

Ändert sich die Zuordnung des Schützes, sind Test und Aktivierung erneut nötig. Eine Abnahme aus Version 2.6 oder älter gilt weiter.

Bei Unstimmigkeiten sperrt die Integration das Laden dauerhaft, auch über Neustarts hinweg, bis die Sperre nach Prüfung quittiert wird.

## Betriebsarten

- **Aus**: keine Ladefreigabe.
- **Smart**: PV-Überschuss, und Netzstrom nur, wenn ein Ladeplan ihn braucht, dann so spät wie möglich.
- **Schnell**: maximal zulässiger Strom.
- **Dauerhaft laden** (Pfeil am Smart-Knopf): Smart ohne Unterbrechung, mindestens mit Minimalstrom, auch aus dem Netz. „Nur 1×“ gilt bis zum Abstecken, „Immer“ wird für das Fahrzeug gespeichert.

**Ladelimit:** Den Griff auf dem Ladebalken ziehen. Mit Sonne lädt das Auto bis zum Limit. Ein Ladeplan mit höherem Ziel lädt darüber hinaus.

**Energiefluss:** Der Balken oben zeigt, woher der Strom gerade kommt und wohin er fließt. Der Hausverbrauch wird aus Netz, PV und Wallbox berechnet und enthält alle übrigen Verbraucher.

**Phasen (Automatisch):** Lädt nichts mehr, geht das Schütz nach 2 Minuten auf eine Phase zurück. Vor jedem Start wird zuerst die passende Phasenzahl gewählt, dann erst geladen. Ohne laufende Ladung liegt zwischen zwei Wechseln mindestens 1 Minute, während einer Ladung sind es 15 Minuten. Alle Zeiten sind einstellbar. Eine fest gewählte Phasenzahl bleibt unverändert.

**Geladene Energie:** Die Karte zeigt unter „Geladene Energie“, wie viele kWh aus PV und aus dem Netz ins Auto gingen: für diese Ladung, heute, diesen Monat und insgesamt. Die Sensoren „Geladen aus PV“ und „Geladen aus dem Netz“ zählen fortlaufend, auch ohne aktivierte Regelung und für alle Fahrzeuge zusammen. Als Netzstrom gilt der Bezug am Netzanschluss während des Ladens, das Haus wird also zuerst mit Sonne versorgt. Ist ein PV-Sensor zugeordnet, zählt höchstens seine Leistung als Sonne. Er sollte deshalb alle PV-Anlagen erfassen, auch ein Balkonkraftwerk. Energie unbekannter Herkunft, etwa nach einem Ausfall, zählt als Netz.

**Mindest-PV-Anteil:** Bei 100 % lädt das Auto nur mit Überschuss. Darunter darf Netzstrom bis zum nächsten Ladeschritt ergänzen. Bei 0 % genügt jeder Überschuss über 0. Als Überschuss zählt, was nach Hausverbrauch und Netzreserve (Standard 200 W) übrig bleibt.

**PV-Anteil automatisch:** Senkt den Anteil alle 5 Minuten so weit, bis der nächste Ladeplan laut Prognose ohne Netzladefenster auskommt. Reicht der Überschuss allein, bleibt es bei 100 %. Reicht auch 0 % nicht, gilt 0 %, und jede Sonne wird genutzt. Ohne aktiven Ladeplan, oder wenn dessen Ziel erreicht ist, gilt der von Hand eingestellte Mindest-PV-Anteil. Der Schalter steht in den Einstellungen und in der Planvorschau, die Begründung unter „Warum?“. Ohne brauchbare Prognose gilt der Regler.

**Mindestladung:** Je Fahrzeug einstellbar (Einstellungen → Fahrzeuge). Liegt der Ladestand darunter, lädt Smart sofort mit voller Leistung, auch aus dem Netz. Danach geht es normal weiter. „Aus“ bleibt aus, und das Ladelimit gilt weiter. 0 schaltet die Mindestladung ab. Ladepläne rechnen das sofortige Laden mit ein, das Diagramm zeigt es orange.

**Prognose:** Das Laden startet erst, wenn der Überschuss stabil ist und laut Prognose mindestens 30 Minuten anhält. Auch ein Phasenwechsel passiert nur, wenn Messwert und Prognose zusammen einen Vorteil für die nächste Stunde ergeben. Der Vergleich steht unter **Warum?**.

**Ladepläne:** Oben steht immer ein einmaliger Plan, darunter beliebig viele wiederholende. Tag, Zeit, Ladeziel und Schalter liegen in einer Zeile, jede Änderung wird sofort gespeichert. Die Vorschau zeigt den gewählten Plan (Klick auf `#1`, `#2` …), auch wenn er noch ausgeschaltet ist. Im Diagramm sind „Jetzt“ und die Abfahrt eingezeichnet.

Alle Aktionen gibt es auch als Home-Assistant-Dienste, etwa `ha_smart_charging.set_mode`, `save_plan` oder `start_guest`.

![Ladeplan](docs/plan.png)

Prognose und Begründung stehen unter **Warum?**:

![Warum lädt mein Auto so?](docs/why.png)

## Neuladen und Neustart während einer Ladung

- **Neuladen** (auch nach geänderter Zuordnung): Das Auto lädt ohne Pause weiter. Läuft gerade eine Phasenumschaltung, wird sie zuerst sicher beendet. Das Neuladen dauert dann bis zu zwei Minuten. Wurde das Schütz noch nicht geschaltet, wird sie abgebrochen und später neu gestartet.
- **Neustart von Home Assistant:** Die Wallbox lädt mit dem letzten Strom weiter, danach übernimmt die Regelung wieder. Das gilt auch, wenn die Wallbox erst später verbunden ist oder kurz ausfällt.
- **Neustart, während das Schütz schaltet:** Das Laden bleibt gesperrt, bis du die Stellung geprüft und die Sperre quittiert hast.
- **Integration deaktivieren oder löschen:** Hat sie die Wallbox geregelt, wird das Laden gestoppt.
- **Handbetrieb:** endet bei jedem Neuladen oder Neustart mit einem Ladestopp.

Solange Home Assistant aus ist, regelt niemand. Die Wallbox lädt dann mit dem letzten Strom weiter, bis das Auto voll ist oder du sie stoppst.

## Testinstanz in Docker

```powershell
docker compose up -d
```

```powershell
node docker/setup.mjs
```

Danach läuft Home Assistant 2026.12.3 auf <http://localhost:8123>, nur von diesem Rechner erreichbar. Benutzer und ein zufälliges Passwort legt das Skript in `docker/test-user.json` an. Nur für diese Testinstanz verwenden. Wallbox, PV, Haus und Auto sind virtuelle Helfer. Nach Änderungen an Python-Dateien `docker compose restart` ausführen.

## Upgrade von v1.x

Gespeicherte Daten werden beim ersten Start umgewandelt, die Originaldaten bleiben zusätzlich erhalten. Die Betriebsart steht danach auf Aus. Ein echtes v1.x-Datenformat lag bei der Entwicklung nicht vor, deshalb nach dem Upgrade Fahrzeuge und Pläne prüfen.

## Bekannte Grenzen

- Kein Test an echter Hardware, siehe [DEVELOPMENT.md](DEVELOPMENT.md).
- Ein Ladepunkt je Eintrag, das Fahrzeug wird von Hand gewählt.
- Während einer Ladung liegen zwischen zwei Phasenwechseln mindestens 15 Minuten (einstellbar ab 5). Das gilt auch bei fest gewählter Phasenzahl, nicht aber im Handbetrieb (1 Minute).
- Prognosen und Fertigstellungszeiten sind Schätzungen, keine Zusagen.
