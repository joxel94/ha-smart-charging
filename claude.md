# HA Smart Charging – Produktspezifikation v2.0

**Stand:** 22.12.2026  
**Status:** Verbindliches Entwicklungsziel für Coding-Agenten  
**Zielprodukt:** Vollständig nutzbare, schlanke Home-Assistant-Custom-Integration zur Wallboxsteuerung mit PV-Überschuss, intelligenten Ladeplänen und moderner evcc-inspirierter Bedienoberfläche.  
**Zusatzprodukt:** Separates **HA Smart Charging Test Lab** zur vollständigen Eingabesimulation und transparenten Ausgabe sämtlicher hypothetischer Wallboxbefehle.  
**Priorität:** Sichere Hardwaregrenzen > Zielerreichung > PV-Eigenverbrauch > Komfort.  
**WICHTIG:** Dies ist eine Produktspezifikation, **keine Simulatorspezifikation**. Das Test Lab ist ein separates Testwerkzeug und darf die produktive Kernarchitektur nicht dominieren.

## 1. Verbindliche Grundsätze für den Agenten

1. Bestehendes Repository und implementierte Module weiterentwickeln, nicht ohne Grund neu beginnen.
2. Diese Spezifikation ist maßgeblich; widersprechende ältere Versionen v1.x werden ersetzt.
3. Implementiere die **echte Home-Assistant-Komponente**, inklusive produktivem Wallboxadapter, Konfigurationsfluss, Entitäten, Planung, Prognosen und Lovelace-Karte. Hardwareabhängige Funktionen bis zur Verifikation sicher sperren.
4. Implementiere daneben eine **klar getrennte Test-Lab-Komponente**, die dieselbe Regelungsengine verwendet, aber niemals echte Hardwarebefehle ausführt.
5. Keine hartcodierten Entity-IDs, kein MQTT-Zwang, keine separate Datenbank, kein eigener Hintergrundserver, keine Hausbatterie- und Strompreisoptimierung.
6. Die Hardware-Sicherheitsfunktion kann nicht durch Home Assistant ersetzt werden. Vor realer externer Phasenumschaltung sind Herstellerfreigabe und elektrische Abnahme erforderlich.
7. Fortschritt in `DEVELOPMENT.md` mit den Stufen **implementiert / Unit-getestet / in HA getestet / an Hardware geprüft** dokumentieren. Nicht vorzeitig „fertig“ melden.
8. Alle neuen UI-Funktionen mit realen Backend-Entitäten/Aktionen verbinden, keine Attrappen oder rein kosmetischen Schalter.

## 2. Bekannte Hardware und Integrationen

- Wallbox: **Shelly TopAC Portable EV Charger 11 kW**. API/Entitäten und Firmware am tatsächlichen Gerät prüfen; dokumentierte Funktionen wie Ladestromlimit, Ladefreigabe, Status und Phasentelemetrie sind Kandidaten, keine ungeprüften Zusicherungen für die konkrete Firmware.
- Ladestrom **konfigurierbar**, Beispiel 6–16 A in 1-A-Schritten; Minimalstrom, Maximalstrom und Schrittweite frei innerhalb verifizierter Hardwaregrenzen.
- **L1 bleibt angeschlossen**, L2/L3 werden durch externes Schütz mit separatem Shelly geschaltet. Die Umschaltung ist keine eingebaute Wallbox-Funktion.
- Vor jeder Umschaltung: Laden beenden und sichere elektrische Freigabe unabhängig von HA sicherstellen; Wallbox-Eingangsspannungen L2/L3 sind nur **zusätzliche Plausibilisierung**, keine sicherheitsgerichtete Rückmeldung.
- **Forecast.Solar** in Home Assistant vorhanden; optionale Hausverbrauchsprognose über **HA Power Predictor** oder anderen kompatiblen Zeitreihensensor.
- Beispiel vorhandener Verbrauchssensor: `sensor.hausverbrauch`; gefilterter Sensor: `sensor.hausverbrauch_geglaettet`. Keine feste Bindung an diese Namen.
- Keine Hausbatterie und keine dynamischen Tarife im Produktumfang.

## 3. Produktmodule und klare Trennung

### A. HA Smart Charging (Produktivkomponente)

- Installierbar via HACS, grafischer Einrichtungs- und Optionsdialog.
- Native Home-Assistant-Entitäten, Dienste/Aktionen und versionierte Persistenz.
- Echte Sensoren, Fahrzeugprofile, Wallboxadapter, Regelung, Prognosen, Ladepläne, Phasenstrategie, Diagnose.
- Eigene, hochwertig gestaltete Lovelace-Karte mit Fahrzeug-, Plan-, Prognose- und Einstellungsdialogen.
- Normaler Betrieb **nicht** von Test-Lab-Entitäten abhängig.
- Bei Inbetriebnahme zunächst schreibfreier Beobachtungsmodus möglich, danach gezielt freigeschaltete echte Steuerung. Beobachtungsmodus ist ein **Werkzeug zur Inbetriebnahme**, nicht das Produktziel.

