#pragma once

#include "ps2_runtime.h"

#include <cstdint>

namespace cnk_native
{
    struct NativeFunction
    {
        uint32_t address;                        // guest address of the function start
        PS2Runtime::RecompiledFunction impl;     // native replacement, same calling convention
        const char *name;
    };

    // Verify mode: run the recompiled version on a snapshot, then the native one on the live state,
    // and report the first difference in GPRs, FPRs or the guest RAM ranges it touched.
    void bindVerified(PS2Runtime &runtime, const NativeFunction &f,
                      PS2Runtime::RecompiledFunction recompiled);
}
