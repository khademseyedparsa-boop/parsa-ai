' Parsa AI - silent launcher (no console window)
Option Explicit
Dim shell, fso, here, pyw, py, cmd
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
here = fso.GetParentFolderName(WScript.ScriptFullName)
pyw = "C:\Users\parsa\AppData\Local\Programs\Python\Python313\pythonw.exe"
py = "C:\Users\parsa\AppData\Local\Programs\Python\Python313\python.exe"
If Not fso.FileExists(pyw) Then
  If fso.FileExists(py) Then
    pyw = py
  Else
    pyw = "pythonw.exe"
  End If
End If
shell.CurrentDirectory = here
cmd = """" & pyw & """ """ & here & "\app.py"""
shell.Run cmd, 0, False
