"""Calibración en seco de los tiempos del cDAQ (11-nov-2026). Solo LEE entradas; no enciende nada.
El panel debe haber soltado el cDAQ. Dos partes, las dos con el MISMO disparo de inicio (verdad conocida: los dos
módulos empiezan en el mismo instante y cuentan con el mismo reloj del chasis):

  1) REP arranques cortos: lo que el método ANTIGUO del panel (cada módulo sellado por su primera lectura, leyendo
     cada 0,1 s) habría puesto de desfase termopares − tensión. Da el retraso fijo y su dispersión.
  2) Una pasada larga: deriva del reloj del chasis frente al reloj del PC (time.time(), el que usa el panel), para
     cada módulo y con la tasa NOMINAL que usa el panel al sellar (98,0 S/s en termopares, no la real del driver).

Uso: python cdaq_calibrar_tiempos.py [REP = 16] [segundos por arranque = 8] [segundos de la pasada larga = 900]
Escribe el resultado también en JSON (última línea «JSON {...}»).
"""
import copy
import json
import os
import sys
import time
import types

import numpy as np

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))
import cdaq
import cdaq_modelo as M

REP = int(sys.argv[1]) if len(sys.argv) > 1 else 16
DUR = float(sys.argv[2]) if len(sys.argv) > 2 else 8.0
LARGO = float(sys.argv[3]) if len(sys.argv) > 3 else 900.0
cfg = cdaq.completar(copy.deepcopy(json.load(open(os.path.join(os.path.dirname(AQUI), "config.json"), encoding="utf-8"))["cdaq"]))
b = cdaq.BackendDAQmx()
K = b.K
tc, v = cdaq._canales_activos(cfg)
equipos, modulos = b._buscar(cfg, tc, v)
chasis = equipos[0]["nombre"]
NCAN = {"termopares": len(tc), "tensiones": len(v)}
drv = types.SimpleNamespace(Task=b.Task, constants=K)
NOMINAL = {r: float(cdaq.cfg_modelo(cfg, r)["tasa_S_s"]) for r in ("termopares", "tensiones")}   # lo que usa el panel


def arrancar():
    ts, real = {}, {}
    for rol in ("termopares", "tensiones"):
        mc = cdaq.cfg_modelo(cfg, rol)
        t = M.crear_tarea(drv, cdaq.NUMERO[rol], modulos[rol], chasis, mc)
        t.in_stream.input_buf_size = max(1000, int(mc["tasa_S_s"] * 30))
        ts[rol], real[rol] = t, float(t.timing.samp_clk_rate)
    ts["termopares"].control(K.TaskMode.TASK_RESERVE)
    ts["tensiones"].triggers.start_trigger.cfg_dig_edge_start_trig(f"/{chasis}/ai/StartTrigger")
    ts["tensiones"].start()
    time.sleep(0.2)
    ts["termopares"].start()
    return ts, real


def medir(ts, dur):
    """Como el panel: cada 0,1 s, primero termopares y luego tensión, pasando las muestras a tuplas (su coste real)."""
    n = {r: 0 for r in ts}
    reg = {r: [] for r in ts}
    fin = time.time() + dur
    while time.time() < fin:
        t_c = time.time()
        for r in ("termopares", "tensiones"):
            d = ts[r].read(number_of_samples_per_channel=K.READ_ALL_AVAILABLE, timeout=0.0)
            tl = time.time()
            if d and not isinstance(d[0], list):
                d = [d] if NCAN[r] == 1 else [[x] for x in d]
            k = len(d[0]) if d else 0
            if k:
                n[r] += k
                reg[r].append((tl, n[r]))
                _ = [[(tl, float(x), "") for x in fila] for fila in d]        # el trabajo que hace cdaq.leer
        time.sleep(max(0.0, 0.1 - (time.time() - t_c)))
    return reg


res = {"fecha": time.strftime("%Y-%m-%dT%H:%M:%S"), "nominal_S_s": NOMINAL}
try:
    # ------------------------------------------------------------ 1) retraso fijo del método antiguo
    difs = []
    for k in range(REP):
        ts, real = arrancar()
        try:
            reg = medir(ts, DUR)
        finally:
            for t in ts.values():
                t.close()
        # método antiguo: t0 de cada módulo = hora de su PRIMERA lectura − muestras/fs nominal
        t0 = {r: reg[r][0][0] - reg[r][0][1] / NOMINAL[r] for r in reg}
        difs.append((t0["termopares"] - t0["tensiones"]) * 1000)
        print(f"arranque {k + 1:2d}/{REP}: termopares − tensión (método antiguo) = {difs[-1]:+.1f} ms", flush=True)
        time.sleep(0.3)
    difs = np.array(difs)
    res["retraso_ms"] = {"n": len(difs), "media": float(difs.mean()), "desv": float(difs.std(ddof=1)), "min": float(difs.min()), "max": float(difs.max())}
    res["tasa_real_S_s"] = real
    print(f"RETRASO FIJO: media {difs.mean():+.1f} ms, desviación {difs.std(ddof=1):.1f} ms, de {difs.min():+.1f} a {difs.max():+.1f} ms ({len(difs)} arranques)")

    # ------------------------------------------------------------ 2) deriva del reloj del chasis frente al del PC
    print(f"pasada larga de {LARGO:.0f} s…", flush=True)
    ts, real = arrancar()
    try:
        reg = medir(ts, LARGO)
    finally:
        for t in ts.values():
            t.close()
    res["deriva"] = {}
    for r in reg:
        a = np.array(reg[r])
        e = a[:, 0] - a[:, 1] / NOMINAL[r]                       # t0 estimado en cada lectura, con la tasa del panel
        tt = a[:, 0] - a[0, 0]
        # envolvente inferior (la lectura con menos retraso de cada tramo de 30 s) y recta
        tramos = np.arange(0, tt[-1], 30.0)
        xs, ys = [], []
        for t0_ in tramos:
            s = (tt >= t0_) & (tt < t0_ + 30)
            if s.sum() > 20:
                j = np.argmin(e[s])
                xs.append(tt[s][j]); ys.append(e[s][j])
        p = np.polyfit(xs, ys, 1)
        resid = np.array(ys) - np.polyval(p, xs)
        ppm = -p[0] * 1e6                                        # e = cte − ε·t  ->  ε = −pendiente
        res["deriva"][r] = {"ppm": float(ppm), "residuo_ms": float(resid.std() * 1000), "puntos": len(xs),
                            "ppm_tasa_nominal_vs_real": float((real[r] / NOMINAL[r] - 1) * 1e6)}
        print(f"DERIVA {r}: el sello del panel se adelanta/atrasa {ppm:+.2f} ppm respecto al reloj del PC "
              f"({ppm * 3.6:+.2f} ms por hora); residuo {resid.std() * 1000:.2f} ms en {len(xs)} tramos; "
              f"tasa real {real[r]:.6f} S/s vs nominal {NOMINAL[r]:g} ({(real[r] / NOMINAL[r] - 1) * 1e6:+.2f} ppm)")
    res["deriva_relativa_ppm"] = res["deriva"]["termopares"]["ppm"] - res["deriva"]["tensiones"]["ppm"]
    print(f"DERIVA RELATIVA termopares − tensión: {res['deriva_relativa_ppm']:+.2f} ppm")
except Exception as ex:
    res["error"] = f"{type(ex).__name__}: {ex}"
    print("ERROR:", res["error"])
print("JSON " + json.dumps(res, ensure_ascii=False))
