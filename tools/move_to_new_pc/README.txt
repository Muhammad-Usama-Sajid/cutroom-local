MOVE CUTROOM LOCAL TO A NEW PC
==============================

You need: a USB or external drive with at least 16 GB free, and internet on the new PC.
Time: packing about 15-30 minutes; setup about 30-60 minutes (most of it is downloading programs).


ON THE OLD PC
-------------
1. Tell Claude: "I am packing for the new laptop now". Wait until Claude says everything is committed
   (so no helper is changing files while you copy).
2. Plug in the USB / external drive.
3. Open the folder  C:\Users\User\VideoEditor\tools\move_to_new_pc
4. Double-click  PACK.bat
5. It shows what it will copy (about 10 GB) and the drives it found.
   Type the drive letter of your USB drive (for example E) and press Enter.
6. Wait until it says DONE. Now the drive has one folder: CutroomMove.
   Inside it: VideoEditor, CutroomData, CutroomEngines, Cutroom-Golden, ClaudeProject, FFmpeg,
   manifest.json, requirements-lock.txt, SETUP.bat, setup_new_pc.ps1, README.txt.


ON THE NEW PC
-------------
1. Sign in to Windows with your own account (the one you will use for Cutroom).
2. Plug in the drive. Copy the whole CutroomMove folder to the desktop (copying first is faster than
   working from the USB drive).
3. Open the CutroomMove folder on the desktop and double-click  SETUP.bat
   - If Windows says "Windows protected your PC": click "More info", then "Run anyway".
   - If it asks "Do you want to allow this app to make changes": click Yes (programs are being installed).
4. It does everything by itself:
   - installs Python 3.13, Git, Node.js, Inno Setup, GitHub CLI, Gitleaks and VS Code (winget);
   - puts the same FFmpeg 9.0.2 in place and adds it to the PATH;
   - copies the folders to the same places as on the old PC:
       C:\Users\<you>\VideoEditor
       C:\Users\<you>\AppData\Local\Cutroom Local
       C:\Users\<you>\CutroomEngines
       C:\Users\<you>\Cutroom-Golden
   - makes Cutroom's Python environment (.venv) with exactly the same package versions;
   - makes the stable folder C:\Users\<you>\Cutroom-Run;
   - gives Claude Code its memory of this project and connects Cutroom to Claude (MCP)
     - answer "y" when it asks;
   - makes the two desktop shortcuts: "Run Cutroom Local (latest)" and "Run Cutroom Local (stable)";
   - checks FFmpeg, the Python packages and runs two quick tests.
5. At the end it says ALL GOOD, or lists what to look at.
   If something failed, you can double-click SETUP.bat again: finished steps are skipped.


AFTER SETUP (only you can do these)
-----------------------------------
1. Restart the PC once (so every new program is on the PATH).
2. Open VS Code > File > Open Folder > C:\Users\<you>\VideoEditor. Open Claude Code and sign in.
3. Start Cutroom with the desktop shortcut > Settings > Connections: type your API keys again.
   (Windows keeps keys locked to one PC, so they could not be copied. Nothing else is lost.)
4. In PowerShell type:  gh auth login   (for the GitHub backup).
5. Install the newest NVIDIA driver (the "NVIDIA app" from nvidia.com) for the RTX 2060.
6. Tell Claude: "setup done on the new laptop". Claude then runs the full test suite there and starts the
   NVIDIA work (faster exports and AI on the graphics card).

Keep the old PC as it is until Claude says the new one passed all tests.
