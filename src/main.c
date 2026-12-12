/*
 * CNK-Vita boot shell.
 *
 * Stage 0 of the port: proves the toolchain, title ID and packaging, and checks that the user has
 * copied their own game files to ux0:data/cnk/. It does not run game code yet: the recompiled
 * EE code (generated locally from the user's ELF by tools/recomp.sh) is linked in a later stage.
 *
 * No commercial game data is bundled in the VPK. The user supplies it.
 */
#include <psp2/ctrl.h>
#include <psp2/io/stat.h>
#include <psp2/kernel/clib.h>
#include <psp2/kernel/processmgr.h>
#include <vita2d.h>

#include <stdio.h>
#include <string.h>

#include "cnk_paths.h"

void vita_runtime_init(void);

typedef struct {
	const char *label;
	const char *path;
	int is_dir;
	int present;
} DataCheck;

static int path_exists(const char *path, int want_dir)
{
	SceIoStat st;
	if (sceIoGetstat(path, &st) < 0)
		return 0;
	return want_dir ? SCE_S_ISDIR(st.st_mode) : SCE_S_ISREG(st.st_mode);
}

int main(void)
{
	vita_runtime_init();

	DataCheck checks[] = {
		{ "Game executable (" CNK_ELF_NAME ")", CNK_ELF_PATH, 0, 0 },
		{ "Disc contents folder (disc/)",       CNK_DISC_DIR, 1, 0 },
	};
	const int n = (int)(sizeof(checks) / sizeof(checks[0]));
	int all_ok = 1;
	for (int i = 0; i < n; i++) {
		checks[i].present = path_exists(checks[i].path, checks[i].is_dir);
		all_ok &= checks[i].present;
		sceClibPrintf("cnk: %s: %s\n", checks[i].path, checks[i].present ? "found" : "MISSING");
	}

	vita2d_init();
	vita2d_set_clear_color(RGBA8(0x10, 0x12, 0x1a, 0xff));
	vita2d_pgf *font = vita2d_load_default_pgf();

	const unsigned int white = RGBA8(0xff, 0xff, 0xff, 0xff);
	const unsigned int grey  = RGBA8(0xa0, 0xa0, 0xb0, 0xff);
	const unsigned int ok    = RGBA8(0x60, 0xe0, 0x80, 0xff);
	const unsigned int bad   = RGBA8(0xff, 0x70, 0x60, 0xff);

	SceCtrlData pad;
	for (;;) {
		sceCtrlPeekBufferPositive(0, &pad, 1);
		if (pad.buttons & SCE_CTRL_START)
			break;

		vita2d_start_drawing();
		vita2d_clear_screen();

		vita2d_pgf_draw_text(font, 40, 60, white, 1.4f, "CNK-Vita  (stage 0: boot shell)");
		vita2d_pgf_draw_text(font, 40, 100, grey, 1.0f, "Data folder: " CNK_DATA_DIR "/");

		for (int i = 0; i < n; i++) {
			char line[256];
			snprintf(line, sizeof(line), "[%s] %s", checks[i].present ? " OK " : "MISSING",
			         checks[i].label);
			vita2d_pgf_draw_text(font, 40, 150 + i * 32, checks[i].present ? ok : bad, 1.0f, line);
		}

		if (all_ok) {
			vita2d_pgf_draw_text(font, 40, 260, ok, 1.0f,
			                     "Game files found. Recompiled game code is not linked in this build yet.");
		} else {
			vita2d_pgf_draw_text(font, 40, 260, bad, 1.0f,
			                     "Copy the files from your own disc as described in README.md.");
		}
		vita2d_pgf_draw_text(font, 40, 500, grey, 0.9f, "Press START to exit.");

		vita2d_end_drawing();
		vita2d_swap_buffers();
	}

	vita2d_fini();
	vita2d_free_pgf(font);
	sceKernelExitProcess(0);
	return 0;
}
