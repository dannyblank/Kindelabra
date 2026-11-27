#!/usr/bin/env python3
# author: DannyBlank (https://github.com/dannyblank/Kindelabra), November 2026
# project: Kindelabra (based on Richard Peng's https://github.com/richardpeng/Kindelabra)
# license: GNU GPL v2
#  - New file: lists programs with files open on a drive, for the eject helper
"""Find which programs have files or folders open on a drive (Windows only).

This does what Resource Monitor's "Associated Handles" search does: it lists
every open handle on the system, keeps the file/folder ones, and checks which
of them point at the drive. No extra software is needed.

Programs running as administrator (or as another user) can only be checked
when this runs as administrator too.
"""

import ctypes
import os
import sys
from ctypes import wintypes

IS_WINDOWS = os.name == 'nt'

SystemExtendedHandleInformation = 64
STATUS_INFO_LENGTH_MISMATCH = 0xC0000004
PROCESS_DUP_HANDLE = 0x0040
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
DUPLICATE_SAME_ACCESS = 0x2
FILE_TYPE_DISK = 0x0001
# Access masks of handles (mostly pipes) that can hang name lookups; skip them.
RISKY_ACCESS = {0x0012019F, 0x001A019F, 0x00120189, 0x00100000, 0x0016019F}


class HANDLE_ENTRY(ctypes.Structure):
    _fields_ = [
        ('Object', ctypes.c_void_p),
        ('UniqueProcessId', ctypes.c_size_t),
        ('HandleValue', ctypes.c_size_t),
        ('GrantedAccess', wintypes.ULONG),
        ('CreatorBackTraceIndex', wintypes.USHORT),
        ('ObjectTypeIndex', wintypes.USHORT),
        ('HandleAttributes', wintypes.ULONG),
        ('Reserved', wintypes.ULONG),
    ]


def _api():
    ntdll = ctypes.WinDLL('ntdll')
    k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    ntdll.NtQuerySystemInformation.argtypes = [wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG,
                                               ctypes.POINTER(wintypes.ULONG)]
    ntdll.NtQuerySystemInformation.restype = ctypes.c_long
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.DuplicateHandle.argtypes = [wintypes.HANDLE, wintypes.HANDLE, wintypes.HANDLE,
                                    ctypes.POINTER(wintypes.HANDLE), wintypes.DWORD,
                                    wintypes.BOOL, wintypes.DWORD]
    k32.DuplicateHandle.restype = wintypes.BOOL
    k32.GetFileType.argtypes = [wintypes.HANDLE]
    k32.GetFileType.restype = wintypes.DWORD
    k32.GetFinalPathNameByHandleW.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD,
                                              wintypes.DWORD]
    k32.GetFinalPathNameByHandleW.restype = wintypes.DWORD
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                               ctypes.POINTER(wintypes.DWORD)]
    k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    return ntdll, k32


def _all_handles(ntdll):
    size = 4 * 1024 * 1024
    while True:
        buf = ctypes.create_string_buffer(size)
        needed = wintypes.ULONG(0)
        status = ntdll.NtQuerySystemInformation(SystemExtendedHandleInformation, buf, size,
                                                ctypes.byref(needed))
        if (status & 0xFFFFFFFF) == STATUS_INFO_LENGTH_MISMATCH:
            size = max(size * 2, needed.value + 1024 * 1024)
            if size > 1024 * 1024 * 1024:
                raise OSError('Too many handles to list')
            continue
        if status < 0:
            raise OSError('NtQuerySystemInformation failed (0x%08X)' % (status & 0xFFFFFFFF))
        count = ctypes.c_size_t.from_buffer(buf).value
        offset = 2 * ctypes.sizeof(ctypes.c_size_t)
        return (HANDLE_ENTRY * count).from_buffer(buf, offset), buf


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def process_path(k32, pid):
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return None
    try:
        size = wintypes.DWORD(1024)
        out = ctypes.create_unicode_buffer(size.value)
        if k32.QueryFullProcessImageNameW(h, 0, out, ctypes.byref(size)):
            return out.value
        return None
    finally:
        k32.CloseHandle(h)


