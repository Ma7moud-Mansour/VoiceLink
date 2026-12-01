"""Local cost lens. Re-run on the laptops used for the discussion."""
import csv
import os
import platform
from statistics import median

from cryptography.hazmat.primitives.asymmetric import rsa

from lab import synthetic_wav
from voice_protocol import LAYERS, RSA_BITS, RSA_EXPONENT, Session

if __name__=="__main__":
    wav = synthetic_wav("A")
    a = rsa.generate_private_key(public_exponent=RSA_EXPONENT, key_size=RSA_BITS)
    b = rsa.generate_private_key(public_exponent=RSA_EXPONENT, key_size=RSA_BITS)
    s = Session(os.urandom(32), os.urandom(16), b"A", a, b.public_key())
    r = Session(s.master, s.sid, b"B", b, a.public_key())
    values = {(op, name): [] for op in ("encrypt", "decrypt") for name in LAYERS}
    with open("cost_lens.csv","w",newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["system","trial","operation","layer","before_bytes","after_bytes","elapsed_ms"])
        for trial in range(1,11):
            packet,enc=s.seal(b"V",os.urandom(16),wav)
            _,_,restored,dec=r.open(packet)
            assert restored==wav
            for op,stats in [("encrypt",enc),("decrypt",dec)]:
                for name,before,after,ms in stats:
                    writer.writerow([platform.system(),trial,op,name,before,after,ms])
                    values[op, name].append(ms)
    for (op, name), times in values.items():
        print(op, name, round(median(times), 3), "ms median")
    print("WAV",len(wav),"bytes. Encrypted record",len(packet),"bytes.")
