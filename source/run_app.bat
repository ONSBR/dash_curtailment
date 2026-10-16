@echo off
title Curtailment - Aplicacao Principal
cd /d "%~dp0"
echo ===================================================
echo Iniciando a Aplicacao de Curtailment (Streamlit)
echo ===================================================
python -m streamlit run app.py --server.headless false --browser.gatherUsageStats false
pause
