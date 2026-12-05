# OneCommand — Schnellstart

Von der Installation bis zum ersten fertigen Projekt. Diese Seite reicht für den Einstieg; die
[README](../README.md) (englisch) beschreibt jede Funktion im Detail.

## 1. Was du brauchst

| Was | Wofür | Prüfen mit |
|---|---|---|
| Claude Code | führt den Build aus | `claude --version` |
| Node.js 24 (mindestens 22) | baut und testet die erzeugte App | `node --version` |
| python3 und rsync | Installation und Prüf-Skripte | `python3 --version` |
| Docker (optional) | Datenbank für Apps mit PostgreSQL | `docker info` |
| Codex CLI (optional) | zweiter Agent fürs Backend; ohne ihn baut Claude allein | `codex --version` |

## 2. Installieren

```bash
git clone https://github.com/rqd6f4g6zn-bit/OneCommand.git ~/OneCommand
cd ~/OneCommand
./install.sh
```

Danach Claude Code neu starten und `/oc-doctor` ausführen. Der Befehl prüft die Installation und nennt
für jedes Problem den genauen Befehl zur Behebung. Updates kommen von selbst, bei jedem Start und stündlich.

## 3. Der erste Build

```text
/onecommand "Terminbuchung für eine Physiotherapie-Praxis mit Online-Buchung und Erinnerung per E-Mail"
```

Ein Satz genügt. Je genauer der Auftrag, desto weniger muss OneCommand annehmen. Nützlich sind: wer die
Software benutzt, was diese Personen damit tun, und was unbedingt enthalten sein muss. Annahmen stehen
später in der Spec (`.onecommand-spec.json`, Feld `assumptions`).

**Womit du rechnen kannst** (gemessen an zwei Benchmark-Builds, eine Notiz-App und ein CRM):

| | |
|---|---|
| Dauer | etwa 50 Minuten, große Projekte länger |
| Kosten | etwa 7 bis 10 US-Dollar an Modellnutzung pro Build |
| Rückfragen | höchstens eine (bei Websites: eigener Code oder WordPress), sonst läuft der Build durch |
| Ergebnis | ein Ordner `~/Desktop/<Projektname>` mit Code, Tests, Docker-Dateien und `ONECOMMAND-DELIVERY.md` |

## 4. Was während des Builds passiert

| Phase | Was entsteht |
|---|---|
| 1 Spec | Anforderungen und prüfbare Abnahmekriterien |
| 2 Build | Oberfläche und Backend, parallel |
| 3 Integration | E-Mail, Login-Anbieter, Docker, README |
| 4 Gate | Installation, Typen, Build, Tests im echten Browser, Rundgang durch alle Seiten, unabhängige Design-Prüfung |
| 5 Automationen | CI, Git-Hooks, Makefile |
| 6 Qualität | Sicherheit, Barrierefreiheit, Dark Mode, danach das Gate noch einmal |
| 7 Lernen | Erkenntnisse für spätere Builds |
| 8 Übergabe | Bericht mit dem Ergebnis jedes Kriteriums |

`/onecommand-status` zeigt jederzeit, in welcher Phase der Build steht.

## 5. Woran du ein fertiges Projekt erkennst

Am Ende steht ein Kasten. Nur zwei Fassungen sind möglich:

- **„✅ Build Complete · verified“**: Das Gate ist grün, alle Muss-Kriterien sind im Browser geprüft,
  die Screenshots sind durchgesehen und die Design-Prüfung ist bestanden.
- **„⚠️ Build finished · NOT VERIFIED“**: Etwas davon fehlt. Der Kasten nennt den Grund und den nächsten
  Schritt. Ein solches Projekt ist nicht fertig, auch wenn es startet.

So startest du das Ergebnis:

```bash
cd ~/Desktop/<Projektname>
npm install && npm run dev        # oder: docker compose up
```

Demo-Zugänge stehen in `ONECOMMAND-DELIVERY.md`.

## 6. Wenn etwas schiefgeht

| Was du siehst | Was es bedeutet | Was du tust |
|---|---|---|
| Der Build bricht ab (Fenster geschlossen, Rechner aus, Limit erreicht) | Der Stand ist nach jeder Phase im Projektordner gespeichert | Im Projektordner `/oc-resume` eingeben. Der Build macht bei der offenen Phase weiter |
| „NOT VERIFIED“ am Ende | Gate, Screenshot-Durchsicht oder Design-Prüfung sind nicht bestanden | `/oc-resume`; die Ursache steht oben in `.onecommand/gate/errors.txt` unter „WAS IST PASSIERT“ |
| `OC_ROOT=NOT_FOUND` | Claude Code findet das Plugin nicht | `./install.sh` erneut ausführen, Claude Code neu starten, `/oc-doctor` |
| „node_modules is missing“ | Eine Prüfstufe lief ohne Installation | Gate mit `--stage all` starten; im Build passiert das von selbst |
| „browser … not installed“ | Der Test-Browser passt nicht zur Playwright-Version | Das Gate korrigiert das selbst. Bleibt es rot: `npx playwright install chromium` |
| „database … not reachable“ | Die Datenbank läuft nicht | Docker starten, dann `/oc-resume` |
| „Tests do not prove their criterion“ | Tests waren grün, prüften aber nichts | Nichts tun: Der Build schreibt die Tests neu. Das Gate lässt solche Tests nicht mehr durch |
| Codex fehlt | Kein Fehler | Der Build läuft mit Claude allein. Mit `/codex:setup` richtest du Codex ein |
| Das Design gefällt nicht | Geschmack lässt sich nicht vollständig messen | In `.onecommand/design-review/review.md` stehen die Befunde. Für Feinschliff: `/emil <was verbessert werden soll>` |

Hilft nichts davon: `/oc-doctor` ausführen und die Ausgabe zusammen mit `.onecommand/gate/errors.txt`
weitergeben.

## 7. Die wichtigsten Befehle

| Befehl | Zweck |
|---|---|
| `/onecommand "<Auftrag>"` | ein Projekt bauen |
| `/oc-resume` | einen unterbrochenen Build fortsetzen (im Projektordner) |
| `/onecommand-status` | Stand des laufenden Builds |
| `/oc-doctor` | Installation prüfen |
| `/oc-skills [Thema]` | alle verfügbaren Skills durchsuchen |
| `/oc-update` | sofort aktualisieren |
