"""Measure the direct transfer process. Uses CPython's Windows process handle."""
import os
import subprocess
import threading
import time
from pathlib import Path

if os.name == "nt":
    import ctypes as C
    from ctypes import wintypes as W

    kernel = C.WinDLL("kernel32", use_last_error=True)
    psapi = C.WinDLL("psapi", use_last_error=True)

    class Memory(C.Structure):
        _fields_ = [("size", W.DWORD), ("faults", W.DWORD)] + [
            (name, C.c_size_t) for name in
            ("peak", "working", "peak_paged", "paged", "peak_nonpaged", "nonpaged",
             "pagefile", "peak_pagefile")]

    def cpu_time(proc):
        times = (C.c_ulonglong * 4)()
        refs = [C.byref(times, i * 8) for i in range(4)]
        if not kernel.GetProcessTimes(W.HANDLE(proc._handle), *refs):
            raise C.WinError(C.get_last_error())
        return (times[2] + times[3]) / 1e7

    def finish(proc):
        proc.wait()
        mem = Memory()
        mem.size = C.sizeof(mem)
        if not psapi.GetProcessMemoryInfo(W.HANDLE(proc._handle), C.byref(mem), mem.size):
            raise C.WinError(C.get_last_error())
        return cpu_time(proc), mem.peak
else:
    TICKS = os.sysconf("SC_CLK_TCK")

    def cpu_time(proc):
        fields = Path(f"/proc/{proc.pid}/stat").read_text().rsplit(")", 1)[1].split()
        return (int(fields[11]) + int(fields[12])) / TICKS

    def finish(proc):
        _, status, usage = os.wait4(proc.pid, 0)
        proc.returncode = os.waitstatus_to_exitcode(status)
        return usage.ru_utime + usage.ru_stime, usage.ru_maxrss * 1024


def measure(command, log):
    """Return wall-clock start, exit status, CPU seconds, peak RSS and sampled CPU."""
    stop = threading.Event()
    samples = []
    start = time.perf_counter()
    with subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT) as proc:
        def sample():
            previous, previous_cpu = start, 0.0
            while not stop.wait(0.25):
                try:
                    used = cpu_time(proc)
                except (OSError, ValueError, IndexError):
                    return
                now = time.perf_counter()
                rate = 100 * (used - previous_cpu) / (now - previous)
                samples[:] = [max(rate, samples[0] if samples else 0)]
                previous, previous_cpu = now, used

        monitor = threading.Thread(target=sample, daemon=True)
        monitor.start()
        try:
            cpu, peak = finish(proc)
        except BaseException:
            proc.kill()
            proc.wait()
            raise
        finally:
            stop.set()
            monitor.join()
        return start, proc.returncode, cpu, peak, samples[0] if samples else None
