# vu1_programs.py LOG DIR: distinct VU1 microprograms (static reachability from each entry until the E bit).
# LOG is a runtime log with PS2X_VU1_CODE_DUMP=1; DIR holds its ps2x_vu1code_*.bin dumps (game data: never commit them).
# CNK's entries end in JR/JALR into code chosen at run time, so use ps2x_vu1cov.txt for real coverage.
import re,struct,sys,hashlib,collections
log,d=sys.argv[1],sys.argv[2]
entries=sorted(set(re.findall(r"\[vu1-entry\] image=([0-9a-f]+) start=0x([0-9a-f]+)",open(log,errors='replace').read())))
BR={0x20:'B',0x21:'BAL',0x24:'JR',0x25:'JALR',0x28:'IBEQ',0x29:'IBNE',0x2C:'IBLTZ',0x2D:'IBGTZ',0x2E:'IBLEZ',0x2F:'IBGEZ'}
progs=collections.defaultdict(list); unknown=0
for img,start in entries:
    try: code=open(f"{d}/ps2x_vu1code_{img}.bin",'rb').read()
    except FileNotFoundError: unknown+=1; continue
    start=int(start,16); seen=set(); work=[start]; indirect=False
    while work:
        pc=work.pop()
        while 0<=pc<len(code) and pc not in seen:
            seen.add(pc)
            lower,upper=struct.unpack_from('<II',code,pc)
            ebit=(upper>>30)&1; ibit=(upper>>31)&1
            op=(lower>>25)&0x7f
            nxt=pc+8
            if not ibit and op in BR:
                imm=lower&0x7ff
                if imm&0x400: imm-=0x800
                if op in (0x24,0x25): indirect=True
                else: work.append(nxt+imm*8)
                seen.add(nxt)  # delay slot
                if op in (0x20,0x21,0x24,0x25):
                    if op==0x21 or op==0x25: work.append(nxt+8)  # return point
                    break
                pc=nxt+8; continue
            if ebit: seen.add(nxt); break
            pc=nxt
    h=hashlib.sha1(b''.join(code[p:p+8] for p in sorted(seen))+start.to_bytes(4,'little')).hexdigest()[:12]
    progs[h].append((img,start,len(seen),indirect))
print("entries",len(entries),"missing images",unknown,"distinct programs",len(progs))
tot=0
for h,v in sorted(progs.items(),key=lambda kv:-kv[1][0][2]):
    tot+=v[0][2]
    print(h,"start=%#x pairs=%d indirect=%s uses=%d"%(v[0][1],v[0][2],v[0][3],len(v)))
print("total pairs",tot)
