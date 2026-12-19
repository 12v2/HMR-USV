@echo off
setlocal
set "UNITY=%~d0\Unity 6000.3.23f1\Editor\Unity.exe"
if not exist "%UNITY%" (echo Unity 6000.3.23f1 not found & pause & exit /b 1)
for %%I in ("%~dp0..") do set "PROJECT=%%~fI"
if not exist "%PROJECT%\Assets\Scenes\MainOcean.unity" exit /b 1
start "" "%UNITY%" -projectPath "%PROJECT%" -force-d3d11
