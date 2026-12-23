# Home Photo Manager (HPM)

Un'app desktop per organizzare e sfogliare le foto in locale, in stile Google Foto o Foto di Apple, senza cloud. Funziona su Windows e macOS.

## Funzioni

**Organizza**
- Scegli la cartella da cui prendere le foto (con o senza sottocartelle) e quella di destinazione.
- La data di scatto viene presa, in ordine, da: EXIF (JPEG/HEIC/PNG), metadati dei video (`com.apple.quicktime.creationdate`, poi `mvhd`), data nel nome del file (`IMG_20230512_…`, `IMG-20230512-WA…`) e infine dalla data del file.
- Modelli per le sottocartelle e per i nomi dei file, con i segnaposto `{anno}` `{mese}` `{mese_nome}` `{giorno}` `{ora}` `{minuto}` `{secondo}` `{nome}` `{n}`. Il default `{anno}/{mese_nome}` + `{mese_nome}_{anno}` dà gli stessi nomi del vecchio script.
- Si può organizzare anche per **etichetta**: `{anno}/{etichetta}` oppure `{anno}/{mese_nome}/{etichetta}`. Le foto senza etichetta vanno in una cartella a scelta (default `Senza etichetta`). Una foto con più etichette va solo nella cartella della prima etichetta inserita, senza copie che occupano spazio, e nella Libreria compare sotto tutte le sue etichette. Prima di organizzare puoi etichettare le foto dell'origine con *Etichetta le foto da organizzare…*.
- I file si possono spostare o copiare. Nessun file viene mai sovrascritto.
- I doppioni vengono cercati: sia i file identici sia le foto simili (hash percettivo), anche confrontandoli con quelle già nella destinazione. Per ogni gruppo scegli con le spunte quali tenere, anche più di una. Quelle non tenute restano dove sono oppure finiscono nel Cestino.

**Libreria**
- **Cartelle**: naviga cartelle e sottocartelle, con copertina e conteggio.
- **Raccolta**: tutte le foto dalla più recente. Mentre scorri, in alto a destra compare il mese e l'anno della foto in alto a sinistra.
- **Per data**: albero anni → mesi.
- **Etichette**: elenco delle etichette con il conteggio. Con Ctrl/⌘ + clic vedi le foto che le hanno tutte insieme; c'è anche la voce "Senza etichetta". Le etichette si possono rinominare (se il nome esiste già vengono unite) ed eliminare.
- Per **etichettare**, seleziona una o più foto e premi `T`, oppure usa il tasto destro. Funziona anche dal visualizzatore. Il campo si completa da solo con le etichette esistenti. Le etichette restano salvate nei dati dell'app e seguono i file quando HPM li sposta, copia o rinomina. Se sposti i file a mano, vengono ritrovati alla successiva apertura della libreria.
- Il visualizzatore a schermo intero ha frecce, zoom con la rotellina, trascinamento, `F` per lo schermo intero e riproduzione dei video. Le etichette stanno a destra della foto, in un pannello che si apre e si chiude dalla linguetta con il loro numero. C'è anche "Mostra nella cartella".
- All'avvio si riapre l'ultima cartella usata, compresa la sottocartella in *Cartelle*, e HPM segnala i file **nuovi o mancanti** dall'ultima apertura, con l'elenco (le foto private non compaiono). Se la cartella è su un disco scollegato, collegalo e premi *Aggiorna*: etichette e volti restano salvati. *Analizza le nuove* cerca i volti solo nelle foto aggiunte.
- Le miniature e le date vengono salvate in cache, quindi le aperture successive sono immediate.

