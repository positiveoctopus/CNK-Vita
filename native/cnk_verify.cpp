// A/B verification for native replacements (CNK_NATIVE_VERIFY=1).
//
// Each call: snapshot the context and guest RAM, run the recompiled version on the snapshot, run the
// native version on the live state, then compare. The first mismatch is logged with the function
// name and the call number, and the process aborts so the state can be inspected.
//
// Only valid for functions with no side effects outside the EE context and guest RAM: no syscalls,
// no calls into the runtime (GS/VIF/DMA/IOP), no timing. Leaf math and data-processing functions,
// which is where most hot spots in a racing game's frame are expected to be. Slow by design:
// it copies 32 MiB per call. Use it on the host build, not on the Vita.

#include "cnk_native.h"

#include "runtime/ps2_memory.h"

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <array>
#include <memory>
#include <utility>

namespace cnk_native
{
    namespace
    {
        constexpr int kMaxVerified = 64;

        struct Slot
        {
            NativeFunction f{};
            PS2Runtime::RecompiledFunction recompiled = nullptr;
            unsigned long calls = 0;
        };
        Slot g_slots[kMaxVerified];
        int g_used = 0;

        bool sameBytes(const void *a, const void *b, size_t n) { return std::memcmp(a, b, n) == 0; }

        // Fields a pure function can legitimately change. Bookkeeping fields (pc, insn_count,
        // delay-slot state) differ between implementations by construction and are not compared.
        const char *firstContextDiff(const R5900Context &want, const R5900Context &got)
        {
            if (!sameBytes(want.r, got.r, sizeof(want.r))) return "GPRs";
            if (want.hi != got.hi || want.lo != got.lo) return "HI/LO";
            if (want.hi1 != got.hi1 || want.lo1 != got.lo1) return "HI1/LO1";
            if (want.sa != got.sa) return "SA";
            if (!sameBytes(want.f, got.f, sizeof(want.f))) return "FPRs";
            if (want.fcr31 != got.fcr31) return "FCR31";
            if (!sameBytes(want.vu0_vf, got.vu0_vf, sizeof(want.vu0_vf))) return "VU0 VF";
            if (!sameBytes(want.vi, got.vi, sizeof(want.vi))) return "VU0 VI";
            if (!sameBytes(&want.vu0_acc, &got.vu0_acc, sizeof(want.vu0_acc))) return "VU0 ACC";
            if (want.vu0_q != got.vu0_q || want.vu0_p != got.vu0_p) return "VU0 Q/P";
            return nullptr;
        }

        long firstRamDiff(const uint8_t *want, const uint8_t *got)
        {
            for (uint32_t i = 0; i < PS2_RAM_SIZE; i += 4096)
            {
                if (!sameBytes(want + i, got + i, 4096))
                {
                    for (uint32_t j = i; j < i + 4096; ++j)
                        if (want[j] != got[j])
                            return static_cast<long>(j);
                }
            }
            return -1;
        }

        template <int N>
        void trampoline(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
        {
            Slot &s = g_slots[N];
            ++s.calls;

            static std::unique_ptr<uint8_t[]> ramCopy(new uint8_t[PS2_RAM_SIZE]);
            std::memcpy(ramCopy.get(), rdram, PS2_RAM_SIZE);
            std::unique_ptr<R5900Context> ctxCopy(new R5900Context(*ctx));

            s.recompiled(ramCopy.get(), ctxCopy.get(), runtime); // reference result
            s.f.impl(rdram, ctx, runtime);                       // native result, live state

            const char *ctxDiff = firstContextDiff(*ctxCopy, *ctx);
            const long ramDiff = firstRamDiff(ramCopy.get(), rdram);
            if (ctxDiff || ramDiff >= 0)
            {
                std::fprintf(stderr, "cnk_native VERIFY FAIL: %s @%08x call #%lu: ", s.f.name,
                             s.f.address, s.calls);
                if (ctxDiff)
                    std::fprintf(stderr, "%s differ", ctxDiff);
                if (ramDiff >= 0)
                    std::fprintf(stderr, "%sRAM[%08lx] recompiled=%02x native=%02x", ctxDiff ? "; " : "",
                                 ramDiff, ramCopy[ramDiff], rdram[ramDiff]);
                std::fprintf(stderr, "\n");
                std::abort();
            }
        }

        template <int... Is>
        constexpr auto makeTable(std::integer_sequence<int, Is...>)
        {
            return std::array<PS2Runtime::RecompiledFunction, sizeof...(Is)>{ &trampoline<Is>... };
        }
    }

    void bindVerified(PS2Runtime &runtime, const NativeFunction &f,
                      PS2Runtime::RecompiledFunction recompiled)
    {
        static const auto table = makeTable(std::make_integer_sequence<int, kMaxVerified>{});
        if (g_used >= kMaxVerified)
        {
            std::fprintf(stderr, "cnk_native: too many verified functions; %s bound unverified\n", f.name);
            runtime.registerFunction(f.address, f.impl);
            return;
        }
        g_slots[g_used] = Slot{ f, recompiled, 0 };
        runtime.registerFunction(f.address, table[g_used]);
        ++g_used;
    }
}
