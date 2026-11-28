"""Local cost lens. Re-run on the laptops used for the discussion."""
import csv
import os
import platform
from statistics import median
from voice_protocol import HEADER, LAYERS, Session
from test_voicelink import tone

if __name__=="__main__":
    wav=tone()
    s=Session(os.urandom(32),os.urandom(16),b"A")
    r=Session(s.master,s.sid,b"B")
    values={name:[] for name in LAYERS}
    with open("cost_lens.csv","w",newline="") as f:
        writer=csv.writer(f)
        writer.writerow(["system","trial","operation","layer","before_bytes","after_bytes","elapsed_ms"])
        for trial in range(1,11):
            packet,enc=s.seal(b"V",os.urandom(16),wav)
            _,_,restored,dec=r.open(packet)
            assert restored==wav
            for op,stats in [("encrypt",enc),("decrypt",dec)]:
                for name,before,after,ms in stats:
                    writer.writerow([platform.system(),trial,op,name,before,after,ms])
                    if op=="encrypt": values[name].append(ms)
    for name,vals in values.items(): print(name,round(median(vals),3),"ms median")
    print("WAV",len(wav),"bytes. Encrypted record",len(packet),"bytes.")
