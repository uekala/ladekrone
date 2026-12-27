# Änderungen

## Unveröffentlicht

- **Preisprüfung ohne Fehlalarm bei gerundeten Nettopreisen.** Viele Quellen melden den Nettopreis auf ganze Cent gerundet. Aus 0,76 € werden so 0,64 € netto und zurückgerechnet 0,7616 €. Die Prüfung hielt das für doppelte Mehrwertsteuer und meldete Ladenetze, deren Preise stimmen, etwa Allego und Mainova. Jetzt zählen nur noch Nettopreise auf einen halben Cent wie bei Aral pulse. Tritt doppelte Steuer auf einen ganzen Centbetrag neu auf, meldet sie weiter der Preissprung. An den Preisen ändert sich nichts.

## 0.10.3

- **Weniger Anfragen an den Datenserver.** Home Assistant fragt stündlich zuerst `meta.json` an. Ist sie unverändert, gibt es keinen neuen Datenstand, und Ladekrone lädt die Kacheln im Umkreis nicht noch einmal an, sondern behält die vorhandenen. Fehlt eine Kachel oder ihre Kennung (ETag), läuft der Abruf wie bisher. Kommt ein neuer Datenstand, werden alle Kacheln wie bisher neu geladen. An den Preisen und Sensoren ändert sich nichts.

## 0.10.2

- **Weniger Wiederholungen im Protokoll bei Störung der Datenquelle.** Ist die Datenquelle nicht erreichbar, schrieb Ladekrone alle 5 Minuten dieselbe Warnung, obwohl die zuletzt geladenen Preise weiter galten. Jetzt steht die Warnung einmal je Störung im Protokoll, und eine Meldung zeigt, wann der Abruf wieder klappt. Die Abrufversuche, die Sensoren und die Diagnosedaten bleiben unverändert.

## 0.10.1

- **Vorschau auch bei alten Preisen richtig.** Hatte im Umkreis kein Betreiber seinen Preis in den letzten 30 Tagen neu gemeldet, fehlten günstigere Zeiten in der Vorschau: „Günstigster Preis in 24 h“ zeigte den Preis von jetzt, und „Jetzt günstig“ blieb an, obwohl es nachts billiger wird. Jetzt zählen veraltete Preise auch in der Vorschau, aber wie beim günstigsten Preis nur, wenn es keinen aktuellen gibt. „Später günstiger“ nennt dann in Karte und Web-App das Datum der letzten Meldung („Preis vom 06.11.2026“).

## 0.10.0

