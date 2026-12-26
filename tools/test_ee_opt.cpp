// Differential test of tools/ee_opt.py: every optimised function against the recompiler's own output, on random machine
// states, with the rest of the game and the runtime replaced by deterministic stand-ins. Built by tools/test_ee_opt.py.
#define ps2TraceGuestWrite ps2TraceGuestWriteReal
#include "ps2_runtime.h"
#undef ps2TraceGuestWrite
#include "ps2_runtime_macros.h"
#include "ps2_ee_locals.h"
#include <csetjmp>
#include <csignal>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <string>
#include <vector>
#include <sys/mman.h>
#include <sys/time.h>
#include <unistd.h>
typedef void (*Fn)(uint8_t *, R5900Context *, PS2Runtime *);
struct TestRow { const char *name; uint32_t addr; Fn now, before; const uint32_t *resume; int resumes; bool leaf; };
extern const TestRow g_rows[]; extern const int g_rowCount;
struct Masks { uint32_t gin, fin, gret, fret; uint8_t xin, xret, vret, entry; };  // x: 1 acc, 2 condition
static std::map<uint32_t, Masks> g_masks;
static std::map<uint32_t, const TestRow *> g_leaf;
static uint64_t g_seed, g_log; static int g_calls, g_checks, g_limit; static bool g_old; static int g_io;
static std::vector<std::string> g_text; static bool g_say;
static uint64_t mix(uint64_t x) { x ^= x >> 31; x *= 0x9E3779B97F4A7C15ull; x ^= x >> 29; x *= 0xBF58476D1CE4E5B9ull; return x ^ (x >> 32); }
static void note(const char *what, uint64_t a, uint64_t b)
{
    g_log = mix(g_log ^ mix(a * 3 + 1) ^ mix(b * 7 + 5));
    if (g_say) { char t[160]; snprintf(t, sizeof t, "%s %llx %llx", what, (unsigned long long)a, (unsigned long long)b); g_text.push_back(t); }
}
static uint32_t word(uint64_t h)
{
    const uint32_t v = (uint32_t)(h >> 20);
    switch (h % 16)
    {
    case 0: case 1: case 2: case 3: case 4: case 5: return 0x00100000u + (v % 0x01D00000u & ~15u);
    case 6: case 7: return 0;
    case 8: case 9: return v % 9;
    case 10: return -(int32_t)(v % 9);
    case 11: case 12: case 13: { float f = ((int32_t)(v % 20001) - 10000) / 16.0f; uint32_t b; memcpy(&b, &f, 4); return b; }
    case 14: return v % 65536;
    default: return (uint32_t)(h >> 8);
    }
}
static uint64_t dword(uint64_t h) { return (int64_t)(int32_t)word(h) ^ ((h >> 60) == 0 ? h << 32 : 0); }
static uint64_t &g64(R5900Context *c, int r) { return *reinterpret_cast<uint64_t *>(&c->r[r]); }
static uint32_t fbits(float f) { uint32_t b; memcpy(&b, &f, 4); return b; }
static const uint32_t kSaved = 0xF0FF0000u;
void test_scrub(uint32_t leaf, R5900Context *c)
{
    const Masks &m = g_masks[leaf];
    for (int r = 1; r < 26; ++r)
        if (!((m.gret | kSaved) >> r & 1)) g64(c, r) = 0x0BAD0000u + r;
    for (int r = 0; r < 20; ++r)
        if (!(m.fret >> r & 1)) c->f[r] = 1000.0f + r;
}
static void regs(const char *what, R5900Context *c, uint32_t g, uint32_t f, unsigned x)
{
    for (int i = 1; i < 32; ++i) if (g >> i & 1) note(what, i, g64(c, i));
    for (int i = 0; i < 32; ++i) if (f >> i & 1) note("  f", i, fbits(c->f[i]));
    if (x & 1) note("  acc", 0, fbits(c->f_acc));
    if (x & 2) note("  cond", 0, c->fcr31 >> 23 & 1);
}
static bool fakeCall(uint8_t *rdram, R5900Context *c, PS2Runtime *rt, uint32_t target, uint32_t ret)
{
    auto l = g_leaf.find(target);
    const uint64_t h = mix(g_seed * 1000003 + g_calls);
    if (l != g_leaf.end()) { if (g_old) { l->second->before(rdram, c, rt); test_scrub(target, c); return true; } std::puts("leaf through the dispatcher"); }
    ++g_calls;
    note("call", target, ret);
    auto m = g_masks.find(target);
    const uint32_t gin = m == g_masks.end() ? 0x00000FF0u : m->second.gin, fin = m == g_masks.end() ? 0x000FF000u : m->second.fin;
    regs(" arg", c, gin | kSaved, fin | 0xFFF00000u, m == g_masks.end() ? 0 : m->second.xin);
    if (h % 19 == 0) { c->pc = target; return false; }
    // The callee: writes memory, clobbers what it may.
    for (int i = 1; i < 26; ++i) if (!(kSaved >> i & 1)) { g64(c, i) = dword(mix(h + i)); reinterpret_cast<uint64_t *>(&c->r[i])[1] = mix(h * 3 + i); }
    if (m != g_masks.end() && m->second.vret) g64(c, 2) = (int64_t)(int32_t)word(mix(h + 2));
    for (int i = 0; i < 20; ++i) { uint32_t b = word(mix(h + 64 + i)); if ((b & 0x7F800000u) == 0x7F800000u) b = 0x3F800000u; memcpy(&c->f[i], &b, 4); }
    c->f_acc = 1.5f; c->fcr31 = (c->fcr31 & ~0x800000u) | ((h >> 9 & 1) << 23);
    for (int k = 0; k < 3; ++k) { const uint32_t w = word(mix(h + 200 + k)); memcpy(rdram + (0x00100000u + (mix(h + k) % 0x01D00000u & ~3u)), &w, 4); }
    c->pc = ret;
    return true;
}
bool ps2EeCall(uint8_t *rdram, R5900Context *c, PS2Runtime *rt, uint32_t target) { return fakeCall(rdram, c, rt, target, Ps2GprU32(c, 31)); }
bool ps2EeCallAt(uint8_t *rdram, R5900Context *c, PS2Runtime *rt, uint32_t target) { return ps2EeCall(rdram, c, rt, target); }
Ps2EeHot g_ps2EeHot{.budget = -1000000};  // every loop edge asks eeCheckpointDue()
bool PS2Runtime::dispatchGuestBranch(uint8_t *rdram, R5900Context *c, uint32_t target, uint32_t, uint32_t ret, GuestBranchKind kind, const char *) noexcept(false)
{
    if (kind == GuestBranchKind::Return) return true;
    return fakeCall(rdram, c, this, target, ret);
}
bool PS2Runtime::eeCheckpointDue(uint32_t) noexcept { g_ps2EeHot.budget = -1000000; return ++g_checks > g_limit; }
template <typename T> static T ioRead(uint32_t a) { note("load", a, sizeof(T)); T v{}; uint64_t h[2] = {dword(mix(a + g_seed + ++g_io)), mix(a * 5 + g_io)}; memcpy(&v, h, sizeof(T)); return v; }
template <typename T> static void ioWrite(uint32_t a, T v) { uint64_t h[2] = {0, 0}; memcpy(h, &v, sizeof(T)); note("store", a + sizeof(T), h[0] ^ mix(h[1])); }
#define IO(N, T) T PS2Runtime::Load##N(uint8_t *, R5900Context *, uint32_t a) { return ioRead<T>(a); } \
    void PS2Runtime::Store##N(uint8_t *, R5900Context *, uint32_t a, T v) { ioWrite<T>(a, v); }
