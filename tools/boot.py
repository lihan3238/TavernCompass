"""The double-click start of a release, installed as sitecustomize.py in its Windows runtime
(tools/runtime.py puts it in runtime/<id>/).

The program folder's 酒馆罗盘.exe is a copy of that runtime's pythonw.exe (signed by the Python
Software Foundation, where a launcher of our own would be unsigned), next to a copy of its DLL and a
python3XX._pth that points into runtime/<id>/. Double-clicked, it has no script to run: this starts
the launcher, TavernCompass.pyw, with the runtime's own pythonw.exe and exits, so nothing keeps
running from the copies in the program folder and the launcher can replace them. Any other start
(a script, -c, -m, python.exe's console) is left alone.
"""
import os
import sys

if sys.argv == [""] and os.path.basename(sys.executable).lower() != "python.exe":  # nothing to run, no console
    _rt = os.path.dirname(os.path.abspath(__file__))
    _root = os.path.dirname(os.path.dirname(_rt))
    _script = os.path.join(_root, "TavernCompass.pyw")
    if os.path.isfile(_script):
        try:
            import subprocess
            subprocess.Popen([os.path.join(_rt, "pythonw.exe"), _script, "--after", str(os.getpid())], cwd=_root,
                             creationflags=0x00000008 | 0x00000200, close_fds=True)  # DETACHED_PROCESS, NEW_PROCESS_GROUP
        except Exception as e:  # nowhere else to say it: pythonw has no console
            try:
                _log = os.path.join(os.environ.get("APPDATA", _root), "TavernCompass", "error.log")
                os.makedirs(os.path.dirname(_log), exist_ok=True)
                with open(_log, "a", encoding="utf-8") as _f:
                    _f.write(f"could not start {_script}: {e!r}\n")
            except OSError:
                pass
        os._exit(0)