### B. HA Smart Charging Test Lab (separates Testwerkzeug)

- Eigener Bereich bzw. zweite Custom-Integration mit eigener Karte und eindeutigem Namen/Badge **TEST LAB – KEINE HARDWARESTEUERUNG**.
- Kann sämtliche externen Eingänge der **gleichen** Kernregelung künstlich setzen, Zeit vor-/zurückstellen und Szenarien abspielen.
- Nimmt **keine echten Steuerbefehle** an Wallbox, Shelly, Schütz oder sonstige Geräte vor.
- Zeigt alle berechneten und hypothetisch auszugebenden Befehle mit Zeit, Parametern, Grund und erwartetem Folgezustand.
- Keine gemeinsame aktive Steuerinstanz oder überschneidende Zustands-/Befehlsqueue mit dem Produktivladepunkt. Strikte Trennung durch Adapter und eindeutige Instanz-IDs.
- Test Lab ist optional installier-/aktivierbar; Produktivkomponente bleibt ohne Test Lab vollständig nutzbar.

## 4. Ladepunkte, Fahrzeuge und Gäste

### 4.1 Datenmodell

`ChargePoint`, `ChargerCapabilities`, `VehicleProfile`, `GuestSession`, `ChargeSession`, `ChargePlan`, `ForecastSeries`, `ControlDecision`, `CommandIntent`, `CommandResult`, `PhaseSwitchState`, `SafetyLockout`.

- MVP: ein Ladepunkt mit **mehreren gespeicherten Fahrzeugen**, jeweils genau **ein aktives Fahrzeug** an diesem Ladepunkt. Architektur für mehrere Ladepunkte vorbereiten.
- Stabile IDs, referenzielle Zuordnung, Migrationslogik für bestehende Pläne und Konfigurationen; kein Datenverlust bei Upgrade.
- Fahrzeugauswahl manuell, bis eine zuverlässige Identifikationsquelle vorhanden ist; **Auswahl ist keine automatische Fahrzeugerkennung**.
- Fahrzeugwechsel muss aktive Planentscheidung abbrechen, neue Limits/Pläne laden, den Regler neu initialisieren und Befehle neu validieren. Keine Übernahme des alten Fahrzeugplans.

### 4.2 Normale Fahrzeuge

Konfigurierbar: Name, Symbol, nutzbare Batterie-kWh, SOC-Sensor, optional Ladelimit-Sensor/-Steuerung, max. AC-Leistung/Strom, unterstützte Phasen, Ladeeffizienz, Standardziel, eigene einmalige und wiederkehrende Ladepläne. Keine SOC-Schätzung als verifizierter Messwert ausgeben.

### 4.3 Gastfahrzeuge

- **Gast laden** ohne Fahrzeug-API/SOC; einfache Modi **Aus / Smart / Schnell**.
- Optionales Ziel **zusätzliche kWh** und/oder **Endzeit**, optional Energie- oder Zeitlimit. Ohne solche Ziele reines PV-Überschussladen oder Schnellladen.
- Keine erfundenen SOC-Prozentwerte, Reichweiten oder SOC-basierten Ladepläne; keine umfangreichen wiederkehrenden Pläne erforderlich.
- Energieziel nur bei zuverlässig messbarer Session-Energie (oder nachvollziehbarer Integrationsrechnung mit Warnhinweis) verfügbar.
- Gastprofil temporär oder gespeichert; temporäre Profile optional nach Ende entfernen.
- Gastwechsel deaktiviert bisherige aktive Ladeziele; gespeicherte normale Fahrzeugpläne bleiben unberührt.

## 5. Betriebsarten und Prioritäten

