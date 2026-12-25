# Codice caldo: le regole prese da celosia

Questo file è il riferimento per ogni lavoro sulle prestazioni del porting (codice caldo, build Vita, GS sulla GPU, thread).
Le regole vengono da [celosia](https://github.com/HenryKun55/celosia), letto al commit `6904e0f` del 3/12/2026.

Celosia porta **Shadow of the Colossus** su Vita con la stessa pipeline di CNK:
- ricompilazione statica con PS2Recomp;
- runtime PS2 portato su Vita;
- vitaGL per la grafica.

Rispetto a noi ha già misure prese **su una Vita reale**. È GPL-3.0 come PS2Recomp: se ne prendiamo codice, lo mettiamo
nelle patch di `patches/PS2Recomp/` e citiamo l'origine nel messaggio di commit e nell'intestazione del file.

Le loro misure valgono per il loro gioco. Per CNK sono **ipotesi da misurare**, non previsioni. Dove una regola è già
verificata da loro sulla console lo diciamo; per CNK niente di tutto questo è stato ancora misurato su una Vita.

Documenti di celosia da leggere prima di cambiare qualcosa di caldo:

| documento | cosa contiene |
|---|---|
| `docs/vita_perf_guide.md` | CPU, cache, memoria, thread e vitaGL della Vita, con il livello di fiducia di ogni dato |
| `docs/console_profile_2026-11-20.md` | dove va il thread del gioco sulla console, per funzione e per sottosistema |
| `docs/arch_plan.md` | perché le riscritture esatte funzione per funzione non bastano, e quali leve scalano |
| `docs/vu1_gpu_path.md`, `docs/vu1_fast_recompiler.md` | perché VIF, VU1, GIF e GS emulati sono troppo lenti sulla Vita, e come li hanno saltati |
| `PS2Recomp/ps2xRuntime/src/lib/gs/gs_hw_backend.cpp` | backend GS su GPU che gira anche su vitaGL (shader CG) |
| `PS2Recomp/ps2xRuntime/src/lib/ps2_vita_runtime.cpp`, `platform/vita/` | heap, stack, clock, thread, wrap di memcpy, patch di vitaGL |

## 1. Cosa hanno misurato sulla console

Tutti questi dati sono di celosia e verificati sulla loro console:
- Cortex-A9 r2p10 a 444 MHz, bus 222 MHz.
- **Il prefetcher hardware dei dati è spento** (ACTLR `0x149`) e un'app non può accenderlo. L'unico prefetch possibile è
  quello software (`__builtin_prefetch`, cioè l'istruzione PLD).
- L1 da 32 KB per le istruzioni e 32 KB per i dati, righe da 32 byte, sostituzione round-robin; L2 da 2 MB condivisa da
  tutti i core.
- **Circa il 42% dei cicli del thread del gioco sono attese di cache**: 7,4 ms per le istruzioni e 9,8 ms per i dati, su
  40,8 ms di frame.
- Il TLB non è un problema: tutte le zone calde sono già mappate a sezioni da 1 MB. Non vanno spesi altri giri sul TLB.
- Vita3K non ha cache, quindi premia il togliere istruzioni. La console premia il togliere **righe di cache distinte
  eseguite**. Una scelta presa solo in Vita3K (per esempio `-O3`) va ricontrollata sulla console.

## 2. Regole per il codice caldo

1. **Il costo sono i byte di codice eseguiti per frame, non il numero di istruzioni.** Una funzione nativa compatta che
   sostituisce molte funzioni ricompilate vince due volte: meno istruzioni e meno righe di cache. Diagnostica, log e
   controlli dentro una funzione calda costano righe di cache anche quando non vengono eseguiti: vanno in funzioni
   `__attribute__((cold, noinline))`. GCC non sa separare da solo il codice caldo da quello freddo su ARM:
   `-freorder-blocks-and-partition` non è supportato (verificato da loro).
2. **Flag di build sulla Vita**:
   - per tutto: `-mcpu=cortex-a9 -mfpu=neon -mfloat-abi=hard -mthumb`;
   - codice del gioco ricompilato a `-O2` (oppure `-Os`);
   - runtime e funzioni native a `-O3` (scelta presa su Vita3K: da confrontare con `-O2` sulla console);
   - `-ffunction-sections` con un file d'ordine `--section-ordering-file` che mette all'inizio di `.text` le funzioni calde
     prese da un profilo della console, da rigenerare dopo ogni grosso blocco di funzioni native;
   - PGO (`-fprofile-use`) da riaddestrare dopo ogni giro di riscritture;
   - LTO non ha dato niente a loro.
   Per l'ordine delle funzioni c'è `scripts/vita_hot_order.py` nella skill vita-port.
3. **Ogni passata per frame su record sparsi nella RAM del PS2** ottiene una di queste due cose:
   - una copia compatta in un array del programma, con i campi caldi per primi e allineati a 32 byte, indici a 16/32 bit
     invece dei puntatori del PS2;
   - oppure `__builtin_prefetch` uno o due record più avanti.
   Una DRAM a circa 100 ns costa circa 45 cicli che nessuno nasconde al posto nostro.
4. **NEON**:
   - tutto il calcolo in NEON oppure tutto in registri interi: spostare valori da NEON ai registri interi blocca la pipeline;
   - niente confronti float seguiti da un salto per ogni elemento: usare `vbsl`/select;
   - niente `-ffast-math` globale sulle parti che devono restare esatte;
   - il flush-to-zero è vicino al comportamento di VU e FPU del PS2, ma va misurato prima di contarci.
5. **memcpy, memmove e memset**:
   - le copie piccole (fino a 512 byte) inline in NEON;
   - quelle grandi verso `sceClibMemcpy`/`sceClibMemset` (celosia usa `-Wl,--wrap=...`; qui le nostre `memcpy`/`memmove`/`memset` sono definite direttamente in `ps2_vita_runtime.cpp`)
     (fanno così sia celosia sia gtasa_vita).
6. **Le copie di DMA e scratchpad non sono gratis** (a loro costano 0,8-1,3 ms a frame): leggere i dati sul posto quando
   una funzione nativa può farlo.
7. **Il clock**: 444 MHz all'avvio (`scePowerSetArmClockFrequency(444)`, bus 222, GPU 222, xbar 166). 500 MHz valgono circa
   il 7% e non l'11%, perché il tempo in DRAM non scala.

## 3. Thread e core

L'app ha 3 core (0-2); il 4° si sblocca solo con CapUnlocker, come opzione disattivabile.

Disposizione di celosia, verificata sulla loro console:
- il thread del gioco **da solo sul core 0** (maschera `0x10000`);
- il render thread sul core 2 (`0x40000`);
- tutti gli altri thread sui core 1-2 (`0x60000`);
- il garbage collector di vitaGL fuori dal core 0 (`vglSetupGarbageCollector`).

Le consegne tra thread vanno fatte poche volte per frame, con blocchi grandi:
- `LwMutex`/`LwCond` costano poco quando nessuno li contende;
- semafori ed event flag sono chiamate al kernel;
- niente attese attive su un flag condiviso, con soli 3 core.

Per CNK questo significa: il GameThread sul core 0, il GS e il render sul core 2, i worker VU1 e l'audio sui core 1-2.
La disposizione va scritta e verificata con un censimento dei thread (`assets/cpu_placement.*` della skill), non lasciata
allo scheduler.

## 4. Il GS sulla Vita: vitaGL, come fa celosia

Celosia disegna il GS su vitaGL (`gs_hw_backend.cpp`, ramo `PS2X_GS_HW_VITA`). Le scelte per adattare il nostro
backend (`gs_gpu_backend.cpp`, oggi GL 3.3) sono queste:

- **shader CG**, compilati da vitaGL con `libshacccg.suprx` (fornito dall'utente) e salvati nella cache degli shader
  (`HAVE_SHADER_CACHE=1`). Si può mettere nel VPK una cache iniziale generata da un'esecuzione in Vita3K;
- **profondità dal vertice**: z nella posizione, con `glDepthRange(-1, 1)`; niente `gl_FragDepth`;
- **niente dual-source blending**: il fattore FIX esce come alfa del frammento (`uBlendFix`), poi si usa il blending
  normale di GL;
- **un solo stato GL per tutti i thread**: il thread host e quello del GS si danno il turno con un mutex ricorsivo;
- **niente texture di profondità, niente fence, niente colore costante di blend**;
- **vitaGL compilato da sorgente** al commit `464876a` con
  `NO_DEBUG=1 STORE_DEPTH_STENCIL=1 NO_SPLASHSCREEN=1 HAVE_VERTEX_LAYOUT_CACHE=1 HAVE_SHADER_CACHE=1`. Il loro
  `celosia.patch` contiene anche altre correzioni.

Il costo di vitaGL per celosia è il render thread: circa 20 ms di CPU per 1300-2000 draw a frame. La maggior parte del
tempo va in costi per chiamata (`sceGxmDraw`, copia delle uniform, `SetVertexStream`). CNK in gara ne fa circa 100,
quindi vitaGL va bene. Questa scelta **sostituisce** l'idea precedente di un backend sceGxm diretto: vitaGL è già
provato con PS2Recomp sulla Vita.

Il punto da risolvere per CNK è il DATE (le ombre), che oggi copia il bersaglio in una texture prima di ogni batch.
Sotto vitaGL va provata la stessa copia, oppure la via di celosia per le fusioni che dipendono dal framebuffer
(`uExactBlend`, copia dell'area del bersaglio): non abbiamo ancora controllato come la gestiscono sulla Vita.
Da decidere con una registrazione della gara.

## 5. La lezione più importante: gli strati emulati non bastano

Celosia ha misurato in Vita3K a velocità Vita che ogni programma VU1 attraversa troppi strati:
- unpack VIF parola per parola;
- preparazione dell'interprete VU1;
- XGKICK;
- decoder GIF registro per registro;
- frontend GS con uno stato completo per ogni triangolo.

Ogni ottimizzazione locale dava il 5-20%; per arrivare a 30 fps serviva circa 50 volte meno. La loro soluzione è stata:
1. i cicli VU1 noti sono diventati **un vertex shader** (`docs/vu1_gpu_path.md`);
2. il batch di vertici e la matrice vanno direttamente al backend come un solo draw;
3. i batch consecutivi con lo stesso stato vengono uniti.

Alla fine hanno un renderer nativo che legge i modelli del gioco.

Per CNK, nell'ordine:
1. Prima build Vita **misurata**: quanto costano il GameThread, i blocchi VU1 AOT, il GIF e il frontend GS.
2. Se VU1, GIF e frontend dominano, cosa molto probabile secondo i dati di celosia: i programmi VU1 della gara (pochi; si
   vedono nel censimento dei blocchi AOT) diventano batch disegnati da un vertex shader, sul modello di `vu1_gpu_path.md`.
3. Le funzioni calde del gioco vanno riscritte native con le regole della sezione 2, scelte da un profilo a campionamento
   **sulla console** (il loro `prof129`). Il profilo del PC host non basta.

## 6. Come misurare

Le regole sono quelle di celosia e della skill vita-port (`references/measurement.md`):
- ogni affermazione sulle prestazioni dice dove è stata misurata (PC host, Vita3K o console) e in quali condizioni (scena,
  durata, switch);
- Vita3K serve per la struttura (immagini, numero di draw), non per tempi di 1-2 ms;
- sulla console: tempo per frame di ogni thread, contatori PMU per thread se disponibili (refill I/D, attese), profilo a
  campionamento del thread del gioco;
- prima e dopo ogni cambiamento, con lo stesso percorso.
