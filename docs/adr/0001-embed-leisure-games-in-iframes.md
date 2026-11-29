# 0001 - Embed Leisure games in iframes

## Status

Accepted

## Context

The site's Leisure area previously had no games. The existing game workbench provides a local Gomoku game, 2048, and a Node.js game room service. Merging all markup and scripts directly into the main site app would tightly couple two separate view systems and increase regression risk.

## Decision

Leisure hosts each game in its own iframe under `/games/`. The site owns a Leisure-specific bottom game navigation. Gomoku defaults to the active frame. Game pages keep their independent visual system and interactive controls, but do not repeat the site's top navigation or page chrome.

## Consequences

- Game UI, local storage, and interaction code stay isolated from the main site app.
- The retained online mode requires the Node.js room service and a production WebSocket proxy at `/games-ws/`.
- Future games can follow the same frame boundary and be added to Game Navigation without changing the main app's view router.
- The retained online mode uses the original Node.js room service. Local development on port 8000 connects to `127.0.0.1:4173/ws`; production uses the same-origin `/games-ws/` proxy.