- **Für alle E-Autos.** Ladekrone behandelt Supercharger wie jedes andere Ladenetz: Die Karte nennt Betreiber, Straße und Ort, und der Hinweis auf die Tesla-App ist weg. Beispiele in Einstellungen und README sind neutral. Bestehende Suchgebiete, Filter und Standorte laufen unverändert weiter.
- Web-App: **Günstig entlang der Strecke.** Unter „Strecke“ ein Ziel wählen, und die App zeigt die günstigsten Stationen bis 1, 2, 5 oder 10 km neben der Strecke, auf Wunsch nur für einen Abschnitt von 100 km. Jede Station nennt den Kilometer ab Start, die Karte zeigt die Strecke. Die Preise gelten für jetzt, nicht für die Ankunft. Start und Ziel gehen erst mit der Wahl des Ziels an den kostenlosen Routendienst des FOSSGIS e. V., auf etwa 100 m gerundet.
- **Öffnungszeiten.** Meldet ein Betreiber eingeschränkte Öffnungszeiten, erscheint die Station nur, solange sie offen ist. „Später günstiger“ rechnet mit den Öffnungszeiten, und kurz vor Schluss steht „Geöffnet bis …“. Angebote solcher Stationen tragen `limited_hours`. Ohne Angabe gilt eine Station weiter als offen. `diag.json` zählt je Quelle, wie Öffnungszeiten gemeldet werden (`operating_hours`, `limited_hours`).
- **Eigene Ladetarife.** Trag deine Ladekarten und Abos mit Preis und Ladenetzen ein. Wo dein Tarif günstiger ist als der gemeldete Preis, gilt er, auch an Stationen ohne gemeldeten Preis. Web-App und Karte nennen den Tarif und dazu den Ad-hoc-Preis. In der Web-App steckt das unter „Filter“ und bleibt auf dem Gerät, in Home Assistant im Feld „Eigene Tarife“. Angebote tragen dann `tariff: own`, `tariff_name` und `adhoc_price`. Gebühren deines Tarifs zählen nicht. Auch die kompakte Karte nennt jetzt den Tarif, wenn der Preis nicht ad hoc gilt.
- **Umweg einrechnen.** Mit deinem Verbrauch zählt Ladekrone auch den Strom für Hin- und Rückweg zu den Kosten der typischen Ladung. Eine nahe Station steht dann vor einer, die pro kWh etwas günstiger, aber weit weg ist. In der Web-App steckt das im Filter „Umweg“, in Home Assistant im Feld „Umweg einrechnen: Verbrauch“ (nur zusammen mit „Typische Ladung“). Die Strecke ist aus der Luftlinie plus 30 % geschätzt. Angebote tragen dann `detour_km` und `detour_cost`, und `ranked_by` heißt `total_cost_with_detour`.
- **Web-App rechnet viel schneller.** Bei großem Umkreis stand die App nach jeder Auswahl spürbar still, am stärksten bei „Nach Entfernung“. Sie rechnete Tausende Stationen für jede Viertelstunde des nächsten Tages neu, auch wenn deren Preis sich gar nicht ändern kann. Die Ergebnisse sind dieselben.
- **Web-App bei schlechter Verbindung.** Im Funkloch oder in der Tiefgarage wartete die App unbegrenzt. Jetzt zeigt sie nach wenigen Sekunden die zuletzt geladenen Preise mit einem Hinweis, ebenso bei einem Fehler des Servers. Nach einer Minute darf sie es wieder mit frischen Daten versuchen.
- **Keine Preise vom falschen Ort.** Nach einem Ortswechsel standen die Preise des alten Orts unter dem neuen Namen, bis die Daten da waren.
- **Standort fährt mit.** Kommst du mit „Meinen Standort verwenden“ nach einer Fahrt in die Web-App zurück, sucht sie rund um die neue Position. Bisher blieb sie beim alten Standort. Klappt die Standortbestimmung beim Start nicht, gilt der zuletzt gesuchte Ort.
- Web-App: Aufgeklappte Stationen bleiben offen, wenn du etwa aus der Navigation zurückkommst oder sich die Preise aktualisieren.
- Web-App: Die Ortssuche versteht „47798 Krefeld“ und „D-47798“, reagiert auf Enter auch vor den Vorschlägen und meldet „Kein Ort gefunden“ auch auf Englisch.
- Web-App: Neue Grunddaten treffen nicht mehr auf bis zu 10 Minuten alte Preisdateien aus dem Cache des Browsers. Fehlt ein Teil der Umgebung, steht auch dort ein Knopf „Erneut versuchen“.
- **Aral pulse nicht mehr rund 21 % zu teuer.** Eco-Movement kennzeichnet die Preise von Aral als netto, obwohl die Mehrwertsteuer schon enthalten ist. Der Datensammler schlug sie ein zweites Mal auf: 0,96 € statt rund 0,80 €. Jetzt erkennt er das am Höchstpreis laut Preisliste. Meldet die Quelle später echte Nettopreise, rechnet er wieder normal. Der gemeldete Wert liegt weiter 1,5 ct über der Preisliste. Im Preisverlauf erscheint die Korrektur nicht als Preissenkung.
- **Daten häufiger aktuell.** GitHub ließ die meisten stündlichen Läufe des Datensammlers aus, es blieben zwei bis sechs am Tag. Er hat jetzt vier Termine je Stunde und bricht sofort ab, solange die Daten jünger als 50 Minuten sind.
- **Preisprüfung.** Nach jedem Lauf vergleicht der Datensammler die Preise je Ladenetz und meldet Auffälliges: Sprünge ab 15 % (mit Hinweis, wenn der Unterschied zur Mehrwertsteuer passt), vermutlich doppelt besteuerte Netze, einzelne Stationen weit neben dem Preis ihres Netzes und Preise außerhalb von 0,05 bis 1,50 €. Neue Befunde erscheinen als Warnung im Workflow, alle stehen in der Zusammenfassung und in `diag.json` (`price_checks`). Geändert wird kein Preis.
- Datensammler: Der dynamische Feed von Tesla wird nicht mehr abgerufen. Er lieferte nur Statusmeldungen, keine Preise, und kostete 3 der rund 5,5 Minuten je Lauf. Die Preise der Supercharger kommen weiter aus dem statischen Angebot. Dynamische Feeds zählen jetzt nur noch, wenn sie in `sources.json` eingetragen sind; eine Abo-ID im Secret allein reicht nicht.
- Datensammler: ladenetz.de und ladebusiness stehen nicht mehr als eigene Quellen „ohne Abo“ da. Ihre Angebote in der Mobilithek sind nicht öffentlich, und ihre rund 16.300 Stationen kommen samt Preisen schon über e-clearing.net.

