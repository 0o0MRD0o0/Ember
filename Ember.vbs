' Ember silent launcher — no console window.
' Double-click this file (or the desktop shortcut) to start the app.
Option Explicit

Dim fso, sh, root, pythonw, cmd
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")

root = fso.GetParentFolderName(WScript.ScriptFullName)
pythonw = root & "\.venv\Scripts\pythonw.exe"

If Not fso.FileExists(pythonw) Then
    MsgBox "Ember is not installed yet." & vbCrLf & vbCrLf & _
           "Run install.ps1 in this folder once, then try again.", _
           vbExclamation, "Ember"
    WScript.Quit 1
End If

sh.CurrentDirectory = root
cmd = """" & pythonw & """ """ & root & "\main.py"""
sh.Run cmd, 0, False
