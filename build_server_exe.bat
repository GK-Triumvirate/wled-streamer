@echo off
REM Builds WLEDStreamerServer.exe - the web server as one file that runs on any
REM Windows PC or Windows Server WITHOUT Python installed.
REM Run this on any Windows machine that has Python, in the WLEDStreamer folder.
REM The result lands in the "dist" folder: WLEDStreamerServer.exe plus a copy of
REM install_server.ps1, ready to copy to the server. Anything else in "dist" (such as
REM WLEDStreamer.exe from build_exe.bat) is left alone.

if exist animations\animartrix_lib.py goto :optional_pack
if exist animations\scripts\animartrix_*.py goto :optional_pack

python -m pip install --upgrade pillow opencv-python pyinstaller yt-dlp icalendar recurring-ical-events tzdata
if errorlevel 1 goto :fail

python -m PyInstaller --noconfirm --onefile --noconsole --name WLEDStreamerServer ^
  --distpath dist --workpath build\server --specpath build\server ^
  --add-data "%CD%\web;web" --add-data "%CD%\animations;animations" --collect-submodules yt_dlp ^
  --collect-all icalendar --collect-all recurring_ical_events --collect-all x_wr_timezone --collect-data tzdata ^
  --hidden-import numpy --hidden-import cv2 ^
  --hidden-import hashlib --hidden-import shutil --hidden-import random --hidden-import traceback ^
  wled_server.py
if errorlevel 1 goto :fail

REM put the installer next to the .exe, and tidy this build's own work folder only
copy /y install_server.ps1 dist\ >nul
if errorlevel 1 goto :fail
rmdir /s /q build\server 2>nul
echo.
echo Done: dist\WLEDStreamerServer.exe and dist\install_server.ps1
echo Next: copy both to the server and run the installer there.
echo (Double-clicking the .exe also works for a quick test - it runs with no window and shows a message.)
if /i not "%~1"=="--ci" pause
exit /b 0

:optional_pack
echo Build from a clean source checkout to keep the optional AnimARTrix pack separate.
goto :fail

:fail
echo.
echo Build failed - see the messages above.
if /i not "%~1"=="--ci" pause
exit /b 1