IO(8, uint8_t) IO(16, uint16_t) IO(32, uint32_t) IO(64, uint64_t) IO(128, __m128i)

static sigjmp_buf g_jump;
void PS2Runtime::handleSyscall(uint8_t *, R5900Context *c, uint32_t n) { note("syscall", n, 0); regs(" arg", c, 0xFFE, 0, 0); g64(c, 2) = 1; }
void PS2Runtime::handleBreak(uint8_t *, R5900Context *) { note("break", 0, 0); raise(SIGABRT); }
static void crashed(int s) { siglongjmp(g_jump, s); }
int main(int argc, char **argv)
{
    const int part = atoi(argv[2]), parts = atoi(argv[3]), seeds = atoi(argv[4]);
    const char *only = argc > 5 ? argv[5] : nullptr; const uint64_t onlySeed = argc > 6 ? strtoull(argv[6], 0, 0) : 0;
    FILE *f = fopen(argv[1], "r"); unsigned v[9];
    while (fscanf(f, "%x %x %x %x %x %x %x %x %x", v, v + 1, v + 2, v + 3, v + 4, v + 5, v + 6, v + 7, v + 8) == 9)
        g_masks[v[0]] = {v[1], v[2], v[3], v[4], (uint8_t)v[5], (uint8_t)v[6], (uint8_t)v[7], (uint8_t)v[8]};
    for (int i = 0; i < g_rowCount; ++i) if (g_rows[i].leaf) g_leaf[g_rows[i].addr] = &g_rows[i];
    const size_t N = 32u << 20, PAD = 1u << 20;
    auto map = [&] { return (uint8_t *)mmap(0, N + PAD, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0); };
    uint8_t *base = map(), *ram[2] = {map(), map()};
    for (size_t i = 0; i < N; i += 4) { const uint32_t w = word(mix(i + 77)); memcpy(base + i, &w, 4); }
    memcpy(ram[0], base, N); memcpy(ram[1], base, N);
    static uint8_t alt[1 << 16]; stack_t ss{}; ss.ss_sp = alt; ss.ss_size = sizeof alt; sigaltstack(&ss, 0);
    struct sigaction sa{}; sa.sa_handler = crashed; sa.sa_flags = SA_ONSTACK | SA_NODEFER;
    for (int s : {SIGSEGV, SIGBUS, SIGILL, SIGFPE, SIGALRM, SIGABRT}) sigaction(s, &sa, 0);
    long ran = 0, stopped = 0, bad = 0, badFns = 0, finished = 0;
    PS2Runtime *rt = reinterpret_cast<PS2Runtime *>(0x10);
    for (int i = 0; i < g_rowCount; ++i)
    {
        const TestRow &row = g_rows[i];
        if (only ? std::string(row.name).find(only) == std::string::npos : i % parts != part) continue;
        int fnBad = 0;
        for (int s = onlySeed ? 0 : 0; s < (onlySeed ? 1 : seeds); ++s)
        {
            const uint64_t seed = onlySeed ? onlySeed : mix(row.addr * 131ull + s) | 1;
            alignas(16) R5900Context c[2]; memset((void *)c, 0, sizeof c); int sig[2] = {0, 0}; uint64_t log[2]; std::vector<std::string> text[2]; int checks[2];
            const Masks &mk = g_masks[row.addr];
            // Entered half-way, a function finds the registers it left: sign-extended where its first half made them so.
            const bool resumed = row.resumes && seed % 3 == 0;
            for (int k = 0; k < 2; ++k)
            {
                R5900Context &x = c[k];
                for (int r = 1; r < 32; ++r)
                {
                    g64(&x, r) = dword(mix(seed + r)); reinterpret_cast<uint64_t *>(&x.r[r])[1] = mix(seed * 5 + r);
                    if (resumed || r == 28 || r >= 29 || (r >= 4 && r < 12 && (mk.entry >> (r - 4) & 1))) g64(&x, r) = (int64_t)(int32_t)word(mix(seed + r));
                }
                g64(&x, 29) = 0x01F00000u - (seed >> 7 & 0xFFF0); g64(&x, 28) = 0x006F0000u; g64(&x, 31) = 0x00123450u;
                for (int r = 0; r < 32; ++r) { uint32_t b = word(mix(seed + 100 + r)); if ((b & 0x7F800000u) == 0x7F800000u) b = 0x40000000u; memcpy(&x.f[r], &b, 4); }
                for (int r = 1; r < 32; ++r) { float q[4]; for (int e = 0; e < 4; ++e) q[e] = (int)(mix(seed + 300 + r * 4 + e) % 2001) / 16.0f - 60; memcpy(&x.vu0_vf[r], q, 16); }
                x.vu0_vf[0] = _mm_set_ps(1, 0, 0, 0); x.f_acc = 2.5f; x.fcr31 = (seed >> 11 & 1) << 23; x.lo = mix(seed + 9) & 0xFFFF; x.hi = 3;
                x.pc = resumed ? row.resume[(seed >> 8) % row.resumes] : row.addr;
                g_seed = seed; g_log = 0; g_calls = g_checks = g_io = 0; g_limit = 40 + seed % 60; g_old = k == 1; g_say = onlySeed != 0; g_text.clear();
                itimerval t{}; t.it_value.tv_usec = 400000; setitimer(ITIMER_REAL, &t, 0);
                if ((sig[k] = sigsetjmp(g_jump, 1)) == 0) (k ? row.before : row.now)(ram[k], &x, rt);
                itimerval z{}; setitimer(ITIMER_REAL, &z, 0);
                note("pc", x.pc, 0); checks[k] = g_checks;
                if (!sig[k])
                {
                    if (x.pc == 0x00123450u) regs(" ret", &x, mk.gret | kSaved, mk.fret | 0xFFF00000u, mk.xret);
                    else if (g_checks > g_limit) regs(" stop", &x, kSaved, 0xFFF00000u, 0);
                }
                log[k] = g_log; text[k] = g_text;
            }
            ++ran;
            if (sig[0] || sig[1]) { ++stopped; }
            if (c[0].pc == 0x00123450u) ++finished;
            bool wrong = sig[0] != sig[1] && !(resumed && sig[0] == SIGILL);  // SIGILL: the stack check, on a random "stack" pointer
            if (!sig[0] && !sig[1])
            {
                wrong = log[0] != log[1] || memcmp(ram[0], ram[1], N) != 0 || c[0].hi != c[1].hi || c[0].lo != c[1].lo || checks[0] != checks[1] ||
                        memcmp(c[0].vu0_vf, c[1].vu0_vf, sizeof c[0].vu0_vf) != 0;
            }
            if (wrong)
            {
                ++bad;
                if (!fnBad++) { ++badFns; printf("BAD %s seed 0x%llx signals %d %d log %d ram %d\n", row.name, (unsigned long long)seed, sig[0], sig[1], log[0] != log[1], memcmp(ram[0], ram[1], N) != 0); }
                if (onlySeed)
                {
                    for (size_t q = 0; q < text[0].size() || q < text[1].size(); ++q)
                    {
                        const std::string a = q < text[0].size() ? text[0][q] : "-", b = q < text[1].size() ? text[1][q] : "-";
                        if (a != b) printf("  line %zu now: %s | before: %s\n", q, a.c_str(), b.c_str());
                    }
                    int shown = 0;
                    for (size_t q = 0; q < N && shown < 12; q += 4) if (memcmp(ram[0] + q, ram[1] + q, 4)) { uint32_t a, b; memcpy(&a, ram[0] + q, 4); memcpy(&b, ram[1] + q, 4); printf("  ram %zx now %x before %x\n", q, a, b); ++shown; }
                    printf("  sp %llx\n", (unsigned long long)g64(&c[1], 29));
                }
            }
            // Restore what either run changed.
            for (int k = 0; k < 2; ++k)
                for (size_t q = 0; q < N; q += 65536) if (memcmp(ram[k] + q, base + q, 65536)) memcpy(ram[k] + q, base + q, 65536);
        }
    }
    printf("part %d: %ld runs (%ld to their end, %ld stopped by a signal), %ld differ, in %ld functions\n", part, ran, finished, stopped, bad, badFns);
    return bad != 0;
}
