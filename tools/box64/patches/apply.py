#!/usr/bin/env python3
"""Applies Pons's Box64 changes to latest Box64 (2efc5e2+): apply.py <box64-src>.

0002: periodic / on-request DynaCache saving while the game runs.
0003: PONS_CALLSTATS=<file> native call statistics (off by default).
0005: CMP with a small immediate encodes it directly in SUBS.
0006: MOVUPS/MOVAPS through [base + index] use arm64 register-offset LDR/STR Q.
0007: MOV r32/r64 <-> [base + index (x4/x8)] use register-offset LDR/STR.
0008: float/double arguments of native calls are not reloaded after sse_purge07cache.
0009: keep x86 RSP/RBP in xR10/xR11 (callee-saved) across native calls; drop eflags reload.
0010: register-zeroing VEORQ -> MOVI #0 (dependency-free).
0011: dependency-free all-ones (VCMEQ) and zeroing (VEOR, VSUBQ, EOR r,r) idioms.
0012: x87_setround/x87_restoreround write FPCR only when the mode changes.
0013: PONS_MEMSTATS=2/3 allocator diagnostic (off by default).
0014: MMAPSIZE 512KB+4KB packing + copy-on-write jump-table leaves (~0.6 GB less RAM).
0015: Android SELinux W^X fallback for Wine PE mapping: if mprotect/file-backed mmap
      with PROT_EXEC fails with EACCES, retry without PROT_EXEC while keeping PROT_EXEC
      in Box64's own protection tables (x86_64 guest pages are never executed natively).
"""
import pathlib
import sys

root_dir = pathlib.Path(sys.argv[1])
src_dir = root_dir / "src"
arm = src_dir / "dynarec/arm64"

def patch_once(path, old, new, what):
    t = path.read_text()
    if t.count(old) != 1:
        sys.exit(f"apply.py: {what} not found once in {path.name} (count={t.count(old)})")
    path.write_text(t.replace(old, new, 1))

# ---- 0002: periodic DynaCache saving + PONS_MEMSTATS=1 ----
core = src_dir / "core.c"
HELPER = r"""
// Pons 0002: periodic / on-request DynaCache saving (see tools/box64/patches/apply.py).
#include <pthread.h>
#include <signal.h>
#include <sys/stat.h>
void SerializeAllMapping();
void testAllBlocks();

static void* pons_dynacache_saver(void* arg)
{
    (void)arg;
    const char* flush = getenv("PONS_DYNACACHE_FLUSH");
    const char* period_env = getenv("PONS_DYNACACHE_PERIOD");
    const long period = period_env ? strtol(period_env, NULL, 10) : 0;
    struct stat st;
    long long seen = (flush && stat(flush, &st) == 0) ? (long long)st.st_mtime : 0;
    long waited = 0, ticks = 0;
    const int memstats = getenv("PONS_MEMSTATS") != NULL;
    while (!box64_quit) {
        sleep(2);
        waited += 2;
        if (memstats && ++ticks % 5 == 0)
            testAllBlocks();
        int save = period > 0 && waited >= period;
        if (flush && stat(flush, &st) == 0 && (long long)st.st_mtime != seen) {
            seen = (long long)st.st_mtime;
            save = 1;
        }
        if (save && !box64_quit) {
            SerializeAllMapping();
            waited = 0;
        }
    }
    return NULL;
}

static void pons_start_dynacache_saver(void)
{
    if (!getenv("PONS_MEMSTATS")) {
        if (!BOX64ENV(dynacache) || BOX64ENV(dynacache) == 2)
            return;
        if (!getenv("PONS_DYNACACHE_FLUSH") && !getenv("PONS_DYNACACHE_PERIOD"))
            return;
    }
    sigset_t all, old;
    sigfillset(&all);
    pthread_sigmask(SIG_SETMASK, &all, &old);
    pthread_t thread;
    if (pthread_create(&thread, NULL, pons_dynacache_saver, NULL) == 0)
        pthread_detach(thread);
    pthread_sigmask(SIG_SETMASK, &old, NULL);
}

int emulate(x64emu_t* emu, elfheader_t* elf_header)
"""
patch_once(core, "\nint emulate(x64emu_t* emu, elfheader_t* elf_header)\n", HELPER, "emulate() def (0002)")
patch_once(core, "    atexit(endBox64);\n    loadProtectionFromMap();\n",
           "    atexit(endBox64);\n    loadProtectionFromMap();\n    pons_start_dynacache_saver();\n", "emulate() start (0002)")

# ---- 0003: native call statistics ----
STATS = r"""
// Pons 0003: native call statistics (see tools/box64/patches/apply.py).
#define PP_STATS_SIZE 4096
typedef struct { uintptr_t fn; uint64_t count; const char* name; } pp_stat_t;
static pp_stat_t pp_stats[PP_STATS_SIZE];
static pthread_mutex_t pp_stats_mutex = PTHREAD_MUTEX_INITIALIZER;
int pons_callstats_on = 0;
static const char* pp_stats_file = NULL;

static pp_stat_t* pp_stats_find(uintptr_t fn)
{
    unsigned h = (unsigned)(((uint64_t)(fn >> 2) * 0x9E3779B97F4A7C15ULL) >> 52);
    for (int i = 0; i < PP_STATS_SIZE; ++i) {
        pp_stat_t* e = &pp_stats[(h + i) & (PP_STATS_SIZE - 1)];
        uintptr_t k = __atomic_load_n(&e->fn, __ATOMIC_ACQUIRE);
        if (k == fn)
            return e;
        if (!k)
            return NULL;
    }
    return NULL;
}

static pp_stat_t* pp_stats_get(uintptr_t fn, void* bridge)
{
    pp_stat_t* e = pp_stats_find(fn);
    if (e)
        return e;
    pthread_mutex_lock(&pp_stats_mutex);
    e = pp_stats_find(fn);
    if (!e) {
        unsigned h = (unsigned)(((uint64_t)(fn >> 2) * 0x9E3779B97F4A7C15ULL) >> 52);
        for (int i = 0; i < PP_STATS_SIZE; ++i) {
            pp_stat_t* c = &pp_stats[(h + i) & (PP_STATS_SIZE - 1)];
            if (!c->fn) {
                const char* n = (bridge ? GetBridgeName(bridge) : NULL);
                if (!n)
                    n = GetNativeName((void*)fn, 1);
                c->name = strdup(n ? n : "?");
                __atomic_store_n(&c->fn, fn, __ATOMIC_RELEASE);
                e = c;
                break;
            }
        }
    }
    pthread_mutex_unlock(&pp_stats_mutex);
    return e;
}

uint64_t* pons_callstats_slot(void* fn, void* bridge)
{
    pp_stat_t* e = pp_stats_get((uintptr_t)fn, bridge);
    return e ? &e->count : NULL;
}

void pons_callstats_count(void* fn, void* bridge)
{
    pp_stat_t* e = pp_stats_get((uintptr_t)fn, bridge);
    if (e)
        __atomic_fetch_add(&e->count, 1, __ATOMIC_RELAXED);
}

static int pp_stats_cmp(const void* a, const void* b)
{
    const pp_stat_t* x = a;
    const pp_stat_t* y = b;
    return (x->count < y->count) - (x->count > y->count);
}

static void pp_stats_dump(void)
{
    if (!pp_stats_file)
        return;
    static pp_stat_t snap[PP_STATS_SIZE];
    static pthread_mutex_t dump_mutex = PTHREAD_MUTEX_INITIALIZER;
    pthread_mutex_lock(&dump_mutex);
    int n = 0;
    for (int i = 0; i < PP_STATS_SIZE; ++i) {
        uintptr_t k = __atomic_load_n(&pp_stats[i].fn, __ATOMIC_ACQUIRE);
        if (k) {
            snap[n].fn = k;
            snap[n].name = pp_stats[i].name;
            snap[n].count = __atomic_load_n(&pp_stats[i].count, __ATOMIC_RELAXED);
            ++n;
        }
    }
    qsort(snap, n, sizeof(pp_stat_t), pp_stats_cmp);
    char tmp[4096];
    if (snprintf(tmp, sizeof(tmp), "%s.tmp", pp_stats_file) < (int)sizeof(tmp)) {
        FILE* f = fopen(tmp, "w");
        if (f) {
            for (int i = 0; i < n; ++i)
                fprintf(f, "%llu %s\n", (unsigned long long)snap[i].count, snap[i].name ? snap[i].name : "?");
            int ok = fflush(f) == 0;
            fclose(f);
            if (ok)
                rename(tmp, pp_stats_file);
        }
    }
    pthread_mutex_unlock(&dump_mutex);
}

static void* pp_stats_thread(void* arg)
{
    (void)arg;
    long waited = 0;
    while (!box64_quit) {
        sleep(2);
        waited += 2;
        if (waited >= 10) {
            pp_stats_dump();
            waited = 0;
        }
    }
    return NULL;
}

static void pons_start_callstats(void)
{
    const char* file = getenv("PONS_CALLSTATS");
    if (!file || !*file)
        return;
    pp_stats_file = file;
    pons_callstats_on = 1;
    atexit(pp_stats_dump);
    sigset_t all, old;
    sigfillset(&all);
    pthread_sigmask(SIG_SETMASK, &all, &old);
    pthread_t thread;
    if (pthread_create(&thread, NULL, pp_stats_thread, NULL) == 0)
        pthread_detach(thread);
    pthread_sigmask(SIG_SETMASK, &old, NULL);
}

int emulate(x64emu_t* emu, elfheader_t* elf_header)
"""
patch_once(core, "\nint emulate(x64emu_t* emu, elfheader_t* elf_header)\n", STATS, "emulate() def (0003)")
patch_once(core, "    pons_start_dynacache_saver();\n",
           "    pons_start_dynacache_saver();\n    pons_start_callstats();\n", "saver start (0003)")

