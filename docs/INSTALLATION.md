# Installation in ein laufendes Home Assistant

**Voraussetzung:** Home Assistant 2026.12 oder neuer. Mit älteren Versionen ist die Integration nicht getestet.

> Die Software lief bisher nur mit virtuellen Geräten, nicht mit einer echten Wallbox. Sie sendet nichts, bis du die Regelung auf der Karte aktivierst.

## 1. Sicherung anlegen

**Einstellungen → System → Sicherungen → Jetzt sichern.**

## 2. Installieren

### Mit dem Marketplace

Der Marketplace ist in Home Assistant eingebaut und hat HACS abgelöst. In älteren Versionen geht es genauso über HACS.

1. **Marketplace → Menü oben rechts → Benutzerdefinierte Repositorys.**
2. Adresse `https://github.com/joxel94/ha-smart-charging` eintragen, Typ **Integration**, hinzufügen.
3. **HA Smart Charging** im Marketplace öffnen und installieren.
4. Home Assistant **neu starten**, dann weiter mit Schritt 3.

Neue Versionen zeigt der Marketplace von selbst an, bei eigenen Repositorys aber erst nach bis zu 48 Stunden und nur mit verbundenem GitHub-Konto. Sofort geht es unter **Installiert** im Menü **⋮** der Zeile **HA Smart Charging** mit **Informationen aktualisieren**.

### Von Hand

1. Das Paket `ha_smart_charging.zip` (auf GitHub unter **Releases**) entpacken. Darin liegt der Ordner `ha_smart_charging`.
2. Den Ordner nach `/config/custom_components/` kopieren. Fehlt `custom_components`, lege den Ordner an.
   - **Home Assistant OS:** mit der App (früher Add-on) *Samba share* unter `\\homeassistant.local\config`, oder mit *Studio Code Server* oder *File editor*.
   - **Docker:** in den Ordner, der im Container als `/config` eingebunden ist.
3. Prüfen: Die Datei `/config/custom_components/ha_smart_charging/manifest.json` muss existieren. Ein doppelter Ordner (`ha_smart_charging/ha_smart_charging`) ist der häufigste Fehler.
4. Home Assistant **neu starten**. Neu laden der Konfiguration genügt nicht.

## 3. Integration einrichten

**Einstellungen → Geräte & Dienste → Integration hinzufügen → HA Smart Charging**

1. **Ladepunkt:** Name vergeben. Beim Shelly TopAC den Adapter *Shelly TopAC* und das Shelly-Gerät wählen. Die Wallbox muss dafür in der offiziellen Shelly-Integration eingerichtet sein. Meldet der Dialog fehlende Entitäten, *Allgemeine Entitäten* wählen.
2. **Wallbox:** Vorschläge prüfen. Ladefreigabe, Sollstrom, Ladezustand und Ladeleistung sind Pflicht.
3. **Netz und PV:** Netzleistung mit **Bezug positiv, Einspeisung negativ**. Ist es umgekehrt, *Vorzeichen umkehren* einschalten. Einen möglichst direkten Messwert nehmen, denn die Regelung glättet selbst. Er muss mindestens alle 90 s aktualisiert werden.
4. **Prognosen:** Forecast.Solar-Anlagen auswählen, optional eine Verbrauchsprognose ohne Autoladen.

## 4. Karte ins Dashboard

**Dashboard → Bearbeiten → Karte hinzufügen → Manuell**

```yaml
type: custom:ha-smart-charging-card
```

Die Karte bindet die Integration selbst ein, als Eintrag unter **Einstellungen → Dashboards → ⋮ → Ressourcen**. Diesen Eintrag nicht ändern, er wird bei jedem Update angepasst. Wer Ressourcen in YAML verwaltet, muss nichts eintragen, sollte aber nach einem Update die Seite einmal neu laden.

Danach auf der Karte **Einstellungen → Fahrzeuge** öffnen: Batteriegröße, Sensor für den Ladestand, Ladelimit und Mindestladung eintragen.

## 5. Beobachten, noch ohne Steuerung

Einige Tage mitlaufen lassen. Unter **Befehle** steht, was gesendet worden wäre, unter **Warum?** die Begründung. Prüfen:

- Zeigt der Energiefluss Bezug und Einspeisung richtig herum?
- Stimmen Ladeleistung, Ladestand und Phasenzahl?
- Kommt die Prognose an? (**Einstellungen → Prognosen**)

## 6. Regelung aktivieren

1. **Andere Steuerungen abschalten.** evcc, Automationen oder die Shelly-Zeitpläne dürfen die Wallbox nicht gleichzeitig regeln.
2. An der Wallbox prüfen: Stromgrenzen, sofortiger Ladestopp, Rückmeldungen. Beim ersten Mal danebenstehen. Dafür gibt es den **Handbetrieb** unter **Einstellungen → Ladepunkt**: starten, Sollstrom ändern, Laden freigeben und stoppen, jeweils Soll und Ist vergleichen, danach beenden.
3. Auf der Karte **Regelung aktivieren** drücken, die drei Prüfungen bestätigen und noch einmal **Regelung aktivieren** drücken.
4. Zuerst mit **Smart** und wenig Strom testen, dann **Aus** drücken und nachsehen, ob das Laden wirklich endet.

**Schütz für L2/L3:** erst einrichten, wenn die Prüfung durch eine Elektrofachkraft vorliegt. Die Schützstellung meldet ein Hilfskontakt. Ohne ihn gelten die Spannungen L2 und L3 der Wallbox, das Feld **Schützstellung** bleibt dann leer. Meldet die Wallbox die Spannungen zu selten, wartet der Phasenwechsel, dann unter **Einstellungen → Ladepunkt** das maximale Messwertalter erhöhen. Eine unabhängige elektrische Freigabe ist optional. Ohne sie schützt nur die Software vor dem Schalten unter Last. Zuordnung unter **Geräte & Dienste → HA Smart Charging → Konfigurieren → Externes Schütz**. Shelly hat das externe Schalten nicht bestätigt, die Nutzung liegt in eigener Verantwortung. Ohne Abnahme regelt die Integration nur den Strom.

## Aktualisieren

Laden beenden. Im Marketplace die neue Version installieren, sonst den Ordner `ha_smart_charging` durch den neuen ersetzen und Home Assistant neu starten. Fahrzeuge, Pläne und Einstellungen bleiben erhalten.

## Zurück

- **Nur anhalten:** Karte → **Einstellungen → Ladepunkt → Regelung ausschalten**. Danach die Wallbox von Hand oder mit der bisherigen Steuerung bedienen.
- **Entfernen:** Integration unter **Geräte & Dienste** löschen, die Karte aus dem Dashboard nehmen, den Ordner löschen und neu starten. Dabei gehen die gespeicherten Fahrzeuge und Pläne verloren.

## Wenn etwas nicht klappt

| Problem | Lösung |
|---|---|
| Integration wird nicht gefunden | Ordner prüfen (Schritt 2.3), neu starten, Protokoll unter **Einstellungen → System → Protokolle** ansehen |
| Karte zeigt „Kein Ladepunkt eingerichtet“ | Schritt 3 nachholen |
| PV-Laden startet nicht | **Warum?** öffnen. Häufig ist das Vorzeichen falsch oder der Netzsensor zu selten aktualisiert |
| Laden ist gesperrt | Anlage prüfen, dann auf der Karte quittieren |
