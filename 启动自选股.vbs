' 自选股 · 无窗口启动（不弹 cmd 黑框，双击即启动服务并自动打开浏览器）
Option Explicit
Dim fso, ws, dir, pythonw, i

Set fso = CreateObject("Scripting.FileSystemObject")
Set ws = CreateObject("WScript.Shell")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
ws.CurrentDirectory = dir

If Not fso.FileExists(dir & "\start.py") Then
    MsgBox "未找到 start.py，请确保本脚本与项目文件在同一目录。" & vbCrLf & "如使用免安装版，请双击 dist\自选股.exe。", 48, "自选股"
    WScript.Quit
End If

' 候选 pythonw 路径（绝对路径存在则优先，否则回退 PATH 中的 pythonw.exe）
Dim candidates
candidates = Array( _
    "C:\Program Files\Python313\pythonw.exe", _
    "C:\Program Files\Python312\pythonw.exe", _
    "C:\Program Files\Python311\pythonw.exe", _
    "C:\Program Files\Python310\pythonw.exe", _
    "C:\Program Files\Python39\pythonw.exe", _
    "C:\Python313\pythonw.exe", _
    "C:\Python312\pythonw.exe", _
    "C:\Python311\pythonw.exe", _
    "C:\Python310\pythonw.exe", _
    "C:\Python39\pythonw.exe")

pythonw = ""
For i = 0 To UBound(candidates)
    If fso.FileExists(candidates(i)) Then
        pythonw = candidates(i)
        Exit For
    End If
Next
If pythonw = "" Then pythonw = "pythonw.exe"  ' 回退：依赖 PATH

On Error Resume Next
ws.Run """" & pythonw & """ """ & dir & "\start.py""", 0, False
On Error GoTo 0
