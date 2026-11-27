' QuickOTP — Hidden launcher (called by START_APP.bat)
' If QuickOTP is already running, main.py's SingleInstanceGuard signals it
' to bring the Dashboard to the front and exits immediately.

Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

scriptsDir = fso.GetParentFolderName(WScript.ScriptFullName)
appDir = fso.GetParentFolderName(scriptsDir)
pythonw = appDir & "\venv\Scripts\pythonw.exe"
mainPy = appDir & "\src\main.py"

If Not fso.FileExists(pythonw) Then
    MsgBox "Python virtual environment not found at:" & vbCrLf & pythonw & vbCrLf & vbCrLf & "Please check your installation.", 16, "QuickOTP"
    WScript.Quit 1
End If

shell.CurrentDirectory = appDir
' 0 = Hidden window, False = Do not wait for exit
shell.Run """" & pythonw & """ """ & mainPy & """", 0, False
