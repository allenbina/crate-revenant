# Agent handoff — On-demand DJ library for Mixxx and Scratch Live

## Goal

Build a shared backend that lets a DJ browse music on a remote server, choose a track, and load a **complete local audio file** into Mixxx or legacy Serato Scratch Live. Once loaded, the deck must be able to cue, loop, seek, and scratch through the track without relying on the network.

The first sources are **Navidrome and Plex**. Build the backend API independently so a browser, a Mixxx integration, and a legacy Mac companion can all use it. The Scratch Live target is an older Intel MacBook dedicated to Scratch Live and a Rane SL1. Confirm the exact macOS and Scratch Live versions before choosing the client build target.

**Fetch audio only after an explicit request.** Playlist browsing, scrolling, highlighting, and search fetch metadata only. There is no speculative preloading. The DJ chooses what to play next.

## 1. Backend server

Run the service on a modern machine, which can be separate from the DJ computer and the media server. A small Python service such as FastAPI is a reasonable starting point. Keep the provider credentials on the backend. Each client gets a configurable **server URL including port**, such as `http://<server>:8080`, and credentials for the backend if required. An example LAN address is illustrative. The actual address and transport depend on deployment and old-Mac compatibility.

Use a provider adapter for each source. The adapter lists playlists, reads playlist tracks in order, and retrieves the original audio where supported. Keep provider-specific IDs internally, and expose stable, opaque IDs to clients. The same track in two playlists should resolve to the same audio cache entry. If the underlying file changes, expose a new audio revision so the client can distinguish it from the old copy.

| Provider | Implementation |
|---|---|
| **Navidrome** | Start here. Use its Subsonic-compatible `getPlaylists`, `getPlaylist`, and `download` operations. Request the original file when the client supports its format. |
| **Plex** | Add an adapter for Plex music playlists, playlist items, and authorized media retrieval. Verify original-file access with the account and server in use. Keep Plex authentication and media paths behind the adapter. |
| **Spotify, later** | Use official OAuth and playlist metadata where the app has access. Match Spotify entries to audio available from Navidrome or Plex. Use identifiers where available and confirm the exact edit when the match is ambiguous. Show unmatched tracks as unavailable. Spotify’s public interfaces do not supply full track files for DJ decks. Treat direct deck playback as a separate partner-integration project. |
| **Other sources** | Add adapters for other servers, middleware, or a local folder if they can supply authorized audio. Clients should use the same API regardless of source. |

For a later Spotify integration, register one application and let each user authorize it through Spotify’s sign-in page. A server-side account link can keep the authorization available across client devices. Store refresh tokens securely and handle reauthorization. Spotify Soloist is an official playback option with its own key and pairing flow, but its control API does not supply deck-ready track files. DJ Sugar is an unofficial reference and is outside the proposed implementation path.

