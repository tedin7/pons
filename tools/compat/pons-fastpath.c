/*
 * pons-fastpath: proot's path translation, done inside the program.
 *
 * proot stops a program at every system call that carries a path, rewrites the
 * path and lets it go on: about 40-190 us per call on Android (cross-core
 * wakeups), against 0.3 us without proot. Games open and stat tens of thousands
 * of files while loading, so that stop dominates loading time and heat.
 *
 * This LD_PRELOAD library resolves guest paths itself (rootfs prefix, the /tmp
 * and /dev/shm binds, symlinks resolved inside the guest like proot does) and
 * issues the call with PROOT_FASTPATH_MAGIC in the 6th argument register, which
 * those calls do not use. Our proot patch (tools/proot/0003-fastpath-marker.patch)
 * lets marked calls through without a stop.
 *
 * Anything unusual falls back to the normal libc call, so proot still handles
 * it: /proc, /dev and /sys, symlink loops, very long paths, paths relative to a
 * directory we did not open. Covered: open/openat, stat family, access, readlink,
 * realpath, statfs/statvfs, fopen, opendir; writes that change the tree go
 * through proot as before.
 *
 * Enabled by PONS_FASTPATH_ROOT=<host rootfs> and
 * PONS_FASTPATH_BINDS=<guest>=<host>[:<guest>=<host>...]; otherwise every
 * function behaves exactly like libc. Not for Steam's client: with it there,
 * ColorOS shows "an attempt by a malicious app to damage the system has been
 * stopped" seconds after Steam starts.
 */
#define _GNU_SOURCE
#include <dirent.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/statfs.h>
#include <sys/statvfs.h>
#include <sys/xattr.h>
#include <sys/mman.h>
#include <sys/syscall.h>
#include <unistd.h>
#include "pons-syscall.h"
#define MAX_BINDS 8
#define MAX_SYMLINKS 40

struct bind {
    char guest[PATH_MAX];
    size_t guest_len;
    char host[PATH_MAX];
    size_t host_len;
};

static int enabled;
static char allow_prefix[PATH_MAX];
static size_t allow_prefix_len;
static char root[PATH_MAX];
static size_t root_len;
static struct bind binds[MAX_BINDS];
static int nbinds;
static uid_t host_uid = (uid_t)-1;
static gid_t host_gid = (gid_t)-1;
/* Descriptors we opened, with their guest path: calls relative to a directory we
 * opened (openat(dirfd, "name")) need no proot stop, and fstat knows them. */
#define MAX_FAST_FD 65536
static unsigned char fast_fds[MAX_FAST_FD / 8];
static char *fd_paths[MAX_FAST_FD];
static __thread char cwd_cache[PATH_MAX];
static __thread int cwd_valid;

/* ---- marked system calls: proot lets these through without a stop ---- */

static long fast_openat(const char *host, int flags, mode_t mode)
{
    return pons_marked_syscall(SYS_openat, (long)AT_FDCWD, (long)host, (long)flags, (long)mode, 0);
}

static long fast_fstatat(const char *host, struct stat *st, int flags)
{
    return pons_marked_syscall(SYS_newfstatat, (long)AT_FDCWD, (long)host, (long)st, (long)flags, 0);
}

static long fast_readlink(const char *host, char *buf, size_t size)
{
    return pons_marked_syscall(SYS_readlinkat, (long)AT_FDCWD, (long)host, (long)buf, (long)size, 0);
}

static long fast_faccessat(const char *host, int mode, int flags)
{
    long r;
    /* Android's untrusted_app seccomp-BPF blocks SYS_faccessat2 (439) with
     * ENOSYS, while SYS_faccessat (48) is allowed. In a single-uid Android
     * app uid == euid, so AT_EACCESS matches SYS_faccessat semantics. */
    if ((flags & ~AT_EACCESS) == 0) {
        r = pons_marked_syscall(SYS_faccessat, (long)AT_FDCWD, (long)host, (long)mode, 0, 0);
    } else {
        r = pons_marked_syscall(SYS_faccessat2, (long)AT_FDCWD, (long)host, (long)mode, (long)flags, 0);
        if (r < 0 && errno == ENOSYS && (flags & AT_SYMLINK_NOFOLLOW)) {
            struct stat st;
            if (fast_fstatat(host, &st, AT_SYMLINK_NOFOLLOW) < 0)
                return -1;
            if (mode == F_OK)
                return 0;
            if (((mode & R_OK) && !(st.st_mode & 0444))
                || ((mode & W_OK) && !(st.st_mode & 0222))
                || ((mode & X_OK) && !(st.st_mode & 0111))) {
                errno = EACCES;
                return -1;
            }
            return 0;
        }
    }
    if (r < 0 && errno == EACCES && (mode & X_OK)) {
        /* Android 10+ (targetSdk >= 29) SELinux W^X denies file { execute }
         * on app_data_file even for 0755 files, making raw faccessat(X_OK)
         * fail with EACCES inside untrusted_app while proot -0 succeeds.
         * Verify any non-X access bits first, then check execute mode bits on
         * non-directory files (zero proot stops, full POSIX parity). */
        int non_x = mode & ~X_OK;
        if (non_x && pons_marked_syscall(SYS_faccessat, (long)AT_FDCWD, (long)host, (long)non_x, 0, 0) < 0)
            return -1;
        struct stat st;
        int stflags = (flags & AT_SYMLINK_NOFOLLOW) ? AT_SYMLINK_NOFOLLOW : 0;
        if (fast_fstatat(host, &st, stflags) == 0 && !S_ISDIR(st.st_mode) && (st.st_mode & 0111))
            return 0;
        errno = EACCES;
    }
    return r;
}

static long fast_fstat(int fd, struct stat *st)
{
    return pons_marked_syscall(SYS_fstat, (long)fd, (long)st, 0, 0, 0);
}

static long fast_close(int fd)
{
    return pons_marked_syscall(SYS_close, (long)fd, 0, 0, 0, 0);
}

static long fast_mkdirat(const char *host, mode_t mode)
{
    return pons_marked_syscall(SYS_mkdirat, (long)AT_FDCWD, (long)host, (long)mode, 0, 0);
}

static long fast_unlinkat(const char *host, int flags)
{
    return pons_marked_syscall(SYS_unlinkat, (long)AT_FDCWD, (long)host, (long)flags, 0, 0);
}

static long fast_renameat2(const char *old_host, const char *new_host, unsigned int flags)
{
    return pons_marked_syscall(SYS_renameat2, (long)AT_FDCWD, (long)old_host, (long)AT_FDCWD, (long)new_host, (long)flags);
}

static long fast_fchmodat(const char *host, mode_t mode, int flags)
{
    return pons_marked_syscall(SYS_fchmodat, (long)AT_FDCWD, (long)host, (long)mode, (long)flags, 0);
}

#ifdef SYS_statx
static long fast_statx(const char *host, int flags, unsigned int mask, struct statx *stx)
{
    return pons_marked_syscall(SYS_statx, (long)AT_FDCWD, (long)host, (long)flags, (long)mask, (long)stx);
}
#endif

