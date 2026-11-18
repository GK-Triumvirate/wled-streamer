WLED Streamer
=============

Streams GIFs, videos, folders of GIFs, YouTube links, 36 built-in animations,
a clock / weather / calendar / stocks / scores screen and Bluesky photo feeds
to one or more WLED or MoonLight LED matrices over DDP, each with its own
optional schedule. Free software under the GNU GPL v3 (see LICENSE).
Two ways to run it:

  * Desktop app (wled_streamer.pyw) - a window on your Windows PC.
  * Web server (wled_server.py) - runs in the background on a Windows server
    and you control it from your phone's browser. Schedules keep running
    with nobody logged in.

Don't run both against the same panel at once - they'd fight over it.


Web server on Windows Server  (control from your phone)
--------------------------------------------------------
Recommended: a single .exe, so the server doesn't need Python.

1. On any Windows PC that has Python (your desktop is fine), in this folder,
   double-click  build_server_exe.bat . It makes  WLEDStreamerServer.exe .
2. Copy  WLEDStreamerServer.exe  and  install_server.ps1  to a folder on the
   server (both files together).
3. On the server, open PowerShell as Administrator in that folder and run:
       powershell -ExecutionPolicy Bypass -File .\install_server.ps1
   Options:  -Port 8080   -Password "something"   -AllNetworks   -Uninstall
4. It prints the address, e.g.  http://192.168.40.10:8080 . Open it on your
   phone, then "Add to Home Screen" for an app-style icon.

What the installer does:
  * program  -> C:\Program Files\WLEDStreamer
  * settings, uploaded media, your animations, server.log
             -> C:\ProgramData\WLEDStreamer
  * a scheduled task "WLED Streamer Server" that starts at boot as SYSTEM
    (no login needed) and restarts it within 5 minutes if it ever stops
  * a Windows Firewall rule for the port (Domain + Private networks;
    -AllNetworks adds Public)

Without the .exe: install Python 3 on the server from python.org with
"Install for all users" + "Add to PATH" ticked, copy this whole folder there
and run the same installer - it uses Python and installs Pillow + OpenCV.

On the phone page you can add/edit receivers, start/stop them (or all), see a
live preview of what each panel shows, change brightness, pick animations and
tweak their settings with a live preview, upload GIFs/videos from the phone,
and set schedules. Schedules use the SERVER's clock and time zone.

Security: anyone on your network can open the page unless you use -Password.
Don't port-forward it to the internet; for access away from home use a VPN
(for example Tailscale) instead.

Moving receivers from the desktop app: copy
  %APPDATA%\WLEDStreamer\settings.json  (on your PC)
to C:\ProgramData\WLEDStreamer\settings.json on the server, then restart the
task. GIF/video receivers need their files re-uploaded from the phone page.

Troubleshooting: C:\ProgramData\WLEDStreamer\server.log, and Task Scheduler >
"WLED Streamer Server" > History.

Upgrading a server that's already installed
  Your receivers, schedules, uploaded media and your own animations live in
  C:\ProgramData\WLEDStreamer and are kept. Only the program is replaced.
  1. On the PC with Python, in the NEW folder, double-click
     build_server_exe.bat  to make a new  WLEDStreamerServer.exe .
  2. Copy the new  WLEDStreamerServer.exe  and  install_server.ps1  to the
     server (over the old copies, or into a fresh folder).
  3. On the server, PowerShell as Administrator, in that folder, run the
     installer again WITH THE SAME OPTIONS you used the first time, e.g.
       powershell -ExecutionPolicy Bypass -File .\install_server.ps1 -Port 8080 -Password "same as before"
     (Leave out -Password if you never set one. Leaving it out when you had
     one turns the password off.) It stops the old server, installs the new
     one, starts it and prints the address.
  4. On the phone, reload the page (or close and reopen the home-screen icon).
  Without the .exe: copy the whole new folder to the server and run step 3
  from it.


Clock, weather, calendar, stocks & scores
-----------------------------------------
Two ways to use it, both set up with the "Clock, weather, calendar & stocks…" button in a
receiver's Content box (with a live preview at that receiver's size):
  * Content "Clock / weather / stocks": a full screen with the time, date,
    current weather and a scrolling stock ticker. Text sizes itself to the
    matrix (big clock on 128x128, tiny font on 60x26); untick rows you don't
    want to give the others more room.
  * "Strip over other content" (Top or Bottom): a one-line strip with the
    clock, temperature and scrolling tickers drawn over any GIF, video,
    YouTube link or animation. The strip shows what's ticked on the Screen
    tab - one set of ticks for both.
