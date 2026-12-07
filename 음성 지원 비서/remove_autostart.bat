@echo off
chcp 65001 >nul
del "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Ring.lnk" 2>nul
rem 이전 버전에서 등록한 감시 작업이 남아 있으면 함께 정리
schtasks /Delete /F /TN "RingWatchdog" >nul 2>&1
echo 자동 실행을 해제했습니다.
pause