static void set_fd_path(long fd, const char *guest)
{
    if (!guest) {
        if (__builtin_expect(__atomic_load_n(&fd_paths[fd], __ATOMIC_RELAXED) == NULL, 1))
            return;
        free(__atomic_exchange_n(&fd_paths[fd], NULL, __ATOMIC_ACQ_REL));
        return;
    }
    char *copy = strdup(guest);
    free(__atomic_exchange_n(&fd_paths[fd], copy, __ATOMIC_ACQ_REL));
}

static void remember_fd(long fd, const char *guest)
{
    if (fd < 0 || fd >= MAX_FAST_FD)
        return;
    __atomic_fetch_or(&fast_fds[fd / 8], (unsigned char)(1u << (fd % 8)), __ATOMIC_RELAXED);
    set_fd_path(fd, guest);
}

/* True (and forgotten) when @fd came from the fast path. */
static int forget_fd(int fd)
{
    if (fd < 0 || fd >= MAX_FAST_FD)
        return 0;
    set_fd_path(fd, NULL);
    unsigned char bit = (unsigned char)(1u << (fd % 8));
    if (!(__atomic_load_n(&fast_fds[fd / 8], __ATOMIC_RELAXED) & bit))
        return 0;
    return __atomic_fetch_and(&fast_fds[fd / 8], (unsigned char)~bit, __ATOMIC_RELAXED) & bit;
}

/* proot -0 reports files owned by the app's user as owned by root. */
static void fake_root(struct stat *st)
{
    if (st->st_uid == host_uid)
        st->st_uid = 0;
    if (st->st_gid == host_gid)
        st->st_gid = 0;
}

/* ---- setup ---- */

__attribute__((constructor)) static void fastpath_init(void)
{
    const char *skip_comm = getenv("PONS_FASTPATH_SKIP_COMM");
    if (skip_comm && skip_comm[0]) {
        char comm[64];
        long cfd = pons_marked_syscall(SYS_openat, (long)AT_FDCWD, (long)"/proc/self/comm", (long)(O_RDONLY | O_CLOEXEC), 0, 0);
        if (cfd >= 0) {
            long cn = read((int)cfd, comm, sizeof comm - 1);
            pons_marked_syscall(SYS_close, cfd, 0, 0, 0, 0);
            if (cn > 0) {
                while (cn > 0 && (comm[cn - 1] == '\n' || comm[cn - 1] == '\r'))
                    cn--;
                comm[cn] = '\0';
                /* Comma-separated list of /proc/self/comm prefixes to skip (e.g. steamwebhelper). */
                const char *sp = skip_comm;
                while (*sp) {
                    const char *comma = strchr(sp, ',');
                    size_t slen = comma ? (size_t)(comma - sp) : strlen(sp);
                    if (slen > 0 && strncmp(comm, sp, slen) == 0)
                        return;
                    sp = comma ? comma + 1 : sp + slen;
                }
            }
        }
    }
    const char *ap = getenv("PONS_FASTPATH_ALLOW_PREFIX");
    if (ap && ap[0] == '/' && strlen(ap) < sizeof allow_prefix) {
        strcpy(allow_prefix, ap);
        allow_prefix_len = strlen(allow_prefix);
        while (allow_prefix_len > 1 && allow_prefix[allow_prefix_len - 1] == '/')
            allow_prefix[--allow_prefix_len] = '\0';
    }
    const char *r = getenv("PONS_FASTPATH_ROOT");
    const char *b = getenv("PONS_FASTPATH_BINDS");
    if (!r || r[0] != '/' || strlen(r) >= sizeof root)
        return;
    strcpy(root, r);
    root_len = strlen(root);
    while (root_len > 1 && root[root_len - 1] == '/')
        root[--root_len] = '\0';

    for (const char *p = b; p && *p && nbinds < MAX_BINDS;) {
        const char *end = strchr(p, ':');
        size_t len = end ? (size_t)(end - p) : strlen(p);
        const char *eq = memchr(p, '=', len);
        if (eq && eq > p && p[0] == '/' && (size_t)(eq - p) < PATH_MAX && len - (eq - p) - 1 < PATH_MAX) {
            struct bind *bd = &binds[nbinds++];
            memcpy(bd->guest, p, eq - p);
            bd->guest[eq - p] = '\0';
            bd->guest_len = eq - p;
            size_t hlen = len - (eq - p) - 1;
            memcpy(bd->host, eq + 1, hlen);
            bd->host[hlen] = '\0';
            bd->host_len = hlen;
        }
        p = end ? end + 1 : NULL;
    }

    /* The rootfs belongs to the app's user: that is whom proot -0 hides. */
    struct stat st;
    if (fast_fstatat(root, &st, 0) != 0)
        return;
    host_uid = st.st_uid;
    host_gid = st.st_gid;
    enabled = 1;
}

/* ---- guest -> host path resolution ---- */

/* Paths proot must keep handling: kernel views whose symlinks need its rewriting. */
static inline int is_special(const char *guest)
{
    if (guest[0] != '/')
        return 0;
    switch (guest[1]) {
    case 'p':
        return guest[2] == 'r' && guest[3] == 'o' && guest[4] == 'c'
            && (guest[5] == '\0' || guest[5] == '/');
    case 'd':
        return guest[2] == 'e' && guest[3] == 'v'
            && (guest[4] == '\0' || guest[4] == '/');
    case 's':
        return guest[2] == 'y' && guest[3] == 's'
            && (guest[4] == '\0' || guest[4] == '/');
    default:
        return 0;
    }
}

/* Maps a canonical guest path of length @glen to the host without snprintf. */
static inline int map_to_host_len(const char *guest, size_t glen, char *host)
{
    const struct bind *best = NULL;
    for (int i = 0; i < nbinds; i++) {
        const struct bind *bd = &binds[i];
        if (glen >= bd->guest_len
            && (guest[bd->guest_len] == '\0' || guest[bd->guest_len] == '/')
            && memcmp(guest, bd->guest, bd->guest_len) == 0
            && (!best || bd->guest_len > best->guest_len))
            best = bd;
    }
    if (best) {
        size_t tail = glen - best->guest_len;
        if (best->host_len + tail >= PATH_MAX)
            return -1;
        memcpy(host, best->host, best->host_len);
        memcpy(host + best->host_len, guest + best->guest_len, tail + 1);
        return 0;
    }
    if (is_special(guest))
        return -1;
    if (root_len + glen >= PATH_MAX)
        return -1;
    memcpy(host, root, root_len);
    memcpy(host + root_len, guest, glen + 1);
    return 0;
}

static int map_to_host(const char *guest, char *host)
{
    return map_to_host_len(guest, strlen(guest), host);
}

