' Runs Ring hidden and keeps it alive.
' If Ring dies (crash or killed), restart it after 3 seconds.
' Exit code 0 (user said "ring, stop" or Ring is already running) -> stop.
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = dir
Do
    code = sh.Run("pythonw """ & dir & "\ring_assistant.py""", 0, True)
    If code = 0 Then Exit Do
    WScript.Sleep 3000
Loop
