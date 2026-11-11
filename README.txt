AnimARTrix animation pack for WLED Streamer (optional)
======================================================

52 animations by Stefan Petrick (AnimARTrix), extended set by Will Tatam
(netmindz), ported to Python.

LICENCE: Creative Commons Attribution-NonCommercial-ShareAlike (CC BY-NC-SA 4.0)
- NON-COMMERCIAL USE ONLY.
See LICENSE-AnimARTrix.txt. This is why the pack is separate from WLED
Streamer itself, which is GPL-3.0: the two licences can't be combined into
one program, so the pack is an add-on you choose to install.

Install
-------
Copy animartrix_lib.py and the animartrix_*.py files (not the README or
LICENSE files) into the "animations" folder of WLED
Streamer's data folder (create it if it isn't there):

  Desktop app:   %APPDATA%\WLEDStreamer\animations
                 (paste that into File Explorer's address bar)
  Web server:    C:\ProgramData\WLEDStreamer\animations
                 (needs an Administrator; then restart the server or the PC)

Restart WLED Streamer. The animations appear in the list under "My
animations" with "(AnimARTrix)" in their names. Receivers that were already
set to one of them work again as before.

Remove
------
Delete animartrix_lib.py and the animartrix_*.py files from that folder.