## 0.9.5

- **Veraltete Preise zählen nicht mehr als günstigster.** Hat ein Betreiber einen Preis seit mehr als 30 Tagen nicht neu gemeldet (`price_freshness: stale`), stand er trotzdem ganz oben, wenn er der niedrigste war – etwa ein Preis vom März vor einem aktuellen. Jetzt stehen solche Preise in Sensor, Karte und Web-App hinter allen aktuellen; „Günstigster Preis“ und „Jetzt günstig“ nehmen den günstigsten aktuellen Preis. Nur wenn es im Umkreis keinen aktuellen gibt, zählt ein veralteter. „Später günstiger“ rechnet nur noch mit aktuellen Preisen. Preise ohne Zeitstempel gelten weiter als aktuell.
- Web-App: **Hauptüberschrift auch mit gewähltem Ort.** Sobald ein Ort gewählt war, blendete die Web-App die Überschrift der Startseite komplett aus; Bildschirmleser fanden dann keine Hauptüberschrift mehr. Sie bleibt jetzt für die Sprachausgabe erhalten, am Bild ändert sich nichts.

## 0.9.4

- **Neuer Datenstand auch nach einem gestörten Abruf.** Scheiterte beim stündlichen Abruf eine einzelne Kachel, merkte sich Ladekrone trotzdem die Kennungen (ETags) der schon geladenen Dateien. Beim nächsten Versuch hieß es dann „unverändert“, und Sensoren und Karte zeigten bis zum nächsten Datenlauf den alten Stand. Jetzt übernimmt Ladekrone Inhalte und Kennungen nur gemeinsam.
- **Diagnosedaten ohne Hinweis auf den Standort.** Scheiterte der Abruf einer Kachel, stand ihre Adresse samt Kachel-Schlüssel in den Diagnosedaten; der Schlüssel verrät grob die Gegend des Suchgebiets. Er wird jetzt ausgeblendet.
- **Schlankere Datenbank.** Die Liste `offers` und das Alter des Preises (`price_age_hours`) gehen nicht mehr in den Verlauf von Home Assistant. Das Alter ändert sich bei jeder Auswertung; bisher schrieb die Datenbank deshalb alle paar Minuten einen neuen, mehrere Kilobyte großen Attributsatz je Preissensor. Am Sensor stehen beide Attribute weiterhin.
- Datensammler: Findet GitHub das frisch hochgeladene Datenpaket beim Veröffentlichen noch nicht, versucht der Sammler es nach 30 Sekunden ein zweites Mal. Bisher fiel der Lauf dann aus, und neue Preise kamen erst mit einem späteren Lauf.
- Datensammler: Ein dynamischer Feed mit vielen wartenden Paketen hält den Lauf nicht mehr auf. Tesla schickt jede Statusmeldung als eigenes Paket; der Sammler holte davon bei jedem Lauf bis zu 300 nacheinander ab, das dauerte 10 bis 20 Minuten. Jetzt bekommt jeder dynamische Feed höchstens 3 Minuten, der nächste Lauf liest dort weiter. Neue Preise sind dadurch früher online. `diag.json` nennt je dynamischem Feed, wie viele Pakete der Lauf abholte (`packages`) und ob er beim neuesten ankam (`caught_up`).
- Datensammler: Liefert ein dynamischer Feed Statusmeldungen, aber keine Preise (derzeit Tesla und Qwello), nennt die Warnung im Protokoll jetzt, welche Felder die Statusmeldungen tragen und wie viele Preisaktualisierungen ohne Preis darin stehen. Dieselben Angaben stehen in `diag.json` (`status_fields`, `rate_updates`, `rate_updates_without_price`) – nur Feldnamen und Zähler, keine Werte.
- README und Startseite beschreiben die Installation über den Marketplace, den Home Assistant seit 2026.11 anstelle von HACS mitbringt. Bestehende Installationen über HACS laufen dort ohne Zutun weiter.
- Web-App: Das Suchfeld zeigt beim Tastaturfokus den üblichen Fokusring statt nur einer anderen Rahmenfarbe.
- Web-App: Schlägt das Laden der Preise fehl, steht neben dem Hinweis ein Knopf „Erneut versuchen“ – kein Neuladen der Seite mehr nötig. Das gilt für die Preise am Ort und für die Grunddaten beim Start.

