"""Valida una configuracion de datalogger Roll: canales, SR, puntos (ventana), duracion.

Configura el osciloscopio, lee en bucle la ventana completa de cada canal,
empalma cada canal por separado (solape exacto) y al final alinea con un
STOP. Informa de huecos, ciclo, tiempos de lectura/proceso y margen.

Uso: python validar.py <canales 1,2> <SR> <puntos> <segundos>
"""
import sys
import time

import numpy as np
import pyvisa

CANALES = [int(c) for c in sys.argv[1].split(",")]
SR = float(sys.argv[2])
PUNTOS = int(float(sys.argv[3]))
DURACION = float(sys.argv[4])
K = 64

o = pyvisa.ResourceManager().open_resource("TCPIP::10.127.105.105::hislip0")
o.timeout = 120000
o.chunk_size = 8 * 1024 * 1024
w = PUNTOS / SR
o.write("*CLS;:FORMat:DATA INT,16;:FORMat:BORDer LSBFirst;:TRIGger:MODE AUTO;"
        ":TIMebase:ROLL:ENABle AUTO;:TIMebase:ROLL:MTIMe 0.5;"
        f":ACQuire:SRATe:MODE MAN;:ACQuire:SRATe {SR};:ACQuire:POINts:MODE MAN;"
        f":ACQuire:POINts {PUNTOS};:TIMebase:SCALe {w / 10};:RUN")
o.query("*OPC?")
sr = float(o.query("ACQuire:SRATe?"))
n = int(float(o.query("ACQuire:POINts?")))
roll = o.query("TIMebase:ROLL:STATe?").strip()
t0 = time.perf_counter()
while int(float(o.query(f"CHANnel{CANALES[0]}:DATA:HEADer?").split(",")[2])) < n:
    if time.perf_counter() - t0 > n / sr + 30:
        raise SystemExit("la ventana no se llena")
    time.sleep(0.1)


def leer(c):
    return o.query_binary_values(f"CHANnel{c}:DATA:VALues? 0,{n}", datatype="h",
                                 container=np.ndarray)


def empalme(prev, nuevo):
    """Posiciones de nuevo donde aparece prev[-K:] (filtrado progresivo, rapido)."""
    h = prev[-K:]
    cand = np.flatnonzero(nuevo[:len(nuevo) - K + 1] == h[0])
    for k in range(1, K):
        cand = cand[nuevo[cand + k] == h[k]]
        if len(cand) == 0:
            break
    return cand


ult, huecos, ambig, n_acum = {}, {c: 0 for c in CANALES}, {c: 0 for c in CANALES}, {}
t_lec, t_pro, ciclos = [], [], 0
t_ini = time.perf_counter()
while time.perf_counter() - t_ini < DURACION:
    for c in CANALES:
        a = time.perf_counter(); d = leer(c); b = time.perf_counter()
        if c in ult:
            pos = empalme(ult[c], d)
            if len(pos) == 0:
                huecos[c] += 1
                n_acum[c] += len(d)
            else:
                ambig[c] += len(pos) > 1
                n_acum[c] += len(d) - (pos[-1] + K)
        else:
            n_acum[c] = len(d)
        ult[c] = d
        t_lec.append(b - a); t_pro.append(time.perf_counter() - b)
    ciclos += 1
t_total = time.perf_counter() - t_ini
o.write("STOP"); o.query("*OPC?")
edad = {}
for c in CANALES:
    pos = empalme(ult[c], leer(c))
    edad[c] = (n - (pos[0] + K)) / sr if len(pos) == 1 else None

ciclo = t_total / ciclos
peor = max((e for e in edad.values() if e is not None), default=None)
ok = all(h == 0 for h in huecos.values()) and all(e is not None for e in edad.values())
print(f"{','.join(map(str, CANALES)):>8} SR={sr:>9g} pts={n:>9} W={n / sr:6.2f}s roll={roll} | "
      f"ciclo {ciclo:5.2f}s lect {np.mean(t_lec) * 1e3:5.0f}ms proc {np.mean(t_pro) * 1e3:4.0f}ms | "
      f"huecos {sum(huecos.values())} ambig {sum(ambig.values())} | "
      f"edad max al STOP {peor if peor is None else round(peor, 2)}s | margen W/ciclo {n / sr / ciclo:4.2f} | "
      f"{'OK' if ok else 'FALLA'}")
err = o.query("SYSTem:ERRor:ALL?").strip()
if not err.startswith("0"):
    print("  errores:", err)
o.close()
