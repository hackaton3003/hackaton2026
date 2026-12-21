"""seccomp filter for the extraction worker (PR #12 item 3, security L7; mail-forensics skill).

The worker parses hostile files with pypdf, python-docx, openpyxl, libmagic and the email package. It runs as
the VM's uid (non-root, all capabilities dropped, no-new-privileges), so it could otherwise read the OAuth token
mounted at /secrets, open a socket, write or delete files in /out, or read the parent's memory. After its imports
and its stdin read, and before it parses anything, the worker calls lock_down(): from then on these syscalls fail
with EPERM:
- opening anything (open, openat, openat2, creat, open_by_handle_at): no token, no /proc/<ppid>/mem, no /out;
- network (socket, socketpair, connect, bind, listen, accept, sendto, sendmsg, sendmmsg);
- new programs, processes and threads (execve, execveat, clone, clone3, fork, vfork; RLIMIT_NPROC 0 as well);
- other processes (fcntl F_SETOWN/F_SETSIG/F_SETOWN_EX, ptrace, process_vm_readv/writev, kill, tkill, tgkill,
  rt_(tg)sigqueueinfo, pidfd_*, prlimit64, setpriority, ioprio_set, sched_set*, migrate/move_pages,
  process_madvise/mrelease, kcmp);
- path changes (unlink, rename, link, symlink, mkdir, rmdir, mknod, truncate, chmod, chown, utime*, xattr
  writes and their *at forms), the new mount API (open_tree, fsopen...), memfd_create/memfd_secret;
- io_uring (it would bypass the filter), namespaces, bpf, perf, keyrings, userfaultfd.
Reading stdin and writing stdout (already open pipes) still work. A lazy import after lock_down() fails, so the
worker imports what it needs first; a format that still needs one ends as 'error' (fail closed).

This is a deny list, not an allow list: what the parsers need (read, write, mmap, futex, stat...) stays allowed,
and a syscall nobody listed is allowed too. The parent also caps what it reads from the worker (attachments.py).
x86_64 only (the demo PC). Any other architecture, or a kernel without seccomp, raises OSError, so the worker
exits non-zero and no attachment is parsed unconfined. The filter kills the process on a foreign syscall ABI.
"""

from __future__ import annotations

import ctypes
import errno
import platform

PR_SET_NO_NEW_PRIVS = 38
PR_SET_SECCOMP = 22
SECCOMP_MODE_FILTER = 2
AUDIT_ARCH_X86_64 = 0xC000003E
X32_SYSCALL_BIT = 0x40000000
SECCOMP_RET_KILL_PROCESS = 0x80000000
SECCOMP_RET_ERRNO = 0x00050000
SECCOMP_RET_ALLOW = 0x7FFF0000

# BPF opcodes
_LD_W_ABS = 0x20  # BPF_LD | BPF_W | BPF_ABS
_JEQ_K = 0x15  # BPF_JMP | BPF_JEQ | BPF_K
_JGE_K = 0x35  # BPF_JMP | BPF_JGE | BPF_K
_RET_K = 0x06  # BPF_RET | BPF_K
_OFF_NR, _OFF_ARCH = 0, 4  # struct seccomp_data