- **Aus:** Keine Ladefreigabe.
- **Smart:** PV-Mindestanteil und aktiven Ladeplan berücksichtigen. Ohne Ladeplan und ohne „Dauerhaft laden“ kein erzwungenes Netzladen.
- **Schnell:** Sofort mit maximal zulässiger Leistung laden, bis Limit/Abbruch; niemals Sicherheits-/Netz-/Fahrzeuggrenzen überschreiten.
- **Dauerhaft laden:** Option innerhalb von Smart: `Aus | Nur diese Ladung | Immer` (pro Fahrzeug gespeichert). Lädt ohne Unterbrechung mindestens mit Minimalstrom, bei mehr Überschuss oder für einen Plan mit höherem Strom. Ladelimit und Sicherheitsgrenzen gelten weiter.
- **Schnell laden bis:** Explizite, sichtbare Übersteuerung mit maximalem Strom bis zum definierten Ende/Limit; Konflikte zu Plänen anzeigen und bei Rückkehr zu Smart neu planen.
- **Mindestladung:** Pro Fahrzeug. Darunter lädt Smart sofort mit maximal zulässiger Leistung bis zu diesem Ladestand, auch aus dem Netz. Aus, Ladelimit und Sicherheitsgrenzen gehen vor. Der Ladeplan rechnet dieses sofortige Laden ein und zeigt es im Diagramm.
- **Ladelimit:** Schieberegler auf dem Ladebalken, pro Fahrzeug. PV lädt bis zum Limit, ein Ladeplan mit höherem Ziel darf darüber hinaus laden. Ein Limit des Autos gilt immer.
- Priorität: Hardware/Sicherheit > Aus > bewusste manuelle Übersteuerung > aktiver Plan > PV-Optimierung.
- Jeder Moduswechsel muss im Backend bestätigt und in der UI als Ist-/Sollzustand unterschieden werden.

## 6. Konfigurierbare Wallbox und Adapter

### 6.1 Entitätsadapter

Grafische Auswahl: Netzanschlusspunkt-Wirkleistung (Bezug positiv, Einspeisung negativ), optional separate Bezug-/Einspeisung, PV-Leistung, Wallbox-Ladefreigabe, Sollstrom, Istleistung, Ladezustand, Fahrzeugverbindung, Session-Energie, Phasenspannungen/Ströme, externe Shelly-Schützsteuerung, echte Schützstellungsrückmeldung, Fahrzeug-SOC.

### 6.2 Fähigkeitenprofil

- `min_current_a`, `max_current_a`, `current_step_a`, unterstützte Phasen, zulässige Umschaltart, max. Schreibfrequenz, Einheiten, Vorzeichen, Zeitlimits und Rückmeldepflicht.
- Quantisierung auf gültiges Raster **`min + n*step`**; unter Mindestleistung pausieren, niemals unzulässigen Sollwert senden.
- Shelly-TopAC-Adapter mit echten verifizierten Kommandos, Rücklese-/Bestätigungslogik, Timeout, Idempotenz, Fehlerdiagnose und Konflikterkennung implementieren. Kein dauerhafter Platzhalter.
- Vor Produktivfreigabe API-/Firmware- und Gerätefähigkeiten anhand echter Dokumentation bzw. Hardwaretest bestätigen. Bei ungeklärter Semantik fail-closed.

### 6.3 Befehlslebenszyklus

**Entscheidung → Befehlsabsicht → Sicherheitsprüfung → Freigabe/Unterdrückung → Versand (nur Produktivmodus) → Bestätigung → Messwertabgleich.**

Jeder Datensatz: Zeitstempel, Ladepunkt/Fahrzeug, Quelle, Regelgrund, Befehlstyp, Wert, Einheit, Phase, Modus, Status `calculated|suppressed|would_send|sent|acknowledged|failed`, Fehlercode, gemessener Folgezustand. Keine Behauptung einer Bestätigung ohne echte Rückmeldung.

## 7. PV-Überschussregelung

- Echtzeitregelung auf Basis **signierter Netzleistung am Netzanschlusspunkt**, nicht allein auf Basis PV-Erzeugung.
- Bei laufendem Laden Ladeleistung korrekt zurückrechnen: `P_available ≈ P_wallbox − P_grid − P_reserve + P_allowed_grid`, mit konsistenter Vorzeichenkonvention.
- Manueller Mindest-PV-Anteil 0–100 %; 100 % bedeutet ohne geplanten Netzbezug, bei 0 % genügt jeder Überschuss über 0. Netzstrom ergänzt bis zum nächsten Ladeschritt. Anzeige des wirksamen Werts.
- Start nur, wenn der Überschuss gemessen stabil ist **und** die Prognose ihn für die nächsten 30 min erwartet (Messwert plus prognostizierte Änderung). Ohne Prognose zählt der Messwert.
- Gerechnet wird immer mit den Leistungsgrenzen der tatsächlich aktiven Phasenzahl.
- Optional **Auto-PV-Anteil** aus Prognose, verbleibender Energie, Deadline und Unsicherheit mit dem Ziel des geringsten Netzbezugs: höchster Anteil, bei dem der nächste Ladeplan ohne Netzladefenster auskommt, sonst 0 %. Ohne Ladeplan mindestens 50 %; aktive Ladepläne dürfen erforderlichen Netzbezug zur Zielerreichung freigeben und müssen dies erklären.
- Start-/Stop-Hysterese, Schaltverzögerung, Messwertalter, Wolken-/Flatterunterdrückung und Befehlsrate konfigurierbar. Startvorschläge: Regelintervall 10 s, Netzreserve 200 W, Startstabilität 120 s, Stopstabilität 180 s.
- Stromraster und 1P/3P-Mindestleistung beachten (bei 230 V ca. 1,38 kW bei 1P/6 A, 4,14 kW bei 3P/6 A).

