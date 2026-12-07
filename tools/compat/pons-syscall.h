/*
 * Marked syscalls for Pons fast path (shared by pons-fastpath.c & pons-sockfast.c).
 *
 * Passing PROOT_FASTPATH_MAGIC in x5 lets Pons' proot seccomp filter allow the
 * syscall without a ptrace stop. On aarch64, glibc's syscall() returns with x5
 * still holding the magic value; any subsequent <6-arg syscall (such as glibc's
 * rename -> renameat, unlink -> unlinkat, mkdirat) never writes x5, so it would
 * inherit PROOT_FASTPATH_MAGIC and bypass proot with untranslated guest paths.
 *
 * Always clear x5 immediately after svc #0 so the marker can never leak.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#ifndef PONS_SYSCALL_H
#define PONS_SYSCALL_H

#include <errno.h>
#include <stdint.h>
#include <sys/syscall.h>
#include <unistd.h>

#define PROOT_FASTPATH_MAGIC 0x48544150534e4f50ULL /* "PONSPATH", same as proot */

#if defined(__aarch64__)
static inline long pons_marked_syscall(long nr, long a0, long a1, long a2, long a3, long a4)
{
    register long x8 __asm__("x8") = nr;
    register long x0 __asm__("x0") = a0;
    register long x1 __asm__("x1") = a1;
    register long x2 __asm__("x2") = a2;
    register long x3 __asm__("x3") = a3;
    register long x4 __asm__("x4") = a4;
    register long x5 __asm__("x5") = (long)PROOT_FASTPATH_MAGIC;
    __asm__ __volatile__(
        "svc #0\n\t"
        "mov x5, xzr"
        : "+r"(x0), "+r"(x5)
        : "r"(x8), "r"(x1), "r"(x2), "r"(x3), "r"(x4)
        : "memory", "cc"
    );
    if ((unsigned long)x0 >= (unsigned long)-4095L) {
        errno = (int)-x0;
        return -1;
    }
    return x0;
}
#else
static inline long pons_marked_syscall(long nr, long a0, long a1, long a2, long a3, long a4)
{
    return syscall(nr, a0, a1, a2, a3, a4, (long)PROOT_FASTPATH_MAGIC);
}
#endif

#endif /* PONS_SYSCALL_H */