/* Reverse of map_to_host_len: translate a host path back into a guest path. */
static int host_to_guest(const char *host_path, char *guest_out, size_t out_sz)
{
    size_t hlen = strlen(host_path);
    const struct bind *best = NULL;
    for (int i = 0; i < nbinds; i++) {
        const struct bind *bd = &binds[i];
        if (hlen >= bd->host_len
            && (host_path[bd->host_len] == '\0' || host_path[bd->host_len] == '/')
            && memcmp(host_path, bd->host, bd->host_len) == 0
            && (!best || bd->host_len > best->host_len))
            best = bd;
    }
    if (best) {
        size_t tail = hlen - best->host_len;
        if (best->guest_len + tail >= out_sz)
            return -1;
        memcpy(guest_out, best->guest, best->guest_len);
        memcpy(guest_out + best->guest_len, host_path + best->host_len, tail + 1);
        return 0;
    }
    if (hlen >= root_len
        && (host_path[root_len] == '\0' || host_path[root_len] == '/')
        && memcmp(host_path, root, root_len) == 0) {
        if (host_path[root_len] == '\0') {
            if (out_sz < 2)
                return -1;
            guest_out[0] = '/';
            guest_out[1] = '\0';
            return 0;
        }
        size_t tail = hlen - root_len;
        if (tail >= out_sz)
            return -1;
        memcpy(guest_out, host_path + root_len, tail + 1);
        return 0;
    }
    return -1;
}

static int has_deleted_suffix(const char *s, size_t len)
{
    return len >= 10 && memcmp(s + len - 10, " (deleted)", 10) == 0;
}

static int fmt_proc_self_fd(int fd, char *buf)
{
    if (fd < 0)
        return -1;
    memcpy(buf, "/proc/self/fd/", 14);
    char rev[16];
    int n = 0;
    unsigned int v = (unsigned int)fd;
    do {
        rev[n++] = (char)('0' + (v % 10));
        v /= 10;
    } while (v);
    for (int i = 0; i < n; i++)
        buf[14 + i] = rev[n - 1 - i];
    buf[14 + n] = '\0';
    return 0;
}

static int guest_cwd(char *out)
{
    if (!cwd_valid) {
        char tmp[PATH_MAX];
        long n = fast_readlink("/proc/self/cwd", tmp, sizeof tmp - 1);
        if (n > 0 && n < (long)sizeof tmp) {
            tmp[n] = '\0';
            if (!has_deleted_suffix(tmp, (size_t)n)
                && host_to_guest(tmp, cwd_cache, sizeof cwd_cache) == 0) {
                cwd_valid = 1;
            }
        }
        if (!cwd_valid) {
            static char *(*real_getcwd_fn)(char *, size_t);
            if (!real_getcwd_fn)
                real_getcwd_fn = (char *(*)(char *, size_t))dlsym(RTLD_NEXT, "getcwd");
            if (!real_getcwd_fn || !real_getcwd_fn(cwd_cache, sizeof cwd_cache) || cwd_cache[0] != '/')
                return -1;
            cwd_valid = 1;
        }
    }
    strcpy(out, cwd_cache);
    return 0;
}

static int map_to_host(const char *guest, char *host);

/*
 * Guest path of directory @dirfd if we opened it and it is still the same file
 * (the number may have been reused for something else since). Returns 0 or -1.
 */
static int dir_path(int dirfd, char *out)
{
    if (dirfd < 0)
        return -1;
    int have_path = 0;
    if (dirfd < MAX_FAST_FD) {
        char *known = __atomic_exchange_n(&fd_paths[dirfd], NULL, __ATOMIC_ACQ_REL);
        if (known) {
            int ok = strlen(known) < PATH_MAX;
            if (ok) {
                strcpy(out, known);
                have_path = 1;
            }
            char *other = NULL;
            if (!__atomic_compare_exchange_n(&fd_paths[dirfd], &other, known, 0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE))
                free(known); /* replaced meanwhile: the newer entry wins */
        }
    }
    if (!have_path) {
        /* Wine receives dirfds via SCM_RIGHTS or moves them via F_DUPFD_CLOEXEC:
         * resolve via host /proc/self/fd/<dirfd> without hitting proot. */
        char pbuf[32], tmp[PATH_MAX];
        if (fmt_proc_self_fd(dirfd, pbuf) < 0)
            return -1;
        long n = fast_readlink(pbuf, tmp, sizeof tmp - 1);
        if (n <= 0 || n >= (long)sizeof tmp)
            return -1;
        tmp[n] = '\0';
        if (has_deleted_suffix(tmp, (size_t)n))
            return -1;
        if (host_to_guest(tmp, out, PATH_MAX) < 0)
            return -1;
    }
    char host[PATH_MAX];
    struct stat by_fd, by_path;
    if (map_to_host(out, host) < 0 || fast_fstat(dirfd, &by_fd) != 0
        || fast_fstatat(host, &by_path, 0) != 0)
        return -1;
    return (by_fd.st_dev == by_path.st_dev && by_fd.st_ino == by_path.st_ino
            && S_ISDIR(by_fd.st_mode)) ? 0 : -1;
}

/*
 * Resolves @path like the kernel would inside the guest, relative to @dirfd when
 * it is not absolute, following symlinks (the last one too when @follow_last).
 * Writes the host path to @host and, when @guest is not NULL, the canonical guest
 * path. Returns 0, or -1 to let proot handle the call.
 */