## 8. Prognosen und Ladeplanung

### 8.1 Prognosedaten

- Forecast.Solar über HA-Service/Zeitreihe integrieren, nicht nur als Diagnose.
- Optionale Verbrauchsprognose aus HA Power Predictor oder anderer Zeitreihe; W/kW normalisieren, Zeitstempel nach UTC, Resampling, Gültigkeit/Alter und fehlende Intervalle prüfen.
- Prognostizierter nutzbarer Überschuss je Slot: `max(0, PV_Prognose − Haushaltslast_Prognose − Sicherheitsabschlag)`.
- Balkonkraftwerk nur einmal in PV-Summe berücksichtigen; Hausverbrauchsprognose muss EV-Ladeanteil ausschließen.
- Unsicherheitsabschlag aus Prognosefehlern; bei Ausfall konservative Grundlast bzw. Istwertregelung ohne ungesicherte Planannahmen.

### 8.2 Reguläre Ladepläne

- Einmalig oder wiederkehrend mit Wochentagen, Ziel-SOC, Abfahrtszeit, Zeitzone/DST, Aktivstatus.
- AC-Restenergie: `max(0, target_soc − actual_soc)/100 × usable_capacity_kwh / efficiency`.
- PV-Ladefenster zuerst nutzen, begrenzt durch Phasen, Stromraster, Mindestlaufzeiten, max. Fahrzeugleistung.
- Verbleibende erforderliche Netzenergie **möglichst spät** laden; vor Deadline genügend Zeitreserve einplanen.
- Bei Unmöglichkeit maximal erreichbaren SOC und Grund anzeigen. Fehlender SOC sperrt SOC-basierte Planberechnung; Gast-kWh-Plan bleibt möglich.

### 8.3 Endzeitregelung statt bloßer Reservefreigabe

- Regulären späten Netzstart mit **Planungsstrom** unter dem Maximum berechnen: z. B. 15 A statt 16 A, konfigurierbare Reserve 1 A.
- Soll-Endzeit = Abfahrtszeit minus konfigurierbarer Zeitpuffer, z. B. 07:00 minus 10 min = 06:50.
- Während notwendigem Netzladen **diskreter Zweipunktregler** zwischen regulärer Planungsstufe und höchster zulässiger Stufe, bei 1-A-Raster also 15/16 A.
- Alle 60 s Endzeit aus Restenergie und geglätteter effektiver Ladeleistung neu prognostizieren. Bei Prognose später als Soll-Endzeit +5 min → auf 16 A, bei früher als Soll-Endzeit −5 min → zurück auf 15 A; dazwischen halten.
- Mindesthaltezeit 10 min, Prognoseglättung 5 min, höchstens zwei normale Wechsel/Stunde als Vorschläge. Bei Gefährdung der tatsächlichen Abfahrt darf auf zulässiges Maximum eskaliert werden.
- Keine unnötigen Befehle, keine Änderung ohne ausreichend stabile Bedingung. Regelung ändert **nur Strom**, nicht eigenständig Phasen.
- Werte, Zeitband und Begründung in der UI sichtbar; keine garantierte Zielerreichung behaupten.

## 9. Phasenstrategie und Sicherheit