Provider references at the end of this section cover the supported APIs and limits. [Navidrome Subsonic API](https://www.navidrome.org/docs/developers/subsonic-api/) · [Plex Media Server API](https://developer.plex.tv/pms/) · [Spotify playlist items API](https://developer.spotify.com/documentation/web-api/reference/get-playlists-items) · [Spotify developer policy](https://developer.spotify.com/policy) · [Spotify Soloist](https://developer.spotify.com/documentation/soloist)

## 2. Proposed API contract

Use versioned HTTP JSON for browsing and an ordinary binary response for downloading audio. These are proposed route names for the first implementation.

| Endpoint | Response |
|---|---|
| `GET /api/v1/health` | Service and API version. Used by the client’s **Test connection** button. |
| `GET /api/v1/sources` | Configured source IDs, names, and capabilities. |
| `GET /api/v1/sources/{source_id}/playlists` | Playlist IDs, names, and track counts where available. |
| `GET /api/v1/sources/{source_id}/playlists/{playlist_id}/tracks` | Ordered track rows. Preserve duplicates and order. Paginate when needed. |
| `GET /api/v1/tracks/{track_id}` | Track metadata and audio availability. Useful when resolving a selection outside a playlist. |
| `GET /api/v1/tracks/{track_id}/audio` | Complete audio file for an explicit download. Return a suitable filename and content type, a length when known, and a revision or `ETag` when available. |
| `GET /api/v1/search?q=…` | Optional after playlist browsing works. Return the same track shape. |

The track record should include a stable track ID, source, title, artist, album, duration, and audio availability. Include artwork, format, file size, BPM, and key when known. **BPM and key are optional.** Mixxx can analyze the actual downloaded file for BPM, key, waveform, and beatgrid. The DJ app should retain ownership of cue points and beatgrid edits. Track tags and provider metadata are useful for browsing, but they should not override a corrected grid. [Mixxx analysis documentation](https://manual.mixxx.org/2.5/en/chapters/getting_started)

Where possible, pass through the original audio. If an exact Scratch Live build cannot play a format in the library, add a compatibility conversion only for that case and give the converted variant its own cache identity. The backend can relay the file from the provider as it reads it. The **client** waits until the entire download completes before exposing it to a deck. A second audio cache on the server is optional.

## 3. Client download and cache

On **Download** or **Load to Deck**, check for a completed local copy of that track revision. On a miss, download to a temporary file and move it to a predictable final path only after success. If the same track is requested twice while it is downloading, reuse the transfer. If it fails, show a retry and keep the currently playing deck untouched. Browsing should remain usable during a download.

| Setting | Behavior |
|---|---|
| **Session only** | Use a local working copy during the session and clear it after the DJ app is finished with it. |
| **Auto-delete after N days** | Make `N` user-configurable. Expire files based on last use so frequently played tracks stay available. |
| **Keep indefinitely** | Leave files in place until the user clears them. |

Use stable paths so re-fetching the same file can reconnect it to the DJ app’s library entry. Verify that behavior on the target builds before promising cue and loop recovery after eviction. A native Mixxx integration can see when a deck releases a file. A Scratch Live companion may not know what is loaded, so run cleanup at a safe session boundary, such as the next launch before Scratch Live opens. Keep browser downloads as a manual proof of concept. The companion or native client is responsible for automatic cache management.

## 4. Client options

### Shared browser proof of concept

Serve a simple playlist browser from the backend. Select a song and click **Download**, then use the completed file in either DJ app. This is the quickest way to validate the provider, API, network transfer, and local file compatibility together. Test the page in the legacy Mac’s actual browser. The browser workflow can use a plain HTML page and an ordinary download link.

### Mixxx

- **Companion workflow.** Use the browser or a desktop companion to obtain the local file, then drag it into a Mixxx deck. This works with stock Mixxx’s documented file-loading workflow.
- **Native workflow.** Add a **Remote Library** sidebar to a C++/Qt Mixxx fork. Model the browsing view after Mixxx’s existing `LibraryFeature` implementations. Add server settings, tracks and playlists, download progress, and **Load to Deck 1 / 2**. Once the download finishes, call Mixxx’s existing local-file loader. Keep network and disk work off the audio thread.
- **Effort.** Once the backend works, allow roughly **one to three weeks** for a first native Mixxx integration on one platform. The scope is browsing and file handoff. Cross-platform packaging and integration into upstream Mixxx are separate work.

[Mixxx file loading](https://manual.mixxx.org/2.5/en/chapters/library) · [Mixxx library developer guide](https://github.com/mixxxdj/mixxx/wiki/Developer-Guide-Library)

### Scratch Live on the old MacBook

- **Verify the handoff first.** Drag a known-good local MP3 from Finder directly onto an idle Scratch Live deck. If it loads, check that both decks accept the gesture. The SL1 manual documents Finder-to-library drops and library-to-deck loading. The direct Finder-to-deck drop remains unverified on the target Mac.
- **Build a small floating companion.** Use Objective-C/AppKit targeting the verified macOS version. Keep Python and the provider integrations on the modern server. The Mac app needs a server URL setting, a playlist and track list, a download action, a local cache, and drag-and-drop.
- **Use real local file drags.** Once the file is ready, drag its local path or file URL using the AppKit pasteboard formats accepted by the installed Scratch Live build. If direct deck drops work, drag to the intended deck. Otherwise, drop into the Scratch Live library and use its deck-load controls. Verify the fallback on the actual machine.
- **Keep deeper integration optional.** The initial design works alongside Scratch Live using its existing file-loading behavior. Decompiling it or simulating clicks is unnecessary for this first path. An automatic **Load to Deck** button would need separate investigation if manual drag-and-drop proves insufficient.
- **Effort.** The companion’s scope is small. The main uncertainty is getting a compatible build and confirming the drop behavior on the actual Mac. Identify the OS, architecture, Scratch Live build, and available toolchain before committing to an estimate.

[Scratch Live 2.5 SL1 manual](https://www.ranecommercial.com/legacy/pdf/old/sl1manual250.pdf) · [Scratch Live version requirements](https://serato.com/scratchlive/downloads) · [Apple drag-source documentation](https://developer.apple.com/documentation/appkit/nsdraggingsource)

## 5. Build order and acceptance

1. **Test Scratch Live immediately.** Record the installed versions, Finder-to-deck result, Finder-to-library result, and one format that plays reliably on the actual Mac.
2. **Build one complete Navidrome path.** From a second computer, open the backend at its LAN URL, list playlists, open a playlist, and download one track. Confirm browsing makes zero audio requests.
3. **Verify deck behavior.** Load the complete file in Mixxx and Scratch Live. During a practice session, disconnect the network after loading and verify that cue jumps, loops, and scratching still work. Keep a playing deck unaffected while fetching another track.
4. **Add the companion and cache policies.** Verify cache hits, failed downloads, duplicate requests, expiry, session cleanup, and indefinite retention. Confirm cleanup cannot remove a file in use.
5. **Add Plex behind the same API.** Switch sources without changing the client’s browsing or download workflow. Verify that playlists preserve order and that the client receives usable local files.
6. **Build the native Mixxx sidebar if the integrated workflow is worth it.** Consider Spotify playlist matching after the authorized file sources work end to end.

The core acceptance test is **choose a track from a remote playlist on the old Mac, download only that track, and use it on the SL1 as a normal local file**. The backend should also serve the same track to Mixxx without needing to know which DJ software requested it.