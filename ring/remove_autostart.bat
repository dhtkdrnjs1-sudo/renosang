@echo off
chcp 65001 >nul
del "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Ring.lnk" 2>nul
schtasks /Delete /F /TN "RingWatchdog" >nul 2>&1
echo 자동 실행과 감시 작업을 해제했습니다. (실행 중인 링은 작업 관리자에서 pythonw.exe 종료)
pause