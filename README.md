# Home Photo Manager (HPM)

A desktop app to organize and browse your photos locally, in the style of Google Photos or Apple Photos, without the cloud. It runs on Windows and macOS, in English and Italian.

## Features

**Home**
- The page shown at startup: the photos taken **on this day** in the past years, divided by year, those of the days **around** it and some of your **Favorites**, different every day. Private photos are not shown. If there is nothing on this day, the closest days are shown.
- *Slideshow* shows the photos full screen, one every five seconds; videos play to the end. Space pauses it, the arrows move, Esc closes. It is also in the viewer (`S`).
- In *File → Settings → General* you can choose to start from the Library instead.

**Map**
- A page of its own: the photos and videos of the library that have a GPS position, grouped when they are close, with the name of the nearest city. A click on a group shows its photos, a double click zooms in. The positions are read the first time you open the map, then only for new or modified files. Private photos are not shown.
- In the viewer, *Map* (`M`) shows where the open photo was taken.
- The map is bundled with the app and deliberately simple (borders, coasts, lakes, main cities): it works without a network and no position leaves the computer.
- **Online map**, off by default: *File → Settings → Map* turns on the [OpenStreetMap](https://www.openstreetmap.org/copyright) one, with streets and place names. HPM warns first about what is sent: the areas of the map you look at (so where the photos were taken, the more precisely the more you zoom in), your IP address and the name and version of the app; never photos, names, people or tags. Turning it off deletes the areas kept on the computer.

**Organize**
- Choose the folder to take the photos from (with or without subfolders) and the destination folder.
- The shooting date is taken, in this order, from: EXIF (JPEG/HEIC/PNG), video metadata (`com.apple.quicktime.creationdate`, then `mvhd`), the date in the file name (`IMG_20230512_…`, `IMG-20230512-WA…`) and finally the file date.
- Templates for subfolders and file names, with the placeholders `{year}` `{month}` `{month_name}` `{day}` `{hour}` `{minute}` `{second}` `{name}` `{tag}` `{n}`. The default is `{year}/{month_name}` + `{month_name}_{year}`. The Italian placeholders (`{anno}`, `{mese}`, `{mese_nome}`…) work too, whatever the language of the app. Month names are written in the language of the app.
- You can also organize by **tag**: `{year}/{tag}` or `{year}/{month_name}/{tag}`. Photos without tags go in a folder of your choice (default `Untagged`). A photo with several tags only goes in the folder of the first tag added, with no copies taking up space, and in the Library it appears under all its tags. Before organizing you can tag the source photos with *Tag the photos to organize…*.
- Files can be moved or copied. No file is ever overwritten. Before starting, a summary shows how many photos and videos there are, their size, the folders to be created and whether there is enough free space.
- Long tasks (here, in the Library, in People, in Duplicates, in To discard and in Import) show the time left.
- Duplicates are searched for: both identical files and similar photos (perceptual hash), also comparing them with those already in the destination. For each group you tick the ones to keep, even more than one. Those not kept stay where they are or go to the trash.
- *Undo the last organization…* puts the files back where they were, with their previous names, even after closing HPM; tags and faces follow them. If the files had been copied, the copies go to the trash. Files modified or moved in the meantime, or whose previous place is taken, are left alone and listed in the report. The folders created are removed only if empty; duplicates sent to the trash don't come back by themselves.

**Library**
- **Folders**: browse folders and subfolders, with cover and count.
- **All photos**: every photo, most recent first. While you scroll, the month and year of the photo at the top left appear at the top right.
- **By date**: a tree of years → months.
- **Tags**: list of tags with their count. Ctrl/⌘ + click shows the photos that have all of them; there is also an "Untagged" entry. Tags can be renamed (if the name already exists they are merged) and deleted.
- To **tag**, select one or more photos and press `T`, or right-click. It works from the viewer too. The field completes itself with the existing tags. Tags are saved in the app data and follow the files when HPM moves, copies or renames them. If you move files by hand, they are found again the next time the library is opened.
- **Albums**: collections of photos with a name and an order. The files stay where they are, and the albums follow them when they are moved, like tags. Select some photos and choose *Album…*; inside an album, drag them to change the order. *Export album…* creates a new folder or a `.zip` file, numbering the files to keep the order.
- **Export…** creates copies of the selected photos in a folder, without touching the originals: in the same format or in JPEG, PNG, WebP, TIFF or HEIC, at the original size or smaller, with or without the GPS position. The shooting date is kept and nothing is overwritten. Videos and animated images are copied as they are: if a video contains the position, it stays.
- **Private photos**: *Move to private* puts them in the library's `private` folder. They no longer appear in the general views or in People: you only see them by opening that folder in *Folders*. They stay hidden also when you open a folder above the library.
- The full-screen viewer has arrows, wheel zoom, dragging, `F` for full screen and video playback. Tags are on the right of the photo, in a panel that opens and closes from the tab showing how many there are. There is also "Show in folder".
- At startup the last folder used is opened again, including the subfolder in *Folders*, and HPM reports the files that are **new or missing** since the last opening, with the list (private photos are not included). If the folder is on a disconnected drive, connect it and press *Refresh*: tags and faces are kept. *Analyze the new ones* looks for faces only in the added photos.
- **Search** (Ctrl/⌘+F) by name, folder, date, tag and person together, e.g. `Anna August 2023 sea`: with more words, all of them must be found. Dates can be written as `2023`, `August`, `August 2023`, `12 August`, `12/08/2023`; capital letters and accents don't matter. The existing tags and people are suggested while typing. *Esc* goes back to the view of before. Private photos are not found.
- Thumbnails, dates and positions are cached, so later openings are immediate.

**Duplicates**
- *Look for duplicates* checks a folder (the library, if you don't choose another one) without organizing anything. Identical files and similar photos are shown in groups: you tick the ones to keep and, after a confirmation, the others go to the trash. Their tags are added to the photos kept in the same group. Private photos are left out, unless you choose that folder.

**To discard**
- Looks for **blurry or shaken photos** and **screenshots** in a folder (the library, if you don't choose another one). They are shown in two separate lists, with nothing selected: a click chooses the ones to throw away, a double click shows them large. After a confirmation they go to the trash.
- A photo is judged by its sharpest area, so a background out of focus on purpose doesn't matter; skies, walls and dark photos, where nothing can be said, are not suggested. You can choose how blurry a photo must be.
- Screenshots are recognized by their name, by what the phone writes in them or by the size of a screen without camera data.
- *Keep the selected ones* remembers your choice: those photos are not suggested again, even if you rename or move them. Favorites and private photos are left out.

**Import**
- Connect an SD card or a USB stick: HPM recognizes it (a notice appears at the bottom right for those of cameras) and shows only the photos and videos **not imported yet**, already selected. A click leaves out the ones you don't want.
- They are always copied, never moved, with the folders and names chosen in Organize: nothing on the card is changed or deleted.
- The files already in the library are recognized by their content, even with another name; those imported once are not suggested again, even if you deleted them.
- If the card is taken out during the copy no file is left halfway: connect it again and look for the new photos to go on.
- RAW files and the other formats that HPM can't open are not imported: it says how many there are, so that you don't erase them. To import from a phone, copy its photos to a folder first and choose *Another folder…*.

**People (face recognition)**
- *Analyze the library* looks for faces in the photos, only in the new or modified ones. If you turn on *Recognize faces* in Organize, the analysis runs before organizing.
- The faces found go in **To identify**: you always give the names, and the photo gets the person's tag. Only in Organize are the faces of known people linked automatically, so that their tags can be used to choose the folders. Faces are grouped by similarity (the same person can appear in several groups: give them all the same name). You name each group or ignore it (an ignored face is not suggested again): all its faces are selected, and a click leaves out the wrong ones. To ignore more groups at once, select them and right click.
- If the name already exists, you can merge the faces with that person or create a new one with the same name, tagged `name_1`, `name_2`…
- From a person's page you can rename them, merge them with someone else, delete them, remove or move wrong faces and choose the cover.
- *Undo last action* (Ctrl/⌘+Z) puts faces, people and tags back as they were before the last action: name assigned, faces ignored, removed or moved, person renamed, merged or deleted, cover. It only covers the last one, for as long as HPM stays open; if you move, delete or copy photos in the meantime it is no longer available.
- If you move or rename photos outside HPM, the next time the library is opened their faces follow them, with the names already given. If you delete them, the faces stay until you press *Remove their faces…* in the notice that appears in People.
- **Privacy**: everything happens on your computer. The OpenCV models (YuNet to find faces, SFace to recognize them) are bundled with the app and don't use the network. Faces and embeddings stay in a local database in the app data; *Delete face data…* deletes them all.

**Backup**
- In *File → Settings → Backup* choose a folder: once a week, while it is open, HPM saves tags, Favorites, albums, people, faces and settings there in a single file (the photos are not included) and keeps the last 5. *Back up now* makes one at any time. If the folder can't be reached HPM says so and tries again every hour.
- *Restore a backup…* also works on another computer: if the photos are in another folder you choose it, and tags and faces are linked to them again. A copy of the data being replaced is kept.
- The file contains names and face data: keep it where only you can read it.

**Language**
- The app asks for the language, English or Italian, the first time it starts. You can change it at any time from *File → Language* or from the settings: the window is reopened in the new language, with the same library, tags and settings.
- A simple illustrated guide is available in Italian: [`docs/Guida semplice HPM.pdf`](docs/Guida%20semplice%20HPM.pdf).

## Crash reports

If the app closes unexpectedly, the next time it opens it says so and saves a report in the `crash_log` folder of the library (in the app data if the library can't be reached). *Help → Crash reports…* opens that folder. Errors that don't close the app are saved there too (`error-….txt`), and only the last 20 reports are kept.

A report has the version, the system, the last operations and the point of the code: no names of photos, folders, tags or people. Nothing is sent: you choose whether to send the file.

## Development

```bash
python -m venv .venv
.venv/Scripts/python tools/install_deps.py   # macOS: .venv/bin/python tools/install_deps.py
python tools/fetch_models.py   # face models (only once, ~39 MB)
python main.py
python -m pytest -q
```

The map data (`assets/map.npz`) come from [Natural Earth](https://www.naturalearthdata.com/), public domain; `tools/make_map.py` prepares them again.

Texts are written in English in the code, inside `tr("…")` (or `trn(n, "1 …", "{n} …")` for plurals). The Italian ones are in `hpm/locales/it.py`, with the English text as key: a test fails if a translation is missing or no longer used.

## Build

- **Windows**: `python tools/build.py` → `dist/HomePhotoManager.exe`
- **macOS**: `python tools/build.py` (it must run on a Mac) → `dist/HomePhotoManager-<version>-<arch>.dmg`
  - The app runs on **macOS 12 Monterey or later** (`MIN_MACOS` in `hpm/__init__.py`). Dependency versions are pinned in `requirements.txt` and `tools/install_deps.py` downloads the packages compiled for that macOS: the build stops if a library needs a more recent macOS.
  - Python must be compiled for an old macOS too: Homebrew's isn't (the build stops). Use python.org or python-build-standalone (`cpython-3.12-*-apple-darwin-install_only`).
  - For the Intel dmg on an Apple Silicon Mac: create a venv with an x86_64 Python and run everything with `arch -x86_64` (e.g. `arch -x86_64 .venv-x86/bin/python tools/build.py`).
- **Version**: when a git tag `vX.Y.Z` starts the build, it is that of the tag; otherwise it is the higher between the last tag and the one in `hpm/__init__.py`. At every start the app checks whether GitHub has a more recent release (it can be turned off in *Settings*). If there is one, it offers to download it, verifies it against the SHA-256 declared by GitHub, puts it in place of the one in use when the app closes and opens it again (Windows and macOS). To publish a new version: `git tag vX.Y.Z && git push origin vX.Y.Z`.
- **Both from GitHub**: the workflow `.github/workflows/build.yml` creates the exe and the dmgs (Apple Silicon and Intel). It starts from *Actions → Build → Run workflow*, or when you push a `v*` tag, in which case it attaches the files to the release. If a tag build can't finish because GitHub has no Mac available, *Actions → Publish built files* publishes the release with the files of earlier builds of the same commit.

The app is not signed. The first time you start it:
- on macOS: right-click the app → *Open*, or `xattr -dr com.apple.quarantine "/Applications/Home Photo Manager.app"`;
- on Windows: SmartScreen → *More info* → *Run anyway*.

To check an app that is already packaged: `HomePhotoManager --selftest=report.txt photo.heic video.mov`