static int resolve_at_ex(int dirfd, const char *path, int follow_last,
                         char *host, char *guest, struct stat *out_st, int *have_st)
{
    char todo[PATH_MAX * 2];   /* populated only for relative paths or symlinks */
    char done[PATH_MAX];       /* canonical guest path walked so far */
    size_t dlen = 0;
    int links = 0;
    int st_valid = 0;
    int host_in_root = 1;      /* 1 when host[0..root_len-1] == root and tracks done */
    struct stat last_st;

    if (have_st)
        *have_st = 0;
    if (!enabled || !path || !path[0])
        return -1;

    const char *p;
    if (path[0] == '/') {
        p = path;
    } else {
        size_t plen = strlen(path);
        if (plen >= PATH_MAX)
            return -1;
        char base[PATH_MAX];
        if (dirfd == AT_FDCWD ? guest_cwd(base) < 0 : dir_path(dirfd, base) < 0)
            return -1;
        size_t blen = strlen(base);
        if (blen + 1 + plen >= sizeof todo)
            return -1;
        memcpy(todo, base, blen);
        todo[blen] = '/';
        memcpy(todo + blen + 1, path, plen + 1);
        p = todo;
    }
    done[0] = '\0';
    memcpy(host, root, root_len);

    while (*p) {
        while (*p == '/')
            p++;
        if (!*p)
            break;
        const char *q = p;
        while (*q && *q != '/')
            q++;
        size_t len = (size_t)(q - p);
        const char *slash = (*q == '/') ? q : NULL;
        const char *after = slash;
        if (after) {
            while (*after == '/')
                after++;
        }
        int last = !after || *after == '\0';

        if (len == 1 && p[0] == '.') {
            st_valid = 0;
            p = q;
            continue;
        }
        if (len == 2 && p[0] == '.' && p[1] == '.') {
            st_valid = 0;
            while (dlen > 0 && done[dlen - 1] != '/')
                dlen--;
            if (dlen > 0)
                dlen--;
            done[dlen] = '\0';
            host_in_root = (dlen == 0);
            if (host_in_root)
                memcpy(host, root, root_len);
            p = q;
            continue;
        }
        if (dlen + 1 + len >= PATH_MAX)
            return -1;
        size_t prev_dlen = dlen;
        done[dlen++] = '/';
        memcpy(done + dlen, p, len);
        dlen += len;
        done[dlen] = '\0';
        p = q;

        if (is_special(done))
            return -1;
        if (last && !follow_last) {
            st_valid = 0;
            break;
        }

        /* Check if a bind could match; if not, append incrementally onto host (O(1) per step). */
        int bind_hit = 0;
        for (int i = 0; i < nbinds; i++) {
            const struct bind *bd = &binds[i];
            if (dlen >= bd->guest_len
                && (done[bd->guest_len] == '\0' || done[bd->guest_len] == '/')
                && memcmp(done, bd->guest, bd->guest_len) == 0) {
                bind_hit = 1;
                break;
            }
        }
        if (bind_hit || !host_in_root) {
            host_in_root = 0;
            if (map_to_host_len(done, dlen, host) < 0)
                return -1;
        } else {
            if (root_len + dlen >= PATH_MAX)
                return -1;
            host[root_len + prev_dlen] = '/';
            memcpy(host + root_len + prev_dlen + 1, done + prev_dlen + 1, len + 1);
        }

        if (fast_fstatat(host, &last_st, AT_SYMLINK_NOFOLLOW) != 0) {
            st_valid = 0;
            if (errno == ENOENT || errno == ENOTDIR)
                break; /* the kernel reports the same error on the full path */
            return -1;
        }
        if (!S_ISLNK(last_st.st_mode)) {
            if (slash && !S_ISDIR(last_st.st_mode))
                return -1; /* let kernel/proot report ENOTDIR on trailing slash */
            st_valid = 1;
            continue;
        }

        st_valid = 0;
        if (++links > MAX_SYMLINKS)
            return -1;
        char target[PATH_MAX];
        long n = fast_readlink(host, target, sizeof target - 1);
        if (n <= 0)
            return -1;
        target[n] = '\0';
        size_t tlen = (size_t)n;
        /* link2symlink stores host paths into the rootfs: take them back to the guest. */
        if (tlen > root_len && memcmp(target, root, root_len) == 0 && target[root_len] == '/') {
            tlen -= root_len;
            memmove(target, target + root_len, tlen + 1);
        }

        size_t rlen = strlen(p);
        if (tlen + 1 + rlen >= sizeof todo)
            return -1;
        char rest[PATH_MAX * 2];
        memcpy(rest, p, rlen + 1);
        if (target[0] == '/') {
            dlen = 0;
            done[0] = '\0';
            host_in_root = 1;
            memcpy(host, root, root_len);
        } else {
            while (dlen > 0 && done[dlen - 1] != '/')
                dlen--;
            if (dlen > 0)
                dlen--;
            done[dlen] = '\0';
            if (host_in_root)
                host[root_len + dlen] = '\0';
        }
        memcpy(todo, target, tlen);
        if (rlen > 0) {
            todo[tlen] = '/';
            memcpy(todo + tlen + 1, rest, rlen + 1);
        } else {
            todo[tlen] = '\0';
        }
        p = todo;
    }
    if (dlen == 0) {
        done[0] = '/';
        done[1] = '\0';
        dlen = 1;
        st_valid = 0;
    }
    /* Keep the rest of the path as given once a component is missing. */
    if (*p) {
        while (*p == '/')
            p++;
        if (*p) {
            st_valid = 0;
            size_t rlen = strlen(p);
            if (dlen + 1 + rlen >= PATH_MAX)
                return -1;
            if (done[dlen - 1] != '/')
                done[dlen++] = '/';
            memcpy(done + dlen, p, rlen + 1);
            dlen += rlen;
        }
    }
    if (allow_prefix_len > 0) {
        if (dlen < allow_prefix_len
            || memcmp(done, allow_prefix, allow_prefix_len) != 0
            || (done[allow_prefix_len] != '\0' && done[allow_prefix_len] != '/'))
            return -1;
    }
    if (guest)
        memcpy(guest, done, dlen + 1);
    if (st_valid) {
        /* host already holds map_to_host_len(done, dlen) from the final component! */
        if (out_st && have_st) {
            *out_st = last_st;
            *have_st = 1;
        }
        return 0;
    }
    return map_to_host_len(done, dlen, host);
}

static int resolve_at(int dirfd, const char *path, int follow_last, char *host, char *guest)
{
    return resolve_at_ex(dirfd, path, follow_last, host, guest, NULL, NULL);
}

static int resolve(const char *path, int follow_last, char *host)
{
    return resolve_at_ex(AT_FDCWD, path, follow_last, host, NULL, NULL, NULL);
}

/* ---- the libc functions ---- */

