# Home Photo Manager (HPM)

Un'app desktop per organizzare e sfogliare le foto in locale, in stile Google Foto o Foto di Apple, senza cloud. Funziona su Windows e macOS.

## Funzioni

**Organizza**
- Scegli la cartella da cui prendere le foto (con o senza sottocartelle) e quella di destinazione.
- La data di scatto viene presa, in ordine, da: EXIF (JPEG/HEIC/PNG), metadati dei video (`com.apple.quicktime.creationdate`, poi `mvhd`), data nel nome del file (`IMG_20230512_…`, `IMG-20230512-WA…`) e infine dalla data del file.
- Modelli per le sottocartelle e per i nomi dei file, con i segnaposto `{anno}` `{mese}` `{mese_nome}` `{giorno}` `{ora}` `{minuto}` `{secondo}` `{nome}` `{n}`. Il default `{anno}/{mese_nome}` + `{mese_nome}_{anno}` dà gli stessi nomi del vecchio script.
- I file si possono spostare o copiare. Nessun file viene mai sovrascritto.
- I doppioni vengono cercati: sia i file identici sia le foto simili (hash percettivo), anche confrontandoli con quelle già nella destinazione. Per ogni gruppo scegli con le spunte quali tenere, anche più di una. Quelle non tenute restano dove sono oppure finiscono nel Cestino.

**Libreria**
- **Cartelle**: naviga cartelle e sottocartelle, con copertina e conteggio.
- **Raccolta**: tutte le foto dalla più recente. Mentre scorri, in alto a destra compare il mese e l'anno della foto in alto a sinistra.
- **Per data**: albero anni → mesi.
- Il visualizzatore a schermo intero ha frecce, zoom con la rotellina, trascinamento, `F` per lo schermo intero e riproduzione dei video. C'è anche "Mostra nella cartella".
- Le miniature e le date vengono salvate in cache, quindi le aperture successive sono immediate.

## Sviluppo

```bash
python -m venv .venv
.venv/Scripts/pip install -r requirements-dev.txt   # macOS: .venv/bin/pip
python main.py
python -m pytest -q
```

## Build

- **Windows**: `python tools/build.py` → `dist/HomePhotoManager.exe`
- **macOS**: `python tools/build.py` (va eseguito su un Mac) → `dist/HomePhotoManager-<versione>-<arch>.dmg`
- **Entrambi da GitHub**: il workflow `.github/workflows/build.yml` crea l'exe e i dmg (Apple Silicon e Intel). Parte da *Actions → Build → Run workflow*, oppure quando pubblichi un tag `v*`, e in quel caso allega i file alla release.

L'app non è firmata. Al primo avvio:
- su macOS: clic destro sull'app → *Apri*, oppure `xattr -dr com.apple.quarantine "/Applications/Home Photo Manager.app"`;
- su Windows: SmartScreen → *Ulteriori informazioni* → *Esegui comunque*.

Per verificare un'app già impacchettata: `HomePhotoManager --selftest=report.txt foto.heic video.mov`
