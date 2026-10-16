# pythonw runs detached from the console, which prevents the terminal's
# SIGINT handler from firing during Qt platform initialization.
& "$PSScriptRoot\.venv\Scripts\pythonw.exe" "$PSScriptRoot\epub2tts_gui.py"
