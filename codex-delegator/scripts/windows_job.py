"""Run one command in a Windows Job Object. Python 3.10+, standard library only.

taskkill /T follows parent links and misses a process whose parent has already exited. A job does not:
every descendant belongs to it, and the job reports how many are still alive.
"""
from __future__ import annotations

import subprocess
import time

import delegator_core as core

CREATE_SUSPENDED = 0x00000004


class WindowsJob:
    """Hold a process and all its descendants, so that all of them can be stopped and counted."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        class BasicLimits(ctypes.Structure):
            _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64),
                        ("flags", wintypes.DWORD), ("minimum_working_set", ctypes.c_size_t),
                        ("maximum_working_set", ctypes.c_size_t), ("active_process_limit", wintypes.DWORD),
                        ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD),
                        ("scheduling", wintypes.DWORD)]

        class IoCounters(ctypes.Structure):
            _fields_ = [(name, ctypes.c_uint64) for name in
                        ("read_operations", "write_operations", "other_operations",
                         "read_bytes", "write_bytes", "other_bytes")]

        class ExtendedLimits(ctypes.Structure):
            _fields_ = [("basic", BasicLimits), ("io", IoCounters),
                        ("process_memory", ctypes.c_size_t), ("job_memory", ctypes.c_size_t),
                        ("peak_process_memory", ctypes.c_size_t), ("peak_job_memory", ctypes.c_size_t)]

        class Accounting(ctypes.Structure):
            _fields_ = [("user_time", ctypes.c_int64), ("kernel_time", ctypes.c_int64),
                        ("period_user_time", ctypes.c_int64), ("period_kernel_time", ctypes.c_int64),
                        ("page_faults", wintypes.DWORD), ("total_processes", wintypes.DWORD),
                        ("active_processes", wintypes.DWORD), ("terminated_processes", wintypes.DWORD)]

        class ThreadEntry(ctypes.Structure):
            _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD),
                        ("thread_id", wintypes.DWORD), ("owner_pid", wintypes.DWORD),
                        ("base_priority", wintypes.LONG), ("delta_priority", wintypes.LONG),
                        ("flags", wintypes.DWORD)]

        self.ctypes, self.Accounting, self.ThreadEntry = ctypes, Accounting, ThreadEntry
        self.api = ctypes.WinDLL("kernel32", use_last_error=True)
        signatures = {
            "CreateJobObjectW": ([ctypes.c_void_p, wintypes.LPCWSTR], wintypes.HANDLE),
            "SetInformationJobObject": ([wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD], wintypes.BOOL),
            "QueryInformationJobObject": ([wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                           wintypes.DWORD, ctypes.c_void_p], wintypes.BOOL),
            "AssignProcessToJobObject": ([wintypes.HANDLE, wintypes.HANDLE], wintypes.BOOL),
            "TerminateJobObject": ([wintypes.HANDLE, wintypes.UINT], wintypes.BOOL),
            "OpenProcess": ([wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE),
            "CreateToolhelp32Snapshot": ([wintypes.DWORD, wintypes.DWORD], wintypes.HANDLE),
            "Thread32First": ([wintypes.HANDLE, ctypes.POINTER(ThreadEntry)], wintypes.BOOL),
            "Thread32Next": ([wintypes.HANDLE, ctypes.POINTER(ThreadEntry)], wintypes.BOOL),
            "OpenThread": ([wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE),
            "ResumeThread": ([wintypes.HANDLE], wintypes.DWORD),
            "CloseHandle": ([wintypes.HANDLE], wintypes.BOOL)}
        for name, (args, result) in signatures.items():
            function = getattr(self.api, name)
            function.argtypes, function.restype = args, result
        self.handle = self.api.CreateJobObjectW(None, None)
        self.assigned = False
        self.termination_confirmed = False
        self.termination_error = None
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            limits = ExtendedLimits()
            limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE; no breakaway.
            if not self.api.SetInformationJobObject(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
                raise ctypes.WinError(ctypes.get_last_error())
        except BaseException:
            self.api.CloseHandle(self.handle)
            self.handle = None
            raise

    def assign_and_resume(self, child):
        ctypes, api = self.ctypes, self.api
        # The child is still suspended and cannot create descendants before assignment.
        process = api.OpenProcess(0x0101, False, child.pid)  # SET_QUOTA | TERMINATE
        if not process:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if not api.AssignProcessToJobObject(self.handle, process):
                raise ctypes.WinError(ctypes.get_last_error())
            self.assigned = True
        finally:
            api.CloseHandle(process)
        snapshot = api.CreateToolhelp32Snapshot(0x00000004, 0)  # TH32CS_SNAPTHREAD
        if snapshot == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            entry = self.ThreadEntry()
            entry.size = ctypes.sizeof(entry)
            found = []
            more = api.Thread32First(snapshot, ctypes.byref(entry))
            while more:
                if entry.owner_pid == child.pid:
                    found.append(entry.thread_id)
                entry.size = ctypes.sizeof(entry)
                more = api.Thread32Next(snapshot, ctypes.byref(entry))
            if ctypes.get_last_error() != 18:  # ERROR_NO_MORE_FILES
                raise ctypes.WinError(ctypes.get_last_error())
            if len(found) != 1:
                raise RuntimeError("Cannot identify exactly one suspended task thread")
        finally:
            api.CloseHandle(snapshot)
        thread = api.OpenThread(0x0002, False, found[0])  # THREAD_SUSPEND_RESUME
        if not thread:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if api.ResumeThread(thread) != 1:
                raise RuntimeError("Task thread resume state was not the expected initial suspension")
        finally:
            api.CloseHandle(thread)

    def terminate(self, child):
        if self.handle is None:
            if self.termination_confirmed:
                return
            raise core.ProcessCleanupError(self.termination_error or "Task job handle closed without confirmed termination")
        ctypes = self.ctypes
        try:
            # Assignment failure leaves only the suspended direct child outside the job.
            if child is not None and not self.assigned and child.poll() is None:
                child.kill()
                child.wait(timeout=30)
            if not self.api.TerminateJobObject(self.handle, 1):
                raise ctypes.WinError(ctypes.get_last_error())
            deadline = time.monotonic() + 30
            while True:
                accounting = self.Accounting()
                if not self.api.QueryInformationJobObject(
                        self.handle, 1, ctypes.byref(accounting), ctypes.sizeof(accounting), None):
                    raise ctypes.WinError(ctypes.get_last_error())
                if not accounting.active_processes:
                    break
                if time.monotonic() >= deadline:
                    raise core.ProcessCleanupError("Task job still contains active processes after termination")
                time.sleep(0.05)
            if child is not None:
                child.wait(timeout=30)
            self.termination_confirmed = True
        except BaseException as exc:
            self.termination_error = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            # Closing also requests termination if an earlier API or wait failed.
            self.api.CloseHandle(self.handle)
            self.handle = None


def run_in_job(command, *, timeout, on_start=None, **options):
    """Run a command and return its exit code only once every process it started is gone.

    Raises subprocess.TimeoutExpired after stopping everything, or ProcessCleanupError when it cannot
    confirm that everything stopped. Closing the wrapper itself also closes the job, which ends them too.
    """
    job, child = WindowsJob(), None
    try:
        # Suspended until it is in the job, so it cannot start a process outside it.
        child = subprocess.Popen(command, creationflags=subprocess.CREATE_NO_WINDOW | CREATE_SUSPENDED, **options)
        job.assign_and_resume(child)
        if on_start:
            on_start(child)
        return child.wait(timeout=timeout)
    finally:
        with core.cleanup_signals():
            try:
                job.terminate(child)
            except Exception as exc:
                raise core.ProcessCleanupError(f"Could not confirm that every process stopped: {exc}") from exc