- Nutzerwahl **Automatisch / Fest 1-phasig / Fest 3-phasig**. Feste Auswahl unterdrückt prognosebasierte Wechsel, ein tatsächlicher Phasenwechsel nutzt immer dieselbe sichere Zustandsmaschine.
- Ruhestellung ist einphasig: Nach Ladeende (auch wenn das Auto selbst beendet) wird im Automatikbetrieb nach kurzer Zeit stromlos auf 1P geschaltet (Vorschlag 2 min).
- Vor jedem Ladestart zuerst die passende Phasenzahl wählen, dann freigeben. Ohne laufende Ladung genügt 1 min zwischen zwei Wechseln.
- Während einer Ladung Hoch- und Herunterschalten nur, wenn Messwert **und** Prognose für die nächste Stunde einen Vorteil ergeben (PV-Energie minus Netzenergie), der die Umschaltung lohnt.
- Auto-Strategie bewertet erwartete PV-Überschussdauer, Energiegewinn, Ladeplan, Umschaltkosten, Mindesthaltezeiten (Vorschlag 10 min hoch, 5 min runter, 15 min zwischen Wechseln).
- Externe Umschaltung über Shelly + Schütz für L2/L3; L1 bleibt wie beschrieben angeschlossen.
- Zustände: `IDLE`, `STOP_REQUESTED`, `WAIT_STOP`, `VERIFY_HARDWARE_SAFE`, `SWITCH_CONTACTOR`, `VERIFY_CONTACTOR`, `SETTLE`, `RESUME`, `FAULT_LOCKOUT`.
- Ladefreigabe aus, Stop bestätigen, sicherheitsgerichtete externe Verriegelung und geeignete Schützstellungsrückmeldung prüfen, erst dann Schützbefehl; danach Stellung und Phasenspannungen plausibilisieren, Sicherheitswartezeit und erneute Ladefreigabe.
- **Keine reale automatische Phasenumschaltung ohne dokumentierte Herstellerfreigabe, Elektrofachkraftprüfung, unabhängige elektrische Verriegelung und echte Schützrückmeldung.** 0 W und Phasenspannungen allein genügen nicht. N/PE dürfen nicht als Schaltphasen behandelt werden.
- Fehlende/stale Messwerte, Kommunikationsverlust, falsche Rückmeldung, Restart während Wechsel → keine ungesicherte Freigabe, persistente Fehlersperre, manuelle Quittierung nach Prüfung.
- Produktive Ladestromregelung bei fester, verifizierter Phase soll unabhängig davon nutzbar sein, sofern alle übrigen Voraussetzungen erfüllt sind.

## 10. UX- und GUI-Spezifikation (verbindlich)

### 10.1 Designziel

**Optisch und funktional klar an der Qualität der gezeigten evcc-Screenshots orientieren**, aber eigenständiges Design ohne kopierte Markenassets. Premium-Anmutung: dunkle Navy-Flächen, leicht hellere Karten, weiche Ecken, präzise Typografie, grüne Akzente für aktive Ladung, dezente graue Sekundärwerte, klare Abstände und hochwertige Zustandsindikatoren. Zusätzlich Home-Assistant-Hellmodus unterstützen.

- Responsiv ab 320 px; keine horizontalen Scrollbalken, Touch-Ziele mindestens ca. 44 px, Tastaturbedienung, Fokusmarkierung, semantische Labels, Kontrast, keine Information nur durch Farbe.
- Visuelle Hierarchie: **Status und nächste Aktion zuerst**, Details aufklappbar, seltene Einstellungen in eigenen Dialogen.
- Zeit-/Leistungs-/Energieeinheiten konsistent (A, W/kW, kWh, %, Uhrzeit), lokale Zeitzone, plausible Rundung.
- Reale Zustände, Prognosen und hypothetische Befehle ausdrücklich unterscheiden. Keine Fake-Daten in der Produktivkarte.

### 10.2 Hauptkarte

1. **Kopfzeile:** Ladepunktname, Verbindung, Betriebsbadge, Einstellungs-Icon.
2. **Segmentsteuerung:** `Aus | Smart | Schnell`; Dauerhaft laden als Menü am Smart-Knopf. Darüber der aktuelle Energiefluss: PV und Netz nach Haus, Auto und Einspeisung.
3. **Kennzahlenzeile:** Ladeleistung, Session-kWh, Ladedauer.
4. **Fahrzeugbereich:** Fahrzeug-Selector mit gespeicherten Autos und `Gast laden`, Name, SOC/Limit, Ladefortschrittsbalken (nur bei verifiziertem SOC), optional Reichweite.
5. **Planzeile:** Ziel-SOC oder Gast-kWh, Abfahrt/Endzeit, prognostizierte Fertigstellung, Status `im Plan | gefährdet | nicht erreichbar`.
6. **Regelstatus:** `1P/3P`, Sollstrom A, tatsächlicher Strom A, PV-Anteil %, Netzleistung, Erklärung in einem Satz, nächste Aktion.
7. **Aktionen:** `Ladeplan`, `Einstellungen`, `Warum?`, `Befehle`.

### 10.3 Ladeplan-Dialog