hc = arm / "dynarec_arm64_helper.c"
patch_once(hc, '#include "dynarec_arm64_functions.h"\n',
           '#include "dynarec_arm64_functions.h"\n'
           'extern int pons_callstats_on;\n'
           'uint64_t* pons_callstats_slot(void* fn, void* bridge);\n', "include anchor (0003)")
patch_once(hc, "    // prepare regs for native call\n    MOVx_REG(0, xRDI);\n",
           """    // Pons 0003: count calls (only when enabled, never in relocatable blocks).
    if(pons_callstats_on && !dyn->need_reloc) {
        uint64_t* slot = pons_callstats_slot((void*)*(uintptr_t*)fnc, (void*)((uintptr_t)fnc - 11));
        if(slot) {
            MOV64x(x3, (uintptr_t)slot);
            LDRx_U12(x4, x3, 0);
            ADDx_U12(x4, x4, 1);
            STRx_U12(x4, x3, 0);
        }
    }
    // prepare regs for native call
    MOVx_REG(0, xRDI);
""", "call_n arg prep (0003)")

int3 = src_dir / "emu/x64int3.c"
patch_once(int3, '#include "tools/bridge_private.h"\n',
           '#include "tools/bridge_private.h"\n'
           'extern int pons_callstats_on;\n'
           'void pons_callstats_count(void* fn, void* bridge);\n', "x64int3 include (0003)")
patch_once(int3, "            wrapper_t w = bridge->w;\n            a = F64(addr);\n",
           "            wrapper_t w = bridge->w;\n            a = F64(addr);\n"
           "            if(pons_callstats_on) pons_callstats_count((void*)a, bridge);\n", "bridge call (0003)")

# ---- 0005: CMP with small immediate in SUBS ----
tests = arm / "dynarec_arm64_emit_tests.c"
CMP_C = """
// Pons 0005: emit CMP32 of s1 against a constant 0 < c < 4096, using s2..s5 as scratch.
void emit_cmp32_c(dynarec_arm_t* dyn, int ninst, rex_t rex, int s1, int64_t c, int s2, int s3, int s4, int s5)
{
    int fallback = 0;
    IFX_PENDOR0 { fallback = 1; }
    IFX(X_AF) { fallback = 1; }
    if (fallback) {
        MOV64xw(s2, c);
        emit_cmp32(dyn, ninst, rex, s1, s2, s3, s4, s5);
        return;
    }
    SET_DFNONE();
    SUBSxw_U12(s5, s1, c);   // res = s1 - c
    IFX(X_ZF) {
        IFNATIVE(NF_EQ) {} else {
            CSETw(s4, cEQ);
            BFIw(xFlags, s4, F_ZF, 1);
        }
    }
    IFX(X_CF) {
        IFNATIVE(NF_CF) {
            GEN_INVERTED_CARRY();
        } else {
            CSETw(s4, cCC);
            BFIw(xFlags, s4, F_CF, 1);
        }
    }
    IFX(X_OF) {
        IFNATIVE(NF_VF) {} else {
            CSETw(s4, cVS);
            BFIw(xFlags, s4, F_OF, 1);
        }
    }
    IFX(X_SF) {
        IFNATIVE(NF_SF) {} else {
            LSRxw(s3, s5, (rex.w)?63:31);
            BFIw(xFlags, s3, F_SF, 1);
        }
    }
    IFX(X_PF) {
        emit_pf(dyn, ninst, s5, s4);
    }
}

// emit CMP32 instruction, from cmp s1 , 0, using s3 and s4 as scratch"""
patch_once(tests, "\n// emit CMP32 instruction, from cmp s1 , 0, using s3 and s4 as scratch", CMP_C, "emit_cmp32_0 (0005)")

hh = arm / "dynarec_arm64_helper.h"
patch_once(hh, "#define emit_cmp32_0    STEPNAME(emit_cmp32_0)",
           "#define emit_cmp32_0    STEPNAME(emit_cmp32_0)\n#define emit_cmp32_c    STEPNAME(emit_cmp32_c)", "helper.h macro (0005)")
patch_once(hh, "void emit_cmp32_0(dynarec_arm_t* dyn, int ninst, rex_t rex, int s1, int s3, int s4);",
           "void emit_cmp32_0(dynarec_arm_t* dyn, int ninst, rex_t rex, int s1, int s3, int s4);\n"
           "void emit_cmp32_c(dynarec_arm_t* dyn, int ninst, rex_t rex, int s1, int64_t c, int s2, int s3, int s4, int s5);", "helper.h decl (0005)")

op00 = arm / "dynarec_arm64_00.c"
code = op00.read_text()
for reg in ("xRAX", "ed"):
    old = ("            if(i64) {\n"
           "                MOV64xw(x2, i64);\n"
           "                emit_cmp32(dyn, ninst, rex, %s, x2, x3, x4, x5);\n" % reg)
    new = ("            if(i64 > 0 && i64 < 0x1000) {\n"
           "                emit_cmp32_c(dyn, ninst, rex, %s, i64, x2, x3, x4, x5);\n"
           "            } else if(i64) {\n"
           "                MOV64xw(x2, i64);\n"
           "                emit_cmp32(dyn, ninst, rex, %s, x2, x3, x4, x5);\n" % (reg, reg))
    if reg == "ed":
        old = old.replace("            ", "                    ")
        new = new.replace("            ", "                    ")
    if code.count(old) != 1:
        sys.exit(f"apply.py: CMP call site for {reg} not found once in dynarec_arm64_00.c")
    code = code.replace(old, new, 1)
op00.write_text(code)

# ---- 0006/0007: register-offset LDR/STR for [base + index] ----
SIB_HELPER = """
// Pons 0006/0007: register-offset [base + index << scale] with no disp/seg, 64-bit addr.
static inline int pons_sib_regoff(uintptr_t addr, uint8_t nextop, rex_t rex, int size_log2,
                                  uint8_t* base, uint8_t* index, uint8_t* shifted)
{
    if ((nextop & 0xC7) != 0x04 || rex.seg || rex.is32bits || rex.is67)
        return 0;
    uint8_t sib = *(uint8_t*)addr;
    int scale = sib >> 6;
    if ((sib & 7) == 5 || (scale != 0 && scale != size_log2))
        return 0;
    int idx = ((sib >> 3) & 7) + (rex.x << 3);
    if (idx == 4)
        return 0;
    *base = TO_NAT((sib & 7) + (rex.b << 3));
    *index = TO_NAT(idx);
    *shifted = scale != 0;
    return 1;
}

#endif"""
code = hh.read_text()
last = code.rstrip().rfind("#endif")
assert last >= 0
hh.write_text(code[:last] + SIB_HELPER.lstrip("\n") + code[last + len("#endif"):])

