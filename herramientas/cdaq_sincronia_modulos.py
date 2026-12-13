"""Sonda con el cDAQ real (11-nov-2026): ¿cuánto se separan en el tiempo las muestras del NI 9213 (termopares) y del
NI 9201 (tensión) tal como las sella el panel? Solo LEE entradas; no enciende nada. El panel debe haber soltado el cDAQ.

El panel sella cada muestra con t0 + i/fs y estima t0 en la PRIMERA lectura (hora del PC al volver − muestras/fs):
supone que la última muestra leída se acaba de tomar. El error de esa suposición es el retraso con que el chasis
entrega los datos por USB en esa primera lectura, distinto en cada módulo.

  A) Como el panel (cada tarea arranca por su cuenta): para cada módulo, cuánto se equivoca la primera lectura
     frente a la mejor estimación posible (la lectura con menos retraso de todas: el retraso nunca es negativo).
  B) Las dos tareas con el MISMO disparo de inicio del chasis (la de tensión espera al StartTrigger de la de
     termopares): las dos empiezan en el mismo instante y cuentan con el mismo reloj, así que su t0 real es
     idéntico. Lo que difieran los t0 estimados por software ES el error de sincronía entre módulos.

Uso: python cdaq_sincronia_modulos.py [segundos por pasada = 12] [repeticiones de B = 4]
"""
import copy
import json
import os
import sys
import time
import types

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))
import cdaq
import cdaq_modelo as M

DUR = float(sys.argv[1]) if len(sys.argv) > 1 else 12.0
REP = int(sys.argv[2]) if len(sys.argv) > 2 else 4
cfg = cdaq.completar(copy.deepcopy(json.load(open(os.path.join(os.path.dirname(AQUI), "config.json"), encoding="utf-8"))["cdaq"]))
b = cdaq.BackendDAQmx()
K = b.K
tc, v = cdaq._canales_activos(cfg)
equipos, modulos = b._buscar(cfg, tc, v)
chasis = equipos[0]["nombre"]
NCAN = {"termopares": len(tc), "tensiones": len(v)}
drv =types.SimpleNamespace(Task=b.Task, constants=K)
print("equipos:", ", ".join(f"{e['rol']} {e['nombre']} ({e['producto']})" for e in equipos))


def crear():
    ts, fs = {}, {}
    for rol in ("termopares", "tensiones"):
        mc = cdaq.cfg_modelo(cfg, rol)
        t = M.crear_tarea(drv, cdaq.NUMERO[rol], modulos[rol], chasis, mc)
        t.in_stream.input_buf_size = max(1000, int(mc["tasa_S_s"] * 30))
        ts[rol], fs[rol] = t, float(t.timing.samp_clk_rate)
    return ts, fs


def medir(ts, fs, dur):
    """Lee las dos tareas cada 0,1 s como el panel. Devuelve por rol [(hora al volver la lectura, muestras acumuladas)]."""
    n = {r: 0 for r in ts}
    reg = {r: [] for r in ts}
    trozos = {r: [] for r in ts}
    fin = time.perf_counter() + dur
    while time.perf_counter() < fin:
        t_ciclo = time.perf_counter()
        for r, t in ts.items():
            d = t.read(number_of_samples_per_channel=K.READ_ALL_AVAILABLE, timeout=0.0)
            tl = time.perf_counter()
            if d and not isinstance(d[0], list):              # igual que cdaq.py: un canal -> lista plana
                d = [d] if NCAN[r] == 1 else [[x] for x in d]
            k = len(d[0]) if d else 0
            if k:
                n[r] += k
                reg[r].append((tl, n[r]))
                trozos[r].append(k)
        time.sleep(max(0.0, 0.1 - (time.perf_counter() - t_ciclo)))
    return reg, trozos


def t0s(reg, fs):
    """(t0 con la primera lectura, t0 con la lectura de menos retraso, lista de retrasos sobre el mejor)."""
    e = [tl - k / fs for tl, k in reg]
    return e[0], min(e), [x - min(e) for x in e]


def resumen(nombre, reg, trozos, fs):
    out = {}
    for r in reg:
        p, m, ret = t0s(reg[r], fs[r])
        ret_ms = sorted(x * 1000 for x in ret)
        out[r] = (p, m)
        print(f"  {r:11s} {fs[r]:12.4f} S/s | {len(reg[r])} lecturas, {reg[r][-1][1]} muestras | muestras por lectura: mín {min(trozos[r])} mediana {sorted(trozos[r])[len(trozos[r]) // 2]} máx {max(trozos[r])}"
              f" | retraso de entrega: mediana {ret_ms[len(ret_ms) // 2]:.1f} ms, máx {ret_ms[-1]:.1f} ms | ERROR de la 1.ª lectura (método del panel): {(p - m) * 1000:+.1f} ms")
    return out


try:
    # ---------------------------------------------------------------- A) como el panel
    print(f"\nA) Como el panel: cada tarea arranca por su cuenta ({DUR:.0f} s)")
    ts, fs = crear()
    try:
        for t in ts.values():
            t.start()
        reg, trozos = medir(ts, fs, DUR)
        resumen("A", reg, trozos, fs)
    finally:
        for t in ts.values():
            t.close()

    # ---------------------------------------------------------------- B) mismo disparo de inicio
    difs_panel, difs_mejor = [], []
    for k in range(REP):
        ts, fs = crear()
        try:
            ttc, tv = ts["termopares"], ts["tensiones"]
            ttc.control(K.TaskMode.TASK_RESERVE)
            try:
                term = ttc.triggers.start_trigger.term
            except Exception:
                term = f"/{chasis}/ai/StartTrigger"
            tv.triggers.start_trigger.cfg_dig_edge_start_trig(term)
            tv.start()                       # armada: espera al inicio de la de termopares
            time.sleep(0.3)
            ttc.start()                      # las dos empiezan en este instante (hardware)
            reg, trozos = medir(ts, fs, DUR)
            print(f"\nB{k + 1}) Mismo disparo de inicio ({term}): el t0 real de los dos módulos es el mismo")
            r = resumen("B", reg, trozos, fs)
            dp = (r["termopares"][0] - r["tensiones"][0]) * 1000
            dm = (r["termopares"][1] - r["tensiones"][1]) * 1000
            difs_panel.append(dp)
            difs_mejor.append(dm)
            print(f"  DESFASE termopares − tensión con el método del panel (1.ª lectura): {dp:+.1f} ms | con la lectura de menos retraso: {dm:+.1f} ms")
        finally:
            for t in ts.values():
                t.close()
        time.sleep(0.5)
    print("\nRESUMEN (hora de los termopares − hora de la tensión; positivo = los termopares salen sellados más tarde de lo real)")
    print("  método del panel (1.ª lectura): " + "  ".join(f"{x:+.1f}" for x in difs_panel) + " ms")
    print("  lectura de menos retraso:        " + "  ".join(f"{x:+.1f}" for x in difs_mejor) + " ms")
except Exception as e:
    print(f"ERROR: {type(e).__name__}: {e}")
    sys.exit(1)
