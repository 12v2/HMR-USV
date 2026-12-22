@echo off
setlocal
cd /d "%~dp0"
title HMR-USV D5
python -B role14_d5.py %*
if errorlevel 1 pause