## 0.9.3

- **Keine leere Anzeige mehr nach einer Fahrt.** Folgt die Suche einem Auto oder einer Person, behält der stündliche Abruf nur die Kacheln rund um den aktuellen Standort. Kam das Auto danach in ein früheres Gebiet zurück, fragte Ladekrone dessen Kacheln mit dem alten ETag an; der Server antwortete „unverändert“, und die Kacheln blieben leer – keine Stationen, kein Preis, bis neue Daten erschienen oder die Integration neu geladen wurde. Jetzt fragt Ladekrone nur dann „unverändert?“, wenn der Inhalt noch im Speicher liegt, und vergisst die ETags verworfener Kacheln. Die Web-App war nicht betroffen.

## 0.9.2

- **Aktuellere Preise.** Der Datensammler läuft jetzt stündlich statt alle 6 Stunden, und Home Assistant sieht stündlich nach neuen Daten statt alle 6 Stunden. Ohne neue Daten kostet das nur eine kurze Anfrage.
- **Web-App übersichtlicher.** Die Filter klappen hinter einen Knopf „Filter“, der zeigt, wie viele gesetzt sind; der günstigste Preis steht dadurch am Handy gleich oben. Jede Zeile der Liste zeigt jetzt Straße und Ort sowie Entfernung, Leistung und Stromart, und ein Pfeil zeigt, dass sie sich aufklappen lässt. Neu ist die Rangfolge „Nach Entfernung“ für die nächste Station.
- **Preise auf einen Blick.** In der Web-App zeigt ein Zeichen vor jedem Preis, ob er im Vergleich zum Umkreis günstig, mittel oder teuer ist (je ein Drittel der Spanne). Form und Legende sagen dasselbe wie die Farbe.
- **Karte in Home Assistant.** Jede Zeile der Liste zeigt jetzt Entfernung, Leistung und Stromart und darunter Straße und Ort; ein Pfeil zeigt, dass sie sich aufklappen lässt.
- Web-App: Gemerkte Orte stehen auf der Startseite als große Knöpfe mit Überschrift.
- Web-App: Nach einer Aktualisierung können sich alte und neue Dateien der App nicht mehr mischen. Skripte und Stil werden mit ihrer Version geladen, und der Speicher für die Offline-Nutzung hält je Version einen vollständigen Satz.
- **Web-App auf Englisch.** Die Web-App richtet sich nach der Sprache des Browsers: Deutsch für deutsche Einstellungen, sonst Englisch. Unten auf der Seite lässt sich die Sprache wechseln; die Wahl bleibt auf dem Gerät gespeichert. Die Datenschutzseite gibt es ebenfalls auf Englisch.
- **Karte in der Web-App.** „Karte“ zeigt die Stationen mit ihren Preisen auf einer Karte, der günstigste Preis ist hervorgehoben; ein Tipp auf einen Preis öffnet Ladenetz, Leistung und „Route starten“. Die Karte lädt erst auf Wunsch. Die Kartendaten kommen vom kostenlosen Dienst OpenFreeMap (ohne Konto, ohne Cookies); ohne die Karte geht weiterhin nichts an fremde Dienste.

## 0.9.1

- **Ein Standort, ein Eintrag.** Manche Ladenetze melden jede Säule als eigene Station; derselbe Standort stand dann mehrfach untereinander. Gleiches Ladenetz, gleiche Adresse, gleiche Stromart und gleicher Preis erscheinen jetzt als ein Angebot mit der höchsten Leistung und allen Ladepunkten, in Karte, Sensor und Web-App. Die Zahl der Stationen und der Durchschnittspreis ändern sich dadurch nicht. Zusammengefasste Angebote tragen das Attribut `stations`.

## 0.9.0