op0f = arm / "dynarec_arm64_0f.c"
code = op0f.read_text()
GETED = "addr = geted(dyn, addr, ninst, nextop, &ed, x1, &fixedaddress, &unscaled, 0xfff<<4, 15, rex, NULL, 0, 0);"
def fused(indent, store):
    lines = [
        "if(pons_sib_regoff(addr, nextop, rex, 4, &ed, &wback, &u8)) {",
        "    addr++; // the SIB byte (scale is 0 here: x86 cannot scale by 16)",
        "    %s(v0, ed, wback);" % ("VSTR128_REG" if store else "VLDR128_REG"),
        "} else {",
        "    " + GETED,
        "    %s(v0, ed, fixedaddress);" % ("VST128" if store else "VLD128"),
        "}",
    ]
    return "\n".join(indent + l for l in lines)

for name, indent, store, tail in (
        ('INST_NAME("MOVUPS Gx,Ex");', " " * 16, False, "VLD128(v0, ed, fixedaddress);   // no alignment issue with ARMv8 NEON :)"),
        ('INST_NAME("MOVAPS Gx,Ex");', " " * 16, False, "VLD128(v0, ed, fixedaddress);"),
        ('INST_NAME("MOVUPS Ex,Gx");', " " * 20, True, "VST128(v0, ed, fixedaddress);"),
        ('INST_NAME("MOVAPS Ex,Gx");', " " * 16, True, "VST128(v0, ed, fixedaddress);")):
    start = code.find(name)
    assert start >= 0 and code.count(name) == 1, f"{name} missing"
    old = indent + GETED + "\n" + indent + tail
    at = code.find(old, start)
    assert at >= 0 and at - start <= 1200, f"memory path of {name} missing"
    code = code[:at] + fused(indent, store) + code[at + len(old):]
op0f.write_text(code)

code = op00.read_text()
LOAD_OLD = """                addr = geted(dyn, addr, ninst, nextop, &ed, x2, &fixedaddress, &unscaled, 0xfff<<(2+rex.w), (1<<(2+rex.w))-1, rex, &lock, 0, 0);
                if(!lock && !dyn->insts[ninst].use_lrcpc && VolatileFenceNeedsUnityFence(ip, fixedaddress))"""
LOAD_NEW = """                if(!dyn->insts[ninst].use_lrcpc && !VolatileFenceNeedsUnityFence(ip, 0) && pons_sib_regoff(addr, nextop, rex, 2+rex.w, &ed, &wback, &u8)) {
                    addr++; // the SIB byte
                    lock = 0;
                    SMREADLOCK(lock);
                    if(!u8) LDRxw_REG(gd, ed, wback);
                    else if(rex.w) LDRx_REG_LSL3(gd, ed, wback);
                    else LDRw_REG_LSL2(gd, ed, wback);
                    break;
                }
                addr = geted(dyn, addr, ninst, nextop, &ed, x2, &fixedaddress, &unscaled, 0xfff<<(2+rex.w), (1<<(2+rex.w))-1, rex, &lock, 0, 0);
                if(!lock && !dyn->insts[ninst].use_lrcpc && VolatileFenceNeedsUnityFence(ip, fixedaddress))"""
start = code.find('INST_NAME("MOV Gd, Ed");')
at = code.find(LOAD_OLD, start)
assert start >= 0 and at >= 0 and at - start < 600, "MOV Gd, Ed memory path not found"
code = code[:at] + LOAD_NEW + code[at + len(LOAD_OLD):]

STORE_OLD = """                } else {
                    addr = geted(dyn, addr, ninst, nextop, &ed, x2, &fixedaddress, &unscaled, 0xfff << (2 + rex.w), (1 << (2 + rex.w)) - 1, rex, &lock, 0, 0);"""
STORE_NEW = """                } else if(!dyn->insts[ninst].use_lrcpc && pons_sib_regoff(addr, nextop, rex, 2+rex.w, &ed, &wback, &u8)) {
                    addr++; // the SIB byte
                    lock = 0;
                    if(!u8) STRxw_REG(gd, ed, wback);
                    else if(rex.w) STRx_REG_LSL3(gd, ed, wback);
                    else STRw_REG_LSL2(gd, ed, wback);
                } else {
                    addr = geted(dyn, addr, ninst, nextop, &ed, x2, &fixedaddress, &unscaled, 0xfff << (2 + rex.w), (1 << (2 + rex.w)) - 1, rex, &lock, 0, 0);"""
start = code.find('INST_NAME("MOV Ed, Gd");')
at = code.find(STORE_OLD, start)
assert start >= 0 and at >= 0 and at - start < 1500, "MOV Ed, Gd memory path not found"
code = code[:at] + STORE_NEW + code[at + len(STORE_OLD):]
op00.write_text(code)

# ---- 0008 & 0009: call_n XMM held + RSP/RBP in xR10/xR11 + drop eflags reload ----
patch_once(hc, "\nvoid call_n(dynarec_arm_t* dyn, int ninst, void* fnc, int w)\n",
           """
// Pons 0008: XMM registers 0-7 that sse_purge07cache stored but left in their V regs.
static __thread int pons_held_ninst = -1;
static __thread uint8_t pons_held_xmm;
#if STEP == 0
__thread int pons_skip_xmm0_ninst = -1;
#else
extern __thread int pons_skip_xmm0_ninst;
#endif

void call_n(dynarec_arm_t* dyn, int ninst, void* fnc, int w)
""", "call_n def (0008)")
patch_once(hc, """void sse_purge07cache(dynarec_arm_t* dyn, int ninst, int s1)
{
    int old = -1;
    for (int i=0; i<8; ++i)
        if(dyn->n.ssecache[i].v!=-1) {
            if (old==-1) {
                MESSAGE(LOG_DUMP, "\\tPurge XMM0..7 Cache ------\\n");
                ++old;
            }
            dyn->n.xmm_used |= (1<<i);
            if(dyn->n.neoncache[dyn->n.ssecache[i].reg].t == NEON_CACHE_XMMW) {
                VSTR128_U12(dyn->n.ssecache[i].reg, xEmu, offsetof(x64emu_t, xmm[i]));
            }""",
           """void sse_purge07cache(dynarec_arm_t* dyn, int ninst, int s1)
{
    int old = -1;
    pons_held_ninst = ninst;
    pons_held_xmm = 0;
    int skip0 = (pons_skip_xmm0_ninst == ninst);
    pons_skip_xmm0_ninst = -1;
    for (int i=0; i<8; ++i)
        if(dyn->n.ssecache[i].v!=-1) {
            pons_held_xmm |= 1<<i;
            if (old==-1) {
                MESSAGE(LOG_DUMP, "\\tPurge XMM0..7 Cache ------\\n");
                ++old;
            }
            dyn->n.xmm_used |= (1<<i);
            if(dyn->n.neoncache[dyn->n.ssecache[i].reg].t == NEON_CACHE_XMMW && !(skip0 && i==0 && dyn->n.ssecache[0].reg==0)) {
                VSTR128_U12(dyn->n.ssecache[i].reg, xEmu, offsetof(x64emu_t, xmm[i]));
            }""", "sse_purge07cache (0008+0020)")
patch_once(hc, """        for(int i=0; i<abs(w)-1; ++i) {
            sse_get_reg(dyn, ninst, x3, i, w);
        }""",
           """        for(int i=0; i<abs(w)-1; ++i) {
            if(pons_held_ninst==ninst && i<8 && (pons_held_xmm&(1<<i))) {
                dyn->n.xmm_used |= 1<<i;
                dyn->n.ssecache[i].reg = fpu_get_reg_xmm(dyn, w?NEON_CACHE_XMMW:NEON_CACHE_XMMR, i);
                dyn->n.ssecache[i].write = w;
            } else {
                sse_get_reg(dyn, ninst, x3, i, w);
            }
        }""", "call_n XMM args (0008)")
