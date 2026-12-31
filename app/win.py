"""The Windows parts: scheduling a wake-up, sleeping, waking the screen and clicking."""
import ctypes
import msvcrt
import os
import re
import subprocess
import sys
import tempfile
import winreg
from ctypes import wintypes
from pathlib import Path
from xml.sax.saxutils import escape

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_DISPLAY_REQUIRED = 0x80000000, 0x1, 0x2
WAKE_TIMERS = "bd3b718a-0680-4d9d-8ab2-e1d2b4ac806d"  # power plan setting "Allow wake timers"


def _run(*args):
    return subprocess.run(args, capture_output=True, text=True, errors="replace",
                          creationflags=NO_WINDOW, timeout=30)


# ---------------------------------------------------------------- files

def open_unshared(path):
    """Open a file for reading while nothing else can write to it. OSError if something already is."""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    f = k.CreateFileW
    f.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
                  wintypes.HANDLE]
    f.restype = wintypes.HANDLE
    handle = f(str(path), 0x80000000, 0x1, None, 3, 0x08000000, None)  # read, others may read, must exist, in order
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    return os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY), "rb")


# ---------------------------------------------------------------- starting with Windows

RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"


def python():
    """Python without a console window."""
    exe = Path(sys.executable)
    return exe.with_name("pythonw.exe") if exe.with_name("pythonw.exe").exists() else exe


def starts_with_windows(name):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN) as k:
            return bool(winreg.QueryValueEx(k, name)[0])
    except OSError:
        return False


def start_with_windows(name, on, script="", *args):
    """Add script to what Windows starts when this user signs in, or take it out."""
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN) as k:
        if on:
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, subprocess.list2cmdline([str(python()), str(script), *args]))
        else:
            try:
                winreg.DeleteValue(k, name)
            except FileNotFoundError:
                pass


# ---------------------------------------------------------------- scheduled task

def task_xml(when, exe, arguments, user, folder, daily=False):
    """A task that wakes the PC, once or every day. `when` is a local datetime."""
    what = "Wakes the PC for the Night Uploader wake test."
    start = f"<StartBoundary>{when:%Y-%m-%dT%H:%M:%S}</StartBoundary><Enabled>true</Enabled>"
    trigger, limit = f"<TimeTrigger>{start}</TimeTrigger>", "PT10M"
    if daily:
        what = "Wakes the PC to upload the Night Uploader queue."
        trigger = (f"<CalendarTrigger>{start}<ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>"
                   "</CalendarTrigger>")
        limit = "PT0S"  # no limit: a night's uploads take hours
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>{what}</Description></RegistrationInfo>
  <Triggers>{trigger}</Triggers>
  <Principals><Principal id="Author">
    <UserId>{escape(user)}</UserId><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel>
  </Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>false</StartWhenAvailable>
    <Enabled>true</Enabled>
    <WakeToRun>true</WakeToRun>
    <ExecutionTimeLimit>{limit}</ExecutionTimeLimit>
    <Priority>5</Priority>
  </Settings>
  <Actions Context="Author"><Exec>
    <Command>{escape(exe)}</Command>
    <Arguments>{escape(arguments)}</Arguments>
    <WorkingDirectory>{escape(folder)}</WorkingDirectory>
  </Exec></Actions>
