#pragma once

/* Where the user's own game files live on the Vita. app0: is read-only, so everything is on ux0:. */
#define CNK_DATA_DIR "ux0:data/cnk"

/* Main EE executable from the disc root. Assumes the NTSC-U release; the exact file name depends on
 * the user's disc (check the BOOT2 line in the disc's SYSTEM.CNF) and is not verified here. */
#ifndef CNK_ELF_NAME
#define CNK_ELF_NAME "SLUS_206.49"
#endif

#define CNK_ELF_PATH CNK_DATA_DIR "/" CNK_ELF_NAME
#define CNK_DISC_DIR CNK_DATA_DIR "/disc"
