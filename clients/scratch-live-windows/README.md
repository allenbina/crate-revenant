# Crate Revenant for Scratch Live (Windows)

A keyboard-driven library window that sits over Scratch Live's library and loads tracks
onto its decks. Scratch Live 2.5 has no scripting API, so loading is done by performing a
real drag and drop onto the deck, driven by the app itself.

## Run

```powershell
.\Crate-Revenant.ps1
```

This creates `.venv` on first run and connects to `$env:CRATE_REVENANT_SERVER` (default `http://127.0.0.1:8080`). Set
`CRATE_REVENANT_TOKEN` in your environment if the server uses an API token. Or run
`.venv\Scripts\python.exe companion.py --server http://host:port` yourself.

Open Scratch Live first and enable **Lock Playing Deck** in Setup > Playback so a load can
never replace a playing deck. The window snaps itself over the library on launch. Press **F2**
to snap it again.

## Keys

| Key | Action |
| --- | --- |
| Tab | Switch between playlists and tracks |
| Up / Down | Move through the list |
| Right | Open a source, or enter a playlist's tracks |
| Left | Collapse a source, or return from tracks to playlists |
| Shift+Left / Shift+Right | Download and load onto the left / right deck |
| Enter | Download only |
| `/` or Ctrl+F | Search. Return runs it and jumps to the results |
| Esc | Leave search and go back to the previous playlist |
| F2 / F5 | Snap over the library / reconnect |

## How loading works

The track downloads to `%LOCALAPPDATA%\Crate Revenant\Scratch Live Companion\Downloads`
at a stable path, so Scratch Live keeps its cues for it. Then the app presses on the selected
row, drags to the deck's title strip (positions are fractions of Scratch Live's window) and drops.
It refuses to drag if the deck, or this window, is covered. Your mouse position is restored afterward.
Dropped files also appear in Scratch Live's library. If a different Scratch Live layout puts
the decks elsewhere, pass `--left x,y --right x,y` as fractions of its window.