- **Echte Ladekosten.** Neue Option „Typische Ladung“ (kWh): Die Rangfolge richtet sich dann nach dem, was diese Ladung kostet – Energie, Startgebühr und Zeitgebühr – statt nur nach dem kWh-Preis. Die Angebote tragen dazu `total_cost` und `effective_price`. Die Ladedauer für die Zeitgebühr wird aus der Leistung des Ladepunkts geschätzt.
- **Binärsensor „Jetzt günstig“.** Mit der neuen Option „Preisgrenze“ ist er an, solange der günstigste Preis höchstens so hoch ist. Ohne Preisgrenze ist er an, solange es in den nächsten 24 Stunden nicht günstiger wird.
- **Preisverlauf.** Der Datensammler merkt sich ab jetzt, wann sich der reguläre Preis einer Station ändert. Karte und Sensor zeigen die letzte Änderung („Seit 03.11. um 5 ct teurer“, Attribute `previous_price` und `price_since`). Der Verlauf beginnt mit dieser Version; frühere Änderungen sind nicht bekannt.
- **Karte.** Zeigt die Kosten der typischen Ladung, wenn die Option gesetzt ist. Zwei neue Optionen im Editor: „Kompakt“ (nur Preis, Station und Route) und „Höchstens so viele weitere Stationen“.
- **Zwei Blueprints.** „Preisalarm“ benachrichtigt, sobald der Preis unter deine Grenze fällt. „Akku niedrig“ schickt die günstigste Station, wenn der Akku des Autos unter deine Grenze fällt. Beide stehen im README zum Importieren.
- **Web-App.** Rangfolge nach den Kosten einer Ladung (20 bis 80 kWh), letzte Preisänderung je Station, Orte merken, Suche als Link teilen. Bei Vertrags- und Abotarifen zeigt sie den Abstand zum Ad-hoc-Preis und mit deiner Grundgebühr, ab wie vielen kWh im Monat sich der Tarif lohnt.
- **Neuer Datenstand ohne Neuladen.** Bleibt die Web-App offen oder läuft sie installiert im Hintergrund, holt sie beim Zurückkehren spätestens nach 15 Minuten den aktuellen Datenstand. Bisher blieben bis zum Neuladen die Preise vom ersten Aufruf stehen, obwohl der Datensammler jetzt alle 6 Stunden neue liefert.
- **Tastaturfokus besser sichtbar.** Im hellen Design umranden Karte und Web-App das per Tastatur gewählte Element jetzt violett statt gold. Der goldene Rahmen hatte auf Weiß zu wenig Kontrast.

## 0.8.0

- **Alte Preise erkennbar.** Ein Preis gilt erst als veraltet (`price_freshness: stale`), wenn der Betreiber ihn seit mehr als 30 Tagen nicht neu gemeldet hat. Bisher lag die Grenze bei 48 Stunden; weil viele Betreiber einen Tarif nur bei einer Änderung neu melden, galt damit fast jeder Preis als veraltet. Karte und Web-App zeigen bei solchen Preisen das Datum der letzten Meldung („Preis vom 03.03.2026“), am günstigsten Angebot und in der Liste.
- **Ausführlichere Diagnosedaten in Home Assistant.** Die heruntergeladene Diagnose enthält jetzt die Integrationsversion, Alter des Datenstands, letzten Abruf und letzten Abrufversuch mit Fehlertext, Kacheln (veröffentlicht, benötigt, geladen, fehlend) und geladene Stationen sowie den Bericht des Datensammlers aus `diag.json`: welche Quellen geladen sind, welche ohne Abo, Zertifikat oder offene Lizenz fehlen, welche fehlschlagen und wie es um die dynamischen Feeds steht. Der Standort bleibt ausgeblendet; `diag.json` wird nur beim Herunterladen der Diagnose abgerufen.
- **Daten alle 6 Stunden.** Der Datensammler läuft viermal am Tag statt einmal. Neue und tageszeitabhängige Preise kommen dadurch schneller an.
- **Datensammler meldet Lücken.** Quellen ohne Mobilithek-Abo wurden bisher stillschweigend übersprungen; jetzt erscheinen sie als Warnung im Log, als Annotation und Tabelle in der Zusammenfassung des Workflows und in der Diagnose (`status: no_subscription`). Dasselbe gilt für dynamische Angebote ohne Abo und für dynamische Feeds, die Status, aber keine Preise liefern (`dynamic.status: no_prices`).
- Web-App: Der Hinweis „Ad-hoc-Preis · ohne Vertrag“ war seit 0.5.1 nicht wie vorgesehen gestaltet (ein Fehler im Stylesheet). Er erscheint jetzt klein und dezent unter dem Preis.
- Die Abschlusszeile nennt „X von Y Quellen geladen“, übersprungene und fehlerhafte Quellen sowie den Stand der dynamischen Feeds. `diag.json` enthält dazu einen Block `summary`.
- Fehlermeldungen von Quellen werden in den Hinweisen des Workflows maskiert, damit ein Zeilenumbruch im Fehlertext keinen weiteren Befehl auslösen kann.

