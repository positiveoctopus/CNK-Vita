# Come passare il progetto a un altro agente IA (e tornare a Claude Code)

Il progetto vive tutto nel repository: codice, patch, stato e regole stanno in `HANDOFF.md` e `README.md`.
Qualsiasi agente che può leggere il repository riparte da lì. I file del gioco (`game/`) e il codice ricompilato
(`generated/`) non sono nel repository: chi riprende deve avere la propria copia del disco.

## A. Passare a un altro agente
1. Apri il repository `positiveoctopus/CNK-Vita` nell'agente (Codex, Cursor, Gemini CLI, un'altra sessione di Claude Code...).
   Ramo da cui partire: `claude/tender-cori-3szcqf`.
2. Incolla come **primo messaggio** il blocco qui sotto.

```text
Stai continuando il porting di Crash Nitro Kart (PS2 PAL SLES_515.11) su PlayStation Vita nel repository
positiveoctopus/CNK-Vita. Il metodo è la ricompilazione statica con PS2Recomp più un runtime PS2 portato su Vita.

PRIMA DI TOCCARE QUALSIASI FILE leggi per intero HANDOFF.md e README.md: contengono le regole, il setup,
lo stato, il crash aperto con tutte le prove già fatte e gli strumenti di debug.

Regole principali (le altre sono in HANDOFF.md):
- Rispondi in italiano chiaro e diretto.
- Mai file del gioco, codice ricompilato, dump o screenshot del gioco nel repository o nel VPK.
- Le modifiche a PS2Recomp (third_party/, ignorato da git) vanno salvate come patch numerate in patches/PS2Recomp/.
- Distingui sempre ciò che hai verificato sul PC host da ciò che è verificato su una Vita reale.
- Ogni VPK deve superare tools/check_vpk.py e tools/check_vpk_contents.py.
- Lavora su un tuo branch (per esempio agent/<nome>-<data>), fai commit e push spesso.
- Prima di chiudere aggiorna HANDOFF.md: sezione "Stato attuale", "Prossimi passi" e una riga nel
  "Registro delle sessioni" con data, agente, branch, cosa hai fatto e cosa resta aperto.

Primo compito: riprendi dal "Prossimo passo" del crash aperto descritto in HANDOFF.md.
```

## B. Tornare a lavorare con Claude Code
1. Assicurati che l'altro agente abbia fatto push e aggiornato il "Registro delle sessioni" in `HANDOFF.md`.
2. Apri una sessione di Claude Code sul repository `positiveoctopus/CNK-Vita` e incolla:

```text
Riprendi il porting di Crash Nitro Kart su Vita. Un altro agente ha lavorato sul branch <NOME-BRANCH>.
Leggi HANDOFF.md (in particolare il "Registro delle sessioni") e README.md, integra il lavoro di quel branch nel
tuo branch di sviluppo, verifica che le patch PS2Recomp si applichino ancora con tools/fetch_ps2recomp.sh,
poi continua dai "Prossimi passi". Rispondi in italiano.
```

Sostituisci `<NOME-BRANCH>` con il branch dell'altro agente. Se l'altro agente non ha fatto push, i suoi cambiamenti
non sono raggiungibili: fagli prima fare commit e push.

## Cosa serve a chi riprende, oltre al repository
- La copia del disco in `game/disc/` (vedi "Setup da zero" in `HANDOFF.md`).
- VitaSDK solo per la build Vita; per il lavoro attuale basta la build host Linux.
- Le cartelle di lavoro temporanee (dump, screenshot) non si trasferiscono: si rigenerano con gli switch di debug.
