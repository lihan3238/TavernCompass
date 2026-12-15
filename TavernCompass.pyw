# Double-click to start the overlay without a console window (pythonw runs .pyw files).
# pythonw discards stderr, so errors go to %APPDATA%\TavernCompass\error.log.
import os
import sys
import traceback
from pathlib import Path

log_dir = Path(os.environ.get("APPDATA", Path.home())) / "TavernCompass"
log_dir.mkdir(parents=True, exist_ok=True)
sys.stderr = open(log_dir / "error.log", "a", encoding="utf-8", buffering=1)

try:
    from taverncompass.app import main

    sys.exit(main())
except SystemExit:
    raise
except BaseException:
    traceback.print_exc()
    raise