def find_open_handles(drive):
    """Programs with files/folders open on `drive` (e.g. 'G:').

    Returns (results, skipped) where results is a list of dicts
    {pid, name, exe, paths} and skipped is how many processes couldn't be checked.
    """
    if not IS_WINDOWS:
        raise OSError('Only available on Windows')
    drive = drive.rstrip('\\/').upper()
    ntdll, k32 = _api()
    me = os.getpid()
    current = k32.GetCurrentProcess()

    # Find the type number Windows uses for "File" objects by opening a file ourselves.
    import msvcrt
    with open(os.path.abspath(__file__), 'rb') as probe:
        probe_handle = msvcrt.get_osfhandle(probe.fileno())
        entries, _keep = _all_handles(ntdll)
        file_type = None
        for e in entries:
            if e.UniqueProcessId == me and e.HandleValue == probe_handle:
                file_type = e.ObjectTypeIndex
                break
    if file_type is None:
        raise OSError('Could not work out the File handle type')

    by_pid = {}
    for e in entries:
        if e.ObjectTypeIndex == file_type and e.GrantedAccess not in RISKY_ACCESS:
            by_pid.setdefault(e.UniqueProcessId, []).append(e.HandleValue)

    results, skipped = [], 0
    path_buf = ctypes.create_unicode_buffer(32768)
    for pid, handles in by_pid.items():
        if pid in (0, 4):  # idle / kernel
            continue
        proc = k32.OpenProcess(PROCESS_DUP_HANDLE, False, pid)
        if not proc:
            skipped += 1
            continue
        paths = set()
        try:
            for hv in handles:
                dup = wintypes.HANDLE()
                if not k32.DuplicateHandle(proc, wintypes.HANDLE(hv), current, ctypes.byref(dup),
                                           0, False, DUPLICATE_SAME_ACCESS):
                    continue
                try:
                    if k32.GetFileType(dup) != FILE_TYPE_DISK:
                        continue
                    n = k32.GetFinalPathNameByHandleW(dup, path_buf, 32768, 0)
                    if not n or n >= 32768:
                        continue
                    path = path_buf.value
                    if path.startswith('\\\\?\\'):
                        path = path[4:]
                    up = path.upper()
                    if up == drive or up.startswith(drive + '\\'):
                        paths.add(path)
                finally:
                    k32.CloseHandle(dup)
        finally:
            k32.CloseHandle(proc)
        if paths:
            exe = process_path(k32, pid) or ''
            results.append({'pid': pid, 'exe': exe,
                            'name': os.path.basename(exe) if exe else 'PID %d' % pid,
                            'paths': sorted(paths, key=str.lower), 'self': pid == me})
    results.sort(key=lambda r: (r['name'].lower(), r['pid']))
    return results, skipped


if __name__ == '__main__':
    drv = sys.argv[1] if len(sys.argv) > 1 else 'G:'
    if '--out' in sys.argv:
        # used by Kindelabra's "Search as administrator": write results as JSON
        import json
        out = sys.argv[sys.argv.index('--out') + 1]
        try:
            res, skipped = find_open_handles(drv)
            data = {'results': res, 'skipped': skipped}
        except Exception as e:
            data = {'error': str(e)}
        with open(out + '.part', 'w', encoding='utf-8') as f:
            json.dump(data, f)
        os.replace(out + '.part', out)
        sys.exit(0)
    res, skipped = find_open_handles(drv)
    for r in res:
        print('%s (PID %d)' % (r['name'], r['pid']))
        for p in r['paths']:
            print('    ' + p)
    if not res:
        print('Nothing has %s open.' % drv)
    if skipped and not is_admin():
        print('(%d processes could not be checked; run as administrator to include them)' % skipped)
