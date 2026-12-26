# Passaggio di consegne: porting di Crash Nitro Kart su PS Vita

Questo file serve a chiunque prenda in mano il progetto: Claude Code, un altro agente IA o una persona.
Va letto per intero prima di toccare qualcosa, insieme a [README.md](README.md).
**Va aggiornato a ogni modifica importante**: il proprietario può cambiare agente in qualsiasi momento.

## Regole concordate con il proprietario
- Rispondi in italiano, in modo chiaro e diretto.
- Il repository e i VPK **non contengono mai** codice o dati del gioco. Restano fuori dal repository:
  `game/` (file del disco), `generated/` (codice ricompilato), le dump di RAM, VRAM e VU, e gli screenshot del gioco.
  I dump vanno generati in una cartella di lavoro esterna, mai dentro il repository.
- PS2Recomp sta in `third_party/` (ignorato da git). Ogni modifica a PS2Recomp va salvata come patch
  numerata in `patches/PS2Recomp/` (vedi "Salvare una modifica al runtime").
- Branch di lavoro: `claude/tender-cori-3szcqf`. Fai commit e push dopo ogni passo, così il lavoro sopravvive a una sessione interrotta.
- Distingui sempre ciò che è verificato **sul PC host** da ciò che è verificato **su una Vita reale**.
  Su Vita reale: la 00.03 si chiudeva all'avvio, 00.04 e 00.05 partono ma non disegnano (schermo viola); la 00.06 (patch `0036`)
  **disegna**: menu e gara raggiunti dal proprietario, ma lentissima (circa 3 immagini/s in gara), filmati a ~1 fps, collisioni rotte.
  Il contatore a 60 fps di quella versione contava i vblank, non le immagini del gioco.
- Ogni VPK deve superare `python3 tools/check_vpk.py <vpk>` (0 errori; serve ATTRIBUTE2=12, cioè +109 MiB)
  e `python3 tools/check_vpk_contents.py <vpk>` (rifiuta file del gioco e moduli Sony).
- Non copiare codice da `yacalox-studios/cnk-decomp`: solo come riferimento di lettura.
- Riferimento per il layer Vita, i gate e il passaggio di consegne:
  [PMW2-vita, branch `claude/pmw2-port`](https://github.com/positiveoctopus/PMW2-vita/tree/claude/pmw2-port)
  (`runtime/vita`, `tools/vita_gates`). Attenzione: quel progetto può includere l'eseguibile nel VPK
  con un'opzione; qui non va fatto.
- **Riferimento per tutto il codice caldo** (prestazioni, flag di build Vita, thread, GS su GPU):
  [celosia](https://github.com/HenryKun55/celosia), stesso PS2Recomp su Vita con misure su console reale.
  Le regole adattate a CNK sono in [docs/riferimento_celosia.md](docs/riferimento_celosia.md): leggerle prima di
  ottimizzare qualcosa.

## Scelte già fatte
- Versione del gioco: PS2 PAL `SLES_515.11` (50 Hz), dalla copia del proprietario.
- Strada: ricompilazione statica con PS2Recomp (pin `a25c97a`) + runtime PS2 portato su Vita.
- In seguito: riscrivere a mano in C/NEON le funzioni più pesanti (`native/`).

## Setup da zero
1. File del disco del proprietario in `game/disc/` (almeno `SLES_515.11`, `SYSTEM.CNF`, `ASSETS.GOB`,
   `ASSETS.GFC`, `POOLS.CSV`, `MODULES/`, `UI/`, `VIDEO/`, `MUSIC/`, `VOICE/`, `LEG*.TGA`).
2. `tools/fetch_ps2recomp.sh`: clona PS2Recomp al pin e applica `patches/PS2Recomp/*.patch`.
3. `tools/recomp.sh`: ricompila l'ELF in `generated/output/`.
4. Build host Linux: `tools/build_host.sh` (oppure, dopo la prima volta,
   `cd third_party/PS2Recomp/out/game && ninja ps2EntryRunner`).
   Se cambi `ps2_runtime_macros.h` o `ps2_runtime.h`, si ricompila tutto il codice generato (oltre 10 minuti).
5. Build Vita: VitaSDK in `$VITASDK` (qui `/root/vitasdk`), poi `third_party/PS2Recomp/vita/setup.sh`
   una volta sola, poi `tools/build_vita.sh`.

## Eseguire il gioco sul PC host
```
cd /home/user/CNK-Vita
DISPLAY=:78 PS2X_DEBUG_UI=0 third_party/PS2Recomp/out/game/ps2xRuntime/ps2EntryRunner game/disc/SLES_515.11
```
Senza schermo serve Xvfb (`Xvfb :78 -screen 0 1280x720x24 &`), i tasti si mandano con `xdotool`.
Tasti: X = croce, C = cerchio, V = triangolo, Z = quadrato, frecce = croce direzionale,
Invio = Start, Q/E = L1/R1, 1/3 = L2/R2.
Percorso fino alla gara: X per tutte le intro → "Load successful" → menu principale →
Giù + X (Single Player) → X (Quick Race) → X (difficoltà) → X (pista) → X (personaggio).
Durante le animazioni dei menu i tasti a volte non vengono presi: controlla lo schermo prima di ogni passo.
La memory card emulata è in `mc0/` (ignorata da git).

## Stato attuale (14/12/2026)
Verificato **solo sul PC host**:
- Boot, intro FMV (CRI Sofdec sul vero libmpeg + IPU emulato), filmato iniziale.
- Front end completo: menu 3D, testo, anteprime video delle piste, selezione personaggio, salvataggio e
  caricamento della memory card.
- **Quick Race (patch `0020`–`0022`)**: il caricamento finisce senza crash, parte il volo di presentazione
  di Inferno Island e poi la gara viene disegnata (HUD, griglia, kart, semaforo).
- **Problema aperto principale: la gara gira lenta.** Con il ricompilatore VU1 (`0024`) è passata da ~3 a ~5,5
  vsync/s; prima: Sembrava «ferma al semaforo»,
  ma il gioco non è bloccato: le vsync del guest avanzano a ~3 al secondo invece di 50 (misurato con il numero
  `tick=` delle righe `[frame:upload]` su 30 s di orologio). Il conto alla rovescia quindi dura minuti.
  **Verificato**: lasciando andare il run (vsync ~9000) il semaforo si spegne, la gara parte, il cronometro
  avanza (`0:08.45`) e i kart della CPU superano il giocatore fermo. La logica della gara funziona.
- **Texture dei piloti in gara: corrette con un workaround** (patch d'istruzione a `0x41C3B0` in
  `config/code_regions.txt`, vedi «Texture dei piloti»). La causa a monte è ancora aperta.

### Texture dei piloti (15/12/2026)
- Catena verificata: texture e CLUT sono decodificate bene; i pacchetti PATH1 dei piloti hanno il tag GIF
  `0x41` (RGBAQ, XYZ2, senza ST), perché il motore Alchemy sceglie il frammento VU1 `TRANS_MVPS` invece di
  `TRANS_MVPS_TEXTURE` per le mesh skinned (`BLEND_W2` + `LIGHT_N_SPOTLIGHT_MC_S`).
- La variante dipende dal bit 10 della capability di stadio (`0x6f46b0[stage]`), letto da `func_41C340`
  (`0x41c398`–`0x41c3b4`). Il bit 10 si accende solo con l'attributo «texture state» a mode 2 (vtable `0x6d3b80`,
  apply `0x4cf200` → `func_575FE0`), che in gara ha una sola istanza e una sola finestra per frame.
- Le geometrie sono display list compilate una volta: salvano i flag del frammento scelto (`+0xD0`,
  copiati in `0x6fc1f8`; `0x100` = template senza UV in `sub_00102AF0`). `CrashLOD1` (elemento `0xce9de8`)
  sta nella lista per frame prima della finestra «texture attiva», come il suo kart, che però riceve le UV:
  la differenza è nel set di frammenti skinned, non ancora capita.
- Workaround: `0x41C3B0` `andi t0,t0,1` → `addiu t0,zero,1`, quindi il test diventa «stadio attivo e texture
  di mode 1/3 legata». In gara piloti texturizzati e spariscono le strisce verdi (vertici con UV letti dal
  programma senza UV). `tools/postprocess_config.py` legge le righe `patch addr value`.
- I nodi Alchemy hanno nomi in RAM (`CrashLOD1`, `kart_crashLOD1`, …): utile per ritrovare gli oggetti nei dump.

### Gara lenta: la VU1 (14-15/12/2026)
- Campionando con gdb il thread `GameThread` (100% di un core) **tutti i campioni stanno in `VU1Interpreter`**.
  In gara il gioco lancia ~1500 microprogrammi VU1 per vsync (~1400 cicli VU1 ciascuno, ~2 milioni di cicli per vsync);
  tutti finiscono normalmente con il bit E (`PS2X_VU1_STATS=1`: `budget=0`). È carico vero del gioco, non un loop.
- L'interprete VU1 di PS2Recomp è **accurato al ciclo** (code di latenza per VF/VI/ACC/flag, controllo degli stalli
  a ogni coppia): circa 4 milioni di cicli VU1 al secondo sul PC host. La PS2 ne fa ~300 milioni.
- Patch `0022`: interpreti caldi (VU1, VIF1, GS) compilati a `-O3` anche se il codice ricompilato resta a `-O1`
  (+25%), e `commitReadyPipelines()` in un solo passaggio che salta i cicli senza scritture pronte (+23%).
  In totale da ~1,9 a ~3 vsync/s in gara. **Non basta**: serve un fattore ~15-20.
- Strada consigliata: un percorso veloce per la VU1 che non simula le code ciclo per ciclo (la VU blocca
  in hardware sulle dipendenze VF/VI, quindi eseguire subito i risultati è equivalente tranne per i flag MAC/status/clip
  a 4 cicli, Q/P e i salti dopo scritture VI), oppure **ricompilare i microprogrammi VU1** in C come il codice EE
  (sono pochi e caricati con `MPG`). La seconda serve comunque per la Vita, che è molto più lenta del PC.

### Interprete VU1 veloce e dati per la ricompilazione (patch `0023`)
- `PS2X_VU1_FAST=1`: le scritture VF/ACC vengono applicate subito invece di passare dalle code di latenza (la VU
  blocca in hardware le letture non pronte, e il calcolo degli stalli resta). Immagine della gara uguale a occhio,
  ma solo +4% (94 vsync in 30 s contro 90). Spento di default.
- Il profilo dell'interprete è piatto (decodifica, normalizzazione float esatta, flag, stalli, XGKICK): nessun punto
  da ottimizzare vale il fattore 15-20 che manca. Serve la **ricompilazione**.
- `PS2X_VU1_CODE_DUMP=1` scrive nella cartella di lavoro ogni immagine distinta della memoria codice VU1
  (`ps2x_vu1code_<fnv1a>.bin`), stampa `[vu1-entry]` per ogni punto d'ingresso nuovo e ogni 20000 programmi
  scrive `ps2x_vu1cov.txt` (immagine, pc, esecuzioni). **Sono dati del gioco: non vanno mai nel repository.**
- Misura su menu + gara a Inferno Island: 160 immagini di codice (il gioco sovrascrive il microcodice di continuo con
  `MPG`), circa 11.400 coppie di istruzioni distinte eseguite (per contenuto e pc). Le 1000 più eseguite coprono
  l'83% delle esecuzioni, le 4000 più eseguite il 98%. I 4 punti d'ingresso sono stub che saltano con `JR`/`JALR`
  al codice vero, quindi l'analisi statica (`tools/vu1_programs.py`) non basta: usare la copertura dinamica.
- Piano per la ricompilazione: blocchi di base (da un pc fino al salto + delay slot o al bit E) generati in C++ e
  indicizzati per (pc, contenuto del blocco); a runtime si controlla che i byte in memoria VU1 coincidano e si esegue
  il blocco compilato, altrimenti l'interprete. Il codice generato deve rispettare il ritardo dei flag MAC/status/clip
  (4 cicli), Q/P e i salti dopo scritture VI, calcolando gli stalli in modo statico dentro il blocco.