- Bedienung nach evcc-Vorbild: ein einmaliger Plan (immer sichtbar) und beliebig viele wiederholende, jeweils eine Zeile mit Tag(en), Zeit, Ladeziel und Schalter. Änderungen werden sofort gespeichert.
- Vorschau des gewählten Plans, auch wenn er nicht aktiv ist, mit Diagramm und Markierungen für jetzt und Abfahrt.
- Normales Fahrzeug: Datum/Abfahrt, Ziel-SOC, aktiv, Wiederholung Wochentage, mehrere Pläne, Liste und Bearbeitung.
- Gast: kWh-Ziel und/oder Endzeit, keine SOC-Prozentfelder ohne echte Daten.
- Sichtbar: geplanter Netzstart, Soll-Endzeit, geschätzte PV-kWh, notwendige Netz-kWh, Planungsreserve und Unsicherheit.
- Validierungs- und Konflikthinweise direkt am Eingabefeld.

### 10.4 Einstellungen als klare Tabs/Abschnitte

- **Ladepunkt:** Entitätsmapping, Hardwarefähigkeiten, Stromraster, Phasenwahl, Sicherheitsstatus.
- **Smart:** PV-Anteil Slider 0–100 %, Auto-Schalter, Start/Stop-Hysterese, Netzreserve.
- **Planung:** Zeitpuffer, Planungsstromreserve, Endzeitregler-Hysterese, Mindesthaltezeit.
- **Fahrzeuge:** Profile, Limits, SOC-Quellen, Gastverwaltung.
- **Prognosen:** Forecast.Solar, Verbrauchsprognose, Qualität/Alter, Fallback.
- **Diagnose:** Messwerte, Entscheidungen, Fehler, Befehlsjournal.
- **Test Lab:** **nicht** im produktiven Einstellungsdialog verstecken, sondern als separat markierte Testoberfläche.

### 10.5 Transparenz: „Warum lädt mein Auto so?“

- **Jetzt:** tatsächlicher Modus, aktuelle Messwerte und Sollwert.
- **Warum:** aktiver Regelgrund, begrenzender Faktor (PV, Netz, Fahrzeug, Stromraster, Phase, Ladeplan, Sicherheitszustand).
- **Als Nächstes:** erwartete Aktion und frühester Entscheidungszeitpunkt.
- **Ladeplan:** prognostizierter Endzeitpunkt, verbleibende Energie, ggf. Deadline-Gefahr.
- **Prognosegrafik:** PV, Grundlast, Überschuss, geplanter Ladestrom/Leistung und Netzladefenster auf gemeinsamer Zeitachse; bei fehlenden Daten keine scheinpräzise Kurve.

### 10.6 Wallbox-Befehlsübersicht

Zwei Bereiche:

**Live-Soll/Ist**
- Berechnete Ladefreigabe, Ladestrom und Phase.
- Befehlsabsicht, Freigabe/Sperrgrund, Übertragungsstatus, Bestätigung und gemessener Istwert.
- Nächster voraussichtlicher Befehl, soweit belastbar.

**Chronologisches Journal**
- Zeit, Ladepunkt, Fahrzeug, Modus, Befehl (`enable`, `disable`, `set_current`, `phase_request`), Wert, Grund, Status (`would_send`, `sent`, `acknowledged`, `suppressed`, `failed`) und Fehler.
- Begrenzt und persistent, filterbar nach Befehl/Status; keine Protokollflut durch unveränderte Sollwerte.
- Im Test Lab `would_send` statt `sent`, niemals eine reale Bestätigung vortäuschen.

### 10.7 Visuelle Abnahme

- Hauptkarte, Plan-Dialog, Einstellungsdialog, Fahrzeugauswahl, Gastmodus, Prognose und Befehlsübersicht auf Desktop und Smartphone prüfen.
- Keine überlappenden Elemente, abgeschnittenen Texte, unleserlichen Kontraste oder funktionslosen Buttons.
- Screenshot-/Browserprüfung mit realer Docker-HA-Instanz; bei Bedarf UI-Regressionstests mit Playwright.

## 11. HA Smart Charging Test Lab – detaillierte Anforderungen

### 11.1 Alle Eingänge manuell steuerbar

**Testzeit und Umgebung:** aktuelle simulierte Uhrzeit, Zeitfortschritt/Zeitsprung, Zeitzone, Ladepunkt-/Fahrzeugauswahl, Betriebsmodus, Auto-/Festphase, Teststart/-pause/-reset.

**Netz/PV:** Netzbezug oder Einspeisung (signiert), PV-Erzeugung, Haushaltsgrundlast, Netzreserve, Prognosezeitreihen pro Slot (PV und Verbrauch), Forecast-Alter, Prognoseunsicherheit, Sensor-Updatezeiten.

**Wallbox:** verbunden/nicht verbunden, Status, gemessene Ladeleistung, Session-kWh, aktuelle Soll-/Iststromstufe, min/max/step, 1P/3P, L1/L2/L3-Spannungen und -Ströme, simulierte Befehlsbestätigung, Timeout, Fehlercodes.

