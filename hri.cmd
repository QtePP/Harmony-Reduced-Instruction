@echo off
setlocal
if defined HRI_PYTHON (
  "%HRI_PYTHON%" -I -B -X utf8 "%~dp0hri.py" %*
) else (
  where py.exe >nul 2>nul
  if errorlevel 1 (
    python.exe -I -B -X utf8 "%~dp0hri.py" %*
  ) else (
    py.exe -3 -I -B -X utf8 "%~dp0hri.py" %*
  )
)
exit /b %errorlevel%