# ---- 0009 + 0016-0019 (b64-02): super-optimized call_n ----
# 0016: Save xEmu once in arm64_prolog free alignment slot [xSavedSP, ARM64_FRAME_FPCR_OFFSET + 8];
#       keep RBX/RSP/RBP in ARM64 callee-saved xR9/xR10/xR11 across BLR (0 stack ops, 0 stores).
# 0017: Zero-MRS fast-path rounding in call_n when mxcsr.RC==0 && host_fpcr.RMode==0 (strict!),
#       and 0 insns when BOX64_DYNAREC_FASTROUND>=2.
# 0018: simpleWrapperInfo() in wrapper.c: emit only exact integer arg MOVs (0 for exp/sin/pow,
#       1 for malloc/free/strlen) and exact return MOVs (0 for void, 1 for 64-bit int, no dead RDX).
# 0019: Skip PUSH1(x2)/POP1(xRIP) around call_n natcall when retn==0, updating xRIP directly.

prolog_s = arm / "arm64_prolog.S"
patch_once(prolog_s,
           "    str     x3, [sp, ARM64_FRAME_FPCR_OFFSET]\n",
           "    stp     x3, x0, [sp, ARM64_FRAME_FPCR_OFFSET]\n",
           "arm64_prolog save xEmu in frame slot (0016)")

# 0018: generate simpleWrapperInfo(wrapper_t) in src/wrapped/generated/wrapper.c
import re as _re
wc = src_dir / "wrapped/generated/wrapper.c"
wtxt = wc.read_text()
m = _re.search(r"(#if defined\(ARM64\)\nint isSimpleWrapper\(wrapper_t fun\) \{\n)(.*?)(\n\treturn 0;\n\}\n)", wtxt, _re.S)
assert m, "ARM64 isSimpleWrapper not found in wrapper.c"
body = m.group(2)
info_lines = [
    "int simpleWrapperInfo(wrapper_t fun) {",
    "\tif (box64_is32bits) return 6 | 0x20;",
]
gpr_chars = set("cCwWiuIUlLp")
for line in body.splitlines():
    if line.startswith("#"):
        info_lines.append(line)
        continue
    mm = _re.match(r"\tif \(fun == &([A-Za-z0-9_]+)\) return (-?\d+);", line)
    if mm:
        sig = mm.group(1)
        fpos = sig.find("F")
        if fpos == 1:
            retc = sig[0]
            args = sig[2:]
            nint = sum(1 for ch in args if ch in gpr_chars)
            if nint > 6:
                nint = 6
            if retc == "v":
                flags = 0x08
            elif retc in gpr_chars:
                flags = 0x10
            elif retc in ("f", "d"):
                flags = 0x00
            else:
                flags = 0x20
            info_lines.append(f"\tif (fun == &{sig}) return {nint | flags};")
info_lines.append("\treturn 6 | 0x20;")
info_lines.append("}")
info_fn = "\n" + "\n".join(info_lines) + "\n"
wtxt = wtxt[:m.end()] + info_fn + wtxt[m.end():]
wc.write_text(wtxt)

CALLN_OLD = r"""void call_n(dynarec_arm_t* dyn, int ninst, void* fnc, int w)
{
    MAYUSE(fnc);
    dyn->insts[ninst].host_call = 1;
    dyn->insts[ninst].host_call_clobber = 1;
    CHECK_DFNONE(1);
    #if STEP == 0
    dyn->insts[ninst].nat_flags_op = NAT_FLAG_OP_UNUSABLE;
    #endif
    STRx_U12(xFlags, xEmu, offsetof(x64emu_t, eflags));
    fpu_pushcache(dyn, ninst, x3, 1);
    // x9..x15, x16,x17,x18 those needs to be saved by caller
    // RDI, RSI, RDX, RCX, R8, R9 are used for function call
    STPx_S7_preindex(xEmu, xRBX, xSP, -16);   // ARM64 stack needs to be 16byte aligned
    STPx_S7_offset(xRSP, xRBP, xEmu, offsetof(x64emu_t, regs[_SP]));
    // float and double args
    if(abs(w)>1) {
        MESSAGE(LOG_DUMP, "Getting %d XMM args\n", abs(w)-1);
        for(int i=0; i<abs(w)-1; ++i) {
            if(pons_held_ninst==ninst && i<8 && (pons_held_xmm&(1<<i))) {
                dyn->n.xmm_used |= 1<<i;
                dyn->n.ssecache[i].reg = fpu_get_reg_xmm(dyn, w?NEON_CACHE_XMMW:NEON_CACHE_XMMR, i);
                dyn->n.ssecache[i].write = w;
            } else {
                sse_get_reg(dyn, ninst, x3, i, w);
            }
        }
    }
    if(w<0) {
        MESSAGE(LOG_DUMP, "Return in XMM0\n");
        sse_get_reg_empty(dyn, ninst, x3, 0);
    }
    // Pons 0003: count calls (only when enabled, never in relocatable blocks).
    if(pons_callstats_on && !dyn->need_reloc) {
        uint64_t* slot = pons_callstats_slot((void*)*(uintptr_t*)fnc, (void*)((uintptr_t)fnc - 11));
        if(slot) {
            MOV64x(x3, (uintptr_t)slot);
            LDRx_U12(x4, x3, 0);
            ADDx_U12(x4, x4, 1);
            STRx_U12(x4, x3, 0);
        }
    }
    // prepare regs for native call
    MOVx_REG(0, xRDI);
    MOVx_REG(x1, xRSI);
    MOVx_REG(x2, xRDX);
    MOVx_REG(x3, xRCX);
    MOVx_REG(x4, xR8);
    MOVx_REG(x5, xR9);
    // native call
    TABLE64_(16, *(uintptr_t*)fnc);    // using x16 as scratch regs for call address
    // Note that if need_reloc is active, the TABLE64 will trigger cancel block, 
    // because native function might be very different on a next run: different function address, different brick, different everything basicaly
    // and we don't have a relocation mecanism here, it's too complex
#ifndef BOX64EC
    restore_host_rounding(dyn, ninst);
#endif
    BLR(16);
    // put return value in x64 regs
    if(w>0) {
        MOVx_REG(xRAX, 0);
        MOVx_REG(xRDX, x1);
    }
    // all done, restore all regs
    LDPx_S7_postindex(xEmu, xRBX, xSP, 16);
#ifndef BOX64EC
    save_host_rounding(dyn, ninst);
#endif
    #define GO(A, B) LDPx_S7_offset(x##A, x##B, xEmu, offsetof(x64emu_t, regs[_##A]))
    GO(RSP, RBP);
    #undef GO

    fpu_popcache(dyn, ninst, x3, 1);
    LDRx_U12(xFlags, xEmu, offsetof(x64emu_t, eflags));
    NATIVE_RESTORE_X87PC();
    //SET_NODF();
}"""

