' 总看板 Launcher v1 (2026-10-07)
' 三合一：短线看板 / 消息看板 / 模拟盘看板 → 收进同一窗口，顶部标签切换。
' 打开 http://localhost:8000/all （原三个网址 /、/news-board、/sim 照常可用）
'
' NOTE: 本文件必须是 GBK(ANSI) 编码。wscript.exe 按 ANSI 解析 .vbs，
'       写成 UTF-8 会导致中文乱码 / 脚本静默失效。

Option Explicit

Dim WshShell, FSO, ProjectDir, url, ts, q, waited, tempFile, tempText, tsFile, needStart
Set WshShell = CreateObject("WScript.Shell")
Set FSO = CreateObject("Scripting.FileSystemObject")
q = Chr(34)

' === 健康检查：僵尸 python 进程可能占着 8000 却不响应 ===
' 只看端口 LISTENING 会把僵尸误判为健康 → 必须发真实 HTTP GET 看是否 200。
Function ServerAlive()
    On Error Resume Next
    Dim h
    Set h = CreateObject("WinHttp.WinHttpRequest.5.1")
    If Err.Number <> 0 Then
        Err.Clear
        ServerAlive = False
        Exit Function
    End If
    h.SetTimeouts 5000, 5000, 5000, 5000
    h.Open "GET", "http://localhost:8000/", False
    h.Send
    If Err.Number <> 0 Then
        Err.Clear
        ServerAlive = False
    ElseIf h.Status = 200 Then
        ServerAlive = True
    Else
        ServerAlive = False
    End If
    On Error Goto 0
End Function

Sub KillPortOwner()
    ' 强杀占用 8000 的僵尸进程
    WshShell.Run "cmd /c for /f ""tokens=5"" %p in ('netstat -ano ^| findstr LISTENING ^| findstr :8000') do taskkill /F /PID %p >nul 2>&1", 0, True
End Sub

' 项目目录：本脚本同级的「短线AI」
ProjectDir = FSO.GetParentFolderName(WScript.ScriptFullName) & "\短线AI"

' 探测端口
tempFile = FSO.GetSpecialFolder(2) & "\_pt.tmp"
WshShell.Run "cmd /c netstat -ano 2>nul | findstr "":8000 "" > """ & tempFile & """", 0, True
tempText = ""
If FSO.FileExists(tempFile) Then
    Set tsFile = FSO.OpenTextFile(tempFile, 1)
    If Not tsFile.AtEndOfStream Then
        tempText = tsFile.ReadAll()
    End If
    tsFile.Close
    FSO.DeleteFile tempFile
End If

needStart = False
If Len(tempText) = 0 Then
    needStart = True
ElseIf Not ServerAlive() Then
    ' v2.10.23（2026-10-09）：服务忙时（早高峰抓消息/选股）看板首页可能 2.5 秒渲染不完
    '   → 会被误判成"僵尸"而误杀 → 08:55 杀掉活着的服务 → 9:00 选股错过。
    ' 改为：**等 10 秒再探一次，两次都失败才当僵尸**。
    WScript.Sleep 10000
    If Not ServerAlive() Then
        needStart = True
        KillPortOwner
        WScript.Sleep 1500
    End If
End If

If needStart Then
    ' v2.10.137（2026-10-22 19:45 服务假死根因）：**必须把 stdout/stderr 重定向到文件**。
    '   原来直接继承 cmd 控制台窗口，窗口最小化后输出缓冲区写满 → 写操作阻塞
    '   → 主线程卡在 logging emit → 整个事件循环停摆 → 8000 监听但接口全部超时。
    '   实测 2026-10-22 19:30 卡死 13 分钟（py-spy 抓到主线程停在 logging.emit）。
    ' 用系统 Python 3.11 起服务（主系统跑 Python311）
    WshShell.Run "cmd /c cd /d """ & ProjectDir & """ && C:\Users\44924\AppData\Local\Programs\Python\Python311\python.exe -m src.main > 日志\console.out.log 2>&1", 7, False

    ' 最多等 30 秒，要求真实 HTTP 200 才算就绪
    waited = 0
    ' v2.10.137：30 → 90 秒。实测启动(拉股票列表+建库连接)要 60 秒左右才监听 8000，
    '   原来 30 秒必超时 → 每次双击都弹"服务可能未就绪"的误报框。
    Do While waited < 90
        WScript.Sleep 1000
        waited = waited + 1
        WshShell.Run "cmd /c netstat -ano 2>nul | findstr "":8000 "" > """ & tempFile & """", 0, True
        tempText = ""
        If FSO.FileExists(tempFile) Then
            Set tsFile = FSO.OpenTextFile(tempFile, 1)
            If Not tsFile.AtEndOfStream Then
                tempText = tsFile.ReadAll()
            End If
            tsFile.Close
            FSO.DeleteFile tempFile
        End If
        If Len(tempText) > 0 Then
            WScript.Sleep 1500
            If ServerAlive() Then Exit Do
        End If
    Loop

    If Not ServerAlive() Then
        MsgBox "看板服务未能在 30 秒内就绪（端口 8000）。" & vbCrLf & _
               "请检查：1) Python 路径  2) 端口 8000 是否被占用  3) 在 CMD 里手动跑一次看报错", _
               vbExclamation, "总看板 - 启动失败"
    End If

    WScript.Sleep 2000
End If

' 刷新板块缓存（与短线看板一致，非阻塞）

' 打开总看板（APP 模式，无地址栏）
ts = Year(Now) & Right("0" & Month(Now), 2) & Right("0" & Day(Now), 2) & _
     Right("0" & Hour(Now), 2) & Right("0" & Minute(Now), 2)
url = "http://localhost:8000/all?v=" & ts

Dim Chrome, Edge, appArgs
Chrome = "C:\Program Files\Google\Chrome\Application\chrome.exe"
Edge   = "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
appArgs = " --app=" & q & url & q & " --window-size=1440,900 --new-window"

On Error Resume Next
If FSO.FileExists(Chrome) Then
    WshShell.Run q & Chrome & q & appArgs, 1, False
ElseIf FSO.FileExists(Edge) Then
    WshShell.Run q & Edge & q & appArgs, 1, False
Else
    WshShell.Run "cmd /c start " & q & q & " " & q & url & q, 1, False
End If
On Error Goto 0

Set WshShell = Nothing
Set FSO = Nothing
