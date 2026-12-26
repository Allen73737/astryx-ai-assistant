Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = "c:\My_Project\Jarvis"
WshShell.Run "cmd.exe /c Start_Jarvis.bat", 0, False
