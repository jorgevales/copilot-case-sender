@echo off
setlocal EnableExtensions DisableDelayedExpansion
title Daily review
rem Double-click to choose a review mode from the menu, or use Run.cmd ui to choose it in the app.
rem   Run.cmd setup       paste/edit your paths, URLs, system names and options (saved in sender_config.json)
rem   Run.cmd check       validate everything without sending (settings, storage, Edge driver, Mission Control)
rem   Run.cmd test-bundle "<bundle file>"   Mission Control test: convert, send and read ONE ready bundle
rem                       (no run records written; the answer is saved as <run>\<groupId>.test-result.json)
rem   Run.cmd ui          the CCLA AI window in Edge (ui\server.py on this computer only; keep this window open)
rem Keep this folder together on S:.  The only thing asked here is where python.exe is (saved once in local_python.cmd,
rem never committed).

rem Choose the file to open. Double-clicking opens the review menu, and the named commands can open other tools.
set "MENU_TARGET=%~dp0orchestrator\run_pipeline.py"
set "TARGET=%MENU_TARGET%"
if /i "%~1"=="setup" set "TARGET=%~dp0shared\core.py"
if /i "%~1"=="check" set "TARGET=%~dp0shared\core.py"
if /i "%~1"=="test-bundle" set "TARGET=%~dp03_mission_control\mission_control.py"
if /i "%~1"=="ui" set "TARGET=%~dp0ui\server.py"
rem The Live folder (a checkout of the approved 'live' branch) only opens the app, or with "setup" asks the
rem two system names.  (/b, not /x: git writes HEAD with a Unix line ending, which findstr /x never matches)
if /i not "%~1"=="setup" findstr /b /c:"ref: refs/heads/live" "%~dp0.git\HEAD" >nul 2>&1 && set "TARGET=%~dp0ui\server.py"

rem Let the supported choices continue to the Python lookup and explain how to start if the choice is unknown.
if not "%TARGET%"=="%MENU_TARGET%" goto findpython
if "%1"=="" goto findpython
if /i "%~1"=="clean" goto findpython
echo Choose a review mode from the menu ^(Run.cmd^) or the app ^(Run.cmd ui^).
exit /b 2

rem Look beside this launcher for the saved Python location or ask the user for the full path.
:findpython
set "SENDER_PY="
if exist "%~dp0local_python.cmd" call "%~dp0local_python.cmd"

:askpython
if defined SENDER_PY if exist "%SENDER_PY%" goto havepython
echo.
echo Where is the embedded Python? Paste the full path of python.exe (quotes are fine).
echo   Tip: Shift + right-click python.exe, then "Copy as path".
set "SENDER_PY="
set /p "SENDER_PY=python.exe: "
if not defined SENDER_PY goto askpython
set "SENDER_PY=%SENDER_PY:"=%"
if not exist "%SENDER_PY%" (echo That file was not found. & set "SENDER_PY=" & goto askpython)
>"%~dp0local_python.cmd" echo set "SENDER_PY=%SENDER_PY%"

rem Start the chosen file and keep the console open at the end so the user can read the outcome.
:havepython
rem Shown at once: loading Python and the script from S: takes a few seconds before the script can print anything.
echo Starting...
rem -B no bytecode files, -E ignore PYTHON* variables, -s no user site packages (embedded Python rules).
"%SENDER_PY%" -B -E -s "%TARGET%" %*
set "SENDER_EXIT=%ERRORLEVEL%"
echo.
if "%SENDER_EXIT%"=="0" (echo Finished.) else (echo Ended with code %SENDER_EXIT% - read the message above.)
if not defined SENDER_NOPAUSE pause
exit /b %SENDER_EXIT%