## 0.7.0

- **Aktualität je Preis.** Jedes Angebot in den Sensor-Attributen trägt jetzt den Zeitstempel seines eigenen Tarifs (`price_updated`) statt nur des Gesamtdatensatzes, dazu das Alter in Stunden (`price_age_hours`) und eine Einstufung (`price_freshness`): `current` bis 48 Stunden, danach `stale`, ohne Zeitstempel `unknown`. Das gilt für die Angebotsliste und für „Später günstiger“.

## 0.6.0

- **Vertrag und Abo, wenn der Betreiber sie veröffentlicht.** Neben dem Ad-hoc-Preis behält Ladekrone weitere Tarife aus derselben Mobilithek-Meldung (DATEX `ratePolicy`, z. B. `contract` oder `subscription`). Im Suchgebiet und in der Web-App lässt sich so ein Tarif wählen. Wo der Betreiber ihn meldet, gilt er. Wo nicht, bleibt der Ad-hoc-Preis und ist weiter als solcher gekennzeichnet. Der eigene Vertragssatz einer Ladekarte steht in diesen Daten nicht.

## 0.5.1

- **Ad-hoc-Preis klar gekennzeichnet.** Web-App und Home-Assistant-Karte weisen direkt am angezeigten Preis darauf hin, dass es sich um einen Ad-hoc-Preis ohne Vertrag handelt. Preise mit Ladekarte oder Abo können abweichen.

## 0.5.0

- **Feiertagstarife.** Tarife, die an Feiertagen anders gelten (DATEX II `recurringSpecialDay`), werden jetzt ausgewertet, in der Integration, in der Karte und in der Web-App. Es zählen die gesetzlichen Feiertage des Bundeslands, in dem die Station steht, dazu „Tag vor“ und „Tag nach einem Feiertag“. Bisher galt eine Feiertagsregel nie, ein Feiertagspreis wurde also nie angezeigt und ein Werktagspreis auch an Feiertagen.
- Der Datensammler ordnet Stationen mit Feiertagstarif einem Bundesland zu (Landesgrenzen aus Natural Earth, gemeinfrei) und zählt in der Diagnose je Quelle, welche Sondertage in den Tarifen vorkommen (`special_days`).
- README: Der Hinweis zu XML-Angeboten ist korrigiert. Die Mobilithek sieht für AFIR-Angebote JSON vor, und alle abonnierten Angebote liefern es.

## 0.4.3

- **Karte zusätzlich als Dashboard-Ressource.** Ladekrone trägt die Karte selbst unter Einstellungen → Dashboards → Ressourcen ein und setzt dort nach jedem Update die neue Version. So lädt ein Dashboard die Karte auf demselben Weg wie Karten aus HACS, auch in Handy-Apps. Dashboards im YAML-Modus bleiben unberührt. Doppelte Einträge der Karte werden zusammengefasst.

## 0.4.2

