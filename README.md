# WLED Streamer

Streams GIFs, videos, folders of GIFs, YouTube links, built-in animations, a
clock / weather / calendar / stocks / scores screen and Bluesky photo feeds to
WLED and MoonLight (MoonModules) LED matrices over DDP. Each receiver has its own
content and optional daily schedule.

- **Desktop app** (`wled_streamer.pyw`): a Windows window with tray icon.
- **Web server** (`wled_server.py`): runs on an always-on Windows machine and is
  controlled from a phone-friendly web page.

Both share one engine, `wled_core.py`. Setup, features and upgrade steps are in
[README.txt](README.txt).

## Licence

GNU GPL v3, see [LICENSE](LICENSE). Third-party parts are listed in
[NOTICE.txt](NOTICE.txt). The 52 AnimARTrix animations are a separate optional
pack on the [`animartrix-pack` branch](../../tree/animartrix-pack), because their
non-commercial licence can't be combined with the GPL.

Most of this program was written with an AI assistant (Anthropic's Claude) at
the direction of the project's author.
