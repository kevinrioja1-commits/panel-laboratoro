"""Sonda con el cDAQ real (11-nov-2026), 3.ª parte. Solo LEE; no enciende nada.

Para saber si los ~74 ms de retraso del NI 9213 son ANTES de tomar la muestra o DESPUÉS: se le pide un reloj de
muestreo mucho más rápido de lo que convierte (1000 S/s). El módulo no puede convertir a ese ritmo: el chasis
devuelve en cada golpe de reloj la última conversión terminada, así que el valor se REPITE hasta que hay una
nueva. Los índices donde el valor cambia dicen, con 1 ms de resolución y en el reloj común del chasis, cuándo
termina cada conversión y cuándo llega la primera. Las dos tareas comparten el disparo de inicio.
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

FS_TC = float(sys.argv[1]) if len(sys.argv) > 1 else 1000.0
DUR = float(sys.argv[2]) if len(sys.argv) > 2 else 3.0          # segundos por pasada
PASADAS = int(sys.argv[3]) if len(sys.argv) > 3 else 3
cfg = cdaq.completar(copy.deepcopy(json.load(open(os.path.join(os.path.dirname(AQUI), "config.json"), encoding="utf-8"))["cdaq"]))
b = cdaq.BackendDAQmx()
K = b.K
tc, v = cdaq._canales_activos(cfg)
equipos, modulos = b._buscar(cfg, tc, v)
chasis = equipos[0]["nombre"]
drv = types.SimpleNamespace(Task=b.Task, constants=K)

for pasada in range(PASADAS):
    ts = {}
    try:
        for rol in ("termopares", "tensiones"):
            ts[rol] = M.crear_tarea(drv, cdaq.NUMERO[rol], modulos[rol], chasis, cdaq.cfg_modelo(cfg, rol))
        ttc, tv = ts["termopares"], ts["tensiones"]
        ttc.timing.cfg_samp_clk_timing(FS_TC, sample_mode=K.AcquisitionType.CONTINUOUS, samps_per_chan=int(FS_TC * 10))
        ttc.in_stream.input_buf_size = int(FS_TC * 20)
        tv.in_stream.input_buf_size = 6_000_000
        ttc.control(K.TaskMode.TASK_RESERVE)
        fs_tc, fs_v = float(ttc.timing.samp_clk_rate), float(tv.timing.samp_clk_rate)
        tv.triggers.start_trigger.cfg_dig_edge_start_trig(f"/{chasis}/ai/StartTrigger")
        tv.start()
        time.sleep(0.3)
        ttc.start()
        n = {"termopares": 0, "tensiones": 0}
        e = {"termopares": [], "tensiones": []}
        datos = []
        fin = time.perf_counter() + DUR
        while time.perf_counter() < fin:
            for r, t in ts.items():
                d = t.read(number_of_samples_per_channel=K.READ_ALL_AVAILABLE, timeout=0.0)
                tl = time.perf_counter()
                if d and not isinstance(d[0], list):
                    d = [d] if (len(tc) if r == "termopares" else len(v)) == 1 else [[x] for x in d]
                k = len(d[0]) if d else 0
                if k:
                    n[r] += k
                    e[r].append(tl - n[r] / (fs_tc if r == "termopares" else fs_v))
                    if r == "termopares":
                        datos.append(np.array(d))
            time.sleep(0.002)
        x = np.concatenate(datos, axis=1)                    # canales × muestras
        cambios = np.flatnonzero(np.any(np.diff(x, axis=1) != 0, axis=0)) + 1
        t0v, t0tc = min(e["tensiones"]), min(e["termopares"])
        per = np.diff(cambios) / fs_tc * 1000
        iguales = int(np.sum(np.all(np.diff(x, axis=1) == 0, axis=0)))      # muestra idéntica a la anterior en TODOS los canales
        por_canal = [int(np.sum(np.diff(x[c]) == 0)) for c in range(x.shape[0])]
        print(f"   REPETIDAS: {iguales} de {x.shape[1] - 1} muestras son idénticas a la anterior en los {x.shape[0]} canales a la vez "
              f"(por canal suelto: {por_canal}) | contadas {n['termopares']} de termopares y {n['tensiones']} de tensión: "
              f"tensión − termopares × {fs_v / fs_tc:.6f} = {n['tensiones'] - n['termopares'] * fs_v / fs_tc:.0f} muestras de tensión "
              f"({(n['tensiones'] / fs_v - n['termopares'] / fs_tc) * 1000:.1f} ms)")
        print(f"pasada {pasada + 1}: reloj de termopares {fs_tc:.6f} S/s, {x.shape[1]} muestras en {DUR:g} s"
              f" | 1.ª muestra de termopares en el PC {1000 * (t0tc - t0v):+.1f} ms respecto a la de tensión")
        print(f"   el valor cambia en los índices (ms desde el inicio común): {' '.join(f'{c / fs_tc * 1000:.0f}' for c in cambios[:14])} ..."
              f" | periodo entre conversiones: mediana {np.median(per):.2f} ms (mín {per.min():.0f}, máx {per.max():.0f}) -> {1000 / np.median(per):.1f} conversiones/s")
        print(f"   primeras 12 muestras del canal 0: {np.round(x[0, :12], 3).tolist()}")
    except Exception as ex:
        print(f"pasada {pasada + 1}: ERROR {type(ex).__name__}: {str(ex)[:500]}")
    finally:
        for t in ts.values():
            try:
                t.close()
            except Exception:
                pass
    time.sleep(0.5)
