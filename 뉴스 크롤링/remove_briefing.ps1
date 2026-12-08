# 링의 아침 경제 브리핑 작업 스케줄러 등록 해제
foreach ($name in "링 경제 브리핑", "링 브리핑 피드백 수집") {
    if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $name -Confirm:$false
        Write-Host "해제: $name"
    }
}