**Fahrzeug:** normales Auto oder Gast, SOC, Batterie-kWh, Fahrzeuglimit, Effizienz, max. Strom/Leistung, optional Ladeziel, Abfahrtszeit, Gast-kWh-Ziel.

**Phasenhardware:** Schütz-Sollstellung, rückgemeldete Stellung, unabhängige Freigabe (nur simuliert), Verzögerung, klebender Kontakt, falsche Phasenspannung, Shelly offline.

**Fehler-Injektion:** `unknown`, `unavailable`, NaN, veraltete Werte, Zeitüberschreitung, fehlender SOC, PV-Ausfall, Prognosefehler, Schützfehler, Neustart mitten im Wechsel.

- Jeder Eingabewert als Slider/Zahlenfeld/Toggle/Dropdown mit Einheit, Grenzen und Hilfe. Zeitreihen per editierbarer Slot-Liste oder CSV/JSON-Import (nur Test Lab).
- Szenarien speicherbar, exportierbar/importierbar; Beispiel-Szenarien sonnig, bewölkt, Deadline, Gast, Phasenwechsel, Sensorfehler.

### 11.2 Vollständige Ausgabe und nachvollziehbarer Ablauf

- Aktueller Controller-Zustand, ausgewählter Plan, PV-Budget, prognostizierte Energie, Soll-Endzeit, berechnete Endzeit, gewählter Strom/Phase.
- **Exakt derselbe `ControlDecision` und `CommandIntent` wie im Produktivcode**, aber über `DryRunCommandSink` statt Hardwareadapter.
- Bei jeder Auswertung: Eingabesnapshot, Entscheidungsgrund, Berechnung, geplante Aktion, `would_send`-Befehl mit vollständigen Parametern und hypothetischem Ergebnis.
- Schalt-/Befehlsjournal und Zeitachse, schrittweises Ausführen, Vor-/Zurücksetzen der Simulation, Export des Testprotokolls.
- Keine Netzwerk-/Geräteaktionen aus dem Test Lab, auch nicht bei versehentlicher Auswahl produktiver Entitäten. Negative Tests erzwingen dies.

### 11.3 Tests

- Snapshot-Tests für Befehlsabsichten und Entscheidungen bei identischen Eingaben.
- Endzeitregler 15/16 A und seltene Wechsel, PV-Anteil 0/50/75/100 %, Phasenwechsel-FSM, SOC-/Gast-kWh-Plan, Forecast-Ausfall, Restart, Fahrzeugwechsel.
- **Test Lab und produktive Engine müssen dieselben Algorithmen verwenden**, sonst ist die Testaussage wertlos.

## 12. Softwarearchitektur

```text
custom_components/ha_smart_charging/
  __init__.py, manifest.json, config_flow.py, coordinator.py
  sensor.py, binary_sensor.py, number.py, select.py, switch.py, button.py
  storage.py, services.yaml, translations/{de,en}.json
  core/{models,controller,surplus,planner,endtime,forecast,phase_fsm,validation}.py
  adapters/{entity_adapter,shelly_topac,command_sink}.py
custom_components/ha_smart_charging_test_lab/
  __init__.py, manifest.json, config_flow.py, coordinator.py
  simulation.py, scenarios.py, services.yaml, translations/{de,en}.json
frontend/
  ha-smart-charging-card.js
  ha-smart-charging-test-lab-card.js
tests/
  unit/, integration/, ui/, scenarios/
.github/workflows/
  tests.yml, hassfest.yml, hacs.yml
hacs.json
README.md
SPECIFICATION.md
DEVELOPMENT.md
LICENSE
```

- Architektur darf sich an vorhandenem Repository orientieren; Verzeichnisnamen sind Vorschläge, **Trennung der Verantwortlichkeiten ist verbindlich**.
- Ein einziger Controller je Ladepunkt besitzt die Befehlsentscheidung; alle Hardware-I/O über Adapter/Sinks, nie direkt aus UI oder Planer.
- HA `DataUpdateCoordinator` und asynchrone APIs; persistente Konfiguration/Pläne/Fehler mit Migrationen.
- Test Lab importiert nur reine Core-Algorithmen und eigene Dry-Run-Adapter, keine produktiven Command-Sinks.
- Logging, Journal, Diagnosesensoren, Versions-/Migrationspfad und datensparsame Speicherung.

## 13. Qualität, Sicherheit und Abnahme

### 13.1 Muss-Tests

