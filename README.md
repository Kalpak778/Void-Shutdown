# Void Shutdown

Windows 10/11 desktop utility for monitoring Steam downloads and installations, then optionally powering down your PC.

## Get the executable
Open the **Actions** tab, select **Build Void Shutdown EXE**, choose a successful run, and download its **VoidShutdown-Windows** artifact ZIP. Extract `VoidShutdown.exe` and double-click it. No Python required.

## Safety and limitations
Test mode is enabled on **every launch**. You must explicitly disable it and confirm before real power actions. Steam monitoring is based on local manifest files, **not** an official Steam completion API, so detection remains experimental. Only Steam is supported for automatic installation monitoring; a manual timer is also available. Use test mode with a real Steam download before enabling shutdown. Unknown statuses and paused installations block shutdown.

## Source
Python 3.12+, `python -m pip install -r requirements.txt`, then `python main.py`.