#define REAL(name) \
    static __typeof__(name) *real_##name; \
    if (!real_##name) real_##name = (__typeof__(name) *)dlsym(RTLD_NEXT, #name)

/* Calls that move the guest working directory make the cached one stale. */
int chdir(const char *path)
{
    REAL(chdir);
    cwd_valid = 0;
    return real_chdir(path);
}

int fchdir(int fd)
{
    REAL(fchdir);
    cwd_valid = 0;
    return real_fchdir(fd);
}

char *getcwd(char *buf, size_t size)
{
    if (enabled) {
        char tmp[PATH_MAX];
        if (guest_cwd(tmp) == 0) {
            size_t len = strlen(tmp) + 1;
            if (!buf) {
                size_t alloc = size ? size : len;
                if (alloc < len) {
                    errno = ERANGE;
                    return NULL;
                }
                char *res = malloc(alloc);
                if (!res) {
                    errno = ENOMEM;
                    return NULL;
                }
                memcpy(res, tmp, len);
                return res;
            }
            if (size < len) {
                errno = ERANGE;
                return NULL;
            }
            memcpy(buf, tmp, len);
            return buf;
        }
    }
    REAL(getcwd);
    return real_getcwd(buf, size);
}

static int open_common(int dirfd, const char *path, int flags, mode_t mode, int *handled)
{
    char host[PATH_MAX], guest[PATH_MAX];
    struct stat st;
    int have_st = 0;
    *handled = 0;
    if (resolve_at_ex(dirfd, path, !(flags & O_NOFOLLOW), host, guest, &st, &have_st) < 0)
        return -1;
    *handled = 1;
    long fd = fast_openat(host, flags, mode);
    int maybe_dir = (flags & O_DIRECTORY) || !have_st || S_ISDIR(st.st_mode);
    remember_fd(fd, maybe_dir ? guest : NULL);
    return (int)fd;
}

static mode_t mode_arg(int flags, va_list ap)
{
    return (flags & (O_CREAT | O_TMPFILE)) ? (mode_t)va_arg(ap, int) : 0;
}

#define DEFINE_OPEN(name)                                                 \
    int name(const char *path, int flags, ...)                            \
    {                                                                     \
        va_list ap;                                                       \
        va_start(ap, flags);                                              \
        mode_t mode = mode_arg(flags, ap);                                \
        va_end(ap);                                                       \
        int handled, fd = open_common(AT_FDCWD, path, flags, mode, &handled); \
        if (handled)                                                      \
            return fd;                                                    \
        REAL(name);                                                       \
        return real_##name(path, flags, mode);                            \
    }
DEFINE_OPEN(open)
DEFINE_OPEN(open64)

#define DEFINE_OPENAT(name)                                               \
    int name(int dirfd, const char *path, int flags, ...)                 \
    {                                                                     \
        va_list ap;                                                       \
        va_start(ap, flags);                                              \
        mode_t mode = mode_arg(flags, ap);                                \
        va_end(ap);                                                       \
        int handled, fd = open_common(dirfd, path, flags, mode, &handled); \
        if (handled)                                                      \
            return fd;                                                    \
        REAL(name);                                                       \
        return real_##name(dirfd, path, flags, mode);                     \
    }
DEFINE_OPENAT(openat)
DEFINE_OPENAT(openat64)

/* Fortified variants (_FORTIFY_SOURCE builds call these). */
/*
 * Descriptors opened via fast_openat were never seen by proot, so proot holds
 * no state for them (no auxv_fd, no netlink, no shadow pipe) and close() can
 * safely bypass proot as long as x5 is cleared after svc #0 (pons-syscall.h).
 * Also intercept dup2/dup3 so overwriting a fast fd drops its fast-close bit.
 */
void pons_sockfast_closing(int fd); /* pons-sockfast.c */

int close(int fd)
{
    pons_sockfast_closing(fd);
    if (forget_fd(fd))
        return (int)fast_close(fd);
    REAL(close);
    return real_close(fd);
}

int dup2(int oldfd, int newfd)
{
    if (oldfd != newfd) {
        forget_fd(newfd);
        pons_sockfast_closing(newfd);
    }
    REAL(dup2);
    return real_dup2(oldfd, newfd);
}

int dup3(int oldfd, int newfd, int flags)
{
    if (oldfd != newfd) {
        forget_fd(newfd);
        pons_sockfast_closing(newfd);
    }
    REAL(dup3);
    return real_dup3(oldfd, newfd, flags);
}

int __open_2(const char *path, int flags) { return open(path, flags); }
int __open64_2(const char *path, int flags) { return open64(path, flags); }
int __openat_2(int dirfd, const char *path, int flags) { return openat(dirfd, path, flags); }
int __openat64_2(int dirfd, const char *path, int flags) { return openat64(dirfd, path, flags); }

static int stat_common(int dirfd, const char *path, struct stat *st, int flags, int *handled)
{
    char host[PATH_MAX];
    int have_st = 0;
    *handled = 0;
    if (flags & AT_EMPTY_PATH)
        return -1;
    if (resolve_at_ex(dirfd, path, !(flags & AT_SYMLINK_NOFOLLOW), host, NULL, st, &have_st) < 0)
        return -1;
    *handled = 1;
    if (have_st) {
        fake_root(st);
        return 0;
    }
    int r = (int)fast_fstatat(host, st, flags & (AT_NO_AUTOMOUNT | AT_SYMLINK_NOFOLLOW));
    if (r == 0)
        fake_root(st);
    return r;
}

#define DEFINE_STAT(name, nofollow)                                       \
    int name(const char *path, struct stat *st)                           \
    {                                                                     \
        int handled, r = stat_common(AT_FDCWD, path, st, nofollow, &handled); \
        if (handled)                                                      \
            return r;                                                     \
        REAL(name);                                                       \
        return real_##name(path, st);                                     \
    }
DEFINE_STAT(stat, 0)
DEFINE_STAT(lstat, AT_SYMLINK_NOFOLLOW)

int stat64(const char *path, struct stat64 *st) { return stat(path, (struct stat *)st); }
int lstat64(const char *path, struct stat64 *st) { return lstat(path, (struct stat *)st); }

int fstatat(int dirfd, const char *path, struct stat *st, int flags)
{
    int handled, r = stat_common(dirfd, path, st, flags, &handled);
    if (handled)
        return r;
    REAL(fstatat);
    return real_fstatat(dirfd, path, st, flags);
}

int fstatat64(int dirfd, const char *path, struct stat64 *st, int flags)
{
    return fstatat(dirfd, path, (struct stat *)st, flags);
}

/* Old glibc ABI, still called by programs built before glibc 2.33 (and Box64's wrappers). */
int __xstat(int ver, const char *path, struct stat *st) { (void)ver; return stat(path, st); }
int __xstat64(int ver, const char *path, struct stat64 *st) { (void)ver; return stat64(path, st); }
int __lxstat(int ver, const char *path, struct stat *st) { (void)ver; return lstat(path, st); }
int __lxstat64(int ver, const char *path, struct stat64 *st) { (void)ver; return lstat64(path, st); }
int __fxstatat(int ver, int dirfd, const char *path, struct stat *st, int flags)
{
    (void)ver;
    return fstatat(dirfd, path, st, flags);
}
int __fxstatat64(int ver, int dirfd, const char *path, struct stat64 *st, int flags)
{
    (void)ver;
    return fstatat64(dirfd, path, st, flags);
}

int access(const char *path, int mode)
{
    char host[PATH_MAX];
    if (resolve(path, 1, host) == 0)
        return (int)fast_faccessat(host, mode, 0);
    REAL(access);
    return real_access(path, mode);
}

int faccessat(int dirfd, const char *path, int mode, int flags)
{
    char host[PATH_MAX];
    if (!(flags & AT_EMPTY_PATH)
        && resolve_at(dirfd, path, !(flags & AT_SYMLINK_NOFOLLOW), host, NULL) == 0)
        return (int)fast_faccessat(host, mode, flags);
    REAL(faccessat);
    return real_faccessat(dirfd, path, mode, flags);
}

static int is_proc_self_fd_path(const char *path)
{
    const char *p = NULL;
    if (strncmp(path, "/proc/self/fd/", 14) == 0)
        p = path + 14;
    else if (strncmp(path, "/proc/thread-self/fd/", 21) == 0)
        p = path + 21;
    if (!p || !*p)
        return 0;
    while (*p) {
        if (*p < '0' || *p > '9')
            return 0;
        p++;
    }
    return 1;
}

static ssize_t readlink_common(int dirfd, const char *path, char *buf, size_t size, int *handled)
{
    char host[PATH_MAX];
    *handled = 0;
    /* Wine calls readlink("/proc/self/fd/N") thousands of times (for NtQueryObject/paths). */
    if (enabled && dirfd == AT_FDCWD && path && is_proc_self_fd_path(path)) {
        char tmp[PATH_MAX], guest[PATH_MAX];
        long n = fast_readlink(path, tmp, sizeof tmp - 1);
        if (n < 0) {
            *handled = 1;
            return -1;
        }
        tmp[n] = '\0';
        const char *out = NULL;
        if (host_to_guest(tmp, guest, sizeof guest) == 0) {
            out = guest;
        } else if (tmp[0] != '/' || strncmp(tmp, "/dev/", 5) == 0
                   || strncmp(tmp, "/proc/", 6) == 0 || strncmp(tmp, "/sys/", 5) == 0) {
            out = tmp;
        }
        if (out) {
            *handled = 1;
            size_t len = strlen(out);
            if (len > size)
                len = size;
            memcpy(buf, out, len);
            return (ssize_t)len;
        }
        return -1;
    }
    if (resolve_at(dirfd, path, 0, host, NULL) == 0) {
        *handled = 1;
        char tmp[PATH_MAX], guest[PATH_MAX];
        long n = fast_readlink(host, tmp, sizeof tmp - 1);
        if (n < 0)
            return -1;
        tmp[n] = '\0';
        const char *out = (host_to_guest(tmp, guest, sizeof guest) == 0) ? guest : tmp;
        size_t len = strlen(out);
        if (len > size)
            len = size;
        memcpy(buf, out, len);
        return (ssize_t)len;
    }
    return -1;
}

ssize_t readlink(const char *path, char *buf, size_t size)
{
    int handled;
    ssize_t n = readlink_common(AT_FDCWD, path, buf, size, &handled);
    if (handled)
        return n;
    REAL(readlink);
    return real_readlink(path, buf, size);
}

ssize_t readlinkat(int dirfd, const char *path, char *buf, size_t size)
{
    int handled;
    ssize_t n = readlink_common(dirfd, path, buf, size, &handled);
    if (handled)
        return n;
    REAL(readlinkat);
    return real_readlinkat(dirfd, path, buf, size);
}

/* fopen/opendir open the file through libc internals proot would trap: open it here. */
static int fopen_flags(const char *mode)
{
    int flags;
    switch (mode[0]) {
    case 'r': flags = 0; break;
    case 'w': flags = O_CREAT | O_TRUNC; break;
    case 'a': flags = O_CREAT | O_APPEND; break;
    default: return -1;
    }
    int plus = strchr(mode, '+') != NULL;
    flags |= plus ? O_RDWR : (mode[0] == 'r' ? O_RDONLY : O_WRONLY);
    if (strchr(mode, 'e'))
        flags |= O_CLOEXEC;
    if (strchr(mode, 'x'))
        flags |= O_EXCL;
    return flags;
}

#define DEFINE_FOPEN(name)                                                \
    FILE *name(const char *path, const char *mode)                        \
    {                                                                     \
        int flags = mode ? fopen_flags(mode) : -1;                        \
        char host[PATH_MAX];                                              \
        if (flags >= 0 && resolve(path, 1, host) == 0) {                  \
            int fd = (int)fast_openat(host, flags, 0666);                 \
            if (fd < 0)                                                   \
                return NULL;                                              \
            FILE *f = fdopen(fd, mode);                                   \
            if (!f)                                                       \
                close(fd);                                                \
            return f;                                                     \
        }                                                                 \
        REAL(name);                                                       \
        return real_##name(path, mode);                                   \
    }
DEFINE_FOPEN(fopen)
DEFINE_FOPEN(fopen64)

/*
 * Directories we open are read by us too: glibc's readdir would call getdents64
 * internally (a proot stop per 32 KiB of entries) and fdopendir/closedir add an
 * fstat and a close stop each. Our DIR is a struct of our own, recognized by its
 * magic; every directory function below checks it and passes others to libc.
 */
#define PONS_DIR_MAGIC 0x5249445350534e4fULL /* "PONSPDIR" */
struct pons_dir {
    uint64_t magic;
    int fd;
    size_t pos, len;
    long last_off;
    char host[PATH_MAX];
    _Alignas(8) char buf[32768];
};

static struct pons_dir *as_pons_dir(DIR *d)
{
    struct pons_dir *pd = (struct pons_dir *)d;
    return pd && pd->magic == PONS_DIR_MAGIC ? pd : NULL;
}

/* struct linux_dirent64 is glibc's struct dirent64 (and dirent) on 64-bit. */
struct pons_dirent {
    uint64_t d_ino;
    int64_t d_off;
    unsigned short d_reclen;
    unsigned char d_type;
    char d_name[];
};

/*
 * proot's link2symlink fakes hard links as symlinks to ".l2s." files and reports
 * the type of what they point to; do the same so both paths list identically.
 */
static void fix_l2s_type(struct pons_dir *pd, struct pons_dirent *e)
{
    /* The ".l2s." intermediates themselves stay symlinks, as in proot. */
    if (e->d_type != DT_LNK || strncmp(e->d_name, ".l2s.", 5) == 0)
        return;
    char path[PATH_MAX], target[PATH_MAX];
    if (snprintf(path, sizeof path, "%s/%s", pd->host, e->d_name) >= (int)sizeof path)
        return;
    long n = fast_readlink(path, target, sizeof target - 1);
    if (n <= 0)
        return;
    target[n] = '\0';
    const char *base = strrchr(target, '/');
    if (strncmp(base ? base + 1 : target, ".l2s.", 5) != 0)
        return;
    struct stat st;
    if (fast_fstatat(path, &st, 0) == 0)
        e->d_type = (unsigned char)IFTODT(st.st_mode);
}

static struct dirent *pons_readdir(struct pons_dir *pd)
{
    if (pd->pos >= pd->len) {
        long n = pons_marked_syscall(SYS_getdents64, (long)pd->fd, (long)pd->buf, (long)sizeof pd->buf, 0, 0);
        if (n <= 0)
            return NULL; /* end (errno untouched) or error (errno set) */
        pd->len = (size_t)n;
        pd->pos = 0;
    }
    struct pons_dirent *e = (struct pons_dirent *)(pd->buf + pd->pos);
    pd->pos += e->d_reclen;
    pd->last_off = e->d_off;
    fix_l2s_type(pd, e);
    return (struct dirent *)e;
}

DIR *opendir(const char *path)
{
    char host[PATH_MAX], guest[PATH_MAX];
    if (resolve_at(AT_FDCWD, path, 1, host, guest) == 0) {
        int fd = (int)fast_openat(host, O_RDONLY | O_DIRECTORY | O_CLOEXEC, 0);
        if (fd < 0)
            return NULL;
        /* Its own pages, not the heap: freeing ~37 KB blocks lets glibc trim the heap,
         * and that trim corrupts malloc's state under proot's emulated brk (seen
         * with ls -R and loadsim; never without trimming). */
        struct pons_dir *pd = mmap(NULL, sizeof *pd, PROT_READ | PROT_WRITE,
                                   MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
        if (pd == MAP_FAILED)
            pd = NULL;
        if (!pd) {
            fast_close(fd);
            errno = ENOMEM;
            return NULL;
        }
        pd->magic = PONS_DIR_MAGIC;
        pd->fd = fd;
        pd->pos = pd->len = 0;
        pd->last_off = 0;
        strcpy(pd->host, host);
        remember_fd(fd, guest);
        return (DIR *)pd;
    }
    REAL(opendir);
    return real_opendir(path);
}

DIR *fdopendir(int fd)
{
    char guest[PATH_MAX], host[PATH_MAX];
    if (enabled && fd >= 0 && fd < MAX_FAST_FD
        && (__atomic_load_n(&fast_fds[fd / 8], __ATOMIC_RELAXED) & (1u << (fd % 8)))
        && dir_path(fd, guest) == 0 && map_to_host(guest, host) == 0) {
        struct pons_dir *pd = mmap(NULL, sizeof *pd, PROT_READ | PROT_WRITE,
                                   MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
        if (pd == MAP_FAILED) {
            errno = ENOMEM;
            return NULL;
        }
        pd->magic = PONS_DIR_MAGIC;
        pd->fd = fd;
        pd->pos = pd->len = 0;
        pd->last_off = 0;
        strcpy(pd->host, host);
        return (DIR *)pd;
    }
    REAL(fdopendir);
    return real_fdopendir(fd);
}

struct dirent *readdir(DIR *d)
{
    struct pons_dir *pd = as_pons_dir(d);
    if (pd)
        return pons_readdir(pd);
    REAL(readdir);
    return real_readdir(d);
}

struct dirent64 *readdir64(DIR *d)
{
    struct pons_dir *pd = as_pons_dir(d);
    if (pd)
        return (struct dirent64 *)pons_readdir(pd);
    REAL(readdir64);
    return real_readdir64(d);
}

int readdir_r(DIR *d, struct dirent *entry, struct dirent **result)
{
    struct pons_dir *pd = as_pons_dir(d);
    if (!pd) {
    #pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wdeprecated-declarations"
        REAL(readdir_r);
        return real_readdir_r(d, entry, result);
#pragma GCC diagnostic pop
    }
    int saved = errno;
    errno = 0;
    struct dirent *e = pons_readdir(pd);
    int err = errno;
    errno = saved;
    if (!e) {
        *result = NULL;
        return err;
    }
    size_t len = ((struct pons_dirent *)e)->d_reclen;
    memcpy(entry, e, len < sizeof *entry ? len : sizeof *entry);
    *result = entry;
    return 0;
}

int closedir(DIR *d)
{
    struct pons_dir *pd = as_pons_dir(d);
    if (pd) {
        pons_sockfast_closing(pd->fd);
        int r = forget_fd(pd->fd) ? (int)fast_close(pd->fd) : (close(pd->fd));
        pd->magic = 0;
        munmap(pd, sizeof *pd);
        return r;
    }
    REAL(closedir);
    return real_closedir(d);
}

int dirfd(DIR *d)
{
    struct pons_dir *pd = as_pons_dir(d);
    if (pd)
        return pd->fd;
    REAL(dirfd);
    return real_dirfd(d);
}

void rewinddir(DIR *d)
{
    struct pons_dir *pd = as_pons_dir(d);
    if (pd) {
        lseek(pd->fd, 0, SEEK_SET);
        pd->pos = pd->len = 0;
        pd->last_off = 0;
        return;
    }
    REAL(rewinddir);
    real_rewinddir(d);
}

long telldir(DIR *d)
{
    struct pons_dir *pd = as_pons_dir(d);
    if (pd)
        return pd->last_off;
    REAL(telldir);
    return real_telldir(d);
}

void seekdir(DIR *d, long loc)
{
    struct pons_dir *pd = as_pons_dir(d);
    if (pd) {
        lseek(pd->fd, loc, SEEK_SET);
        pd->pos = pd->len = 0;
        pd->last_off = loc;
        return;
    }
    REAL(seekdir);
    real_seekdir(d, loc);
}

/* fstat has no path: proot only stops to fix fake-root owners, so any fd can use fast_fstat. */
int fstat(int fd, struct stat *st)
{
    if (enabled && fd >= 0) {
        int r = (int)fast_fstat(fd, st);
        if (r == 0)
            fake_root(st);
        return r;
    }
    REAL(fstat);
    return real_fstat(fd, st);
}

int fstat64(int fd, struct stat64 *st) { return fstat(fd, (struct stat *)st); }
int __fxstat(int ver, int fd, struct stat *st) { (void)ver; return fstat(fd, st); }
int __fxstat64(int ver, int fd, struct stat64 *st) { (void)ver; return fstat64(fd, st); }

#ifdef SYS_statx
int statx(int dirfd, const char *path, int flags, unsigned int mask, struct statx *stx)
{
    if (enabled && (flags & AT_EMPTY_PATH) && (!path || !path[0])
        && dirfd >= 0 && dirfd < MAX_FAST_FD
        && (__atomic_load_n(&fast_fds[dirfd / 8], __ATOMIC_RELAXED) & (1u << (dirfd % 8)))) {
        int r = (int)pons_marked_syscall(SYS_statx, (long)dirfd, (long)"", (long)flags, (long)mask, (long)stx);
        if (r == 0) {
            if (stx->stx_uid == host_uid)
                stx->stx_uid = 0;
            if (stx->stx_gid == host_gid)
                stx->stx_gid = 0;
        }
        return r;
    }
    char host[PATH_MAX];
    if (!(flags & AT_EMPTY_PATH) && path && path[0]
        && resolve_at(dirfd, path, !(flags & AT_SYMLINK_NOFOLLOW), host, NULL) == 0) {
        int r = (int)fast_statx(host, flags & (AT_NO_AUTOMOUNT | AT_SYMLINK_NOFOLLOW | AT_STATX_SYNC_TYPE), mask, stx);
        if (r == 0) {
            if (stx->stx_uid == host_uid)
                stx->stx_uid = 0;
            if (stx->stx_gid == host_gid)
                stx->stx_gid = 0;
        }
        return r;
    }
    REAL(statx);
    return real_statx(dirfd, path, flags, mask, stx);
}
#endif

/* realpath walks the path with lstat/readlink, one proot stop each: resolve it here. */
char *realpath(const char *path, char *resolved)
{
    char host[PATH_MAX], guest[PATH_MAX];
    struct stat st;
    int have_st = 0;
    if (path && resolve_at_ex(AT_FDCWD, path, 1, host, guest, &st, &have_st) == 0) {
        if (!have_st && fast_fstatat(host, &st, 0) != 0)
            return NULL; /* errno from the kernel, like realpath */
        if (!resolved)
            return strdup(guest);
        strcpy(resolved, guest);
        return resolved;
    }
    REAL(realpath);
    return real_realpath(path, resolved);
}

char *canonicalize_file_name(const char *path) { return realpath(path, NULL); }

char *__realpath_chk(const char *path, char *resolved, size_t size)
{
    (void)size;
    return realpath(path, resolved);
}

int statfs(const char *path, struct statfs *buf)
{
    char host[PATH_MAX];
    if (resolve(path, 1, host) == 0)
        return (int)pons_marked_syscall(SYS_statfs, (long)host, (long)buf, 0, 0, 0);
    REAL(statfs);
    return real_statfs(path, buf);
}

int statfs64(const char *path, struct statfs64 *buf) { return statfs(path, (struct statfs *)buf); }

int statvfs(const char *path, struct statvfs *buf)
{
    char host[PATH_MAX];
    if (resolve(path, 1, host) == 0) {
        int fd = (int)fast_openat(host, O_PATH | O_CLOEXEC, 0);
        if (fd < 0)
            return -1;
        int r = fstatvfs(fd, buf);
        int saved = errno;
        fast_close(fd);
        errno = saved;
        return r;
    }
    REAL(statvfs);
    return real_statvfs(path, buf);
}

int statvfs64(const char *path, struct statvfs64 *buf) { return statvfs(path, (struct statvfs *)buf); }

int euidaccess(const char *path, int mode) { return faccessat(AT_FDCWD, path, mode, AT_EACCESS); }
int eaccess(const char *path, int mode) { return faccessat(AT_FDCWD, path, mode, AT_EACCESS); }

int fstatfs(int fd, struct statfs *buf)
{
    if (enabled && fd >= 0)
        return (int)pons_marked_syscall(SYS_fstatfs, (long)fd, (long)buf, 0, 0, 0);
    REAL(fstatfs);
    return real_fstatfs(fd, buf);
}

int fstatfs64(int fd, struct statfs64 *buf) { return fstatfs(fd, (struct statfs *)buf); }

ssize_t getxattr(const char *path, const char *name, void *value, size_t size)
{
    char host[PATH_MAX];
    if (resolve(path, 1, host) == 0)
        return pons_marked_syscall(SYS_getxattr, (long)host, (long)name, (long)value, (long)size, 0);
    REAL(getxattr);
    return real_getxattr(path, name, value, size);
}

ssize_t lgetxattr(const char *path, const char *name, void *value, size_t size)
{
    char host[PATH_MAX];
    if (resolve(path, 0, host) == 0)
        return pons_marked_syscall(SYS_lgetxattr, (long)host, (long)name, (long)value, (long)size, 0);
    REAL(lgetxattr);
    return real_lgetxattr(path, name, value, size);
}

ssize_t fgetxattr(int fd, const char *name, void *value, size_t size)
{
    if (enabled && fd >= 0)
        return pons_marked_syscall(SYS_fgetxattr, (long)fd, (long)name, (long)value, (long)size, 0);
    REAL(fgetxattr);
    return real_fgetxattr(fd, name, value, size);
}


/*
 * Scoped write-tree fastpath (active only when PONS_FASTPATH_ALLOW_PREFIX is set,
 * e.g. Steam's steamapps/ tree during Preallocating/downloading/staging).
 * Every syscall goes through pons_marked_syscall() so x5 is always cleared.
 */
int mkdir(const char *path, mode_t mode)
{
    char host[PATH_MAX];
    if (allow_prefix_len > 0 && resolve_at(AT_FDCWD, path, 0, host, NULL) == 0)
        return (int)fast_mkdirat(host, mode);
    REAL(mkdir);
    return real_mkdir(path, mode);
}

int mkdirat(int dirfd, const char *path, mode_t mode)
{
    char host[PATH_MAX];
    if (allow_prefix_len > 0 && resolve_at(dirfd, path, 0, host, NULL) == 0)
        return (int)fast_mkdirat(host, mode);
    REAL(mkdirat);
    return real_mkdirat(dirfd, path, mode);
}

int unlink(const char *path)
{
    char host[PATH_MAX];
    if (allow_prefix_len > 0 && resolve_at(AT_FDCWD, path, 0, host, NULL) == 0)
        return (int)fast_unlinkat(host, 0);
    REAL(unlink);
    return real_unlink(path);
}

int unlinkat(int dirfd, const char *path, int flags)
{
    char host[PATH_MAX];
    if (allow_prefix_len > 0 && resolve_at(dirfd, path, 0, host, NULL) == 0)
        return (int)fast_unlinkat(host, flags);
    REAL(unlinkat);
    return real_unlinkat(dirfd, path, flags);
}

int rmdir(const char *path)
{
    char host[PATH_MAX];
    if (allow_prefix_len > 0 && resolve_at(AT_FDCWD, path, 0, host, NULL) == 0)
        return (int)fast_unlinkat(host, AT_REMOVEDIR);
    REAL(rmdir);
    return real_rmdir(path);
}

int rename(const char *oldpath, const char *newpath)
{
    char old_host[PATH_MAX], new_host[PATH_MAX];
    if (allow_prefix_len > 0
        && resolve_at(AT_FDCWD, oldpath, 0, old_host, NULL) == 0
        && resolve_at(AT_FDCWD, newpath, 0, new_host, NULL) == 0)
        return (int)fast_renameat2(old_host, new_host, 0);
    REAL(rename);
    return real_rename(oldpath, newpath);
}

int renameat(int olddirfd, const char *oldpath, int newdirfd, const char *newpath)
{
    char old_host[PATH_MAX], new_host[PATH_MAX];
    if (allow_prefix_len > 0
        && resolve_at(olddirfd, oldpath, 0, old_host, NULL) == 0
        && resolve_at(newdirfd, newpath, 0, new_host, NULL) == 0)
        return (int)fast_renameat2(old_host, new_host, 0);
    REAL(renameat);
    return real_renameat(olddirfd, oldpath, newdirfd, newpath);
}

int renameat2(int olddirfd, const char *oldpath, int newdirfd, const char *newpath, unsigned int flags)
{
    char old_host[PATH_MAX], new_host[PATH_MAX];
    if (allow_prefix_len > 0
        && resolve_at(olddirfd, oldpath, 0, old_host, NULL) == 0
        && resolve_at(newdirfd, newpath, 0, new_host, NULL) == 0)
        return (int)fast_renameat2(old_host, new_host, flags);
    REAL(renameat2);
    return real_renameat2(olddirfd, oldpath, newdirfd, newpath, flags);
}

int chmod(const char *path, mode_t mode)
{
    char host[PATH_MAX];
    if (allow_prefix_len > 0 && resolve_at(AT_FDCWD, path, 1, host, NULL) == 0)
        return (int)fast_fchmodat(host, mode, 0);
    REAL(chmod);
    return real_chmod(path, mode);
}

int fchmodat(int dirfd, const char *path, mode_t mode, int flags)
{
    char host[PATH_MAX];
    if (allow_prefix_len > 0 && !(flags & AT_SYMLINK_NOFOLLOW)
        && resolve_at(dirfd, path, 1, host, NULL) == 0)
        return (int)fast_fchmodat(host, mode, flags);
    REAL(fchmodat);
    return real_fchmodat(dirfd, path, mode, flags);
}
