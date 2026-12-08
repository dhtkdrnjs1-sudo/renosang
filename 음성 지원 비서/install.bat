@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [1/3] 필요한 패키지를 설치합니다...
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
if errorlevel 1 (
  echo 설치 실패. Python이 설치되어 있는지 확인하세요: https://www.python.org/downloads/
  pause
  exit /b 1
)
echo [2/3] "링" 전용 한국어 음성 모델을 받습니다 (약 80MB, 한 번만)...
if not exist "models\vosk-model-small-ko-0.22" (
  if not exist models mkdir models
  powershell -NoProfile -Command "Invoke-WebRequest https://alphacephei.com/vosk/models/vosk-model-small-ko-0.22.zip -OutFile models\ko.zip; Expand-Archive models\ko.zip -DestinationPath models -Force; Remove-Item models\ko.zip"
)
echo [3/3] 설치 완료! start_ring.bat 을 실행하세요.
pause