On the LED Triumvirate cube the text is drawn upright on each panel instead of
on the flat 128x128 picture. Pick what each face shows in the settings window
(the preview shows the faces unfolded: left | right | top):
  * Left face "Wide across both sides" (default): one 128x64 screen that wraps
    around the front corner over both side faces.
  * Or separate content per face: clock, clock & date, weather, stocks,
    everything, or nothing. "Turn top text" rotates the top face's text so it
    reads the right way from where you usually stand.
  * The strip over other content becomes a band around both side faces.
Weather: enter a ZIP code (or a town) and country (US, CA, GB…). It comes from
Open-Meteo (free, no account) and refreshes every 10 minutes.
Sports scores (Sports tab): tick the leagues you follow - NFL, college
football, NBA, WNBA, men's/women's college basketball, MLB, NHL, MLS, NWSL,
Premier League, La Liga, Bundesliga, Serie A, Ligue 1, Champions League.
  * Shows today's games: live ones first (score, clock/period), then upcoming
    start times (your local time), then finals. Untick "Upcoming games" or
    "Final scores" to show only live games.
  * "Only these teams": names or abbreviations, e.g. Seahawks, LAL, Arsenal.
  * When a team scores, its score flashes yellow. Refreshed every 30 seconds
    while a game is on (or about to start), every 5 minutes otherwise.
  * Shows in the strip over other content (Strip tab: tick Scores and pick
    Top or Bottom), as a row on the clock screen, and as a cube-face choice.
  * Scores come from ESPN's public scoreboard feed - free and no account, but
    unofficial, so ESPN could change it without notice. College scoreboards
    only list the games ESPN features (mostly ranked teams).

Stock quick lists (Stocks tab): tick Top gainers, Top losers, Biggest movers
(the largest moves up or down) and/or Most active, and how many stocks each
list shows. They're Yahoo's US-market lists, refreshed every 2 minutes, and
scroll after your own symbols with a label (GAINERS:, LOSERS:, MOVERS:,
ACTIVE:). You can leave your own symbols empty and show only the lists.
Outside market hours they show the last session's lists.

Calendar (Calendar tab): paste one or more calendar links (iCal / ICS), one per
line. Shows the rest of today's events ("Now Call with Sam  2:30p Dentist") or
just the next one; when the day is done it shows tomorrow's first event. The
strip can show the next event too, and a cube face can be "Calendar".
  * Google Calendar: calendar.google.com > Settings > (your calendar) >
    Integrate calendar > "Secret address in iCal format".
  * Outlook / Office 365: Outlook on the web > Settings > Calendar > Shared
    calendars > "Publish a calendar" > pick the calendar and "Can view all
    details" > Publish > copy the ICS link. (Work accounts: your IT department
    may have publishing turned off - then that section isn't there.)
  * Links are re-read every 10 minutes. Google/Outlook can take a while to
    update the published copy, so a just-added meeting may appear late.
  * Anyone with one of these links can read that calendar. They're kept only
    in this PC's settings file - don't share them.
  * Running wled_streamer.pyw needs:  pip install icalendar recurring-ical-events tzdata
    (the .exe has them built in).
Stocks: symbols separated by commas, e.g. AAPL, MSFT, ^GSPC (S&P 500), ^DJI,
BTC-USD, EURUSD=X (none are pre-filled). Prices come from Yahoo Finance (no account; an unofficial
feed) and refresh about every 20 seconds - with many symbols, a bit slower,
so Yahoo doesn't block your PC. A price flashes green or red when it changes;
the % is the change since yesterday's close. If Yahoo does refuse requests,
the app waits 2 minutes and tries again, keeping the last prices on screen.

Bluesky feeds (e.g. WeRateDogs)
-------------------------------
Content "Bluesky feed" shows a public Bluesky account's latest posts one after
another: the photo above a scrolling caption, ratings like 13/10 picked out in
gold. No Bluesky account or sign-in needed. WeRateDogs is weratedogs.com.
  * "Check" shows how many recent photo/video posts there are, and today's.
  * Show the latest N posts, X seconds per photo (a long caption gets enough
    time to scroll past once). "Only today's" sticks to today's posts when
    there are some, otherwise the latest ones.
  * Videos are downloaded once (with the same yt-dlp that YouTube links use)
    and played; if that fails, the video's thumbnail is shown instead.
  * Reposts, replies and text-only posts are skipped. New posts are checked
    every 5 minutes; pictures are kept in %APPDATA%\WLEDStreamer\bluesky.
  * On the LED Triumvirate cube: photo on the left face, the whole caption
    word-wrapped on the right face, and the rating big on the top face.
  * Strip alerts: in "Clock, weather, calendar & stocks…" > Strip, enter a
    handle under "New Bluesky posts from" - a post from the last 3 hours
    scrolls by in the strip over whatever else is playing.

