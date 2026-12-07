/*
 * pons-gpuperf: GPU work in clock cycles, read from the Adreno's own counters
 * through KGSL (the same device node Turnip uses). Busy % alone misleads: the
 * GPU governor lowers the clock when there is less work, so the same % can
 * mean less work. Busy cycles per second do not depend on the clock.
 *
 *   pons-gpuperf <seconds>   prints one line per second, then the average:
 *   clock MHz (CP always-count), busy Mcycles/s (CP busy cycles), busy %.
 *
 * Countables are a8xx (Adreno 830): CP_ALWAYS_COUNT = 1, CP_BUSY_CYCLES = 3.
 * Dev tool, run inside Pons' Linux: tools/dev/pp-run.sh 'pons-gpuperf 30'.
 */
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>

#define KGSL_IOC_TYPE 0x09
#define KGSL_PERFCOUNTER_GROUP_CP 0x0
struct kgsl_perfcounter_get { unsigned groupid, countable, offset, offset_hi, pad; };
struct kgsl_perfcounter_read_group { unsigned groupid, countable; unsigned long long value; };
struct kgsl_perfcounter_read { struct kgsl_perfcounter_read_group *reads; unsigned count, pad[2]; };
#define IOCTL_KGSL_PERFCOUNTER_GET _IOWR(KGSL_IOC_TYPE, 0x38, struct kgsl_perfcounter_get)
#define IOCTL_KGSL_PERFCOUNTER_READ _IOWR(KGSL_IOC_TYPE, 0x3B, struct kgsl_perfcounter_read)

enum { ALWAYS = 1, BUSY = 3 };

static double now(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec + t.tv_nsec / 1e9;
}

int main(int argc, char **argv)
{
    int seconds = argc > 1 ? atoi(argv[1]) : 10;
    int fd = open("/dev/kgsl-3d0", O_RDWR);
    if (fd < 0) { perror("open /dev/kgsl-3d0"); return 1; }
    unsigned countables[] = { ALWAYS, BUSY };
    for (int i = 0; i < 2; i++) {
        struct kgsl_perfcounter_get g = { KGSL_PERFCOUNTER_GROUP_CP, countables[i] };
        if (ioctl(fd, IOCTL_KGSL_PERFCOUNTER_GET, &g) < 0) { perror("PERFCOUNTER_GET"); return 1; }
    }
    struct kgsl_perfcounter_read_group r[2] = {
        { KGSL_PERFCOUNTER_GROUP_CP, ALWAYS }, { KGSL_PERFCOUNTER_GROUP_CP, BUSY },
    };
    struct kgsl_perfcounter_read req = { r, 2 };
    if (ioctl(fd, IOCTL_KGSL_PERFCOUNTER_READ, &req) < 0) { perror("PERFCOUNTER_READ"); return 1; }
    unsigned long long a0 = r[0].value, b0 = r[1].value, a = a0, b = b0;
    double t0 = now(), t = t0;
    for (int s = 0; s < seconds; s++) {
        sleep(1);
        if (ioctl(fd, IOCTL_KGSL_PERFCOUNTER_READ, &req) < 0) { perror("PERFCOUNTER_READ"); return 1; }
        double tn = now(), dt = tn - t;
        double da = (double)(r[0].value - a), db = (double)(r[1].value - b);
        printf("clock %6.0f MHz  busy %6.0f Mcycles/s  %5.1f%%\n", da / dt / 1e6, db / dt / 1e6, da ? 100 * db / da : 0);
        fflush(stdout);
        a = r[0].value; b = r[1].value; t = tn;
    }
    double dt = t - t0, da = (double)(a - a0), db = (double)(b - b0);
    printf("AVG clock %.0f MHz  busy %.0f Mcycles/s  %.1f%%\n", da / dt / 1e6, db / dt / 1e6, da ? 100 * db / da : 0);
    return 0;
}