### Note su DI/EI (patch `0022`)
- Il controllo DI della `0020` ora vale solo per il thread in stato `Running`: un thread che si blocca (WaitSema ecc.)
  con EIE=0 non blocca più gli interrupt degli altri (sulla PS2 il kernel cambia thread e lo Status è per thread).
  Correzione di principio: **non** era la causa della lentezza (avevo letto male i log, le vsync non si fermavano).
- `PS2X_IGNORE_DI=1` non è più utilizzabile: senza il blocco DI il thread principale fa una chiamata nulla a `0x484aa4`
  già durante il filmato iniziale.

### Crash della gara a `0x1ec674`: risolto da `0020` + `0021`

### Crash aperto: chiamata virtuale nulla a `0x1ec674`
Catena di cause trovata finora:
1. Il gioco usa il motore **Intrinsic Alchemy**. Ogni classe ha un `igMetaObject`; il campo `+0x60` è
   il vtable delle istanze.
2. Alchemy **copia i vtable nello scratchpad** (`0x70000000`) per velocità: la funzione `0x511510`
   alloca la copia con l'allocatore dello scratchpad (oggetto `0x73e2c8`, base `0x70000000`, dimensione `0x3ffc`)
   e scrive il nuovo indirizzo in `meta+0x60`. Per `igGeometryAttr1_5` la copia sta a `0x70000bf8`.
3. Il decoder video (libmpeg/CRI) usa a sua volta lo scratchpad (`0x0–0xc00`, `0x1b00–0x2700`) e lo
   **scambia per intero**: `fromSPR` del contenuto del gioco in `0x70c180`, `toSPR` del proprio contesto, e il contrario a fine decodifica.
   Lo scambio avviene in una sezione critica `DI`/`EI` (helper `0x446220` = DI, `0x446268` = EI).
4. Il runtime **ignorava `DI`/`EI`**: cambiava thread e consegnava la vsync anche dentro la sezione critica.
   La patch `0019` bloccava solo `EeScheduler::checkpointDue`, ma restavano **quattro falle nel loop di
   `EeScheduler::run()`**: a ogni tail-call, salto indiretto o ritorno di funzione il loop chiamava comunque
   `processPendingEvents()`, avviava gli handler in `m_pendingInvocations` e faceva preemption su
   `m_rescheduleRequested` ignorando `COP0.Status.EIE == 0`.
5. Audit del DMA dello scratchpad (`ps2_memory.cpp` + `Stubs/DMA.cpp` rispetto a PCSX2 `SPR.cpp`/`Hw.cpp`) e
   correzione nella **patch `0020`** (`patches/PS2Recomp/0020-di-scheduler-and-spr-dma-fixes.patch`):
   - **Scheduler `DI`/`EI` (`EeScheduler.cpp`)**: protetti tutti i punti di `EeScheduler::run()` (inizio ciclo,
     dispatch `m_pendingInvocations`, post-chiamata e `applyPendingPreemption()`), mantenendo `m_checkpointPending`
     attivo così eventi/interrupt/preemption accodati partono subito dopo `EI`. Aggiunti anche `th` e `eie` ai log
     `[spr-watch]`/`[spr-normal]`/`[spr-tag]`/`[spr-chain*]`.
   - **Registro di stall sbagliato (`ps2_memory.cpp`)**: `kDStadr` puntava a `0x1000E020` (`D_PCR`) invece di
     `0x1000E060` (`D_STADR`).
   - **Canali scratchpad `toSPR`/`fromSPR` (`ps2_memory.cpp`)**: su `toSPR` (Ch9) aggiunti trasferimento iniziale
     con `QWC > 0`, supporto `CHCR.TTE`, mascheramento indirizzi a 16 byte (`& 0x7FFFFFF0`), aggiornamento di
     `CHCR[31:16]`, sorgenti in memoria VU0/VU1 e regole hardware di Ch9 (nessuno stack `ASR0`/`ASR1`: tag `call`/`ret`
     terminano la catena invece di corrompere lo scratchpad). Aggiunti anche `fromSPR` Destination Chain (`MOD=1` con
     `CNTS`/`CNT`/`END` e aggiornamento `D_STADR`) e modalità Interleave (`MOD=2` con `D_SQWC`) per entrambi i canali.
   - **Stub `libdma` (`Support.h`, `DMA.cpp`)**: corretto `sceDmaSendI` su `MOD=2` (era `MOD=1`) e implementati
     `sceDmaRecv` (`MOD=1`, `DIR=0`) e `sceDmaRecvI` (`MOD=2`, `DIR=0`).
   - **Stato di verifica della patch `0020`**: verificata **solo tramite compilazione `g++ -std=c++20` e unit test
     standalone** in sandbox (senza il disco `SLES_515.11`): i test dimostrano il bug di leak `DI` della `0019` su
     tail-call, la tenuta della `0020`, `D_STADR`/`D_PCR`, `toSPR` chain/TTE/QWC/Ch9-call, `fromSPR` chain e
     interleave. **NON ancora verificata sul PC host con il gioco né su Vita reale.**
   - **Provata sul PC host il 14/12/2026 (Claude Code):** la `0020` da sola **bloccava l'avvio** (schermo nero, thread
     fermo a `pc 0x427e40`, anche con `PS2X_IGNORE_DI=1`). Causa: in `applyPendingPreemption()` aveva aggiunto anche la
     condizione `!self->invocations.empty()`, che vieta la preemption a un thread che sta eseguendo un handler o un
     callback, indipendentemente da `DI`. La **patch `0021`** (`0021-preempt-inside-invocations.patch`) toglie solo
     quella condizione e lascia il blocco su `DI`. Con `0001`–`0021` l'avvio è normale, il front end funziona e la
     Quick Race arriva alla gara **senza il crash** a `0x1ec674`.

### Altri problemi noti
- A volte l'avvio si blocca sul filmato Vicarious Visions (thread CRI a `pc 0x46f060`): intermittente.
- I file `\*\EARTH1_*.CSV` non trovati in tre cartelle sono probabilmente normali (stanno in `ASSETS.GOB`).
- Bug di PS2Recomp notato e non corretto: `VLQI`/`VSQI` (macro VU0) leggono la RAM principale invece della memoria dati della VU0.

### Ricompilatore VU1 (patch `0024`)
- `runtime/ps2_vu1_aot.h` + `src/lib/vu/ps2_vu1_aot.cpp`. Tre switch:
  - `PS2X_VU1_AOT_EMIT=<cartella>`: l'interprete conta gli ingressi nei blocchi (dall'inizio del programma o dopo il delay
    slot di un salto) e scrive un file C++ per ogni blocco eseguito almeno 32 volte (`PS2X_VU1_AOT_EMIT_MIN`), con nome
    `vu1_<pc>_<hash>.cpp`. Un blocco finisce su salto + delay slot, sul bit E + coppia successiva, o prima di bit D/T.
  - `PS2X_VU1_AOT=1`: se l'immagine di codice VU1 caricata contiene esattamente le parole del blocco a quel pc, `run()`
    esegue il blocco compilato. Implica `PS2X_VU1_FAST`.
  - `PS2X_VU1_AOT_VERIFY=1`: le prime 8 esecuzioni di ogni blocco (senza XGKICK) girano compilate e poi interpretate dallo
    stesso stato; stampa le differenze di VF/VI/ACC/Q/P/I/clip/flag/pc/cicli/memoria VU.
- Il codice generato fa quello che fa `run()` coppia per coppia (stalli dinamici su `m_vfReady`/`m_viReady`/`m_accReady`,
  code di Q/P/clip/flag/store, avanzamento di XGKICK, cicli), ma con la decodifica fatta prima e le FMAC in linea.
  I flag MAC/status vengono calcolati dal risultato float (non da quello esatto in `long double`) e senza i bit sticky
  dei prodotti: le immagini che leggono bit sticky (`FSAND` con maschera > `0x3F`, `FSEQ`, `FSOR`) restano all'interprete.
  Il gioco legge di continuo il flag S con `FSAND 0x2` (~1 milione di volte in una gara), per questo i flag servono.
- I blocchi generati vanno in `generated/vu1/` (ignorata da git: è codice derivato dal gioco). Per compilarli:
  `cmake -DPS2X_RUNNER_SOURCE_DIRS="/home/user/CNK-Vita/generated/output;/home/user/CNK-Vita/native;/home/user/CNK-Vita/generated/vu1" .`
  (sono fuori dalla build unity e a `-O2`; la prima ricompilazione rifà anche gli unity del gioco: ~20 min).
- **Misure (PC host, 15/12/2026)**: 1308 blocchi generati giocando menu + gara a Inferno Island (23 MB di C++).
  Verifica: 8000 esecuzioni di blocchi confrontate tra menu e gara, **0 differenze**. Gara: **166 vsync in 30 s** contro
  94 con `PS2X_VU1_FAST` (×1,77). Menu e gara disegnati correttamente.
- Nuovo profilo in gara: ~1/3 dei campioni del `GameThread` aspetta la coda del rasterizzatore software
  (`GSCpuBackend::Enqueue`), il resto è nei blocchi VU1, soprattutto `Vu1Aot::tick` → `commitReadyPipelines` e
  `progressXgkick` (il costo per ciclo rimasto). Prossimi guadagni: avanzare i cicli a blocchi invece che uno per uno
  quando nessuna coda ha scadenze, XGKICK istantaneo, e alleggerire il GS software.
- Patch `0025`: `m_xgkick = {}` azzerava anche il buffer del pacchetto da 64 KiB a ogni microprogramma e a ogni XGKICK
  (~100 MB di memset per vsync): ora si azzerano solo i campi. `commitReadyPipelines()` salta le code vuote con una
  maschera `m_pendMask`; XGKICK copia 16 byte con `memcpy`. Nessun cambio di comportamento.
  Un secondo giro di generazione con `PS2X_VU1_AOT=1 PS2X_VU1_AOT_EMIT=...` ha portato i blocchi a **1911**: in gara
  l'interprete non compare più nel profilo. Gara: **184-191 vsync in 30 s** (da 166). Ora ~40% dei campioni del
  `GameThread` aspetta il rasterizzatore software (`GSCpuBackend::Enqueue`/`WaitForQueue`), il resto è nei blocchi VU1
  (`commitReadyPipelines` per la coda dei flag a 4 cicli, i flag FMAC). La macchina di prova ha solo 4 core,
  condivisi da gioco, GS e llvmpipe: sulla Vita il GS dovrà comunque andare sulla GPU.

### Velocità della gara sul PC host: il GS software (patch `0027`, 15/12/2026)
- Dopo i blocchi VU1 nuovi della gara (1971; serve `cmake .` nella build per compilarli) l'interprete VU1 in gara è a
  **0 coppie** (`PS2X_VU1_STATS` ora stampa `aotBlocks=`/`interpPairs=` e, con `PS2X_VU1_CODE_DUMP=1`, i pc interpretati
  più frequenti per immagine). Un'immagine VU1 nuova richiede di rigenerare i blocchi e rifare `cmake .`.
- Profilo con `perf` (si installa con `apt-get install linux-tools-generic`, binario in `/usr/lib/linux-tools/*/perf`):
  il tempo è diviso tra `GameThread` (blocchi VU1, flag FMAC) e i thread GS (DrawTriangle, campionamento texture,
  WriteSpan). Su 4 core nessun thread è saturo: il gioco e il GS si aspettano a vicenda (FINISH, coda piena).
