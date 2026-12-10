' Start AI Quota Meter without a console window.
Set shell = CreateObject("Wscript.Shell")
Set files = CreateObject("Scripting.FileSystemObject")
folder = files.GetParentFolderName(WScript.ScriptFullName)
shell.Run """" & folder & "\Launch AI Quota Meter.cmd""", 0, False
