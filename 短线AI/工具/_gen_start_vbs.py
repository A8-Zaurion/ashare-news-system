# -*- coding: utf-8 -*-
"""生成一个只启动主服务、不打开浏览器的 VBS（GBK 编码，wscript 可执行）。

为什么用 VBS：README/铁律 8 记录过，本机用 bash 的 nohup 或 Python DETACHED_PROCESS
起的常驻进程会被会话回收；而 wscript 的 WScript.Shell.Run 创建的进程不受会话影响。
"""
import os

WD = r"C:\Users\44924\Desktop\hello\短线AI"
PY = r"C:\Users\44924\AppData\Local\Programs\Python\Python311\pythonw.exe"
OUT = os.path.join(WD, "_启动服务.vbs")

lines = [
    "Option Explicit",
    "Dim WshShell",
    'Set WshShell = CreateObject("WScript.Shell")',
    'WshShell.CurrentDirectory = "%s"' % WD,
    'WshShell.Run """%s"" -u -m src.main", 0, False' % PY,
]
with open(OUT, "w", encoding="gbk") as f:
    f.write("\r\n".join(lines) + "\r\n")
print("written:", OUT)
