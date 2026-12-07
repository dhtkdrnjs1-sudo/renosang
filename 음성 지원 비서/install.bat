@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [1/2] 필요한 패키지를 설치합니다...
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
if errorlevel 1 (
  echo 설치 실패. Python이 설치되어 있는지 확인하세요: https://www.python.org/downloads/
  pause
  exit /b 1
)
echo [2/2] 설치 완료! start_ring.bat 을 실행하세요.
pause
