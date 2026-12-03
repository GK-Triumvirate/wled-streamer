@echo off
REM Builds WLEDStreamer.exe from wled_streamer.pyw (run this in the WLEDStreamer folder,
REM next to the "animations" folder). The finished program lands in the "dist" folder.

if exist animations\animartrix_lib.py goto :optional_pack
if exist animations\scripts\animartrix_*.py goto :optional_pack

python -m pip install --upgrade pillow opencv-python pystray pyinstaller yt-dlp icalendar recurring-ical-events tzdata
if errorlevel 1 goto :fail

python -m PyInstaller --noconfirm --onefile --windowed --name WLEDStreamer ^
  --distpath dist --workpath build\desktop --specpath build\desktop ^
  --add-data "%CD%\animations;animations" --collect-submodules yt_dlp ^
  --collect-all icalendar --collect-all recurring_ical_events --collect-all x_wr_timezone --collect-data tzdata ^
  --hidden-import pystray._win32 --hidden-import PIL._tkinter_finder --hidden-import numpy --hidden-import cv2 ^
  --hidden-import hashlib --hidden-import shutil --hidden-import random --hidden-import traceback ^
  wled_streamer.pyw
if errorlevel 1 goto :fail

echo.
echo Done: dist\WLEDStreamer.exe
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