</Task>
"""


def create_wake_task(name, when, script, *args, daily=False):
    user = f"{os.environ['USERDOMAIN']}\\{os.environ['USERNAME']}"
    xml = task_xml(when, str(python()), subprocess.list2cmdline([str(script), *args]), user, str(Path(script).parent),
                   daily)
    fd, path = tempfile.mkstemp(suffix=".xml")
    os.close(fd)
    try:
        Path(path).write_text(xml, encoding="utf-16")
        r = _run("schtasks", "/Create", "/TN", name, "/XML", path, "/F")
    finally:
        os.unlink(path)
    if r.returncode:
        raise RuntimeError((r.stderr or r.stdout).strip() or "Windows refused to create the scheduled task.")


def delete_task(name):
    return _run("schtasks", "/Delete", "/TN", name, "/F")


def task_exists(name):
    return _run("schtasks", "/Query", "/TN", name).returncode == 0


def remove_task(name):
    """Delete a task and make sure it's gone. RuntimeError if it isn't."""
    if task_exists(name):
        r = delete_task(name)
        if task_exists(name):
            raise RuntimeError((r.stderr or r.stdout).strip() or "Windows kept the scheduled task.")


# ---------------------------------------------------------------- power

def wake_timers_state():
    """0 = off, 1 = on, 2 = important ones only, None = couldn't tell (plugged-in value)."""
    out = _run("powercfg", "/q", "SCHEME_CURRENT", "SUB_SLEEP", WAKE_TIMERS).stdout
    values = re.findall(r"0x([0-9a-fA-F]{8})\s*$", out, re.M)
    return int(values[-2], 16) if len(values) >= 2 else None  # last two lines: plugged in, battery


def enable_wake_timers():
    _run("powercfg", "/setacvalueindex", "SCHEME_CURRENT", "SUB_SLEEP", WAKE_TIMERS, "1")
    _run("powercfg", "/setactive", "SCHEME_CURRENT")
    return wake_timers_state() == 1


class _GUID(ctypes.Structure):
    _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]


SUB_NONE = _GUID(0xFEA3413E, 0x7E05, 0x4911, (ctypes.c_ubyte * 8)(0x9A, 0x71, 0x70, 0x03, 0x31, 0xF1, 0xC2, 0x94))
CONSOLELOCK = _GUID(0x0E796BDB, 0x100D, 0x47D6, (ctypes.c_ubyte * 8)(0xA2, 0xD5, 0xF7, 0xD2, 0xDA, 0xA5, 0x1F, 0x51))


def logon_after_sleep():
    """Whether Windows shows the logon screen after sleep (plugged in). None = couldn't tell."""
    power = ctypes.WinDLL("powrprof")
    scheme, value = ctypes.POINTER(_GUID)(), wintypes.DWORD()
    power.PowerGetActiveScheme.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.POINTER(_GUID))]
    power.PowerReadACValueIndex.argtypes = [ctypes.c_void_p] + [ctypes.POINTER(_GUID)] * 3 + [
        ctypes.POINTER(wintypes.DWORD)]
    if power.PowerGetActiveScheme(None, ctypes.byref(scheme)):
        return None
    try:
        failed = power.PowerReadACValueIndex(None, scheme, ctypes.byref(SUB_NONE), ctypes.byref(CONSOLELOCK),
                                             ctypes.byref(value))
    finally:
        free = ctypes.windll.kernel32.LocalFree
        free.argtypes, free.restype = [ctypes.c_void_p], ctypes.c_void_p
        free(scheme)
    return None if failed else bool(value.value)


def set_logon_after_sleep(on):
    """Runs powercfg as administrator (Windows asks first). False if that was declined."""
    f = ctypes.windll.shell32.ShellExecuteW
    f.argtypes = [wintypes.HWND] + [wintypes.LPCWSTR] * 4 + [ctypes.c_int]
    f.restype = ctypes.c_ssize_t
    command = (f"/c powercfg /SETACVALUEINDEX SCHEME_CURRENT SUB_NONE CONSOLELOCK {int(on)}"
               " && powercfg /SETACTIVE SCHEME_CURRENT")
    return f(None, "runas", "cmd.exe", command, None, 0) > 32


def clocks():
    """(seconds since boot, the same without time spent asleep). The gap grows only while asleep."""
    k = ctypes.windll.kernel32
    k.GetTickCount64.restype = ctypes.c_ulonglong
    awake = ctypes.c_ulonglong()
    k.QueryUnbiasedInterruptTime(ctypes.byref(awake))
    return k.GetTickCount64() / 1000, awake.value / 1e7


