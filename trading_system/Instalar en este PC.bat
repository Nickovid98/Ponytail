@echo off
chcp 65001 >nul
title Instalar la mesa de bots en este PC
setlocal
rem Instala la mesa de bots en este PC y la deja arrancando sola al iniciar sesion: Git y Python si faltan (con
rem winget), el codigo desde GitHub y la app; la memoria de los bots la trae el lanzador desde OneDrive. Se puede
rem abrir otra vez sin miedo: lo que ya esta, lo deja. Para probarlo sin tocar nada: DESTINO=otra carpeta y
rem NO_ARRANCAR=1 antes de abrirlo.
set "REPO=https://github.com/Nickovid98/Ponytail.git"
set "RAMA=claude/alpha-vantage-mcp-connection-xpwtx6"
if not defined DESTINO set "DESTINO=%USERPROFILE%\Ponytail"
set "BOTS=%DESTINO%\trading_system"
set "INTENTO=%TEMP%\mesa-de-bots-winget.txt"

set "FALTA="
where git >nul 2>nul || set "FALTA=%FALTA% Git"
where py >nul 2>nul || python --version >nul 2>nul || set "FALTA=%FALTA% Python"
if defined FALTA (
  if exist "%INTENTO%" goto :a_mano
  where winget >nul 2>nul || goto :a_mano
  echo Falta en este PC:%FALTA%. Lo instalo con winget; Windows puede pedirte permiso.
  echo %FALTA% | find "Git" >nul && winget install --id Git.Git -e --accept-package-agreements --accept-source-agreements
  echo %FALTA% | find "Python" >nul && winget install --id Python.Python.3.12 -e --accept-package-agreements --accept-source-agreements
  echo winget> "%INTENTO%"
  echo.
  echo Hecho. Cierra esta ventana y abre otra vez el instalador para terminar: Windows necesita una ventana nueva
  echo para encontrar lo que se acaba de instalar.
  pause
  exit /b 0
)
del "%INTENTO%" 2>nul

if exist "%DESTINO%\.git" (
  echo Actualizando %DESTINO% ...
  git -C "%DESTINO%" pull --ff-only
) else (
  echo Descargando la mesa de bots en %DESTINO% ...
  git clone --single-branch --branch %RAMA% %REPO% "%DESTINO%"
)
if not exist "%BOTS%\Iniciar cuenta de fondeo.bat" goto :fallo
if defined NO_ARRANCAR goto :listo

powershell -NoProfile -Command "$s = (New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Startup') + '\Cuenta de fondeo (bots).lnk'); $s.TargetPath = $env:BOTS + '\Iniciar cuenta de fondeo.bat'; $s.WorkingDirectory = $env:BOTS; $s.WindowStyle = 7; $s.Description = 'Abre la app y los bots de la cuenta de fondeo simulada'; $s.Save()"
start "" "%BOTS%\Iniciar cuenta de fondeo.bat"

:listo
echo.
echo Listo: la mesa de bots esta en %BOTS%
echo - Arranca sola cada vez que inicias sesion en Windows (acceso directo en la carpeta Inicio).
echo - Su memoria viaja por OneDrive (carpeta Ponytail). Enciende los bots en un solo PC a la vez.
echo - Para mejorarla con Claude: en la app de Claude, pestana Code, abre la carpeta %BOTS%
pause
exit /b 0

:a_mano
echo.
echo Instala a mano lo que falta y vuelve a abrir este instalador:
echo - Git: https://git-scm.com/download/win (todo lo que propone por defecto)
echo - Python 3.11 o superior: https://www.python.org/downloads/ (marca la casilla "Add python.exe to PATH")
pause
exit /b 1

:fallo
echo.
echo No se pudo descargar la mesa de bots. Revisa la conexion a internet y vuelve a abrir el instalador.
pause
exit /b 1
