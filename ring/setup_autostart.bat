@echo off
chcp 65001 >nul
cd /d "%~dp0"
powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Startup')+'\Ring.lnk'); $s.TargetPath='%~dp0ring_hidden.vbs'; $s.WorkingDirectory='%~dp0'; $s.Save()"
echo 윈도우 시작 시 링이 자동으로 실행되도록 등록했습니다.
echo 해제하려면 remove_autostart.bat 을 실행하세요.
pause
