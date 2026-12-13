"""Mide el coste de CHANnel:DATA:VALues? en modo Roll segun el tamano del registro.

Uso: python medir_lectura.py <SR> <puntos,puntos,...> [formato INT,16|INT,8|REAL,32]
"""
import sys
import time

import numpy as np
import pyvisa

SR = float(sys.argv[1])
PUNTOS = [int(float(p)) for p in sys.argv[2].split(",")]
FMT = sys.argv[3] if len(sys.argv) > 3 else "INT,16"
TIPO = {"INT,16": "h", "INT,8": "b", "REAL,32": "f"}[FMT]
REP = 4

o = pyvisa.ResourceManager().open_resource("TCPIP::10.127.105.105::hislip0")
o.timeout = 60000
o.chunk_size = 8 * 1024 * 1024
o.write(f"*CLS;:FORMat:DATA {FMT};:FORMat:BORDer LSBFirst;:TRIGger:MODE AUTO;"
        ":TIMebase:ROLL:ENABle AUTO;:TIMebase:ROLL:MTIMe 0.5;"
        ":ACQuire:SRATe:MODE MAN;:ACQuire:POINts:MODE MAN")


def rd(off, n):
    return o.query_binary_values(f"CHANnel1:DATA:VALues? {off},{n}", datatype=TIPO,
                                 container=np.ndarray)


print(f"SR={SR:g}  formato {FMT}")
print(f"{'puntos':>10} {'ventana_s':>9} {'roll':>4} {'total_ms':>9} {'1k_ms':>7} {'parado_ms':>9}")
for n in PUNTOS:
    w = n / SR
    o.write(f"ACQuire:SRATe {SR};:ACQuire:POINts {n};:TIMebase:SCALe {w / 10};:RUN")
    o.query("*OPC?")
    sr_real = float(o.query("ACQuire:SRATe?"))
    n_real = int(float(o.query("ACQuire:POINts?")))
    roll = o.query("TIMebase:ROLL:STATe?").strip()
    t0 = time.perf_counter()
    while int(float(o.query("CHANnel1:DATA:HEADer?").split(",")[2])) < n_real:
        if time.perf_counter() - t0 > w + 30:
            break
        time.sleep(0.1)
    tt, tk = [], []
    for _ in range(REP):
        t = time.perf_counter(); rd(0, n_real); tt.append(time.perf_counter() - t)
        t = time.perf_counter(); rd(n_real - 1000, 1000); tk.append(time.perf_counter() - t)
    o.write("STOP"); o.query("*OPC?")
    tp = []
    for _ in range(REP):
        t = time.perf_counter(); rd(0, n_real); tp.append(time.perf_counter() - t)
    flag = "" if (sr_real == SR and n_real == n) else f"  (real SR={sr_real:g}, pts={n_real})"
    print(f"{n_real:>10} {n_real / sr_real:>9.2f} {roll:>4} {np.median(tt) * 1e3:>9.0f} "
          f"{np.median(tk) * 1e3:>7.0f} {np.median(tp) * 1e3:>9.0f}{flag}")
print("Errores:", o.query("SYSTem:ERRor:ALL?").strip())
o.close()