CALLN_NEW = r"""// Pons 0016-0020: thread-local wrapper info passed from dynarec_arm64_00.c
#if STEP == 0
__thread int pons_calln_info = 6 | 0x20;
#else
extern __thread int pons_calln_info;
#endif
#define PONS_FRAME_EMU_OFFSET (ARM64_FRAME_FPCR_OFFSET + 8)

void call_n(dynarec_arm_t* dyn, int ninst, void* fnc, int w)
{
    MAYUSE(fnc);
    int info = pons_calln_info;
    int nint = info & 7;
    if (nint > 6) nint = 6;
    pons_calln_info = 6 | 0x20;
    dyn->insts[ninst].host_call = 1;
    dyn->insts[ninst].host_call_clobber = 1;
    // Pons 0020: no CHECK_DFNONE(1) needed — native C simple wrapper never sees xEmu or emu->df!
    #if STEP == 0
    dyn->insts[ninst].nat_flags_op = NAT_FLAG_OP_UNUSABLE;
    #endif
    fpu_pushcache(dyn, ninst, x3, 1);
    // float and double args (while xEmu is still in x0)
    if(abs(w)>1) {
        MESSAGE(LOG_DUMP, "Getting %d XMM args\n", abs(w)-1);
        for(int i=0; i<abs(w)-1; ++i) {
            if(pons_held_ninst==ninst && i<8 && (pons_held_xmm&(1<<i))) {
                dyn->n.xmm_used |= 1<<i;
                dyn->n.ssecache[i].reg = fpu_get_reg_xmm(dyn, w?NEON_CACHE_XMMW:NEON_CACHE_XMMR, i);
                dyn->n.ssecache[i].write = w;
            } else {
                sse_get_reg(dyn, ninst, x3, i, w);
            }
        }
    }
    if(w<0) {
        MESSAGE(LOG_DUMP, "Return in XMM0\n");
        sse_get_reg_empty(dyn, ninst, x3, 0);
    }
    // Pons 0003: count calls (only when enabled, never in relocatable blocks).
    if(pons_callstats_on && !dyn->need_reloc) {
        uint64_t* slot = pons_callstats_slot((void*)*(uintptr_t*)fnc, (void*)((uintptr_t)fnc - 11));
        if(slot) {
            MOV64x(x3, (uintptr_t)slot);
            LDRx_U12(x4, x3, 0);
            ADDx_U12(x4, x4, 1);
            STRx_U12(x4, x3, 0);
        }
    }
#ifndef BOX64EC
    // Pons 0017+0020: single-check strict rounding — read mxcsr & host_fpcr ONCE before BLR!
    // x8 holds (mxcsr[14:13] | host_fpcr[23:22]); x9 holds host_fpcr. Both survive arg MOVs x0..x5!
    int check_round = (BOX64ENV(dynarec_fastround) < 2);
    if (check_round) {
        LDRw_U12(8, xEmu, offsetof(x64emu_t, mxcsr));
        LDRx_U12(9, xSavedSP, ARM64_FRAME_FPCR_OFFSET);
        ORRx_REG_LSR(8, 8, 9, 9);
        UBFXw(8, 8, 13, 2);
    }
#else
    int check_round = 0;
#endif
    // Pons 0021: keep emu->eflags and emu->regs[_SP/_BP] synced before BLR so
    // any GO() native function that synchronously calls back into x86 (e.g.
    // libpulse pa_stream_connect_playback -> pulse_stream_state via RunFunctionFmt)
    // runs its callback on the live x86 stack instead of stale emu->regs[_SP/_BP].
    // When bit 0x40 is set (Pons 0019 skipped PUSH1(retaddr)), subtract 8 so
    // RunFunctionFmt sees the standard SysV post-CALL RSP%16==8 alignment.
    STRx_U12(xFlags, xEmu, offsetof(x64emu_t, eflags));
    if (info & 0x40) {
        SUBx_U12(x1, xRSP, 8);
        STPx_S7_offset(x1, xRBP, xEmu, offsetof(x64emu_t, regs[_SP]));
    } else {
        STPx_S7_offset(xRSP, xRBP, xEmu, offsetof(x64emu_t, regs[_SP]));
    }
    // prepare only the integer args this wrapper actually takes (0018)
    if (nint >= 1) MOVx_REG(0, xRDI);
    if (nint >= 2) MOVx_REG(x1, xRSI);
    if (nint >= 3) MOVx_REG(x2, xRDX);
    if (nint >= 4) MOVx_REG(x3, xRCX);
    if (nint >= 5) MOVx_REG(x4, xR8);
    if (nint >= 6) MOVx_REG(x5, xR9);
    // Pons 0009+0016: keep RBX/RSP/RBP in ARM64 callee-saved xR9/xR10/xR11 (x19/x20/x21)
    MOVx_REG(xR9, xRBX);
    MOVx_REG(xR10, xRSP);
    MOVx_REG(xR11, xRBP);
    // native call target in x16
    TABLE64_(16, *(uintptr_t*)fnc);
#ifndef BOX64EC
    if (check_round) {
        // Fast common path (RN on both): BLR(16) + B(done) — ZERO rounding ops after BLR!
        int ret_insns = (w > 0 && !(info & 0x08)) ? ((info & 0x20) ? 2 : 1) : 0;
        // Fast path emits: BLR(1) + ret_insns + LDR xEmu(1) + B(1) -> slow path starts at +(3 + ret_insns) insns
        CBNZw(8, 4 * (4 + ret_insns));
        BLR(16);
        if(w>0 && !(info & 0x08)) {
            MOVx_REG(xRAX, 0);
            if(info & 0x20) MOVx_REG(xRDX, x1);
        }
        LDRx_U12(xEmu, xSavedSP, PONS_FRAME_EMU_OFFSET);
        // Slow path emits: 6(restore) + 1(BLR) + ret_insns + 1(LDR xEmu) + 10(save_host_rounding) = 18 + ret_insns insns
        B(4 * (19 + ret_insns));
        // Slow path (rare: non-RN rounding): x9 already holds host_fpcr, x0..x5/v0..v7/x16 intact!
        MRS_fpcr(8);
        EORx_REG(9, 9, 8);
        ANDw_mask(9, 9, 10, 1);
        CBZw(9, 12);
        EORx_REG(8, 8, 9);
        MSR_fpcr(8);
        BLR(16);
        if(w>0 && !(info & 0x08)) {
            MOVx_REG(xRAX, 0);
            if(info & 0x20) MOVx_REG(xRDX, x1);
        }
        LDRx_U12(xEmu, xSavedSP, PONS_FRAME_EMU_OFFSET);
        save_host_rounding(dyn, ninst);
    } else
#endif
    {
        BLR(16);
        if(w>0 && !(info & 0x08)) {
            MOVx_REG(xRAX, 0);
            if(info & 0x20) MOVx_REG(xRDX, x1);
        }
        LDRx_U12(xEmu, xSavedSP, PONS_FRAME_EMU_OFFSET);
    }
    // restore RBX/RSP/RBP from callee-saved regs
    MOVx_REG(xRBX, xR9);
    MOVx_REG(xRSP, xR10);
    MOVx_REG(xRBP, xR11);
    fpu_popcache(dyn, ninst, x3, 1);
    NATIVE_RESTORE_X87PC();
}"""

patch_once(hc, CALLN_OLD, CALLN_NEW, "call_n super-opt (0009+0016+0017+0018)")

patch_once(op00,
           '#include "dynarec_arm64_functions.h"\n',
           '#include "dynarec_arm64_functions.h"\nextern int simpleWrapperInfo(wrapper_t fun);\nextern __thread int pons_calln_info;\nextern __thread int pons_skip_xmm0_ninst;\n',
           "dynarec_arm64_00.c externs (0018)")

patch_once(op00,
           "                    if ((BOX64ENV(log)<2 && !BOX64ENV(rolling_log) && !BOX64ENV(dynarec_test)) && tmp) {\n"
           "                        //GETIP(ip+3+8+8); // read the 0xCC\n"
           "                        call_n(dyn, ninst, (void*)(addr+8), tmp);",
           "                    if ((BOX64ENV(log)<2 && !BOX64ENV(rolling_log) && !BOX64ENV(dynarec_test)) && tmp) {\n"
           "                        //GETIP(ip+3+8+8); // read the 0xCC\n"
           "                        pons_calln_info = simpleWrapperInfo(*(wrapper_t*)(addr));\n"
           "                        call_n(dyn, ninst, (void*)(addr+8), tmp);",
           "call_n site1 simpleWrapperInfo (0018)")

NATCALL_OLD = r"""                case 3:
                    SETFLAGS(X_ALL, SF_SET_NODF);    // Hack to set flags to "dont'care" state
                    if(dyn->last_ip && (addr-dyn->last_ip<0x1000)) {
                        ADDx_U12(x2, xRIP, addr-dyn->last_ip);
                    } else if(dyn->last_ip && (dyn->last_ip-addr<0x1000)) {
                        SUBx_U12(x2, xRIP, dyn->last_ip-addr);
                    } else {
                        if(dyn->need_reloc) {
                            TABLE64(x2, addr);
                        } else {
                            MOV64x(x2, addr);
                        }
                    }
                    PUSH1(x2);
                    SKIPTEST(x1);    // disable test as this hack dos 2 instructions for 1
                    // calling a native function
                    SMEND();
                    sse_purge07cache(dyn, ninst, x3);
                    if ((BOX64ENV(log) < 2 && !BOX64ENV(rolling_log) && !BOX64ENV(dynarec_test)) && dyn->insts[ninst].natcall) {
                        tmp=isSimpleWrapper(*(wrapper_t*)(dyn->insts[ninst].natcall+2));
                    } else
                        tmp=0;
                    MESSAGE(LOG_DUMP, "Native Call to %s (retn=%d, simpleWrapper=%d)\n", GetBridgeName((void*)(dyn->insts[ninst].natcall - 1)) ?: GetNativeName(GetNativeFnc(dyn->insts[ninst].natcall - 1), 1), dyn->insts[ninst].retn, tmp);
                    if(dyn->insts[ninst].natcall && isRetX87Wrapper(*(wrapper_t*)(dyn->insts[ninst].natcall+2)))
                    // return value will be on the stack, so the stack depth needs to be updated
                        x87_purgecache(dyn, ninst, 0, x3, x1, x4);
                    if ((BOX64ENV(log)<2 && !BOX64ENV(rolling_log)) && dyn->insts[ninst].natcall && tmp) {
                        //GETIP(ip+3+8+8); // read the 0xCC
                        call_n(dyn, ninst, (void*)(dyn->insts[ninst].natcall+2+8), tmp);
                        SMWRITE2();
                        POP1(xRIP);   // pop the return address
                        dyn->last_ip = addr;
                    } else {"""

