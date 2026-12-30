#!/usr/bin/env python3
"""
Solum demo launcher. One command to try Solum with sample data, no setup:

    python start_demo.py

It installs the dependencies (first run only), loads the sample memory into a
throwaway SQLite database, starts the server, and opens your browser at
http://localhost:4320. Everything is local. Nothing leaves your machine.

This is the DEMO. To run your own Solum, see the README "Getting started".
"""
import os
import sys
import time
import shutil
import threading
import subprocess
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = os.environ.get("SOLUM_PORT", "4320")
URL = f"http://localhost:{PORT}"


# Ubuntu, Debian and Raspberry Pi OS refuse "pip install" into the system Python, so the demo
# keeps its libraries in its own folder. Delete the folder to remove them.
DEMO_ENV = os.path.join(HERE, ".demo-venv")
# mcp.server.fastmcp only exists in mcp 1.x, so this also catches a version that is too new.
CHECK = "import mcp.server.fastmcp, fastembed, numpy, uvicorn, starlette"


def ensure_deps():
    """Return a Python that has everything installed. Installs on the first run only."""
    if sys.version_info < (3, 11):
        sys.exit(f"[demo] Solum needs Python 3.11 or newer. This is Python {sys.version.split()[0]}.")
    if subprocess.call([sys.executable, "-c", CHECK], stderr=subprocess.DEVNULL) == 0:
        return sys.executable
    python = os.path.join(DEMO_ENV, *(("Scripts", "python.exe") if os.name == "nt" else ("bin", "python")))
    # Closing the demo during its first run leaves this folder without pip. --clear starts it over.
    if not os.path.exists(python) or subprocess.call(
            [python, "-m", "pip", "--version"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) != 0:
        print("[demo] First run: making a folder for the libraries (.demo-venv)...")
        if subprocess.call([sys.executable, "-m", "venv", "--clear", DEMO_ENV]) != 0:
            # venv leaves a half made folder behind when pip is missing. Remove it so the next run starts clean.
            shutil.rmtree(DEMO_ENV, ignore_errors=True)
            sys.exit("[demo] Python could not make that folder. On Ubuntu, Debian or Raspberry Pi OS run:\n"
                     "         sudo apt install python3-venv\n"
                     "       then start the demo again.")
    if subprocess.call([python, "-c", CHECK], stderr=subprocess.DEVNULL) != 0:
        print("[demo] Installing the libraries (first run only, about a minute)...")
        if subprocess.call([python, "-m", "pip", "install", "--disable-pip-version-check", "-r",
                            os.path.join(HERE, "requirements.txt")]) != 0:
            sys.exit("[demo] The install did not finish. Check your internet connection and start the demo again.")
    return python


# The demo wipes its database on every run, so it must never share a folder with a real install,
# which keeps its memory in data/brain.db.
DEMO_DATA = os.path.join(HERE, "data", "demo")


def prep_db():
    """Copy the sample database into the demo's own folder. Fresh each run, so the demo resets."""
    data = DEMO_DATA
    os.makedirs(data, exist_ok=True)
    dst = os.path.join(data, "brain.db")
    for ext in ("", "-wal", "-shm"):
        p = dst + ext
        if os.path.exists(p):
            os.remove(p)
    shutil.copy(os.path.join(HERE, "solum_demo.db"), dst)


def open_when_ready():
    """Wait for the server to answer, then open the browser."""
    for _ in range(60):
        time.sleep(1)
        try:
            urllib.request.urlopen(URL + "/health", timeout=1)
            break
        except Exception:
            continue
    print(f"\n[demo] Solum demo is live -> {URL}\n")
    try:
        import webbrowser
        webbrowser.open(URL)
    except Exception:
        pass


def main():
    python = ensure_deps()
    prep_db()
    env = dict(os.environ)
    env["SOLUM_DB_BACKEND"] = "sqlite"
    env["SOLUM_DEMO_MODE"] = "true"
    env["SOLUM_DATA_DIR"] = DEMO_DATA
    env.setdefault("SOLUM_PORT", PORT)
    print(f"[demo] Starting the Solum demo. Open {URL} when it says it is ready.")
    threading.Thread(target=open_when_ready, daemon=True).start()
    try:
        subprocess.run([python, os.path.join(HERE, "server.py")], env=env)
    except KeyboardInterrupt:
        pass  # Ctrl+C is how you stop the demo


if __name__ == "__main__":
    main()
