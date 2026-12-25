// Hand-written native replacements for hot guest functions.
//
// How a function gets here:
//   1. The recompiled game runs (host first, then Vita).
//   2. A profile names it as hot (share of frame time, not call count).
//   3. Its behaviour is reimplemented natively in native/fn_*.cpp: written from what the function
//      does (inputs, outputs, side effects on guest memory), not by copying the generated C.
//   4. CNK_NATIVE_VERIFY=1 runs both versions on the same state and compares (cnk_verify.cpp).
//   5. Only then is it listed in kNativeFunctions below.
//
// Addresses are specific to one ELF build. The override only applies when the ELF name, entry
// point and CRC32 match the values below (SLES_515.11, PAL).

#include "cnk_native.h"

#include "game_overrides.h"
#include "ps2_runtime.h"

#include <cstdio>
#include <cstdlib>

namespace cnk_native
{
    // { guest address, native implementation, name for logs }
    // Example once a function is ported and verified:
    //   { 0x00123450u, &fn_track_collision, "track_collision" },
    static const NativeFunction kNativeFunctions[] = {
        { 0u, nullptr, nullptr }, // sentinel; keeps the array non-empty
    };

    static bool verifyMode()
    {
        const char *v = std::getenv("CNK_NATIVE_VERIFY");
        return v && v[0] == '1';
    }

    void bindFilmMessages(PS2Runtime &runtime); // fn_film_messages.cpp

    static void apply(PS2Runtime &runtime)
    {
        bindFilmMessages(runtime);
        const bool verify = verifyMode();
        int bound = 0;
        for (const NativeFunction &f : kNativeFunctions)
        {
            if (!f.impl)
                continue;
            PS2Runtime::RecompiledFunction recompiled = runtime.lookupFunction(f.address);
            if (!recompiled)
            {
                std::fprintf(stderr, "cnk_native: %s @%08x has no recompiled function; ELF mismatch?\n",
                             f.name, f.address);
                continue;
            }
            if (verify)
                bindVerified(runtime, f, recompiled);
            else
                runtime.registerFunction(f.address, f.impl);
            ++bound;
        }
        std::fprintf(stderr, "cnk_native: %d native function(s) bound%s\n", bound,
                     verify ? " in verify mode" : "");
    }
}

// Build identity of the supported ELF. Filled from the user's dump; see README "Native functions".
#ifndef CNK_ELF_NAME_LITERAL
#define CNK_ELF_NAME_LITERAL "SLES_515.11"
#endif
#ifndef CNK_ELF_ENTRY
#define CNK_ELF_ENTRY 0x00108D28u
#endif
#ifndef CNK_ELF_CRC32
#define CNK_ELF_CRC32 0xEF22C282u
#endif

PS2_REGISTER_GAME_OVERRIDE("cnk-native", CNK_ELF_NAME_LITERAL, CNK_ELF_ENTRY, CNK_ELF_CRC32,
                           &cnk_native::apply)