**Persone (riconoscimento dei volti)**
- *Analizza la libreria* cerca i volti nelle foto, solo in quelle nuove o modificate. Se in Organizza attivi *Riconosci i volti*, l'analisi parte prima di organizzare.
- I volti trovati finiscono in **Da identificare**: i nomi li dai sempre tu, e la foto riceve l'etichetta della persona. Solo in Organizza i volti delle persone già note vengono associati da soli, perché le loro etichette servano a scegliere le cartelle. I volti sono raggruppati per somiglianza (la stessa persona può comparire in più gruppi: dai a tutti lo stesso nome). Per ogni gruppo dai un nome oppure lo ignori (un volto ignorato non viene più proposto).
- Se il nome esiste già, puoi unire i volti a quella persona oppure crearne una nuova con lo stesso nome, etichettata `nome_1`, `nome_2`…
- Dalla scheda di una persona puoi rinominarla, unirla a un'altra, eliminarla, togliere o spostare volti sbagliati e scegliere la copertina.
- *Annulla ultima azione* (Ctrl/⌘+Z) rimette volti, persone ed etichette com'erano prima dell'ultima azione: nome assegnato, volti ignorati, tolti o spostati, persona rinominata, unita o eliminata, copertina. Vale solo per l'ultima e finché HPM resta aperto; se intanto sposti, elimini o copi foto non è più disponibile.
- Se sposti o rinomini le foto fuori da HPM, alla successiva apertura della libreria i volti le seguono con i nomi già dati. Se le elimini, i volti restano finché non premi *Togli i loro volti…* nell'avviso che compare in Persone.
- **Privacy**: tutto avviene sul computer. I modelli OpenCV (YuNet per trovare i volti, SFace per riconoscerli) sono inclusi nell'app e non usano la rete. Volti e impronte restano in un database locale nei dati dell'app; *Cancella dati dei volti…* li elimina tutti.

## Sviluppo

```bash
python -m venv .venv
.venv/Scripts/python tools/install_deps.py   # macOS: .venv/bin/python tools/install_deps.py
python tools/fetch_models.py   # modelli dei volti (una volta sola, ~39 MB)
python main.py
python -m pytest -q
```

## Build

- **Windows**: `python tools/build.py` → `dist/HomePhotoManager.exe`
- **macOS**: `python tools/build.py` (va eseguito su un Mac) → `dist/HomePhotoManager-<versione>-<arch>.dmg`
  - L'app funziona su **macOS 12 Monterey o successivo** (`MIN_MACOS` in `hpm/__init__.py`). Le versioni delle dipendenze sono fissate in `requirements.txt` e `tools/install_deps.py` scarica i pacchetti compilati per quel macOS: la build si ferma se una libreria richiede un macOS più recente.
  - Anche Python deve essere compilato per un macOS vecchio: quello di Homebrew no (la build si ferma). Usa python.org oppure python-build-standalone (`cpython-3.12-*-apple-darwin-install_only`).
  - Per il dmg Intel su un Mac Apple Silicon: crea un venv con un Python x86_64 e lancia tutto con `arch -x86_64` (es. `arch -x86_64 .venv-x86/bin/python tools/build.py`).
- **Versione**: viene dal tag git `vX.Y.Z` (es. `git tag v1.1.0`); senza tag resta quella di `hpm/__init__.py`. L'app controlla una volta al giorno se su GitHub c'è una release più recente (si disattiva in *Preferenze*). Su Mac la scarica, ne verifica lo SHA-256 dichiarato da GitHub, la mette al posto di quella in uso quando l'app si chiude e la riapre; su Windows apre la pagina della release. Per pubblicare una nuova versione: `git tag vX.Y.Z && git push origin vX.Y.Z`.
- **Entrambi da GitHub**: il workflow `.github/workflows/build.yml` crea l'exe e i dmg (Apple Silicon e Intel). Parte da *Actions → Build → Run workflow*, oppure quando pubblichi un tag `v*`, e in quel caso allega i file alla release.

L'app non è firmata. Al primo avvio:
- su macOS: clic destro sull'app → *Apri*, oppure `xattr -dr com.apple.quarantine "/Applications/Home Photo Manager.app"`;
- su Windows: SmartScreen → *Ulteriori informazioni* → *Esegui comunque*.

Per verificare un'app già impacchettata: `HomePhotoManager --selftest=report.txt foto.heic video.mov`
