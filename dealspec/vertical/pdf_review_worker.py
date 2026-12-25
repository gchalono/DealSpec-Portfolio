"""Linux-only bounded pdftotext review worker. No network sockets.

Not a general native-code sandbox and never an assurance projection. If
seccomp or limits cannot be installed, fail before invoking the PDF parser.
Run with isolated Python startup, no inherited input or extraneous descriptors.
"""
import ctypes
import errno
import os
import resource
import sys

def install_limits():
    if sys.platform!="linux":raise RuntimeError("Linux seccomp unavailable")
    for kind, limit in ((resource.RLIMIT_AS,512*1024*1024),(resource.RLIMIT_CPU,8),
                        (resource.RLIMIT_FSIZE,1_200_000),(resource.RLIMIT_NOFILE,64),
                        (resource.RLIMIT_CORE,0)):
        resource.setrlimit(kind,(limit,limit))
    lib=ctypes.CDLL("libseccomp.so.2")
    lib.seccomp_init.argtypes=[ctypes.c_uint32];lib.seccomp_init.restype=ctypes.c_void_p
    lib.seccomp_syscall_resolve_name.argtypes=[ctypes.c_char_p];lib.seccomp_syscall_resolve_name.restype=ctypes.c_int
    lib.seccomp_rule_add.argtypes=[ctypes.c_void_p,ctypes.c_uint32,ctypes.c_int,ctypes.c_uint];lib.seccomp_rule_add.restype=ctypes.c_int
    lib.seccomp_load.argtypes=[ctypes.c_void_p];lib.seccomp_load.restype=ctypes.c_int
    lib.seccomp_release.argtypes=[ctypes.c_void_p]
    ctx=lib.seccomp_init(0x7fff0000) # SCMP_ACT_ALLOW
    if not ctx:raise RuntimeError("seccomp initialization failed")
    try:
        for name in ("socket","socketcall","socketpair","connect","bind","listen","accept","accept4",
                     "sendto","sendmsg","sendmmsg","recvfrom","recvmsg","recvmmsg","shutdown",
                     "io_uring_setup","io_uring_enter","io_uring_register","clone","clone3","fork","vfork"):
            n=lib.seccomp_syscall_resolve_name(name.encode())
            if n<0:
                if name=="socket":raise RuntimeError("socket syscall not resolved")
                continue
            if lib.seccomp_rule_add(ctx,0x00050000|errno.EPERM,n,0):raise RuntimeError("seccomp rule failed")
        if lib.seccomp_load(ctx):raise RuntimeError("seccomp enforcement failed")
    finally:lib.seccomp_release(ctx)

def main():
    if len(sys.argv)<2:raise RuntimeError("missing parser executable")
    install_limits()
    os.execv(sys.argv[1],sys.argv[1:])

if __name__=="__main__":main()
