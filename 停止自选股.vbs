' 自选股 · 停止服务（无窗口）
Option Explicit
Dim fso, ws, dir, pidFile, pid, shellCmd

Set fso = CreateObject("Scripting.FileSystemObject")
Set ws = CreateObject("WScript.Shell")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
pidFile = dir & "\server.pid"

If Not fso.FileExists(pidFile) Then
    MsgBox "未检测到正在运行的服务（找不到 server.pid）。", 64, "自选股"
    WScript.Quit
End If

pid = Trim(fso.OpenTextFile(pidFile).ReadAll)
If pid = "" Then
    fso.DeleteFile pidFile
    MsgBox "未检测到正在运行的服务。", 64, "自选股"
    WScript.Quit
End If

shellCmd = "taskkill /F /PID " & pid
On Error Resume Next
ws.Run shellCmd, 0, True
On Error GoTo 0

If fso.FileExists(pidFile) Then
    fso.DeleteFile pidFile
End If
