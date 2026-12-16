@echo off
rem `infinitebuild` in any terminal: the front door runs the managed app, or `infinitebuild setup`
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0..\scripts\frontdoor.ps1" %*
exit /b %ERRORLEVEL%