NATCALL_NEW = r"""                case 3:
                    SETFLAGS(X_ALL, SF_SET_NODF);    // Hack to set flags to "dont'care" state
                    if ((BOX64ENV(log) < 2 && !BOX64ENV(rolling_log) && !BOX64ENV(dynarec_test)) && dyn->insts[ninst].natcall) {
                        tmp=isSimpleWrapper(*(wrapper_t*)(dyn->insts[ninst].natcall+2));
                    } else
                        tmp=0;
                    if (!((BOX64ENV(log)<2 && !BOX64ENV(rolling_log)) && dyn->insts[ninst].natcall && tmp && !dyn->insts[ninst].retn)) {
                        if(dyn->last_ip && (addr-dyn->last_ip<0x1000)) {
                            ADDx_U12(x2, xRIP, addr-dyn->last_ip);
                        } else if(dyn->last_ip && (dyn->last_ip-addr<0x1000)) {
                            SUBx_U12(x2, xRIP, dyn->last_ip-addr);
                        } else {
                            if(dyn->need_reloc) {
                                TABLE64(x2, addr);
                            } else {
                                MOV64x(x2, addr);
                            }
                        }
                        PUSH1(x2);
                    }
                    SKIPTEST(x1);    // disable test as this hack dos 2 instructions for 1
                    // calling a native function
                    SMEND();
                    if (tmp < 0) pons_skip_xmm0_ninst = ninst;
                    sse_purge07cache(dyn, ninst, x3);
                    MESSAGE(LOG_DUMP, "Native Call to %s (retn=%d, simpleWrapper=%d)\n", GetBridgeName((void*)(dyn->insts[ninst].natcall - 1)) ?: GetNativeName(GetNativeFnc(dyn->insts[ninst].natcall - 1), 1), dyn->insts[ninst].retn, tmp);
                    if(dyn->insts[ninst].natcall && isRetX87Wrapper(*(wrapper_t*)(dyn->insts[ninst].natcall+2)))
                    // return value will be on the stack, so the stack depth needs to be updated
                        x87_purgecache(dyn, ninst, 0, x3, x1, x4);
                    if ((BOX64ENV(log)<2 && !BOX64ENV(rolling_log)) && dyn->insts[ninst].natcall && tmp) {
                        //GETIP(ip+3+8+8); // read the 0xCC
                        pons_calln_info = simpleWrapperInfo(*(wrapper_t*)(dyn->insts[ninst].natcall+2))
                                        | (!dyn->insts[ninst].retn ? 0x40 : 0);
                        call_n(dyn, ninst, (void*)(dyn->insts[ninst].natcall+2+8), tmp);
                        SMWRITE2();
                        if (!dyn->insts[ninst].retn) {
                            // Pons 0019: update xRIP directly without x86 stack PUSH1/POP1
                            if(dyn->last_ip && (addr-dyn->last_ip<0x1000)) {
                                ADDx_U12(xRIP, xRIP, addr-dyn->last_ip);
                            } else if(dyn->last_ip && (dyn->last_ip-addr<0x1000)) {
                                SUBx_U12(xRIP, xRIP, dyn->last_ip-addr);
                            } else {
                                if(dyn->need_reloc) {
                                    TABLE64(xRIP, addr);
                                } else {
                                    MOV64x(xRIP, addr);
                                }
                            }
                        } else {
                            POP1(xRIP);   // pop the return address
                        }
                        dyn->last_ip = addr;
                    } else {"""

patch_once(op00, NATCALL_OLD, NATCALL_NEW, "call_n site2 simpleWrapperInfo + skip PUSH1/POP1 (0018+0019)")

# ---- 0010 & 0011: dependency-free zeroing and all-ones idioms ----
em = arm / "arm64_emitter.h"
patch_once(em, "#define VEORQ(Vd, Vn, Vm)                   EMIT(VLOGIC_gen(1, 0b00, Vm, Vn, Vd))",
           "#define VEORQ(Vd, Vn, Vm)                   do { if ((Vn) == (Vm)) MOVIQ_64(Vd, 0); else EMIT(VLOGIC_gen(1, 0b00, Vm, Vn, Vd)); } while (0)", "VEORQ (0010)")
code = em.read_text()
for old, new in (
    ("#define VEOR(Vd, Vn, Vm)                    EMIT(VLOGIC_gen(0, 0b00, Vm, Vn, Vd))",
     "#define VEOR(Vd, Vn, Vm)                    do { if ((Vn) == (Vm)) MOVI_64(Vd, 0); else EMIT(VLOGIC_gen(0, 0b00, Vm, Vn, Vd)); } while (0)"),
    *[("#define VSUBQ_%d(Vd, Vn, Vm)%s EMIT(ADDSUB_vector(1, 1, 0b%s, Vm, Vn, Vd))" % (b, pad, sz),
       "#define VSUBQ_%d(Vd, Vn, Vm)%s do { if ((Vn) == (Vm)) MOVIQ_64(Vd, 0); else EMIT(ADDSUB_vector(1, 1, 0b%s, Vm, Vn, Vd)); } while (0)" % (b, pad, sz))
      for b, sz, pad in ((8, "00", " " * 16), (16, "01", " " * 15), (32, "10", " " * 15), (64, "11", " " * 15))],
    *[("#define VCMEQ%s_%d(Rd, Rn, Rm)%s EMIT(CMEQ_vector(%d, 1, 0b%s, Rm, Rn, Rd))" % (q, b, pad, int(q == "Q"), sz),
       "#define VCMEQ%s_%d(Rd, Rn, Rm)%s do { if ((Rn) == (Rm)) MOVI%s_64(Rd, 0xff); else EMIT(CMEQ_vector(%d, 1, 0b%s, Rm, Rn, Rd)); } while (0)" % (q, b, pad, q, int(q == "Q"), sz))
      for q, b, sz, pad in (("", 8, "00", " " * 8), ("", 16, "01", " " * 7), ("", 32, "10", " " * 7),
                            ("Q", 8, "00", " " * 7), ("Q", 16, "01", " " * 6), ("Q", 32, "10", " " * 6), ("Q", 64, "11", " " * 6))]):
    if code.count(old) != 1:
        sys.exit(f"apply.py: {old!r} not found once in arm64_emitter.h")
    code = code.replace(old, new, 1)
em.write_text(code)

lg = arm / "dynarec_arm64_emit_logic.c"
patch_once(lg, "    EORxw_REG(s1, s1, s2);\n    IFX(X_PEND) {\n        STRxw_U12(s1, xEmu, offsetof(x64emu_t, res));",
           "    if (s1 == s2) MOVxw_REG(s1, xZR); else EORxw_REG(s1, s1, s2);\n    IFX(X_PEND) {\n        STRxw_U12(s1, xEmu, offsetof(x64emu_t, res));", "emit_xor32 (0011)")

# ---- 0012: x87_setround / x87_restoreround write FPCR only when mode changes ----
patch_once(hc, "    MSR_fpcr(s1);               // put new fpscr\n    return s3;\n",
           "    // Pons 0012: write FPCR only if mode changes; else mark bit 63 of s3.\n"
           "    EORx_REG(s2, s1, s3);\n"
           "    CBNZx(s2, 12);\n"
           "    ORRx_mask(s3, s3, 1, 1, 0);\n"
           "    B(8);\n"
           "    MSR_fpcr(s1);               // put new fpscr\n    return s3;\n", "x87_setround (0012)")
