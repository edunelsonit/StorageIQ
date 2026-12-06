import os, sys, subprocess

def is_admin():
    if os.name == "nt":
        try:
            import ctypes
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    return hasattr(os, "geteuid") and os.geteuid() == 0

def relaunch_elevated():
    if is_admin():
        return True
    if os.name == "nt":
        import ctypes
        params = " ".join(f'"{a}"' for a in sys.argv)
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, None, 1)
        return rc > 32
    if sys.platform.startswith("linux"):
        try:
            subprocess.Popen(["pkexec", sys.executable, *sys.argv])
            return True
        except FileNotFoundError:
            return False
    return False
