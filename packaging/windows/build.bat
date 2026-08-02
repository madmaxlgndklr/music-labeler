@echo off
rem Build the Windows binaries (GUI + CLI) with PyInstaller.
rem Run from a machine with Python 3 installed (uses the py launcher).
setlocal
cd /d "%~dp0..\.."

echo === Installing build dependencies ===
py -3 -m pip install --upgrade pip pyinstaller mutagen musicbrainzngs || goto :err

echo === Building CLI (cdtag.exe) ===
py -3 -m PyInstaller --onefile --console --name cdtag --clean cdtag.py || goto :err

echo === Building GUI (CDTagger, one-folder to avoid AV false positives) ===
py -3 -m PyInstaller --onedir --windowed --noupx --name CDTagger --clean cdtag_gui.py || goto :err

echo.
echo Done. Binaries are in the dist\ folder:
echo   dist\CDTagger.exe   (double-click GUI)
echo   dist\cdtag.exe      (command line)
goto :eof

:err
echo BUILD FAILED (exit %errorlevel%).
exit /b %errorlevel%
