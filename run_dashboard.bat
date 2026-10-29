@echo off
title UPPCL MRI Analysis Dashboard
echo ========================================================
echo Launching UPPCL Master Billing Non-MD Analysis Dashboard
echo ========================================================
echo Opening browser at http://localhost:8501 ...
start "" http://localhost:8501
python -m streamlit run dashboard.py --server.headless false
pause
