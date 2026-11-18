@echo off
REM Builds WLEDStreamer.exe from wled_streamer.pyw (run this in the WLEDStreamer folder,
REM next to the "animations" folder). The finished program lands in the "dist" folder.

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
pause
exit /b 0

:fail
echo.
echo Build failed - see the messages above.
pause
exit /b 1
