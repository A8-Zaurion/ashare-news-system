Option Explicit
Dim WshShell
Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = "C:\Users\44924\Desktop\hello\¶ÌÏßAI"
WshShell.Run """C:\Users\44924\AppData\Local\Programs\Python\Python311\pythonw.exe"" -u -m src.main", 0, False