- Rechenfälle für 1P/3P, Stromraster, Netzvorzeichen, PV-Quote, Hysterese, Endzeitregelung, Ladepläne, DST, Gäste, mehrere Autos.
- Prognosen: Lücken, veraltete Slots, Einheiten, Fehlprognose, Grundlastfallback, PV- und EV-Doppelzählung.
- Phasen-FSM: Stopp-Timeout, 0-W-Fehlschluss, Schützrückmeldung falsch, Strom/Spannung widersprüchlich, Neustart im Wechsel, persistente Sperre.
- Produktiver Adapter: Schreibbestätigung, Retry-Policy, Offline, Idempotenz, falsche Firmware/Entität, konkurrierende Steuerung; mit Mocks.
- Test Lab: jeder Eingang setzbar, korrekter `would_send`-Output, **garantiert keine realen Schaltbefehle**.
- Datenmigration aus v1.x ohne Verlust von Fahrzeugplänen und Einstellungen.
- Browser/UI: Desktop/Mobil, hell/dunkel, Tastatur, Touch, Formvalidierung, Dialoge, Befehlsjournal.

### 13.2 Docker-HA-Testumgebung

- Bestehende Docker-Desktop-Instanz auf Windows nutzen (`docker-compose.yml`, Home Assistant 2026.12.3 als bekannte Testbasis, Port 8123), isolierte Konfiguration und keine realen Geräte.
- Agent soll tatsächlich starten, Konfiguration/Entitäten/Karten prüfen, Benutzerflüsse testen, Neustart/Persistenz verifizieren, Logs prüfen und Fehler beheben.
- CI: Unit-/HA-Integrationstests, Hassfest, HACS-Validierung, Lint, Typprüfung, JS-Prüfung und Releases.

### 13.3 Fertigkriterien

1. **Produktivkomponente:** Alle Softwarefunktionen implementiert und über HA bedienbar; produktiver TopAC-Adapter vorhanden, realer Betrieb bei ungeprüfter Hardware bewusst gesperrt.
2. **Test Lab:** Unabhängig nutzbar, alle Eingänge steuerbar, alle hypothetischen Wallboxbefehle transparent, keine echte Hardwaresteuerung.
3. **GUI:** Hochwertige evcc-inspirierte Hauptkarte und vollständige Dialoge; keine nur simulierten Einstellungen im normalen Produktdialog.
4. **Fahrzeuge:** Mehrere Profile, korrekte Plantrennung, Gast ohne SOC und mit kWh-/Zeit-Ziel.
5. **Prognosen:** beeinflussen Entscheidungen nachweislich, nicht nur Diagnoseanzeigen.
6. **Tests:** Docker-HA-Browserflows und automatisierte Tests bestanden, offene Hardwareprüfungen explizit ausgewiesen.
7. **Dokumentation:** Setup, Entity-Mapping, Screenshots, Sicherheitsvoraussetzungen, Migration, Test-Lab-Bedienung, bekannte Grenzen.

## 14. Offene Hardwarefragen (nicht durch den Agenten erfinden)

- Exakte TopAC-Firmware, lokale API/HA-Entitäten, Schreib-/Lesesemantik, Phasentelemetrie und zulässige externe Phasenumschaltung.
- Externer Shelly, Schütztyp, Verdrahtung, geeignete Hilfskontakte, unabhängige elektrische Verriegelung, elektrische Abnahme und Herstellerfreigabe.
- Netzsensor, PV-Gesamtleistung, Fahrzeug-SOC-Quellen und tatsächliche Limits.
- Produktivfreigabe darf nicht durch einen simplen UI-Schalter erfolgen, wenn erforderliche Nachweise fehlen.

## 15. Verbindliche Reihenfolge

1. Vorhandenen Code/Tests mit dieser Spezifikation abgleichen und v1.x-Migration planen.
2. **Produktive Kernarchitektur und Fahrzeug-/Gastmodell** vervollständigen.
3. **Prognosegestützte Ladeplanung und Endzeitregelung** fertigstellen.
4. **Produktiven TopAC-Adapter** implementieren, zunächst mit Mock-Hardware und schreibfreiem Test.
5. **Externe Phasenstrategie** mit sicherer FSM implementieren, Hardwarefreigabe bis zur Abnahme sperren.
6. **GUI sichtbar und umfassend modernisieren**: Hauptkarte, Pläne, Fahrzeuge, Gäste, Prognose, Befehlsübersicht.
7. **Separates Test Lab** auf derselben Engine implementieren, sämtliche Eingänge und Befehle abbilden.
8. Docker-Browserabnahme, Regression, HACS/Hassfest/CI, Dokumentation und Releasevorbereitung.

**Leitsatz:** Eine fertige Home-Assistant-Ladekomponente ist das Produkt. Das Test Lab ist ein isoliertes Diagnose- und Entwicklungswerkzeug. Prognosen planen, Istwerte regeln, Hardwareverriegelungen sichern.