# x86_64 syscall numbers (arch/x86/entry/syscalls/syscall_64.tbl)
DENY_X86_64 = {
    "open": 2, "creat": 85, "openat": 257, "openat2": 437, "open_by_handle_at": 304, "name_to_handle_at": 303,
    "socket": 41, "connect": 42, "accept": 43, "sendto": 44, "sendmsg": 46, "bind": 49, "listen": 50,
    "socketpair": 53, "accept4": 288, "sendmmsg": 307,
    "clone": 56, "fork": 57, "vfork": 58, "execve": 59, "execveat": 322, "clone3": 435,
    "ptrace": 101, "process_vm_readv": 310, "process_vm_writev": 311, "kill": 62, "tkill": 200, "tgkill": 234,
    "pidfd_send_signal": 424, "pidfd_open": 434, "pidfd_getfd": 438,
    "truncate": 76, "rename": 82, "mkdir": 83, "rmdir": 84, "link": 86, "unlink": 87, "symlink": 88,
    "chmod": 90, "chown": 92, "lchown": 94, "mknod": 133, "mkdirat": 258, "mknodat": 259, "fchownat": 260,
    "unlinkat": 263, "renameat": 264, "linkat": 265, "symlinkat": 266, "fchmodat": 268, "renameat2": 316,
    "fchmodat2": 452,
    "io_uring_setup": 425, "io_uring_enter": 426, "io_uring_register": 427,
    "unshare": 272, "setns": 308, "bpf": 321, "perf_event_open": 298, "userfaultfd": 323,
    "add_key": 248, "request_key": 249, "keyctl": 250,
    # acting on other processes of the same uid (signals, limits, priority, memory) (re-review M1)
    "rt_sigqueueinfo": 129, "rt_tgsigqueueinfo": 297, "prlimit64": 302, "setpriority": 141, "ioprio_set": 251,
    "sched_setparam": 142, "sched_setscheduler": 144, "sched_setaffinity": 203, "sched_setattr": 314,
    "migrate_pages": 256, "move_pages": 279, "process_madvise": 440, "process_mrelease": 448, "kcmp": 312,
    "get_robust_list": 274,
    # file metadata by path, the new mount API, anonymous executable memory files
    "utime": 132, "utimes": 235, "futimesat": 261, "utimensat": 280,
    "setxattr": 188, "lsetxattr": 189, "fsetxattr": 190, "removexattr": 197, "lremovexattr": 198,
    "fremovexattr": 199, "open_tree": 428, "move_mount": 429, "fsopen": 430, "fsconfig": 431, "fsmount": 432,
    "fspick": 433, "mount_setattr": 442, "memfd_create": 319, "memfd_secret": 447,
    "setxattrat": 463, "removexattrat": 466, "file_setattr": 469,
}
# fcntl commands that make the kernel signal another process when the pipe is read (re-check M1): F_SETOWN,
# F_SETSIG, F_SETOWN_EX. Other fcntl commands (F_GETFL, F_SETFD...) stay allowed.
NR_FCNTL = 72
DENY_FCNTL_CMDS = (8, 10, 15)
_OFF_ARG1 = 24  # struct seccomp_data: args[1], low 32 bits (little endian)


class _SockFilter(ctypes.Structure):
    _fields_ = [("code", ctypes.c_ushort), ("jt", ctypes.c_ubyte), ("jf", ctypes.c_ubyte), ("k", ctypes.c_uint)]


class _SockFprog(ctypes.Structure):
    _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.POINTER(_SockFilter))]


def program(deny: dict[str, int] = DENY_X86_64) -> list[tuple[int, int, int, int]]:
    """The BPF program as (code, jt, jf, k): wrong arch -> kill; x32 or a denied number -> EPERM; else allow."""
    nrs = sorted(set(deny.values()))
    head = [
        (_LD_W_ABS, 0, 0, _OFF_ARCH),
        (_JEQ_K, 1, 0, AUDIT_ARCH_X86_64),
        (_RET_K, 0, 0, SECCOMP_RET_KILL_PROCESS),
        (_LD_W_ABS, 0, 0, _OFF_NR),
    ]
    checks = [X32_SYSCALL_BIT, *nrs]
    # layout: head, checks, fcntl test (1), allow, fcntl block (load arg1, one jeq per cmd, allow), deny
    n_cmds = len(DENY_FCNTL_CMDS)
    fcntl_at = len(head) + len(checks)
    allow_at = fcntl_at + 1
    block_at = allow_at + 1
    deny_at = block_at + 1 + n_cmds + 1
    body = []
    for i, nr in enumerate(checks):
        at = len(head) + i
        jt = deny_at - (at + 1)
        if jt > 255:
            raise ValueError("deny list too long for one BPF jump")
        body.append((_JGE_K if nr == X32_SYSCALL_BIT else _JEQ_K, jt, 0, nr))
    body.append((_JEQ_K, block_at - (fcntl_at + 1), 0, NR_FCNTL))
    body.append((_RET_K, 0, 0, SECCOMP_RET_ALLOW))
    body.append((_LD_W_ABS, 0, 0, _OFF_ARG1))
    for i, cmd in enumerate(DENY_FCNTL_CMDS):
        at = block_at + 1 + i
        body.append((_JEQ_K, deny_at - (at + 1), 0, cmd))
    body.append((_RET_K, 0, 0, SECCOMP_RET_ALLOW))
    return [*head, *body, (_RET_K, 0, 0, SECCOMP_RET_ERRNO | errno.EPERM)]


def lock_down() -> None:
    """Install the filter on this process (irreversible). Raises OSError if it can't be installed."""
    if platform.machine() not in ("x86_64", "AMD64"):
        raise OSError(errno.ENOSYS, f"seccomp filter not built for {platform.machine()}")
    prog = program()
    arr = (_SockFilter * len(prog))(*(_SockFilter(*ins) for ins in prog))
    fprog = _SockFprog(len(prog), ctypes.cast(arr, ctypes.POINTER(_SockFilter)))
    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong]
    if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        e = ctypes.get_errno()
        raise OSError(e, "PR_SET_NO_NEW_PRIVS failed")
    if libc.prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, ctypes.addressof(fprog), 0, 0) != 0:
        e = ctypes.get_errno()
        raise OSError(e, "seccomp filter not installed")
