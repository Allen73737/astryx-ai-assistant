' Runs at Windows sign-in, without a window: starts Astryx's ears, which open Astryx hidden and listen for a call.
Set fso = CreateObject("Scripting.FileSystemObject")
root = fso.GetParentFolderName(WScript.ScriptFullName)
Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = root & "\backend"
WshShell.Run """" & root & "\backend\.venv\Scripts\pythonw.exe"" """ & root & "\backend\ears.py""", 0, False