def since_wake():
    """Seconds since the PC last woke from sleep, or None if it hasn't slept since it was started."""
    now, woke = ctypes.c_ulonglong(), ctypes.c_ulonglong()
    ctypes.WinDLL("kernelbase").QueryInterruptTime(ctypes.byref(now))
    f = ctypes.WinDLL("powrprof").CallNtPowerInformation
    f.argtypes = [ctypes.c_int, ctypes.c_void_p, wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG]
    failed = f(14, None, 0, ctypes.byref(woke), 8)  # LastWakeTime
    return None if failed or not woke.value else (now.value - woke.value) / 1e7


class _LASTINPUT(ctypes.Structure):
    _fields_ = [("Size", wintypes.UINT), ("Time", wintypes.DWORD)]


def idle():
    """Seconds since the mouse or keyboard was last used."""
    last, ticks = _LASTINPUT(ctypes.sizeof(_LASTINPUT)), ctypes.windll.kernel32.GetTickCount
    ticks.restype = wintypes.DWORD
    ctypes.windll.user32.GetLastInputInfo(ctypes.byref(last))
    return ((ticks() - last.Time) & 0xFFFFFFFF) / 1000


def slept_total():
    total, awake = clocks()
    return total - awake


class _LUID(ctypes.Structure):
    _fields_ = [("Low", wintypes.DWORD), ("High", wintypes.LONG)]


class _PRIVILEGES(ctypes.Structure):
    _fields_ = [("Count", wintypes.DWORD), ("Luid", _LUID), ("Attributes", wintypes.DWORD)]


def _allow_sleep_call():
    """SetSuspendState needs the shutdown privilege switched on for this process."""
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.GetCurrentProcess.restype = wintypes.HANDLE
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    adv.LookupPrivilegeValueW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.POINTER(_LUID)]
    adv.AdjustTokenPrivileges.argtypes = [wintypes.HANDLE, wintypes.BOOL, ctypes.POINTER(_PRIVILEGES),
                                          wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]
    token = wintypes.HANDLE()
    if not adv.OpenProcessToken(k.GetCurrentProcess(), 0x28, ctypes.byref(token)):
        return
    try:
        p = _PRIVILEGES(1, _LUID(), 2)
        if adv.LookupPrivilegeValueW(None, "SeShutdownPrivilege", ctypes.byref(p.Luid)):
            adv.AdjustTokenPrivileges(token, False, ctypes.byref(p), 0, None, None)
    finally:
        k.CloseHandle(token)


def sleep_pc():
    """Sleep with wake timers left on. Returns False if Windows refused; returns after the PC wakes."""
    _allow_sleep_call()
    f = ctypes.WinDLL("powrprof").SetSuspendState
    f.argtypes, f.restype = [ctypes.c_ubyte] * 3, ctypes.c_ubyte
    return bool(f(0, 0, 0))


def shut_down():
    """Turn the PC off. Returns False if Windows refused. Nothing is forced: a program with unsaved work can stop it."""
    try:
        return _run("shutdown", "/s", "/t", "0").returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def keep_awake(on, screen=True):
    f = ctypes.windll.kernel32.SetThreadExecutionState
    f.argtypes, f.restype = [wintypes.DWORD], wintypes.DWORD
    f(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0) | (ES_DISPLAY_REQUIRED if on and screen else 0))


# ---------------------------------------------------------------- mouse

def _mouse(flags, dx=0, dy=0):
    f = ctypes.windll.user32.mouse_event
    f.argtypes, f.restype = [wintypes.DWORD] * 4 + [ctypes.c_size_t], None
    f(flags, dx & 0xFFFFFFFF, dy & 0xFFFFFFFF, 0, 0)


def wake_screen():
    """Mouse movement is what makes Windows turn the monitor back on after a timed wake."""
    _mouse(0x1, 8, 0)
    _mouse(0x1, -8, 0)


def click_window(hwnd):
    """A real mouse click in the middle of a window/control. False if Windows blocked it (e.g. locked)."""
    u = ctypes.windll.user32
    u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    r = wintypes.RECT()
    if not u.GetWindowRect(hwnd, ctypes.byref(r)):
        return False
    if not u.SetCursorPos((r.left + r.right) // 2, (r.top + r.bottom) // 2):
        return False
    _mouse(0x2)
    _mouse(0x4)
    return True