patch_once(hc, "    dyn->x87round_active = 0;\n    MSR_fpcr(s1);\n",
           "    dyn->x87round_active = 0;\n    TBNZ(s1, 63, 8);            // Pons 0012: FPCR was not changed\n    MSR_fpcr(s1);\n", "x87_restoreround (0012)")

# ---- 0014: MMAPSIZE 512KB+4KB packing + copy-on-write jump-table leaves (~0.6 GB less RAM) ----
cm = src_dir / "custommem.c"
patch_once(cm, "#define MMAPSIZE (512*1024)     // allocate 512kb sized blocks\n",
           "size_t pons_mmapsize = 512*1024+4096;  // Pons 0014-mem\n#define MMAPSIZE pons_mmapsize\n", "MMAPSIZE (0014)")
COW = r"""
// Pons 0014-mem: copy-on-write jump-table leaves.
#include <sys/mman.h>
#include <sys/syscall.h>
#include <fcntl.h>
#include <sys/stat.h>
#include <sys/resource.h>
uint64_t pons_cow_leaves = 0, pons_cow_total = 0, pons_cow_fallback = 0, pons_cow_lost = 0;
static dev_t pons_cow_dev; static ino_t pons_cow_ino;
int pons_cow_state = 0;
static int pons_cow_fd = -1;
static uint64_t pons_cow_max = 8000;
static volatile int pons_cow_lock = 0;
static void pons_cow_init(void)
{
    pons_cow_state = -1;
    const char* e = getenv("PONS_JMPTBL_COW");
    if(e && e[0]=='0') return;
    e = getenv("PONS_MMAP_PACK");
    if(e && e[0]=='0') pons_mmapsize = 512*1024;
    const size_t sz = sizeof(uintptr_t)<<JMPTABL_SHIFT0;
    if(box64_is32bits || (sz & (box64_pagesize-1))) return;
    int fd = -1;
    #ifdef __NR_memfd_create
    fd = (int)syscall(__NR_memfd_create, "box64-jmptbl", 1 /*MFD_CLOEXEC*/);
    #endif
    if(fd<0) {
        const char* dirs[] = {"/dev/shm", getenv("TMPDIR"), "/tmp"};
        for(int i=0; i<3 && fd<0; ++i) {
            if(!dirs[i] || !dirs[i][0]) continue;
            char path[512];
            snprintf(path, sizeof(path), "%s/box64-jmptbl-XXXXXX", dirs[i]);
            fd = mkstemp(path);
            if(fd>=0) { unlink(path); fcntl(fd, F_SETFD, FD_CLOEXEC); }
        }
    }
    if(fd<0) return;
    if(ftruncate(fd, sz)) { close(fd); return; }
    uintptr_t* t = (uintptr_t*)InternalMmap(NULL, sz, PROT_READ|PROT_WRITE, MAP_SHARED, fd, 0);
    if(t==(uintptr_t*)MAP_FAILED) { close(fd); return; }
    for(size_t i=0; i<(sz/sizeof(uintptr_t)); ++i)
        t[i] = (uintptr_t)native_next;
    InternalMunmap(t, sz);
    FILE* f = fopen("/proc/sys/vm/max_map_count", "r");
    if(f) {
        unsigned long mc = 0;
        if(fscanf(f, "%lu", &mc)==1 && mc>=1000) pons_cow_max = mc/8;
        fclose(f);
    }
    e = getenv("PONS_JMPTBL_COW_MAX");
    if(e && atol(e)>0) pons_cow_max = atol(e);
    {
        struct rlimit rl;
        int target = 512;
        if(getrlimit(RLIMIT_NOFILE, &rl)==0 && rl.rlim_cur!=RLIM_INFINITY && rl.rlim_cur<1024)
            target = rl.rlim_cur>2 ? (int)rl.rlim_cur-1 : 0;
        int hi = target ? fcntl(fd, F_DUPFD_CLOEXEC, target) : -1;
        if(hi>=0) { close(fd); fd = hi; }
    }
    struct stat st;
    if(fstat(fd, &st) || !S_ISREG(st.st_mode) || (size_t)st.st_size!=sz) { close(fd); return; }
    pons_cow_dev = st.st_dev;
    pons_cow_ino = st.st_ino;
    pons_cow_fd = fd;
    pons_cow_state = 1;
}
static int pons_cow_template_ok(size_t sz)
{
    struct stat st;
    return pons_cow_fd>=0 && fstat(pons_cow_fd, &st)==0 && S_ISREG(st.st_mode) && (size_t)st.st_size==sz
        && st.st_dev==pons_cow_dev && st.st_ino==pons_cow_ino;
}
static void pons_cow_drop(void)
{
    while(__sync_lock_test_and_set(&pons_cow_lock, 1)) {}
    if(pons_cow_state>0) { pons_cow_state = -1; ++pons_cow_lost; }
    __sync_lock_release(&pons_cow_lock);
}
static uintptr_t* pons_cow_leaf(void)
{
    if(pons_cow_state==0) {
        while(__sync_lock_test_and_set(&pons_cow_lock, 1)) {}
        if(pons_cow_state==0) pons_cow_init();
        __sync_lock_release(&pons_cow_lock);
    }
    if(pons_cow_state<0) return NULL;
    const size_t sz = sizeof(uintptr_t)<<JMPTABL_SHIFT0;
    if(__sync_fetch_and_add(&pons_cow_leaves, 1) >= pons_cow_max) goto fail;
    if(!pons_cow_template_ok(sz)) { pons_cow_drop(); goto fail; }
    void* p = InternalMmap(NULL, sz, PROT_READ|PROT_WRITE, MAP_PRIVATE, pons_cow_fd, 0);
    if(p==MAP_FAILED) goto fail;
    if(((uintptr_t*)p)[0]!=(uintptr_t)native_next || ((uintptr_t*)p)[sz/sizeof(uintptr_t)-1]!=(uintptr_t)native_next) {
        InternalMunmap(p, sz); pons_cow_drop(); goto fail;
    }
    if(mapallmem) {
        if(setting_prot) {
            if(defered_prot_p) { InternalMunmap(p, sz); goto fail; }
            defered_prot_sz = sz;
            defered_prot_prot = PROT_READ|PROT_WRITE;
            defered_prot_flags = MEM_ALLOCATED;
            __sync_synchronize();
            defered_prot_p = (uintptr_t)p;
        } else
            setProtection((uintptr_t)p, sz, PROT_READ|PROT_WRITE);
    }
    __sync_fetch_and_add(&pons_cow_total, 1);
    return (uintptr_t*)p;
fail:
    __sync_fetch_and_sub(&pons_cow_leaves, 1);
    __sync_fetch_and_add(&pons_cow_fallback, 1);
    return NULL;
}
static void pons_leaf_free(uintptr_t* leaf, int cow)
{
    if(!cow) {
        mutex_lock(&mutex_blocks);
        cow = (pons_cow_state>0 && !findBlock((uintptr_t)leaf));
        mutex_unlock(&mutex_blocks);
    }
    if(cow) {
        InternalMunmap(leaf, sizeof(uintptr_t)<<JMPTABL_SHIFT0);
        __sync_fetch_and_sub(&pons_cow_leaves, 1);
    } else
        customFree(leaf);
}

#ifdef JMPTABL_SHIFT4
static uintptr_t *create_jmptbl(int for32bits, uintptr_t idx0, uintptr_t idx1, uintptr_t idx2, uintptr_t idx3)
"""
patch_once(cm, "\n#ifdef JMPTABL_SHIFT4\nstatic uintptr_t *create_jmptbl(int for32bits, uintptr_t idx0, uintptr_t idx1, uintptr_t idx2, uintptr_t idx3)\n", COW, "create_jmptbl (0014)")
OLD_ALLOC = ("        uintptr_t* tbl = (uintptr_t*)customMalloc((1<<JMPTABL_SHIFT0)*sizeof(uintptr_t));\n"
             "        for(int i=0; i<(1<<JMPTABL_SHIFT0); ++i)\n"
             "            tbl[i] = (uintptr_t)native_next;\n")
NEW_ALLOC = ("        uintptr_t* tbl = pons_cow_leaf();\n"
             "        const int pons_cow = tbl!=NULL;\n"
             "        if(!tbl) {\n"
             "            tbl = (uintptr_t*)customMalloc((1<<JMPTABL_SHIFT0)*sizeof(uintptr_t));\n"
             "            for(int i=0; i<(1<<JMPTABL_SHIFT0); ++i)\n"
             "                tbl[i] = (uintptr_t)native_next;\n"
             "        }\n")