Clock, weather, calendar, stocks & scores (phone page)
-----------------------------------------------------
In a receiver: Content "Clock & info" shows a screen laid out for that panel;
the card "Clock, weather, calendar, stocks & scores" > Set up… opens the
settings with a live preview (Screen / Strip over content):
  * Screen: which rows to show, 24-hour clock, seconds, colours.
  * Weather: ZIP code (or town) + country, °F/°C (Open-Meteo, free).
  * Stocks: your symbols, plus quick lists - Top gainers, Top losers, Biggest
    movers, Most active - with how many per list (Yahoo, unofficial feed).
  * Calendar: iCal links, one per line (Google "Secret address in iCal
    format", Outlook "Publish a calendar" ICS link); rest of today or next.
  * Sports scores: tick leagues, optional team list; live first, flashing
    when a team scores (ESPN's public feed, unofficial).
  * Strip over other content: Off/Top/Bottom. It shows what's ticked under
    Show (clock, temperature, next event, scores, stocks) plus new Bluesky posts. Works over
    GIFs, videos, YouTube, animations and Bluesky feeds.
  * Cube faces (LED Triumvirate only): what each face shows; text upright.
Every section has a Check button. The clock uses the server's time zone.

Bluesky feeds (phone page)
--------------------------
Content "Bluesky": a public account's latest photo/video posts with
captions, ratings like 13/10 in gold (WeRateDogs = weratedogs.com). Latest N
posts, seconds per photo, today's only, captions, videos. No account needed.
On the cube: photo left, caption right, rating on top.

Running from Python needs:  pip install icalendar recurring-ical-events tzdata yt-dlp
(the .exe built with build_server_exe.bat has them built in).

Folder playlist (rotate through a folder)
-----------------------------------------
Phone page, Content "Folder": leave "Folder on the server" empty to rotate
through everything you've uploaded, or type a folder path on the server
(e.g. D:\LED\GIFs). "Check folder" shows what it found. For safety the phone
page can only use the uploads folder and folders approved on the server:
list them, one per line, in C:\ProgramData\WLEDStreamer\allowed_folders.txt
(or install with  -Folders "D:\LED\GIFs;E:\More"). No restart needed.
Desktop app: Content "Folder (rotate)" and Browse… to any folder.
  * Change every N minutes (decimals work: 0.5 = 30 seconds). A GIF loops for
    its whole turn; a long video is cut off when its time is up.
  * In order (by file name) or Shuffle (a new random order each round, never
    the same file twice in a row). Include subfolders if you like.
  * The folder is re-read every round, so files you add or delete are picked
    up without restarting. Files that won't open are skipped.
  * Works with the ticker strip over it, and on the cube.
  * Supported: .gif .png .jpg .jpeg .webp .bmp .mp4 .mov .webm .mkv .avi .m4v

YouTube links
-------------
In a receiver's Content section pick "YouTube" and paste the link (a video,
a youtu.be short link, or a live stream). "Check link" shows the title.
  * Normal videos are downloaded once by the server in a small size (360p,
    no sound) and looped from there, so they keep playing if the internet
    drops. The 25 most recently used videos are kept (desktop app:
    %APPDATA%\WLEDStreamer\youtube, server: C:\ProgramData\WLEDStreamer\youtube).
  * Live streams play directly; if the stream drops, it reconnects.
  * While it fetches, the status shows "Downloading 40%". If a link fails it
    says why and tries again every minute (Stop still works).
YouTube support comes from yt-dlp, built into the .exe (or downloaded on first
use when running from Python). YouTube changes things every few weeks, which
can break it: press "Update YouTube support" to get the newest yt-dlp, then
stop and start the stream. No reinstall needed.
YouTube's terms of service restrict downloading or playing videos outside
YouTube; use this for your own displays at your own discretion.


MoonLight (MoonModules) and the LED Triumvirate cube
-----------------------------------------------------
In a receiver's settings (desktop or phone page):
  Device        WLED, or MoonLight. "Test" detects which one it is.
  Pixel layout  Plain matrix - any panel or grid, e.g. 128x128 or 60x26.
                LED Triumvirate cube - three 64x64 panels chained 192x64 on
                a cube. Pictures are drawn on a 128x128 canvas and folded onto
                the three faces; pick each panel's face and rotation.
For MoonLight, the streamer switches two layers live (nothing is saved on the
device, so a reboot brings back your own effects):
  Stream layer  holds MoonLight's Network Receive effect; turned on while
                streaming. "Set up on device" creates or fixes it - mapped by
                "sender" for the cube, "receiver" for a plain matrix (so
                MoonLight's own wiring, serpentine and panel order still apply).
  Effects layer your own layer, turned off while streaming and back on when
                you press Stop.
"Test" also reads MoonLight's layout and fills in the matrix size, and warns
if the stream layer is set up for the other kind of layout.

A row of cubes as one canvas
  Put several cubes side by side, corners facing you, and stream to them as
  one display: edit the left-most cube's receiver and use "Cubes in a row…"
  (desktop) or "More cubes in a row" (phone page) to add the others, left to
  right, each with its IP, device (WLED or MoonLight), panels (P2 or P2.5),
  wiring, and the space between it and the cube to its left (mm, measured
  from the front).
  Content is drawn on one wide canvas laid out the way you see the row: each
  cube is its hexagon, at its real size and spacing, bottoms lined up. Each
  LED shows the canvas pixel where it really sits, so video, animations and
  scrolling text travel from cube to cube; whatever falls in the gaps between
  cubes isn't shown. Every frame goes to all cubes back to back, so they stay
  in step. The clock / weather screen and the ticker strip run around the
  side faces of all the cubes ("Wide across both sides"); other face choices
  repeat on every cube. MoonLight cubes each need the stream layer ("Set up
  MoonLight layer" next to each cube); the layer names are shared.


Desktop app setup
-----------------
1. Install Python 3.13 from python.org (tick "Add python.exe to PATH").
2. In a Command Prompt:
     python -m pip install pillow opencv-python pystray icalendar recurring-ical-events tzdata
3. Keep this whole folder together somewhere permanent, e.g. C:\WLEDStreamer
   (wled_streamer.pyw needs wled_core.py and the "animations" folder).
4. Double-click wled_streamer.pyw.
   Optional: build_exe.bat makes dist\WLEDStreamer.exe, which runs without
   Python (animations included).


Your own animations
-------------------
Put your own .py animation scripts in the "animations" subfolder of the data
folder (%APPDATA%\WLEDStreamer\animations for the desktop app,
C:\ProgramData\WLEDStreamer\animations for the server). They show up in the
list as your own. The built-in ones in animations\scripts are good examples.

Optional AnimARTrix pack: 52 more animations (Stefan Petrick's AnimARTrix)
are a separate download because their licence is non-commercial-only and
can't be combined with the GPL. Get them from the "animartrix-pack" branch:
https://github.com/GK-Triumvirate/wled-streamer/tree/animartrix-pack
(Code > Download ZIP). Copy the pack's files into that same data
"animations" folder and restart.


Security notes (web server)
---------------------------
  * Meant for a home network you trust. The page is plain http: set a password
    (-Password) and don't expose the port to the internet.
  * The data folder (settings, private calendar links) is readable only by
    Administrators and SYSTEM. Saved calendar links are never sent back to
    browsers - the page shows "saved:… (site)" in their place.
  * The phone page can only read media from the uploads folder and the folders
    in allowed_folders.txt.
  * Stock prices (Yahoo), scores (ESPN) and YouTube use unofficial public
    feeds. They can change or stop without notice and their terms of use are
    your responsibility.


Licence and credits
-------------------
WLED Streamer is free software: you can redistribute it and/or modify it under
the terms of the GNU General Public License version 3 (see LICENSE). It comes
with NO WARRANTY. Third-party parts and libraries are listed in NOTICE.txt.

Most of this program was written with an AI assistant (Anthropic's Claude) at
the direction of the project's author.

The animation engine (animations\scripting.py), 18 of the built-in animations
and the fonts come from DDP Streamer by Bob Kojima,
https://github.com/bobko69/ddp-streamer - GPL-3.0. The live-data part of DDP
Streamer (weather, stocks, Counter-Strike etc.) was not included.

The 18 "(Aurora)" animations (animations\scripts\aurora_*.py and
animations\aurora_lib.py) are ported from Aurora by Jason Coon and
contributors (https://github.com/pixelmatix/aurora), via Marc Merlin's
https://github.com/marcmerlin/FastLED_NeoMatrix_SmartMatrix_LEDMatrix_GFX_Demos
- MIT licence (animations\LICENSE-Aurora-MIT.txt).

The fonts in animations\fonts are under the SIL Open Font License, except
DejaVu Sans which has its own free licence (animations\fonts\licenses).

Not affiliated with WLED, MoonModules, Yahoo, ESPN, Bluesky, Google or
Microsoft.
