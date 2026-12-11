@echo off
chcp 65001 >nul
title Testando o Baixador
cd /d "%~dp0"
echo ============================================
echo   Abrindo o Baixador em modo de teste.
echo   Deixe esta janela aberta: ela mostra o que
echo   acontece. Se der erro, tire um print dela.
echo ============================================
echo.
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (
    where python >nul 2>nul && set "PY=python"
)
if not defined PY (
    echo [ERRO] Python nao encontrado. Rode o GERAR_EXE.bat primeiro.
    pause
    exit /b 1
)
%PY% -m pip install --quiet --upgrade "yt-dlp[default]" pywebview pymupdf python-docx pillow pillow-heif segno opencv-python-headless numpy
set "PYWEBVIEW_LOG=debug"
%PY% "baixador.py"
echo.
echo ============================================
echo   Terminou. Se o app nao abriu, tire um print
echo   desta janela e mande.
echo ============================================
pause
