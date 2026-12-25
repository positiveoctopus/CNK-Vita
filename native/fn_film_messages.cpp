// Guard for the film player (CRI DTX messages, EE side of the audio stream).
//
// sub_00484A30(context, buffer) walks the message block the IOP has sent and calls method 0x20 of the object each message
// names. When a film is skipped, a block sent just before the stream was closed can still name an object the EE has
// already cleared; its method table is then null, the game calls address 0 and its main thread ends (freeze on the film's
// last frame). Such messages are marked as handled (their flag byte, which the original skips on) and the original runs.
#include "cnk_native.h"

#include <cstdio>

namespace cnk_native
{
    static PS2Runtime::RecompiledFunction g_filmMessages = nullptr;

    static uint32_t guestWord(const uint8_t *rdram, uint32_t address)
    {
        uint32_t value;
        std::memcpy(&value, rdram + (address & (PS2_RAM_SIZE - 1u) & ~3u), sizeof(value));
        return value;
    }

    void bindFilmMessages(PS2Runtime &runtime);
    static void filmMessages(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t buffer = getRegU32(ctx, 5);
        if (buffer != 0u)
        {
            const uint32_t count = guestWord(rdram, buffer);
            for (uint32_t i = 0; i < count && i < 512u; ++i)
            {
                const uint32_t entry = buffer + i * 0x10u;
                uint8_t *flag = rdram + ((entry + 0x10u) & (PS2_RAM_SIZE - 1u));
                if (*flag != 0u)
                    continue;
                const uint32_t handle = guestWord(rdram, entry + 0x14u);
                const uint32_t object = handle ? guestWord(rdram, handle + 4u) : 0u;
                const uint32_t methods = object ? guestWord(rdram, object) : 0u;
                if (methods == 0u || guestWord(rdram, methods + 0x20u) == 0u)
                {
                    *flag = 1u;
                    std::fprintf(stderr, "cnk_native: film message for a closed stream dropped\n");
                }
            }
        }
        g_filmMessages(rdram, ctx, runtime);
    }

    void bindFilmMessages(PS2Runtime &runtime)
    {
        g_filmMessages = runtime.lookupFunction(0x00484A30u);
        if (g_filmMessages)
            runtime.registerFunction(0x00484A30u, &filmMessages);
    }
}
