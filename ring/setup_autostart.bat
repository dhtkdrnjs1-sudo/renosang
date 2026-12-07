@echo off
chcp 65001 >nul
cd /d "%~dp0"
powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Startup')+'\Ring.lnk'); $s.TargetPath='%~dp0ring_hidden.vbs'; $s.WorkingDirectory='%~dp0'; $s.Save()"
rem 감시 작업: 5분마다 링이 꺼져 있으면 다시 켬 (이미 실행 중이면 바로 종료됨)
schtasks /Create /F /TN "RingWatchdog" /SC MINUTE /MO 5 /TR "wscript.exe \"%~dp0ring_hidden.vbs\"" >nul
echo 윈도우 시작 시 링이 자동으로 실행되고, 꺼지면 5분 안에 다시 켜지도록 등록했습니다.
echo 해제하려면 remove_autostart.bat 을 실행하세요.
pause