- **Karte lädt zuverlässig, auch in der Handy-App.** Die Karte meldete sich manchmal an, bevor Home Assistant seine Oberfläche fertig geladen hatte. HA ersetzt dabei die Liste der Bausteine, und das Dashboard zeigte dann „Konfigurationsfehler“ (Custom element doesn't exist: ladekrone-card). Ob das passierte, hing vom Tempo ab, deshalb traf es vor allem Handys. Jetzt wartet die Karte, bis HA bereit ist.

## 0.4.1

- **Karte: Supercharger mit Ort.** Statt „Tesla, Inc.“ steht „Supercharger Willich“, in der Liste dann die Straße. Zeigt die Karte Supercharger-Preise, weist sie darauf hin, dass der Preis in der Tesla-App abweichen kann.
- Ein Release, das schon von Hand angelegt ist, lässt den Release-Workflow nicht mehr scheitern.

## 0.4.0

- **Dashboard-Karte im Look der Web-App**: `custom:ladekrone-card` zeigt den günstigsten Preis groß, Ladenetz, Adresse, Leistung, Ladepunkte, Gebühren und bis wann der Preis gilt, dazu „Route starten“, „Später günstiger“ und die weiteren Stationen zum Aufklappen. Mit den Schriften der App, hell und dunkel, Deutsch und Englisch. Die Karte kommt mit der Integration, ist im Karten-Dialog unter „Ladekrone“ zu finden und lässt sich dort ohne YAML einrichten.

## 0.3.2

- **Ladenetze aus Entität**: Die Liste „Nur diese Ladenetze“ kann zusätzlich aus dem Attribut `operators` einer Entität kommen, z. B. aus `sensor.ladecockpit_multipass` (Ladenetze, an denen Tesla MultiPass schon funktioniert hat). Kommt ein Ladenetz dazu, zählen sofort alle seine Stationen, ohne Neustart. Die zuletzt bekannte Liste übersteht Neustarts und kurze Ausfälle der Entität. Ist noch kein Ladenetz bekannt, wird keine Station vorgeschlagen.
- Namen aus der Liste werden wortweise verglichen: „Aral pulse“ findet auch „Aral AG“, „E.ON Drive“ auch „E.ON Drive Infrastructure GmbH“.
- Der Sensor „Ladestationen im Umkreis“ zeigt die aktuelle Liste im Attribut `networks`.

## 0.3.1

- **Durchschnittspreis**: neuer Sensor mit dem mittleren aktuellen Ad-hoc-Preis aller passenden Stationen im Umkreis, mit `stations`, `min_price` und `max_price`. Gut als Standardpreis, wenn der echte Preis einer Ladung fehlt.

## 0.3.0

- **Neuer Name: Ladekrone.** Ladekönig heißt jetzt Ladekrone, die Krone bleibt. Repository, Integration (`ladekrone`) und Datenseite sind umbenannt.
- **Web-App** unter uekala.github.io/ladekrone/app: günstigster Preis in der Nähe per Standort oder Ortssuche, „Später günstiger“ für die nächsten 24 Stunden, Filter, Route, offline nutzbar und installierbar. Rechnet mit derselben Logik wie die Integration.
- **Ortsverzeichnis** (`v1/places.json`): Postleitzahlen und Orte aus den Adressen der Stationen, für die Suche ohne fremden Dienst.
- Die Standard-Datenquelle wird in den Optionen nicht mehr festgeschrieben. So ziehen Einträge bei einem Umzug der Daten automatisch mit.
- **Umstieg:** In HACS das Repository `uekala/ladekrone` hinzufügen und Ladekrone installieren, die alte Integration Ladekönig entfernen und die Suchgebiete neu anlegen. Entitäts-IDs richten sich wie bisher nach dem Namen des Suchgebiets.

## 0.2.0

- **Günstigster Preis in 24 h**: neuer Sensor mit dem niedrigsten Preis der nächsten 24 Stunden im Umkreis, inklusive Zeitfenster (`from`, `until`).
- **Tageszeitpreise**: Jedes Angebot zeigt, bis wann sein Preis gilt (`until`) und welcher danach kommt (`next_price`).
- **Suche, die mitfährt**: Der Mittelpunkt kann einem `device_tracker`, einer `person` oder einer `zone` folgen. Fehlende Kacheln werden beim Ortswechsel nachgeladen.
- **Betreibernamen**: Wo eine Quelle nur die Betreiber-ID meldet (z. B. `DE*EWE`), steht jetzt der Firmenname. Betrifft über 11.000 Stationen.
- **Dynamische AFIR-Preise**: Der Datensammler liest Preisaktualisierungen aus den dynamischen Angeboten.
- **Logo** für Home Assistant ab 2026.3.
- **Neue Datenseite**: freundlich gestaltet, mit einer Punktkarte Deutschlands aus den echten Daten, hellem und dunklem Modus und gut lesbarer Schrift (Atkinson Hyperlegible). Sie zeigt auch abonnierte Quellen ohne Preise und verlinkt eine Diagnose je Quelle.
- **Sprache**: „Ladenetze“ statt „Betreiber“ in Einrichtung, Datenseite und README.
- Die Vorschau auf 24 Stunden läuft außerhalb der Ereignisschleife und wird nur einmal pro Viertelstunde neu berechnet.

## 0.1.0

- Erste Version: günstigster Ad-hoc-Preis im Umkreis, Filter, mehrere Suchgebiete, Datensammler mit GitHub Pages.
