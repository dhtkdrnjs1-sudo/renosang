# 링의 아침 경제 브리핑을 윈도우 작업 스케줄러에 등록한다.
# - "링 경제 브리핑"      : 매일 06:30 시작 (자료 수집 + Claude 작성) → 07:00 정각 텔레그램 전송
#                          절전 중이면 깨워서 실행, 그 시각에 꺼져 있었으면 켜지자마자 실행
# - "링 브리핑 피드백 수집": 2시간마다 텔레그램 답장을 모음 (텔레그램은 24시간만 보관)
# 해제: remove_briefing.ps1

$ErrorActionPreference = "Stop"
$dir = $PSScriptRoot
$py = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
if (-not $py) {
    $py = Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\pythonw.exe"
}
if (-not (Test-Path $py)) { throw "pythonw.exe 를 찾지 못했습니다." }
$script = Join-Path $dir "ring_briefing.py"

$settings = New-ScheduledTaskSettingsSet -WakeToRun -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 1) -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

$briefAction = New-ScheduledTaskAction -Execute $py -Argument "`"$script`" brief --send-at 07:00" -WorkingDirectory $dir
$briefTrigger = New-ScheduledTaskTrigger -Daily -At "06:30"
Register-ScheduledTask -TaskName "링 경제 브리핑" -Action $briefAction -Trigger $briefTrigger `
    -Settings $settings -Principal $principal -Force | Out-Null

$fbAction = New-ScheduledTaskAction -Execute $py -Argument "`"$script`" feedback" -WorkingDirectory $dir
$fbTrigger = New-ScheduledTaskTrigger -Once -At "10:00" -RepetitionInterval (New-TimeSpan -Hours 2)
$fbSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 5) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName "링 브리핑 피드백 수집" -Action $fbAction -Trigger $fbTrigger `
    -Settings $fbSettings -Principal $principal -Force | Out-Null

Write-Host "등록 완료: 매일 06:30 '링 경제 브리핑'(07:00 전송), 2시간마다 '링 브리핑 피드백 수집'"
