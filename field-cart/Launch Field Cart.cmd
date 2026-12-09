@echo off
setlocal
cd /d "%~dp0"
if not exist "%~dp0bin\FieldCart.exe" (
  echo The FieldCart runtime is missing. Keep this launcher beside the bin folder.
  pause
  exit /b 1
)
if "%~1"=="" (
  start "" "%~dp0bin\FieldCart.exe"
  exit /b 0
)
"%~dp0bin\FieldCart.exe" %*
exit /b %errorlevel%
