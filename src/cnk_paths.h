#pragma once

/* Where the user's own game files live on the Vita. app0: is read-only, so everything is on ux0:. */
#define CNK_DATA_DIR "ux0:data/cnk"

/* Main EE executable from the disc root: the PAL release "Crash Nitro Kart (Europe) (En,Fr,De,Es,It,Nl)"
 * ships SLES_515.11 (seen in the disc listing). Other releases use another name; check
 * the BOOT2 line in the disc's SYSTEM.CNF. */
#ifndef CNK_ELF_NAME
#define CNK_ELF_NAME "SLES_515.11"
#endif

#define CNK_ELF_PATH CNK_DATA_DIR "/" CNK_ELF_NAME
#define CNK_DISC_DIR CNK_DATA_DIR "/disc"