t = cm.read_text()
assert t.count(OLD_ALLOC) == 2, f"leaf alloc count={t.count(OLD_ALLOC)}"
t = t.replace(OLD_ALLOC, NEW_ALLOC)
OLD_F = "box64_jmptbldefault0)!=tbl)\n            customFree(tbl);\n"
assert t.count(OLD_F) == 2, f"leaf free count={t.count(OLD_F)}"
t = t.replace(OLD_F, "box64_jmptbldefault0)!=tbl)\n            pons_leaf_free(tbl, pons_cow);\n")
OLD_FINI = "                        customFree(box64_jmptbl2[i2][i1]);\n"
assert t.count(OLD_FINI) == 1, f"fini leaf free count={t.count(OLD_FINI)}"
t = t.replace(OLD_FINI, "                        pons_leaf_free(box64_jmptbl2[i2][i1], 0);\n")
cm.write_text(t)

# ---- 0015: Android SELinux W^X fallback for Wine PE loading in my_mmap64 / my_mprotect ----
wl = src_dir / "wrapped/wrappedlibc.c"
patch_once(wl,
           "        ret = box_mmap(addr, length, prot, flags, fd, offset);\n        e = errno;\n",
           "        ret = box_mmap(addr, length, prot, flags, fd, offset);\n"
           "        if(ret == MAP_FAILED && errno == EACCES && emu && (prot & PROT_EXEC) && !(flags & MAP_ANONYMOUS))\n"
           "            ret = box_mmap(addr, length, prot & ~PROT_EXEC, flags, fd, offset);\n"
           "        e = errno;\n", "my_mmap64 Android W^X fallback (0015)")
patch_once(wl,
           "    if(box64_pagesize == X86_PAGE_SIZE) {\n        int ret = mprotect(addr, len, prot);\n",
           "    if(box64_pagesize == X86_PAGE_SIZE) {\n        int ret = mprotect(addr, len, prot);\n"
           "        if(ret < 0 && errno == EACCES && (prot & PROT_EXEC))\n"
           "            ret = mprotect(addr, len, prot & ~PROT_EXEC);\n", "my_mprotect Android W^X fallback (0015)")

# ---- 0021: ARM64 NEON 1-op/2-op fast paths for PSHUFD, VPSHUFD, and SHUFPS ----
# Replace 5-op + 2-literal-pool-load TBL fallback with single NEON TRN/ZIP/UZP
# (and 2-op REV64+EXT for reverse 0x1B) on common 32-bit lane shuffles.
d660f = src_dir / "dynarec/arm64/dynarec_arm64_660f.c"
PSHUFD_OLD = r"""            case 0x93:
                if(!MODREG)
                    VLDR128_U12(v1, wback, 0);
                VEXTQ_8(v0, v1, v1, 12);
                break;"""
PSHUFD_NEW = r"""            case 0x93:
                if(!MODREG)
                    VLDR128_U12(v1, wback, 0);
                VEXTQ_8(v0, v1, v1, 12);
                break;
            case 0xA0: // [0, 0, 2, 2]
                if(!MODREG)
                    VLDR128_U12(v1, wback, 0);
                VTRNQ1_32(v0, v1, v1);
                break;
            case 0xF5: // [1, 1, 3, 3]
                if(!MODREG)
                    VLDR128_U12(v1, wback, 0);
                VTRNQ2_32(v0, v1, v1);
                break;
            case 0x50: // [0, 0, 1, 1]
                if(!MODREG)
                    VLDR128_U12(v1, wback, 0);
                VZIP1Q_32(v0, v1, v1);
                break;
            case 0xFA: // [2, 2, 3, 3]
                if(!MODREG)
                    VLDR128_U12(v1, wback, 0);
                VZIP2Q_32(v0, v1, v1);
                break;
            case 0x88: // [0, 2, 0, 2]
                if(!MODREG)
                    VLDR128_U12(v1, wback, 0);
                VUZP1Q_32(v0, v1, v1);
                break;
            case 0xDD: // [1, 3, 1, 3]
                if(!MODREG)
                    VLDR128_U12(v1, wback, 0);
                VUZP2Q_32(v0, v1, v1);
                break;
            case 0x1B: // [3, 2, 1, 0]
                if(!MODREG)
                    VLDR128_U12(v1, wback, 0);
                VREV64Q_32(v0, v1);
                VEXTQ_8(v0, v0, v0, 8);
                break;"""
patch_once(d660f, PSHUFD_OLD, PSHUFD_NEW, "PSHUFD ARM64 NEON 1-op TRN/ZIP/UZP/REV64+EXT (0021)")

davx660f = src_dir / "dynarec/arm64/dynarec_arm64_avx_66_0f.c"
VPSHUFD_OLD = r"""                    case 0x93:
                        if(!MODREG)
                            VLDR128_U12(v1, wback, 0);
                        VEXTQ_8(v0, v1, v1, 12);
                        break;"""
VPSHUFD_NEW = r"""                    case 0x93:
                        if(!MODREG)
                            VLDR128_U12(v1, wback, 0);
                        VEXTQ_8(v0, v1, v1, 12);
                        break;
                    case 0xA0: // [0, 0, 2, 2]
                        if(!MODREG)
                            VLDR128_U12(v1, wback, 0);
                        VTRNQ1_32(v0, v1, v1);
                        break;
                    case 0xF5: // [1, 1, 3, 3]
                        if(!MODREG)
                            VLDR128_U12(v1, wback, 0);
                        VTRNQ2_32(v0, v1, v1);
                        break;
                    case 0x50: // [0, 0, 1, 1]
                        if(!MODREG)
                            VLDR128_U12(v1, wback, 0);
                        VZIP1Q_32(v0, v1, v1);
                        break;
                    case 0xFA: // [2, 2, 3, 3]
                        if(!MODREG)
                            VLDR128_U12(v1, wback, 0);
                        VZIP2Q_32(v0, v1, v1);
                        break;
                    case 0x88: // [0, 2, 0, 2]
                        if(!MODREG)
                            VLDR128_U12(v1, wback, 0);
                        VUZP1Q_32(v0, v1, v1);
                        break;
                    case 0xDD: // [1, 3, 1, 3]
                        if(!MODREG)
                            VLDR128_U12(v1, wback, 0);
                        VUZP2Q_32(v0, v1, v1);
                        break;
                    case 0x1B: // [3, 2, 1, 0]
                        if(!MODREG)
                            VLDR128_U12(v1, wback, 0);
                        VREV64Q_32(v0, v1);
                        VEXTQ_8(v0, v0, v0, 8);
                        break;"""
patch_once(davx660f, VPSHUFD_OLD, VPSHUFD_NEW, "VPSHUFD ARM64 NEON 1-op TRN/ZIP/UZP/REV64+EXT (0021)")

d0f = src_dir / "dynarec/arm64/dynarec_arm64_0f.c"
SHUFPS_OLD = r"""            } else if (v0 == v1 && u8 == 0xb1) {
                VREV64Q_32(v0, v0);"""
SHUFPS_NEW = r"""            } else if (v0 == v1 && u8 == 0x93) {
                VEXTQ_8(v0, v0, v0, 12);
            } else if (v0 == v1 && u8 == 0xa0) {
                VTRNQ1_32(v0, v0, v0);
            } else if (v0 == v1 && u8 == 0xf5) {
                VTRNQ2_32(v0, v0, v0);
            } else if (v0 == v1 && u8 == 0x50) {
                VZIP1Q_32(v0, v0, v0);
            } else if (v0 == v1 && u8 == 0xfa) {
                VZIP2Q_32(v0, v0, v0);
            } else if (v0 == v1 && u8 == 0x1b) {
                VREV64Q_32(v0, v0);
                VEXTQ_8(v0, v0, v0, 8);
            } else if (v0 == v1 && u8 == 0xb1) {
                VREV64Q_32(v0, v0);"""
patch_once(d0f, SHUFPS_OLD, SHUFPS_NEW, "SHUFPS self-shuffle ARM64 NEON 1-op fast paths (0021)")

print("pons box64 2efc5e2 patches (b64-04) applied")
