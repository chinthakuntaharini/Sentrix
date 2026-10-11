Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
strPath = fso.GetParentFolderName(WScript.ScriptFullName)

WshShell.CurrentDirectory = strPath

' Check for pythonw or python
strPython = "pythonw.exe"
If fso.FileExists(strPath & "\venv\Scripts\pythonw.exe") Then
    strPython = """" & strPath & "\venv\Scripts\pythonw.exe"""
ElseIf fso.FileExists(strPath & "\.venv\Scripts\pythonw.exe") Then
    strPython = """" & strPath & "\.venv\Scripts\pythonw.exe"""
ElseIf fso.FileExists("C:\Python313\pythonw.exe") Then
    strPython = """C:\Python313\pythonw.exe"""
End If

' Run main.py with 0 (hidden console window)
WshShell.Run strPython & " """ & strPath & "\main.py""", 0, False
