# Launch Citavex Reference Manager and open it in the default browser
$py = "D:\Antigravity\.venv\Scripts\python.exe"
$srv = "D:\Antigravity\app\server.py"
Start-Process "http://127.0.0.1:8765"
& $py $srv