- Patch `0027` (tutto esatto, nessun cambio d'immagine):
  - `PS2X_GS_FINISH_SYNC=0`: FINISH non aspetta che il GS svuoti la coda (le letture aspettano da sole).
  - `PS2X_GS_IDLE_US=N`: quando la coda resta vuota, il thread GS aspetta N µs prima di rasterizzare il lotto. Senza,
    la gara faceva ~4400 lotti seriali da ~30 primitive al secondo; con 500 µs scendono a ~170/s.
  - interpolazione bilineare in SSE4.1 bit-esatta rispetto al codice scalare (verificata su 50 milioni di input),
    senza `lroundf`; maschere di pagina calcolate una volta per primitiva; helper dei blocchi VU1 forzati inline.
- **Misure in gara (Inferno Island, dopo il via, 30 s)**: default 208 vsync; con
  `PS2X_GS_FINISH_SYNC=0 PS2X_GS_IDLE_US=500 PS2X_GS_THREADS=3` **249-252 vsync** (+20%), 28 Mpx/s rasterizzati.
  Ancora ~8 vsync/s su 50: il resto richiede un GS su GPU (sulla Vita è comunque obbligatorio) e meno costo per
  ciclo nei blocchi VU1.
- Visto una volta: gara bloccata al via con tutti i thread EE in attesa (DMA fermo); non si è ripetuto. Per indagare
  usare `PS2X_EE_THREADS=1` (stato dei thread guest ogni 300 vsync).

### Backend GS su GPU (patch `0028`, 15/12/2026)
- **Censimento** (`PS2X_GS_CENSUS=1`, stampa con il file `ps2x_census_go`): menu e gara disegnano solo in due
  framebuffer PSMCT32 (fbp 0/0x90, fbw 8, 512x576) con Z16S a 0x120. Texture T4/T8 con palette CT32 (`csm=0`), CT32 e
  CT24, tutte caricate prima della gara (nessun trasferimento in gara). Una trentina di stati: blend `0x44`
  (Cs-Cd)*As+Cd, `0x01`, `0x2a`, `0x68` con FIX=0x80; test alfa KEEP; Z GEQUAL. Unico render-to-texture: poche
  primitive che leggono il framebuffer (`tbp=0`/`0x1200` CT32). Primitive con DATE (test sull'alfa di destinazione): ~700 in 8 presentazioni.
- **Registrazione e riproduzione** (sviluppo senza gioco): `PS2X_GS_RECORD=<file>` registra, quando compare il file
  `ps2x_gsrec_go`, la memoria GS (4 MiB) e tutte le chiamate al backend per `PS2X_GS_RECORD_FRAMES` (8) presentazioni.
  `out/game/ps2xRuntime/gsReplay <file> <dir> [cpu|gpu]` le riesegue e scrive `frame_NNN.ppm`. **Le registrazioni
  contengono dati del gioco: restano in scratch, mai in git.** Su Xvfb serve `DISPLAY=:78` per la modalità gpu.
- **`GSGpuBackend` v0** (`gs_gpu_backend.cpp`, OpenGL 3.3 via glad/GLFW di raylib): la memoria GS resta il
  riferimento; un `GSCpuBackend` interno fa trasferimenti, CLUT, letture, presentazione e le primitive non supportate.
  I framebuffer e gli Z disegnati dalla GPU sono texture GL; le loro pagine da 8 KiB tornano in memoria solo quando la
  CPU le tocca. Texture decodificate dal campionatore CPU (`GSCpuBackend::DecodeTexture`, CLUT/TEXA identici) e messe
  in cache per contenuto. Vertici con w=1 (interpolazione lineare come il GS), Z intero in `gl_FragDepth`, blend con
  dual-source (`SRC1_ALPHA` = As/128 o FIX/128) o nello shader quando non serve Cd.
  Supporta triangoli e sprite, frame CT32/CT24, Z16/16S/24/32, test alfa KEEP, maschere di canale intere, wrap
  REPEAT/CLAMP. Il resto (DATE, AFAIL≠KEEP, region clamp, linee/punti) passa alla CPU.
- **Verifica sulla registrazione di gara**: 225.379 primitive su GPU, 696 su CPU (tutte DATE), 732 draw call in 8
  presentazioni; differenze >3% sull'1,5% dei pixel (bordi dei triangoli e scritte dell'HUD). Velocità **non
  misurabile qui**: la «GPU» del PC di prova è llvmpipe (software sugli stessi 4 core).
- Patch `0029`: **DATE su GPU** (copia del bersaglio prima del lotto, lo shader legge l'alfa di destinazione): ora il
  100% delle primitive della gara va su GPU, 3 letture per presentazione e nessun ping-pong. **Integrazione nel
  runner con `PS2X_GS_GPU=1`**: contesto GLFW nascosto condiviso con la finestra raylib, reso corrente sul
  `GameThread`; il backend gira in modo sincrono sul thread del gioco e alla prima chiamata dopo ogni vblank prepara
  il fotogramma da mostrare; `Present()` dal thread principale lo restituisce senza toccare GL.
- **Misure (PC host con llvmpipe, Inferno Island dopo il via, 30 s)**: backend GPU **282 vsync** contro 208 del
  backend CPU con gli stessi switch (+35%). In `gsReplay` la gara costa 26-60 ms per presentazione su GPU contro
  59-88 ms su CPU. Su una GPU vera il guadagno sarà molto maggiore: llvmpipe usa gli stessi 4 core del gioco.
- Riproduzioni CPU e GPU della stessa registrazione (menu, gara) coincidono salvo i bordi (~1,5% dei pixel). Una
  volta, in una gara dimostrativa partita dal menu, il pilota del giocatore è apparso bianco con il backend GPU: non
  riprodotto nelle gare registrate; da ricontrollare.
- Prossimi passi del backend: presentazione diretta dalla texture (senza lettura e conversione CPU), regola di
  copertura top-left anche sulla CPU o correzione dei bordi dell'HUD, AFAIL≠KEEP, region clamp, linee e punti. **Per la Vita**: vitaGL, come il backend GS di celosia
  (shader CG, Z dal vertice senza `gl_FragDepth`, FIX come alfa del frammento invece del dual-source); dettagli in
  [docs/riferimento_celosia.md](docs/riferimento_celosia.md) §4. Abbandonata l'idea di un backend sceGxm diretto.
- Patch `0030`: **profilo vitaGL** del backend GPU (sempre attivo sulla Vita, `PS2X_GS_GPU_VITA=1` sul PC per
  provarlo contro la CPU). Fa solo ciò che vitaGL sa fare:
  - niente dual-source: il fattore di blend esce come alfa del frammento e l'alfa salvato viene scritto da una seconda
    passata solo-alfa (stessi test; ZTST GREATER diventa GEQUAL, niente scrittura Z);
  - Z dal vertice (in 0..1 con `glDepthRangef(-1, 1)`), niente `gl_FragDepth`;
  - profondità che la CPU non legge né scrive pixel per pixel: un buffer Z si imposta con un clear (esatto se la
    memoria GS ha un solo valore, altrimenti il valore più frequente, contato come «lossy») e poi resta della GPU.
  Sulla Vita: shader CG (compilati da vitaGL con `libshacccg.suprx` dell'utente), un framebuffer per buffer Z con
  l'attacco colore che segue il bersaglio (come celosia), letture dalla memoria della texture dopo `glFinish`, copia
  DATE con un blit dell'altezza intera, prova all'avvio del verso delle righe di disegno e scissor (log
  `[gs:gpu] vitaGL rows: ...`).
  **Verificato sul PC** con `gsReplay` (gara registrata su CPU, gara registrata su GPU, menu): il profilo vitaGL dà le
  stesse differenze dalla CPU del percorso GPU normale (gara 1,7% di pixel, menu 6,2%; solo il primo o i primi due
  fotogrammi peggiori perché la registrazione parte con uno Z non uniforme). 344 passate alfa su 1140 draw in 8
  fotogrammi di gara. **Verificato con VitaSDK**: il file compila per la Vita e tutti i 57 simboli GL usati esistono
  in `libvitaGL.a`. **Non verificato**: compilazione degli shader CG, verso delle righe, blit, comportamento su Vita.
- Patch `0031`: **strato host su vitaGL** (`ps2xRuntime/platform/vita/raylib/`, sul modello di celosia
  `platform/vita/raylib`, attribuzione nell'intestazione). Il sottoinsieme di raylib che il runtime usa, su vitaGL,
  sceCtrl (touch posteriore sinistra/destra = L2/R2), sceAudioOut (porta BGM 48 kHz, thread `cnk_audio` sui core 1-2).
  Clock 444/222/222/166, vitaGL con soglia RAM 32 MiB (l'heap newlib di 96 MiB è già riservato prima di `main`;
  numeri da controllare: `InitWindow` scrive la memoria libera prima e dopo vitaGL), cache degli shader in
  `ux0:data/cnk/shader_cache`, `stderr` su `ux0:data/cnk/stderr.log`. Un solo contesto GL condiviso dall'host e dal
  backend GS (sul thread di gioco) sotto `ps2xVitaGlMutex()`: ogni metodo pubblico di `GSGpuBackend` lo prende.
  Sulla Vita il backend GPU è il predefinito (`PS2X_GS_GPU=0` torna alla CPU) e l'audio SPU2 è acceso.
  CMake: `PS2X_VITA_VITAGL_SHIM=ON` (predefinito; `OFF` = vecchio raylib-vita su PVR), `PS2X_VITA_VITAGL_DIR` =
  vitaGL di `tools/build_vitagl.sh` (commit fisso `bc2d814`, `NO_DEBUG STORE_DEPTH_STENCIL HAVE_SHADER_CACHE ...`).
  Nel VPK non ci sono più moduli PowerVR. Corretto anche un `unsigned __int128` in `EeScheduler.cpp` (non esiste su
  ARM a 32 bit; ora calcolo esatto in 64 bit) e `gsReplay` escluso dalla build Vita.
  **Verificato**: il VPK senza codice di gioco si compila con VitaSDK e passa `check_vpk.py`/`check_vpk_contents.py`;
  sul PC `gsReplay` dà gli stessi fotogrammi di prima, bit per bit, nei due profili. **Mai eseguito su una Vita.**

### Codice EE riscritto, VU1 veloce, thread di disegno (patch `0032`-`0034`, 24-25/12/2026)
Tutto verificato **solo sul PC**. Il proprietario ha avviato VPK precedenti sulla sua console (due log `stderr` analizzati),
quindi «mai eseguito su una Vita» nelle sezioni sopra vale per la data in cui sono state scritte; il VPK 00.03 non è ancora
stato provato su console.

- **Codice EE** (`tools/ee_locals.py`, lanciato da `tools/ee_fast.sh` dentro gli script di build): riscrive
  `generated/output` in `generated/eefast`. Le chiamate diventano `ee_call` (`ps2EeCall` nel runtime), spariscono le scritture
  morte di `ctx->pc` e lo `switch` di ripresa si paga solo se serve; le funzioni di `patches/ee_locals.txt` tengono anche i
  registri in variabili locali (solo quelle in cui il codice ARM risulta più piccolo). `EE_LOCALS=0` usa il codice originale. La tabella delle funzioni diventa
  dati invece di 155.000 assegnazioni in un costruttore (compilazione da oltre 20 minuti a pochi secondi).
- **VU1**: `tools/vu1_fast.py` produce blocchi veloci in `generated/vu1fast` (patch `0033`).
- **Thread di disegno** (`ps2_gfx_worker`): VIF1/VU1 e GS su due thread propri. `PS2X_GFX_THREADS=0/1/2`,
  `PS2X_GFX_STATS=1`. Il file `ps2x_dump_now` stampa anche gli ultimi 256 eventi EE-GS (`[gfx-events]`).
- **Texture corrotte e blocco all'inizio della gara**: stessa causa, risolta. A inizio gara il gioco rilegge lo schermo dal
  canale VIF1 (`0x40ffe0`) con l'interrupt spento, aspetta la fine da solo e azzera il bit in `D_STAT`. Il runtime
  conservava l'interrupt e lo consegnava dopo: il gioco credeva finita la lista successiva e la saltava (texture non caricate,
  oppure SIGNAL di fine fotogramma mai arrivato). Ora scrivere `D_STAT` cancella anche l'interrupt in attesa.
  Riproduzione: `PS2X_REALTIME=0` (EE in ritardo, come su una console lenta).
- **PAL**: 50 vblank/s quando il gioco sceglie il modo 3 (prima 60). **Orologio del gioco**: gli overflow di T1 non si perdono
  più durante il recupero del tempo; il cronometro della gara prima correva a circa 0,65 del tempo reale, ora coincide.
- `CVT.W.S` tronca (cifre del cronometro giuste); il limite di memoria delle texture è `PS2X_GS_TEX_MB`; gli upload a pezzi
  invalidano ogni volta le texture già decodificate; `native/fn_film_messages.cpp` protegge il salto dei filmati.
- Aperti: 8 differenze su 3000 programmi di menu nel VU1 veloce (`vf15.z`, programma `0x80`); velocità e memoria sulla Vita.

### Primo avvio su Vita e binario ARM in Vita3K (patch `0035`, 25/12/2026)
- **La VPK 00.03 non partiva su Vita reale** (core dump del proprietario): `main()` teneva `PS2Runtime` sullo stack, 526 KB
  di frame con 256 KB di stack principale. Ora sta nell'heap e lo stack principale è di 1 MiB. Le VPK precedenti avevano
  lo stesso difetto. Gate: `tools/check_vita_stack.py` (nessun frame oltre 48 KiB).
- **Errore di GCC 15.2 su ARM**: con `-Os`, "questo valore a 32 bit esteso a 64 è -1" diventava `cmp r0,#-1; cmpeq r0,#0`,
  mai vero. Otto funzioni del gioco sbagliate: il menu della lingua ignorava ogni conferma (`0x29A5E0`). Il codice del
  gioco ora si compila con `-fno-split-wide-types`. Gate: `tools/check_vita_codegen.py` sull'ELF finito.
- **Cartella del disco**: con `ux0:data/cnk/SLES_515.11` + `ux0:data/cnk/disc/` (quella del README) il runtime cercava i
  file in `ux0:data/cnk/`. Ora usa `disc/` se c'è `disc/SYSTEM.CNF`; accetta l'eseguibile anche dentro `disc/`.
- Zona morta di 24/127 sugli stick: uno stick fermo della Vita non dà mai esattamente 128.
- **Vita3K** esegue il binario ARM vero. Senza `libshacccg.suprx` vitaGL non compila gli shader, quindi in
  `ux0:data/cnk/env.txt`: `PS2X_VITA_NO_DRAW=1` (niente GL, un'immagine ogni 50 in `ux0:data/cnk/frame.rgba`),
  `PS2X_GS_GPU=0`, `PS2X_GS_STATS=1`; `PS2X_VITA_PAD_TRACE=1` registra i tasti. Il file `ux0:data/cnk/ps2x_dump_now` fa il
  dump della RAM del gioco: confrontarlo con quello del PC trova gli errori che esistono solo su ARM. Vita3K non dice
  nulla su velocità, memoria reale e disegno con vitaGL.
- Verificato in Vita3K con la build 00.04 (GS su CPU, senza vitaGL): lingua, filmati, creazione del salvataggio, menu,
  Quick Race su Inferno Island per circa 20 secondi di gara (2 minuti reali) senza crash. Con `-fno-split-wide-types` il
  codice passa da 34,0 a 35,5 MB. vitaGL lì non è provato.
- **00.04 su Vita reale** (log del proprietario): parte, 4 core attivi con CapUnlocker, file e moduli letti, codice del
  gioco in esecuzione; schermo viola perché lo shader Cg dei pixel non si compilava. Causa: una variabile chiamata
  `pass`, parola riservata in Cg, confermata con `cgc` di NVIDIA. Corretto nella 00.05, con il gate
  `tools/check_cg_shaders.py` (`apt-get install nvidia-cg-toolkit`, o `CGC=`). `cgc` non è il compilatore di Sony: la 00.05
  resta da provare su console. vitaGL ora è compilata con `HAVE_SHARK_LOG=1`; il log dice se `libshacccg.suprx` c'è e
  riporta gli errori degli shader; `PS2X_GS_STATS` e `PS2X_GFX_STATS` sono accesi sulla Vita (si spengono con `=0`).

### Schermo viola della 00.05 (patch `0036`, 25/12/2026)

- Il viola era il colore che `UploadFrame` mostra finché il GS non consegna un'immagine (ora nero su Vita). Il log della 00.05 finisce
  prima della riga `[gs:gpu] vitaGL rows`: il thread GS non ha mai finito `createGl()`.
- Causa più probabile, **non confermata su Vita**: celosia annota che libshacccg vuole più stack di quello del thread GS (compila sul
  principale, 8 MiB) e che "did not come back" da shader con `if`. Il nostro pixel shader era pieno di `if` e veniva compilato sul thread
  GS (2 MiB) al primo disegno, con il lock di vitaGL in mano.
- Ora: lo stato arriva come pesi e lo shader è solo aritmetica, in tre programmi (senza scarto, test alfa, test alfa + DATE): con `cgc`
  47 / 63 / 73 istruzioni. Compilati prima di avviare il gioco, su un thread temporaneo da 8 MiB, con una barra a schermo.
  Se la compilazione dà errore si disegna con la CPU (lento). `tools/test_cg_shader.py`: 1500 stati a caso, 0 pixel diversi dallo
  shader desktop. `tools/check_cg_shaders.py` rifiuta i salti.
- `EndDrawing` aspettava il vblank con il lock di vitaGL in mano e lo riprendeva subito: ora l'attesa è fuori dal lock.
- `stderr.log`: righe `[step]` (cosa sta facendo l'avvio) e `[alive]` (vblank, immagini mostrate, PC del gioco, dove sono il thread
  principale e il GS), scritte subito sulla scheda.
- Provato in Vita3K: framebuffer, clear, attesa della GPU e ripiego sulla CPU. **Non** provabili lì: compilazione e disegno con vitaGL
  (manca `libshacccg.suprx`).

### Collisioni e programmi VU1 nativi (patch `0040`, 25/12/2026)

- **Collisioni rotte: causa trovata e corretta (verificato sul PC, da confermare su Vita).** I kart sprofondavano nella pista, sempre negli
  stessi punti, a qualunque velocità. Sul PS2 un `double` passa nei registri interi (`$a0`, `$a1`, risultato in `$v0`), perché la FPU
  dell'EE è solo a precisione singola. Gli stub C di PS2Recomp (`sqrt`, `floor`, `ceil`, `fabs`, `sin`, `cos`, `atan`, `pow`, `log`...)
  leggevano `$f12` e scrivevano `$f0`: `sqrt(x)` restituiva `x`. La fisica usa `sqrt` in 0x3C5190–0x3E6C90. Ora
  passano da `getArgDouble`/`setReturnDouble` (`Kernel/Stubs/LibC.cpp`). La spiegazione data prima (passo di tempo troppo lungo) era sbagliata.
- **Programmi VU1 nativi** (`ps2_vu1_native.cpp`): le liste di routine più usate in gara diventano una sola passata NEON che scrive vertici già
  pronti per la GPU, saltando microcodice, XGKICK e GIF. `PS2X_VU1_NATIVE=0` li spegne. Servono il GS su GPU. In `vu1Replay`: 4.274 programmi,
  forma/profondità/texture uguali, 5 programmi con una sfumatura di colore appena diversa (altro taglio dei triangoli).
- `PS2X_EE_ROUND=1`: arrotondamento verso zero per il codice EE (prova; non era la causa delle collisioni).

### Velocità della gara dopo la 00.06 (patch `0037`, 25/12/2026)

- **VU1 a sezioni**: `tools/vu1_sections.py` genera `generated/vu1sec` (programmi interi invece di blocchi, con le corsie inutili tolte);
  lo lancia `tools/build_vita.sh`. Verifica: `PS2X_VU1_VERIFY`, nessun pacchetto diverso su 24-30 mila programmi in gara.
- **UNPACK mascherati in SIMD** (più di metà di quelli di una gara): `PS2X_UNPACK_FAST=0` torna al vecchio ciclo.
- **Texture riconosciute dal contenuto** e non dall'indirizzo: il gioco le ricarica ogni volta altrove.
- **DMA per riferimento**: i blocchi CNT del VIF1 li legge il thread VU1 dalla RAM. `PS2X_DMA_REF=0` copia sull'EE, `=2` controlla che
  nessun blocco cambi nel frattempo (3,5 milioni controllati, 0 cambiati). L'EE aspetta se il VU1 è indietro di più di un'immagine.
- **Collisioni rotte**: a 3 immagini/s il gioco simulava ~1/3 di secondo per passo. Ora, oltre 3 vblank senza immagini nuove, il tempo del
  gioco si ferma (`PS2X_MAX_STEP_VBLANKS`, 0 = spento): la gara va al rallentatore invece di saltare. Non era la causa: vedi patch `0040`.
- Filmati saltati sulla Vita (`PS2X_NO_MOVIES=0` in `env.txt` li riaccende).
- Misure in qemu ARM con un modello del Cortex-A9 (**stime**, non una Vita): il limite della gara è il thread EE.

### IOP su un thread suo e dati del VIF1 letti sul posto (patch `0038`, 25/12/2026)

- **IOP** (suono, disco, memory card, pad) su un thread proprio: core 3 con CapUnlocker, altrimenti core 2. Scritture nella RAM del
  gioco e comandi SIF sono rimandati e applicati in ordine dal thread EE. `PS2X_IOP_THREAD=0` torna a prima.
- **VIF1**: i comandi si leggono direttamente nei blocchi di RAM, senza ricomporli; le texture arrivano al thread GS senza copie.
  L'EE aspetta VU1 e GS se sono indietro di più di un'immagine. Test: `fastPathTest` (130 mila comandi, 0 differenze).
- **Contatore a schermo** (Vita, in alto a sinistra): immagini nuove del gioco al secondo, non i 60 aggiornamenti dello schermo.
  `PS2X_SHOW_FPS=0` lo toglie.
- Modello Cortex-A9 in qemu, milioni di cicli per immagine in gara: EE 83 → 52 (circa 8 sono strumenti di misura assenti sulla Vita),
  VU1 48 → circa 43 (stimato a parità di lavoro VU1), GS circa 15. **Stime**: da misurare su Vita. Il limite resta l'EE.
- **VPK 00.07 in Vita3K** (disegno su CPU, senza `libshacccg`): lingua, menu 3D, memory card caricata, Quick Race su Inferno Island per 40 s
  di gioco a circa 2 immagini/s: il kart resta in pista, il tempo della gara rallenta invece di saltare. Disegno con vitaGL e velocità
  si provano solo su console.
- Kart tutto nero in mare aperto (fuori pista): succede anche con `PS2X_DMA_REF=0 PS2X_IOP_THREAD=0`; causa non cercata.
- Risoluzione: il GS disegna alla risoluzione della PS2 e l'immagine è ingrandita; non c'è ancora una scala interna.

### Dopo il log della 00.07: attese, lock di vitaGL, avvio (patch `0039`, 25/12/2026)

**Misure sulla Vita reale (log della 00.07, CapUnlocker attivo):** gara a 6-9 immagini al secondo (circa 3 nella 00.06). A 9,1
un'immagine dura circa 110 ms: thread VU1 85, thread GS 78, EE 61 di lavoro e 48 ferma. Avvio fermo per circa 70 s.

- **Thread GS:** nel profilo ARM (che non contiene vitaGL) costa il 29% della VU1, sulla Vita il 92%. Circa 50 ms per immagine non
  sono quindi codice nostro ma vitaGL, GPU o lock. Ipotesi, **da confermare con il prossimo log**: l'host presentava 36-60 volte
  al secondo tenendo il lock GL, e `vglSwapBuffers` lì dentro può aspettare il vblank o il garbage collector (priorità bassa, sui
  core di VU1 e GS). Ora l'host presenta solo le immagini nuove (`g_ps2PictureSerial`, comunque una ogni 30 refresh), vitaGL non
  aspetta il vblank nella sua coda, il collector può usare anche il core 0. La nuova riga `[gs-stats] gl` dà tempo nei draw,
  attesa del lock e tempo in cui l'host lo tiene.
- **EE:** se dall'ultima immagine il gioco ha avuto meno tempo dell'host, non aspetta più il vblank reale (non può superare il
  tempo reale; a velocità piena resta a 20,00 ms per vblank). Nella simulazione 12,2 -> 13,0 immagini/s (+7%, scene non identiche).
- **Avvio:** l'indice del disco faceva circa 6.263 `stat`; ora usa le informazioni di `sceIoDread`. Letture in ordine con 512 KiB
  di anticipo. Effetto sulla Vita non ancora misurato.
- **VU1 su un thread separato da VIF1** (`PS2X_VU1_SPLIT=1`): funziona (2 milioni di programmi sovrapposti, pacchetti identici;
  la memoria VU differisce in 1.162 casi; i 12 stampati sono tutti del programma `0x80`), ma è **spento**: il modello misurato dà al massimo
  -20% di tempo, -11% con un passaggio da 0,2 us (PC), una perdita con 1 us. I programmi sono circa 700 per vblank, troppo corti.

**Prove della 00.08:** PC (gara, filmati, `fastPathTest` 0 differenze); Vita3K fino in gara (Inferno Island), 1,0-1,2 immagini/s come
la 00.07 nello stesso tratto (GS su CPU, che lì è il limite). Il percorso vitaGL/GPU, dove stanno le modifiche al lock, gira solo sulla
Vita reale: **non provato**.

`PS2X_SIM_SLOW=1` con un file `ps2x_slow` ("ee vif vu gs [split]") rallenta ogni thread sul PC nelle proporzioni della Vita:
`8 25 25 4 0` riproduce i tempi del log. Non vale con `split` 1: lì il costo della misura domina.

### Costi di VU1, GS e orologio del gioco (patch `0041`, 26/12/2026)

- **Log della 00.08 su Vita vera:** VU1 circa 110 ms per immagine, GS 45-50, EE circa 61; gara tra 6 e 9,3 fps.
- **VU1:** `fastUnpack` conserva le maschere già calcolate; `ps2_vu1_native.cpp` divide proiezione, prove e scrittura dei
  vertici in passate separate. Attenzione: GCC scompone `vcgtq_f32` e simili corsia per corsia se non può ignorare i
  denormali (150 istruzioni invece di sei): si guarda il segno della differenza con operazioni intere.
- **GS:** gli uniform vengono inviati solo quando cambiano (`sendUniform`), `touchPages` visita solo le pagine usate.
- **EE:** il punto di controllo lento passa ogni 1024 cicli invece di 256.
- **Orologio:** finché arrivano immagini, il tempo del gioco può recuperare tutto il ritardo (`PS2X_CATCH_UP`, 40; prima 3) e
  il freno scatta dopo 6 vblank (`PS2X_MAX_STEP_VBLANKS`, prima 3). Con i valori vecchi la gara andava a circa il 40% della
  sua velocità a qualunque fps. Le collisioni reggono anche a 7 fps simulati: la causa era la libreria C (patch `0040`).
- **Finestra del PC:** ogni tanto compariva un'immagine con solo cielo e mare. La finestra leggeva la texture mentre il GS
  vi disegnava già l'immagine dopo; ora c'è un lucchetto (`ps2xShownMutex`): 0 casi su 1.440. La Vita lo aveva già.
- **Misure in qemu ARM** (milioni di cicli per immagine, linea di partenza): VU1 62,8 -> 19,6 (32,2
  con la sola `0040`), GS 18,3 -> 5,8, EE 65,6 -> 54,1 (circa 8 sono tracciamento assente su Vita). Il limite è ora l'EE:
  codice del gioco sparso su circa 1.900 funzioni, senza un punto caldo.
- **Non fatto:** cache della geometria statica (passo 2); riscrittura nativa delle funzioni EE (passo 3).

### GPU: programmi corti, pulizie vere, un solo passaggio (patch `0042`, 26/12/2026)

- **Log della 00.09 su Vita vera:** gara tra 6,7 e 10,9 fps (stimavo 12-18). Per immagine: EE 55-87 ms, VU1 42-134, lavoro del
  GS 14-61, e fino a 70 ms di `vglSwapBuffers` con il lucchetto GL tenuto: è la GPU che non ha finito.
- **Conteggio sul PC** (`GL_SAMPLES_PASSED` per stato): 2,78 milioni di pixel per immagine, su uno schermo di circa 230 mila.
  0,88 milioni erano pulizie di Z con lo shader intero e colore mascherato, 0,73 il secondo passaggio dell'alfa.
- **Pulizie di Z:** sprite con `FBMSK` pieno e `ZTST` ALWAYS diventano `glClear` (`clearDepthOnly`).
- **Alfa memorizzato:** il secondo passaggio si fa solo se qualcuno legge l'alfa (DATE, bersaglio usato come texture, lettura
  indietro), per 600 vblank da ogni uso (`wantAlpha`).
- **Due programmi corti** (texture x colore, solo colore) per quasi tutti i pixel; divisione per Q fatta da `tex2Dproj`. Se
  libshacccg li rifiuta si usa quello generale (`[gs:gpu] short program ... refused`). `PS2X_GS_SHORT_SHADERS=0` li spegne.
- **Verifica:** `gsReplay` su una gara, corti contro generali: 0 pixel oltre 8 livelli, differenza media 0,08. Tempo GPU su
  Vita non misurato: `host held it` in `[gs-stats] gl` deve scendere. Poi il limite atteso è l'EE (circa 65 ms).

### Codice EE, secondo stadio (patch `0043`, `tools/ee_opt.py`, 26/12/2026)

- **Cosa fa:** `tools/ee_fast.sh` passa le 1.485 funzioni di `patches/ee_opt.txt` (ordinate per costo misurato in gara, le prime
  400 fanno l'86% del tempo) a `ee_opt.py`; 1.467 convertite, le altre prendono la forma leggera di `ee_locals.py`.
  Registri come variabili a 32 bit, estensioni di segno solo se servono, registri salvati scritti quando cambiano e non riletti
  dopo le chiamate, funzioni foglia chiamate direttamente (`NAME_leaf`), un solo controllo d'indirizzo per gruppo di accessi,
  pila con un puntatore. I gruppi `eespeed_*`/`eesize_*` stanno vicini nel programma; i primi 50 sono compilati con `-O2`.
- **Runtime (`0043`):** chiamate del gioco e punti di controllo dello scheduler senza passaggi inutili, `PS2_RAM_TAIL` di 32 KB,
  denormali a zero sul thread del gioco come sull'R5900. `add`/`addi`/`sub` non sollevano più l'eccezione di overflow.
- **Misura (ARM in qemu con modello delle cache, non una Vita):** thread del gioco da circa 807 a 495 kcicli per chiamata
  grafica, circa -39% rispetto al codice della 00.10 (misurati 938 con il tracciamento delle scritture, che la build Vita non ha: 807 è
  una stima senza). VU1 e GS invariati (16,6 e 4,5 M di cicli per immagine): il prossimo limite è vicino.
- **Test:** `tools/test_ee_opt.py` esegue ogni funzione prima e dopo con registri e memoria casuali (8.910 esecuzioni, 0 differenze).
  `-DPS2X_EE_SAVED_CHECK=1` su `ps2_runtime.cpp` controlla che nessuna funzione alteri `$s0-$s7`, `$gp`, `$sp`, `$fp`,
  `$f20-$f31`: oltre 200 milioni di chiamate in gara sul PC, nessuna. In Vita3K la 00.11 arriva dal menu alla gara in corso.
- **Attenzione:** cambiando `patches/ee_opt.txt` o il numero di file, i vecchi oggetti Unity fuori da CMake (build ARM di prova) vanno
  tolti: un doppione di `fn_film_messages.cpp` si aggancia due volte e gira a vuoto.

### VU1 a qualunque indirizzo, modelli letti dalla RAM (patch `0044`, 26/12/2026)

- **Il problema trovato:** solo i primi `0x260` byte del microcodice stanno fermi. Il gioco tiene nell'eseguibile una libreria di
  routine VU1 (`0x5F4210`, circa 72 KB) e carica quelle che servono dove c'è posto, in un ordine che cambia da una gara all'altra.
  Programmi nativi e sezioni erano legati agli indirizzi: su 1.056 disposizioni raccolte in 14 gare i nativi ne riconoscevano **una**,
  quella del giro di prova. Con le altre lavorava l'interprete: 1,5-3,7 milioni di istruzioni ogni 2.000 programmi. Le misure
  di `0040`-`0043` valgono solo per quella disposizione; su Vita, con altri menu o piste, il VU1 nativo quasi certamente non partiva.
- **Sezioni:** `tools/vu1_sections.py` ora compila la libreria intera dall'eseguibile, con indirizzi relativi all'ingresso (`S.pc`).
  236 sezioni invece di 849, valide ovunque; `Vu1Aot::bindImage` le trova dal contenuto. Ingressi: `patches/vu1_entries.txt`
  più quelli impliciti (dopo ogni JR/JALR). Non servono più `generated/vu1`, `vu1code` e `vu1fast` per la build Vita.
- **Nativi:** `ps2xVu1Native::knows` riconosce 23 routine dal contenuto e traduce gli indirizzi delle liste in quelli noti a `plan()`.
- **Modelli dalla RAM:** `readModel` (`ps2_vif1_interpreter.cpp`) riconosce il blocco UNPACK + MSCAL di un modello e il programma nativo legge
  posizioni, colori, normali e pesi direttamente dalla RAM del gioco, senza passare per la memoria VU. `PS2X_VU1_MODELS=0` lo spegne,
  `=2` esegue ogni programma nei due modi e confronta i vertici. Pelle e luci sono cicli NEON separati (luci: 4 vertici alla volta).
- **Verifica (PC):** interprete a zero su tutte le 12 piste della gara veloce (prima fino a milioni di istruzioni); modelli diretti: 82 milioni di vertici su 2 piste, 0 differenze;
  sezioni contro interprete su altre 2 prove (48.000 programmi): 0 pacchetti diversi. Per questo confronto servono
  `PS2X_VU1_FASTREC_VERIFY=1 PS2X_VU1_NATIVE=0 PS2X_VU1_MODELS=0`: con i modelli diretti il riferimento parte da dati vecchi.
- **Misura (qemu ARM, non una Vita), milioni di cicli per immagine:** VU1 da 16,6 a 10,8 sulla pista e disposizione di prova; 11,6 su
  Barin 1. EE 23-24, GS 4-4,5. (Su Vita vera il limite è risultato la GPU: vedi `0045`.)
  La 00.11 su Barin 1 (Meteor Gorge), stessa prova: 3 immagini in 40 s con il VU1 saturo, partenza non raggiunta (due volte su due).
- **Vita3K:** la 00.12 va dal menu alla gara su Meteor Gorge, grafica corretta. Nessuna prova su Vita vera.
- **Resta alle sezioni:** circa metà dei programmi di Barin 1 (routine della libreria `0xD540`, `0xFAD0`, `0xFA90`, `0x1CC0`, `0xB850`...).

### GPU: una scena per immagine (patch `0045`, 26/12/2026)

**Log della 00.12 su Vita vera** (Inferno Island): 7,5-11,5 fps, 87-133 ms per immagine. EE occupato 42-65 ms, VU1 22-54, e il lock di
vitaGL tenuto da `vglSwapBuffers` per 25-83 ms, anche con soli 9.000 triangoli. **Il limite era la GPU, non l'EE.** qemu e Vita3K non
lo mostrano: il primo non ha GPU, il secondo senza `libshacccg` disegna su CPU. La causa si legge nel sorgente di vitaGL e nella traccia dei disegni:

- **Scissor.** vitaGL lo realizza con due disegni a tutto schermo, ogni volta che lo si imposta (anche uguale, anche con
  `glDisable`), e il backend lo impostava a ogni disegno: circa 160 passate per immagine. Ora `setScissor` lo tocca solo se cambia, ed è spento
  quando contiene tutto il target. Lo stesso per il contatore fps, disegnato con `glClear` ritagliate.
- **Scene.** Ogni cambio di framebuffer è una scena, che rilegge e riscrive ogni tile di colore e Z. Erano circa 17: i disegni senza Z
  usavano un altro framebuffer, e ogni ombra (DATE) copiava il target. Ora i primi restano sul framebuffer dell'ultimo Z, e le ombre usano lo
  stencil (`stencilRole`: solo se il disegno DATE ha la stessa forma di uno dei disegni di sola alpha prima di lui, altrimenti la copia).
- **Seconda passata per l'alpha** su ogni disegno trasparente: la chiedeva la copia per DATE. Non serve più.
- **`discard`.** Quasi tutti i disegni hanno l'alpha test, che impedisce alla GPU di saltare i pixel nascosti. Il backend conosce l'alpha
  minima e massima dei vertici e della texture: un test che passa sempre si toglie, uno che non passa mai non disegna, una fusione con fattore 1
  è un disegno opaco. Per gli altri c'è un programma corto con il test.
- **Altezza dei target:** 576 righe (la distanza fra i buffer del gioco) invece di 1024.
- **Scritte:** alpha 255 sulla PS2 è un fattore 2, che il blender limita a 1 (scritte scure). Programma `kShortBright`, solo per il 2D.

| per immagine | 00.12 | 00.13 |
|---|---|---|
| scene GPU | circa 17 | 1 (più 1 per mostrarla) |
| passate dello scissor | circa 160 | 0 |
| seconde passate dell'alpha | una per disegno trasparente | 0 |

- **Verifica (PC, `gsReplay`, 2 gare e 2 menu, 180 immagini):** contro la 00.12, 0 pixel oltre 8 livelli nelle gare; contro la CPU uguale o meglio di
  prima in tutte e quattro. 12 piste con grafica corretta, `interpPairs=0`.
- **Vita3K** (disegno su CPU): la 00.13 va dal menu alla gara su Meteor Gorge.
- **Non verificato:** stencil e programmi nuovi su vitaGL non sono mai stati eseguiti (Vita3K disegna su CPU). Se le ombre fossero sbagliate:
  `PS2X_GS_STENCIL_DATE=0`; per i programmi `PS2X_GS_SHORT_SHADERS=0`.
- **Da guardare nel log:** `[gs-stats]` stampa ora `scenes`, `scissors`, `opaque`, `short`, `stencil`, `alpha passes`; `host held it` è l'attesa della GPU.


### Immagini in orario: scatti e ritardo dei comandi (patch `0046`, 26/12/2026)

**Log della 00.13 su Vita vera (Inferno Island):** 14-21 immagini al secondo (00.12: 7,5-11,5); la GPU non è più il limite
(`draw calls` circa 3 ms per vblank, lock 0,3). Restano 40-45 ms di EE per immagine più 5-15 ms di `ahead`. L'utente segnala
scatti, fisica instabile e comandi in ritardo di circa mezzo secondo. Cause trovate sul PC con `PS2X_SIM_SLOW`, tutte nel runtime:

- **Freno del tempo:** oltre 6 vblank per immagine l'orologio del gioco si fermava, ma il gioco mostra l'immagine nel suo
  interrupt di vblank: un'immagine da 120 ms ne diventava una da 300-400 seguita da tre cortissime. Ora 12 vblank.
- **Immagine mostrata tardi:** la GS la catturava con la prima primitiva dell'immagine dopo (mezza immagine di ritardo). Ora
  `EeScheduler::noteShown` la vede dopo l'interrupt che scrive DISPFB e il thread GS la prende subito (`ps2xGfx::showNow`).
- **Sonno durante il lavoro (`ahead`):** le ore reali dei vblank si sfasavano dall'orologio dell'EE dopo ogni vblank in ritardo.
- **Attesa del vblank a disegno finito:** se l'immagine è in ritardo (oltre 1,5 vblank) il vblank arriva subito dopo il FINISH,
  al massimo un periodo prima (`PS2X_EARLY_VBLANK=0`: mai). I successivi restano al loro posto: sempre 50 al secondo, e
  l'orologio T1 con cui il gioco si muove non viene toccato.
- **Vita:** l'host prende un'immagine nuova entro 2 ms invece che al refresh dopo, e legge i comandi ogni 2 ms.

`[ee-waits]` stampa anche l'immagine più lunga, quante superano 100 ms e il tempo dalla lettura del pad all'immagine pronta.

| simulazione sul PC, stessa lentezza | prima | dopo |
|---|---|---|
| immagini al secondo | 24-25 | 40-44 |
| dal pad all'immagine | 43 ms | 17-19 ms |

**Attenzione ai lucchetti:** `GS::showNow` prende `m_stateMutex`, non `m_backendLifetimeMutex`: l'host tiene il contesto GL
mentre chiede quest'ultimo, e la cattura vuole il contesto GL (con la prima versione la gara si bloccava).

**Prove della 00.14:** PC, 12 piste a velocità simile alla Vita con il PC carico: nessun blocco, orologio esatto (20,0 ms per
vblank), `ahead` 0; a velocità piena e nei filmati come la 00.13 (circa 49 e 30 immagini/s). Vita3K: dal menu alla gara su Meteor
Gorge (disegno su CPU). **Non verificato:** il guadagno sulla Vita vera, e lì la cattura immediata con vitaGL.

## Prossimi passi, in ordine
1. Pezzi generici della CPU da celosia (heap, memcpy NEON, thread sui core, flag, ordine caldo); presentazione
   direttamente dalla texture GS sulla Vita (oggi lettura e conversione CPU); primo avvio su Vita reale.
   Velocità della gara sul PC: backend GS su GPU (`PS2X_GS_GPU=1`, vedi «Backend GS su GPU»)
   e il costo per ciclo nei blocchi VU1;
   switch consigliati oggi: `PS2X_VU1_AOT=1 PS2X_GS_FINISH_SYNC=0 PS2X_GS_IDLE_US=500 PS2X_GS_THREADS=3`.
   Causa a monte delle texture dei piloti (oggi c'è un workaround).
2. Arrivare a giocare una gara intera sul PC host.
3. ~~PAL a 50 Hz corretto.~~ Fatto (`0034`).
4. Build Vita con il codice ricompilato e i flag di celosia (`docs/riferimento_celosia.md` §2), primo avvio su Vita
   reale, misure di memoria e velocità per thread. Se VU1/GIF/frontend GS dominano, programmi VU1 della gara come
   vertex shader (§5).
5. Funzioni calde riscritte a mano (`native/`), ognuna con un test differenziale contro l'originale.
6. Layer Vita sul modello di PMW2-vita: `cpu_placement` (CapUnlocker opzionale), profiler a campionamento,
   diario su `ux0:data/cnk/journal.txt`.

## Salvare una modifica al runtime (patch PS2Recomp)
`$S/fresh` è una copia di PS2Recomp con le patch applicate e un commit per patch.
In un'altra sessione si ricrea con `tools/fetch_ps2recomp.sh` in una cartella temporanea.
```
for f in $(diff -rq --exclude=.git --exclude=out --exclude=outvita --exclude=module third_party/PS2Recomp $S/fresh | awk '{print $2}'); do
  cp "$f" "$S/fresh/${f#third_party/PS2Recomp/}"; done
(cd $S/fresh && git add -A && git diff --cached > /home/user/CNK-Vita/patches/PS2Recomp/00NN-nome.patch && git commit -qm 00NN)
diff -rq --exclude=.git --exclude=out --exclude=outvita --exclude=module third_party/PS2Recomp $S/fresh   # deve stampare niente
```

## Switch di debug del runtime (variabili d'ambiente)
| Switch | Cosa fa |
|---|---|
| `PS2X_DEBUG_UI=0` | avvia senza il pannello del debugger |
| `PS2X_GS_GPU=1` | backend GS su OpenGL 3.3 (sul thread del gioco, contesto condiviso) |
| `PS2X_GS_STENCIL_DATE=0` | ombre (DATE) dalla copia del target invece che dallo stencil |
| `PS2X_GS_GPU_VITA=1` | con il backend GPU (runner o `gsReplay ... gpu`): profilo vitaGL, per provarlo sul PC (patch 0030) |
| `PS2X_GS_CENSUS=1` | censimento di stati, bersagli, texture e trasferimenti del GS (file `ps2x_census_go`) |
| `PS2X_GS_RECORD=<file>`, `PS2X_GS_RECORD_FRAMES=N` | registra i comandi GS (file `ps2x_gsrec_go`) per `gsReplay` |
| `PS2X_GS_FINISH_SYNC=0` | FINISH del GS senza attesa della coda del backend |
| `PS2X_GS_IDLE_US=N` | il thread GS aspetta N µs di coda vuota prima di rasterizzare il lotto (consigliato 500) |
| `PS2X_GS_THREADS=N`, `PS2X_GS_STATS=1` | thread di rasterizzazione; statistiche del GS software (`[gsstats]`) |
| `PS2X_EE_THREADS=1` | stato dei thread guest ogni 300 vsync |
| `PS2X_EE_TRACE`, `PS2X_IOP_TRACE`, `PS2X_CD_TRACE`, `PS2X_CD_TRACE_MAX`, `PS2X_DMA_TRACE` | trace di EE, IOP, letture disco, DMA |
| `PS2X_CALL_PROFILE` | conteggio delle funzioni chiamate |
| `PS2X_WATCH_CALLS=a,b` + `PS2X_WATCH_ARG=hex` + `PS2X_WATCH_STR=1` + `PS2X_WATCH_EVERY=N` | registra le chiamate a quelle funzioni (filtro su a0–a2, stringhe) |
| `PS2X_WATCH_WRITE=a,b` | registra chi scrive quegli indirizzi (per lo scratchpad usa `addr & 0x1FFFFFFF`, es. `10000bf8`) |
| `PS2X_WATCH_MEM`, `PS2X_WATCH_RA`, `PS2X_WATCH_QUIET=1` | parole extra, chiamate da un ra, dump compatto al crash |
| `PS2X_RAM_DUMP_AT=vsync`, `PS2X_RAM_DUMP_ON_FAULT=1` | dump di RAM e scratchpad (`ps2x_*ram.bin`, `ps2x_*spr.bin`) |
| `PS2X_PEEK=addr,...` | parole guest e conteggi DMA ogni 300 vsync |
| `PS2X_SPR_WATCH=off`, `PS2X_SPR_TRACE=N`, `PS2X_SPR_CHAIN_DUMP=N` | DMA dello scratchpad che cambiano un offset, intervalli `SADR`, tag delle catene |
| `PS2X_IGNORE_DI=1` | torna al vecchio comportamento (checkpoint anche dentro `DI`) |
| file `ps2x_dump_now` nella cartella di lavoro | il runtime scrive `ps2x_now_ram.bin`/`ps2x_now_spr.bin` e stampa `[sched-state]` (thread, Status, invocazioni, eventi), anche se le vsync sono ferme |
| `PS2X_VU1_STATS=1` | ogni 2000 microprogrammi VU1: quanti finiti, quanti fermati dal budget, cicli medi |
| `PS2X_VU1_FAST=1` | VU1: scritture VF/ACC subito, senza code di latenza (sperimentale) |
| `PS2X_VU1_AOT_EMIT=<dir>`, `PS2X_VU1_AOT_EMIT_MIN=N` | VU1: scrive i blocchi caldi come C++ |
| `PS2X_VU1_MODELS=0`/`=2` | VU1: modelli sempre dalla memoria VU; confronto dei due modi (`[vu1-models]`) |
| `PS2X_VU1_AOT=1`, `PS2X_VU1_AOT_VERIFY=1` | VU1: esegue i blocchi compilati; confronto con l'interprete |
| `PS2X_VU1_CODE_DUMP=1` | VU1: immagini del codice, punti d'ingresso e copertura (`ps2x_vu1cov.txt`) |
| `PS2X_PIPE_STATS=1`, `PS2X_GS_STATS` | statistiche VIF/XGKICK/GIF/primitive |
| `PS2X_XGKICK_DUMP=N`, `PS2X_XGKICK_SKIP=N` | dump dei pacchetti PATH1 |
| `PS2X_VU1_DUMP_AT=vsync`, `PS2X_VU1_DUMP_N` | dump di codice e dati VU1 |
| `PS2X_UNPACK_TRACE_FROM`, `PS2X_UNPACK_TRACE_MAXADDR`, `PS2X_CHAIN_TRACE_FROM` | unpack VIF e catene VIF1 |
| `PS2X_PRIM_FROM`/`PS2X_PRIM_N`, `PS2X_PRIM_FBP`, `PS2X_PRIM_BIG`, `PS2X_PRIM_TBP_LO/HI`, `PS2X_PRIM_AFTER`, `PS2X_GS_ZPASS`, `PS2X_PRMODE_TRACE`, `PS2X_TRX_TRACE(_FROM)` | trace del GS |
| `PS2X_VRAM_DUMP=N` | dump della VRAM |
| `PS2X_EE_THREADS=1`, `PS2X_TIMER_TRACE=1` | elenco dei thread guest, timer |
| `PS2X_REALTIME=0`, `PS2X_ASPECT=16:9` / `square` | niente recupero del tempo reale; aspetto dell'immagine |
| `PS2X_TEX_DUMP=<tbp>\|all` (+`PS2X_TEX_DUMP_EVERY`, file `ps2x_tex_dump_go`) | dump PPM/PGM delle texture campionate |
| `PS2X_PRIM_TBP`, `PS2X_PRIM_RECT="x0 y0 x1 y1"`, `PS2X_PRIM_FROM=file` (file `ps2x_prim_go`), `PS2X_PRIM_TINT`, `PS2X_PRIM_SKIP_FILE` | filtri del log `[gs:all]` delle primitive |
| `PS2X_PRMODE_TRACE=file` (file `ps2x_prmode_go`) | trace di PRMODE, tag GIF e A+D |
| `PS2X_TRX_HIST`, `PS2X_CLUT_TRACE` | istogramma degli upload, trace delle CLUT |
| `PS2X_XGKICK_SKIP=file` (file `ps2x_xgkick_go`), `PS2X_XGKICK_WATCH=<qw>`, `PS2X_XGKICK_REGS=<hex>` | pacchetti PATH1 filtrati, con dati VU |
| `PS2X_GIFPKT_RECT="x0 y0 x1 y1"` (file `ps2x_gifpkt_go`) | hexdump dei pacchetti GIF con vertici nel rettangolo |
| `PS2X_RAM_DUMP_AT=file` (file `ps2x_ram_go`), `PS2X_WATCH_WRITE_GO=1` (file `ps2x_watch_go`) | dump RAM e watch delle scritture avviati a comando |
- `PS2X_EARLY_VBLANK=0` niente vblank anticipato.
- `PS2X_NO_LATE_WAIT=0` aspetta sempre il vblank reale; `PS2X_PRESENT_ALL=1` presenta a ogni refresh (0: solo immagini nuove, anche
  su PC); `PS2X_VU1_SPLIT` 0/1, 3 controllo della sovrapposizione, 4 modello dei tempi (patch `0039`).

## Registro delle sessioni
Ogni agente aggiunge una riga quando chiude (data, agente, branch, cosa ha fatto, cosa resta aperto).

| Data | Agente | Branch | Fatto | Aperto |
|---|---|---|---|---|
| 14/12/2026 | Claude Code | `claude/tender-cori-3szcqf` | Front end funzionante (patch 0016), memory card, diagnostica (0017–0019), rispetto di `DI`/`EI`, causa del crash ristretta allo scratchpad, file di passaggio | Crash della gara: DMA `toSPR` a catena che azzera lo scratchpad |
| 14/12/2026 | Gemini | `agent/gemini-2026-12-14` | Patch `0020`: chiusi i 4 leak di `DI`/`EI` in `EeScheduler::run()`/`applyPendingPreemption()`, corretto `D_STADR` (`0x1000E060`), completati `toSPR`/`fromSPR` (chain, `TTE`, `QWC>0`, Ch9 senza `ASR`, `fromSPR` chain, interleave, VU) e stub `sceDmaSendI`/`sceDmaRecv`/`sceDmaRecvI`, arricchiti i trace SPR con `tadr`/`sadr`/`th`/`eie`. Verificato con unit test C++ in sandbox (senza disco) e round-trip `0001`–`0020` | Test sul PC host con `SLES_515.11` (Quick Race + eventuale `PS2X_SPR_CHAIN_DUMP=300 PS2X_SPR_WATCH=c00`); build e test su Vita reale |
| 14/12/2026 | Claude Code | `claude/tender-cori-3szcqf` | Provata la `0020` col gioco: bloccava l'avvio; patch `0021` (preemption permessa dentro gli handler, resta il blocco su `DI`). Con `0001`–`0021` la Quick Race arriva alla gara disegnata, senza il crash a `0x1ec674` | Gara ferma al semaforo (cronometro a `0:00.00`) |
| 15/12/2026 | Claude Code | `claude/tender-cori-3szcqf` | La gara «ferma al semaforo» è in realtà lentissima (~3 vsync/s): collo di bottiglia l'interprete VU1 accurato al ciclo. Patch `0022`: interpreti a `-O3`, commit delle pipeline VU1 in un passaggio (+55% in totale), DI solo per il thread in esecuzione, diagnostica `ps2x_dump_now`/`[sched-state]`/`PS2X_VU1_STATS` | VU1 veloce (fattore ~15-20 mancante); texture dei personaggi in gara |
| 15/12/2026 | Claude Code | `claude/tender-cori-3szcqf` | Patch `0023`: `PS2X_VU1_FAST` (solo +4%), dump del codice VU1 e copertura: ~11.400 istruzioni distinte, 4000 coprono il 98%. Piano della ricompilazione VU1 a blocchi | Ricompilatore VU1; texture dei personaggi in gara |
| 15/12/2026 | Claude Code | `claude/tender-cori-3szcqf` | Patch `0024`: ricompilatore VU1 a blocchi (emissione, registro, verifica). 1308 blocchi, 0 differenze su 8000 confronti, gara da 94 a 166 vsync in 30 s | Costo per ciclo nei blocchi e GS software; texture dei personaggi in gara |
| 15/12/2026 | Claude Code | `claude/tender-cori-3szcqf` | Texture dei piloti: causa ristretta alla capability «texture» (bit 10) spenta alla compilazione delle display list skinned; workaround con patch d'istruzione `0x41C3B0` (supporto `patch` in `postprocess_config.py`); patch `0026` con la diagnostica GS/GIF/VU1 | Causa a monte delle texture; velocità della gara |
| 15/12/2026 | Claude Code | `claude/tender-cori-3szcqf` | Patch `0025`: niente memset da 64 KiB per microprogramma/XGKICK, commit VU1 che salta le code vuote; 1911 blocchi. Gara a 184-191 vsync in 30 s | GS software (40% dell'attesa del gioco sul PC host); texture dei personaggi in gara |
| 15/12/2026 | Claude Code | `claude/tender-cori-3szcqf` | Patch `0027`: VU1 interpretata a zero in gara (1971 blocchi), profilo `perf`, GS: `PS2X_GS_FINISH_SYNC=0`, `PS2X_GS_IDLE_US`, bilineare SSE esatta, maschere di pagina; gara da 208 a 249-252 vsync in 30 s | GS su GPU; costo per ciclo VU1; texture dei piloti (causa a monte) |
| 15/12/2026 | Claude Code | `claude/tender-cori-3szcqf` | Patch `0028`: censimento GS, registrazione/riproduzione (`gsReplay`), backend GS su OpenGL v0: 99,7% delle primitive della gara su GPU, 1,5% di pixel diversi dal riferimento CPU | DATE su GPU, integrazione nel runner, GXM per la Vita |
| 15/12/2026 | Claude Code | `claude/tender-cori-3szcqf` | Patch `0029`: DATE su GPU, backend GPU nel runner (`PS2X_GS_GPU=1`): gara a 282 vsync in 30 s su llvmpipe contro 208 su CPU | Presentazione dalla texture, bordi/HUD, vitaGL per la Vita |
| 15/12/2026 | Claude Code | `claude/tender-cori-3szcqf` | Celosia (SotC su Vita con PS2Recomp) adottato come riferimento per il codice caldo: `docs/riferimento_celosia.md`; GS sulla Vita con vitaGL come il loro backend, non sceGxm diretto | Build Vita con i loro flag e misura per thread |
| 15/12/2026 | Claude Code | `claude/tender-cori-3szcqf` | Patch `0030`: profilo vitaGL del backend GS su GPU (blend in due passate, Z dal vertice, profondità solo GPU), shader CG; verificato sul PC con `gsReplay` (stesse differenze del percorso GPU) e compilato con VitaSDK | Strato host raylib su vitaGL, primo avvio su Vita |
| 15/12/2026 | Claude Code | `claude/tender-cori-3szcqf` | Patch `0031`: strato host Vita su vitaGL (raylib minimo, input, audio sceAudioOut), backend GS su GPU predefinito sulla Vita, lock GL condiviso; VPK compilato e gate passati, mai eseguito su Vita | Pezzi CPU da celosia, primo avvio su Vita |
| 24-25/12/2026 | Claude Code | `claude/tender-cori-3szcqf` | Patch `0032`-`0034`, `tools/ee_locals.py`: codice EE riscritto, VU1 veloce, thread di disegno, 50 Hz, orologio, causa delle texture corrotte e del blocco a inizio gara; VPK 00.03 | Prova su Vita reale |
| 25/12/2026 | Claude Code | `claude/tender-cori-3szcqf` | Patch `0035`: crash all'avvio della 00.03 trovato dal core dump, errore del compilatore ARM nei menu, cartella `disc/`; binario Vita provato in Vita3K; VPK 00.04 (parte su Vita reale, schermo viola) e 00.05 (shader corretto) | Prova della 00.05 su Vita reale |
| 25/12/2026 | Claude Code | `claude/tender-cori-3szcqf` | Patch `0036`: la 00.05 si ferma al primo disegno (viola = nessuna immagine dal GS); shader e thread di compilazione rifatti; VPK 00.06 da provare su Vita reale. |
| 25/12/2026 | Claude Code | `claude/tender-cori-3szcqf` | Patch `0037`, `tools/vu1_sections.py`: la 00.06 disegna su Vita ma è lentissima; VU1, UNPACK, texture e DMA più veloci, passo di gioco limitato | Alleggerire il thread EE, VPK 00.07 |
| 25/12/2026 | Claude Code | `claude/tender-cori-3szcqf` | Patch `0038`: IOP su un thread suo, dati del VIF1 e texture senza copie, contatore delle immagini vere | VPK 00.07 su Vita reale |
| 25/12/2026 | Claude Code | `claude/tender-cori-3szcqf` | Patch `0039`: dal log della 00.07 (6-9 fps in gara), meno attese su lock e vblank, avvio più veloce, misure del lock GL; VPK 00.08 | Riga `[gs-stats] gl` dal log della Vita reale |
| 26/12/2026 | Claude Code | `claude/tender-cori-3szcqf` | Patch `0040`, `0041`: collisioni riparate (funzioni C in doppia precisione), programmi VU1 comuni in nativo NEON, costi VU1/GS, orologio del gioco; VPK 00.09 | Log della Vita reale; cache della geometria statica; funzioni EE native |
| 26/12/2026 | Claude Code | `claude/tender-cori-3szcqf` | Patch `0042`: dal log della 00.09 il limite è la GPU; shader corti, pulizie di Z vere, alfa solo se letto; VPK 00.10 | Log della Vita reale; poi EE |
| 26/12/2026 | Claude Code | `claude/tender-cori-3szcqf` | Patch `0043`, `tools/ee_opt.py`: codice del gioco riscritto, circa -39% di cicli EE per chiamata grafica (qemu); VPK 00.11 | Log della Vita reale; VU1 e geometria statica |
| 26/12/2026 | Claude Code | `claude/tender-cori-3szcqf` | Patch `0044`, `tools/vu1_sections.py`: VU1 compilato e nativo su ogni pista, modelli dalla RAM; VPK 00.12 | Log della Vita reale; ridurre ancora l'EE |
| 26/12/2026 | Claude Code | `claude/tender-cori-3szcqf` | Patch `0045`: log reale della 00.12 (limite: GPU), una scena per immagine, niente scissor, ombre con lo stencil; VPK 00.13 | Log della Vita reale: `host held it`, `scenes` |
| 26/12/2026 | Claude Code | `claude/tender-cori-3szcqf` | Patch `0046`: log reale della 00.13 (14-21 fps), scatti e ritardo dei comandi; VPK 00.14 | Log della Vita con la 00.14; costo dell'EE |

## Cronologia delle patch PS2Recomp
- 0004 HLE di USBD e del volante Logitech; 0005 interrupt del GS; 0006–0007 profilo e watch; 0008 FINISH del GS;
  0010 `dispatchGuestBranch` con catene ricorsive; 0011 recupero del tempo reale e interrupt latched;
  0012–0013 watch con stringhe, limite al recupero, thread guest, nodata di `sceMpegGetPicture`;
  0014 pannello di debug nascosto; 0015 aspetto 4:3, riuso degli stack, `sceSdTransToIOP`;
  0016 allineamento di `LQ`/`SQ` a 16 byte e diagnostica del rendering; 0017 dump al crash; 0018 filtro `PS2X_WATCH_ARG`;
  0019 rispetto di `DI`/`EI` nello scheduler e trace dei DMA dello scratchpad;
  0020 chiusura completa dei leak `DI`/`EI` in `EeScheduler`, fix `D_STADR`, completamento DMA `toSPR`/`fromSPR` (chain/interleave/TTE/VU) e stub `sceDmaRecv*`/`sceDmaSendI`;
  0021 toglie il divieto di preemption dentro gli handler aggiunto dalla 0020 (bloccava l'avvio).
  0022 interpreti caldi a `-O3`, commit delle pipeline VU1 in un passaggio, DI solo per il thread in esecuzione, diagnostica di stallo e statistiche VU1.
  0023 modalità VU1 veloce sperimentale, dump del codice VU1 e copertura dinamica.
  0024 ricompilatore VU1 a blocchi (`PS2X_VU1_AOT_EMIT`, `PS2X_VU1_AOT`, `PS2X_VU1_AOT_VERIFY`).
  0025 VU1: reset di XGKICK senza azzerare il buffer, commit che salta le code vuote.
  0026 diagnostica di texture, primitive, tag GIF, PATH1 e dump a comando (file `ps2x_*_go`).
  0030 profilo vitaGL del backend GPU (`PS2X_GS_GPU_VITA=1`), variante Vita con shader CG.
  0031 strato host Vita su vitaGL (`platform/vita/raylib`), backend GPU e audio accesi sulla Vita.
  0029 DATE su GPU e backend GPU nel runner (`PS2X_GS_GPU=1`).
  0028 censimento GS, registratore e `gsReplay`, backend GS su OpenGL v0 (`GSGpuBackend`).
  0032 impostazioni CPU della Vita, memcpy NEON. 0033 VU1 veloce e percorsi caldi nativi.
  0034 thread di disegno, 50 Hz, orologio T1, interrupt DMA azzerati da `D_STAT`, `ps2EeCall`.
  0035 stack principale, cartella `disc/`, `-fno-split-wide-types`, zona morta, prove in Vita3K.
  0036 shader senza salti compilati all'avvio, lock di vitaGL non tenuto durante il vblank, righe `[step]` e `[alive]`.
  0038 IOP su un thread suo, VIF1 e texture letti sul posto, contatore delle immagini vere.
  0039 niente attese inutili quando si è in ritardo, solo immagini nuove allo schermo, indice del disco veloce, VU1 separata (spenta).
  0040 funzioni C in doppia precisione (collisioni), programmi VU1 comuni in nativo.
  0041 costi di VU1 e GS, orologio del gioco che recupera, lucchetto sulla finestra del PC.
  0042 programmi pixel corti, pulizie di Z come clear, secondo passaggio dell'alfa solo se serve.
  0043 chiamate del gioco e punti di controllo leggeri, accessi a gruppi, gruppi caldi a `-O2`.
  0044 VU1 indipendente dagli indirizzi (sezioni e programmi nativi trovati dal contenuto), modelli letti dalla RAM.
  0045 GPU: una scena per immagine, scissor solo se cambia, ombre con lo stencil, alpha test tolto dove passa sempre.
  0046 immagini in orario: niente freno a 6 vblank, cattura immediata, vblank anticipato, comandi letti ogni 2 ms.
  0037 VU1 a sezioni, UNPACK mascherati SIMD, texture per contenuto, DMA per riferimento, tempo del gioco trattenuto.
  0027 velocità della gara: lotti GS più grandi (`PS2X_GS_IDLE_US`), FINISH senza attesa, bilineare SSE, statistiche VU1.

### Dettaglio storico (dal vecchio README)

**Recompiles** `SLES_515.11` (23k functions, 0 recompiler errors) and **boots on a Linux host** through heap setup, C++ constructors, SIF RPC, IOP module loading (LIBSD real IRX; USBD and the Logitech wheel driver replaced by a no-device HLE, patch 0004) through the first disc reads (`POOLS.CSV`, `ASSETS.GFC`, `ASSETS.GOB`), loading the real pad, memory card and audio IRX modules (PADMAN, MCMAN, CRI ADX, SDRDRV, VVAA), and **draws the first screen** (legal notice). Patch 0005 adds the GS interrupt (CSR.VSINT on INTC 0), which the game's frame loop waits on. After the legal screen the frame loop now keeps running (thousands of frames, double-buffered at FBP 0/0x90): `tools/postprocess_config.py` drops 59 false-positive "self-modifying code" NOP patches from the analyzer (one of them, 0x424254, re-armed the GS-ready flag 0x649310 and its loss stalled the VIF1 queue after two frames); the Logitech wheel HLE answers port enumeration with "no more devices" (a zero reply looped forever); a GS FINISH raised while the previous one is still pending is held and raised after the guest clears CSR.FINISH (patch 0008). Patch 0010 fixes a runtime bug in `dispatchGuestBranch`: when a checkpoint unwound a recursive call chain, an outer call to the same function took the pending resume pc for a normal return and continued with the callee's stack frame (the game later returned to $ra = 0); five runs out of five now keep running. Patch 0011 lets the emulated clock catch up with the host clock when it falls behind (`PS2X_REALTIME=0` turns this off): the runtime charges guest code a small fixed cost per call, so while CNK spun in its boot loop polling its T1-based clock, its 4-second wait took about 35 s of wall time. The main loop now runs one iteration per vsync (60 per second, was about 12.5) and the boot state machine (`0x10A2B0`, state in `[0x750AE0]`) leaves state 0 after about 5 s, loads the memory card modules and reaches state 0xB. The same patch latches an INTC/DMAC cause raised while masked and delivers it when the cause is re-enabled, as the hardware does. State 0xB is the intro (`UI/INTRO*` data: logos, controller check, language select); it waits for input. Pressing X in the window (keyboard X = cross, Enter = Start; F1 hides the runtime debugger panel) gets past the intro: the game plays its FMVs from `VIDEO\` (CRI Sofdec: `INTRO\ALCHEMY.SFD` and the following movies) and then **draws its 3D scenes**. Three fixes got the movies playing: patch 0013 caps the realtime catch-up at 3x the executed cycles (an interrupt handler that cost more host time than a frame got a new VBLANK every slice and the interrupted loop never finished); CRI Sofdec feeds the IPU itself through DMA channel 4, so `config/code_regions.txt` now has `unstub sceMpeg`/`_sceMpeg`/`sceIpu` lines (read by `tools/postprocess_config.py`) and the game's own libmpeg runs on the runtime's emulated IPU instead of the HLE stubs; the HLE `sceMpegGetPicture` (still used by other games) now calls the registered nodata callback. Patch 0015 presents the picture at the TV's 4:3 aspect (the PS2 stretches its 512-pixel scan-out across the screen; `PS2X_ASPECT=16:9` or `square` override it), reuses the invocation stacks of deleted threads (CRI creates threads for every movie and the never-released 16 KiB stacks ran out after the `SEQ01` cutscene) and implements `sceSdTransToIOP`. The game now runs past the intro movies and the opening cutscene, loads the front end and scans the track preview movies (`VIDEO\TRACKS\*.SFD`) for 200+ s without stopping; Patch 0016 fixed the front end, which was drawn as flat colour panels: `LQ`/`SQ` (and `LQC2`/`SQC2`) ignore the low four address bits on the R5900, the runtime used the raw address, so the game's unaligned `LQ`+`QFSRV` load idiom shifted its matrices twice and every VU1 vertex collapsed to one point. The **front end now renders fully** (3D background, text, menus, track preview movies, character select), and the memory card save is created, saved and loaded. Starting a Quick Race shows the loading screen and then the main thread calls a null virtual method (`0x1ec674`): an object allocated by the pool allocator at `0x510530` gets its vtable from its class descriptor (`+0x60`), and that descriptor holds a scratchpad address instead of a vtable; the game runs on the Intrinsic Alchemy engine, the descriptor is the `igMetaObject` of `igGeometryAttr1_5` (a class loaded with the track data) and its instance vtable field holds `0x70000bf8`; this is under investigation (`PS2X_RAM_DUMP_ON_FAULT=1` dumps RAM and scratchpad at the first such fault, patch 0017). Debug switches: `PS2X_EE_TRACE`, `PS2X_IOP_TRACE`, `PS2X_CD_TRACE`, `PS2X_DMA_TRACE`, `PS2X_CALL_PROFILE` (patch 0006), `PS2X_WATCH_CALLS`/`PS2X_WATCH_MEM`/`PS2X_WATCH_RA`/`PS2X_WATCH_WRITE` (patch 0007), `PS2X_VRAM_DUMP=N` (patch 0008), `PS2X_WATCH_QUIET=1` with a crash dump of the last writes, calls and dispatches (patches 0009-0010), `PS2X_PIPE_STATS=1` (VIF codes, XGKICKs, GIF packets and primitive kicks per 300 vsyncs, plus VIF1/DMA registers), `PS2X_XGKICK_DUMP=N`/`PS2X_XGKICK_SKIP=N` (hex dump of PATH1 packets), `PS2X_WATCH_EVERY=N` (log every Nth watched call), `PS2X_TIMER_TRACE=1` (patch 0011), `PS2X_WATCH_STR=1` (print watched-call arguments that point at strings, patch 0012), `PS2X_EE_THREADS=1` (guest thread list every 300 vsyncs, patch 0013), `PS2X_DEBUG_UI=0` (start with the debugger panel hidden, patch 0014), `PS2X_PRMODE_TRACE`, `PS2X_TRX_TRACE`/`PS2X_TRX_TRACE_FROM` (GS image uploads), `PS2X_PRIM_FBP`, `PS2X_PRIM_FROM`/`PS2X_PRIM_N` (every primitive with its vertices from a vsync), `PS2X_PRIM_BIG`/`PS2X_PRIM_TBP_LO`/`PS2X_PRIM_TBP_HI`/`PS2X_PRIM_AFTER`, `PS2X_GS_ZPASS`, `PS2X_PEEK=addr,...` (guest words and per-channel DMA starts every 300 vsyncs), `PS2X_RAM_DUMP_AT=vsync`, `PS2X_VU1_DUMP_AT=vsync`/`PS2X_VU1_DUMP_N`, `PS2X_UNPACK_TRACE_FROM`/`PS2X_UNPACK_TRACE_MAXADDR`, `PS2X_CHAIN_TRACE_FROM`, `PS2X_CD_TRACE_MAX` (patch 0016), `PS2X_RAM_DUMP_ON_FAULT=1` (patch 0017), `PS2X_WATCH_ARG=hex` (log only watched calls whose a0, a1 or a2 equals the value, patch 0018)

