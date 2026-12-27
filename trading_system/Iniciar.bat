@echo off
chcp 65001 >nul
if not defined APP_TITLE set "APP_TITLE=Mesa de bots"
if not defined APP_PORT set "APP_PORT=8501"
title %APP_TITLE%
cd /d "%~dp0"

rem Trae las mejoras subidas a GitHub desde otro PC o desde la nube; sin red, sin Git o con cambios sin subir en este
rem PC, arranca con lo que hay. Luego vuelve a empezar este archivo, por si la actualizacion lo ha cambiado: Windows
rem lee los .bat a trozos mientras los ejecuta.
if not defined BOTS_AL_DIA (
  set "BOTS_AL_DIA=1"
  set "GIT_TERMINAL_PROMPT=0"
  set "GCM_INTERACTIVE=never"
  where git >nul 2>nul && (git pull --ff-only --quiet || echo No se pudo traer la ultima version de GitHub: se arranca con la de este PC.)
  "%~f0"
)

set "PY=python"
where py >nul 2>nul && set "PY=py -3"
%PY% --version >nul 2>nul
if errorlevel 1 (
  echo No encuentro Python en este equipo.
  echo Instala Python 3.11 o superior desde https://www.python.org/downloads/
  echo y marca la casilla "Add python.exe to PATH" durante la instalacion.
  pause
  exit /b 1
)

if not exist venv\Scripts\python.exe (
  echo Preparando el entorno. Solo ocurre la primera vez y tarda unos minutos...
  %PY% -m venv venv
  if errorlevel 1 goto :fallo
  venv\Scripts\python -m pip install --quiet --disable-pip-version-check --upgrade pip
)
rem Las librerias se instalan la primera vez y otra vez cuando una version nueva cambia requirements.txt.
fc /b requirements.txt venv\requirements.txt >nul 2>nul
if errorlevel 1 (
  echo Instalando lo que necesita esta version...
  venv\Scripts\python -m pip install --quiet --disable-pip-version-check -r requirements.txt
  if errorlevel 1 goto :fallo
  copy /y requirements.txt venv\requirements.txt >nul
)
if not exist .env copy .env.example .env >nul

rem Memoria de los bots compartida entre PCs (SYNC_DIR, la pone el lanzador de la cuenta de fondeo): trae la copia de
rem OneDrive si va mas adelantada, y pregunta antes de arrancar si los bots estan encendidos en otro PC o si no hay
rem memoria en ningun sitio.
:traer
venv\Scripts\python -m utils.sync traer
if errorlevel 2 (
  choice /c SNR /t 120 /d R /m "S arranca aqui igualmente, N sale, R vuelve a mirar (sola a los 2 minutos)"
  if errorlevel 3 goto :traer
  if errorlevel 2 exit /b 1
  venv\Scripts\python -m utils.sync traer --forzar
)

echo.
echo Abriendo la app en el navegador: http://localhost:%APP_PORT%
echo Deja esta ventana abierta. Al cerrarla se apagan la app y el motor.
echo.
rem El navegador se abre cuando la app ya responde (como mucho unos 3 minutos; luego se abre igual): al iniciar
rem Windows tarda mas en arrancar, y con ENGINE_AUTOSTART el motor se enciende al abrirse la app en una pestana.
start "" /b cmd /c "curl -s -o nul --retry 60 --retry-delay 1 --retry-connrefused http://localhost:%APP_PORT%/_stcore/health & start http://localhost:%APP_PORT%"
venv\Scripts\python -m streamlit run dashboard.py --server.headless true --server.port %APP_PORT%
pause
exit /b 0

:fallo
echo.
echo No se pudo preparar el entorno. Copia el mensaje de arriba y revisa tu conexion a internet.
pause
exit /b 1
