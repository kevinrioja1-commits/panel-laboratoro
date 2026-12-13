"""Sonda con el cDAQ real (11-nov-2026), continuación de cdaq_sincronia_modulos.py. Solo LEE; no enciende nada.

Con el mismo disparo de inicio, los datos del NI 9213 llegan al PC ~74 ms más tarde que los del NI 9201. Falta saber
POR QUÉ: (a) el primer reloj de muestreo de los termopares sale ~74 ms después del inicio (entonces la hora que pone
el panel es CORRECTA), o (b) sale al instante y lo que tarda es la conversión/entrega (entonces el panel sella los
termopares ~74 ms TARDE). Se mide en HARDWARE con un contador del propio chasis: tiempo entre el disparo de inicio
y el primer flanco del reloj de muestreo de cada tarea (medida «separación entre dos flancos»).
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
import nidaqmx
from nidaqmx.constants import Edge, TimeUnits

cfg = cdaq.completar(copy.deepcopy(json.load(open(os.path.join(os.path.dirname(AQUI), "config.json"), encoding="utf-8"))["cdaq"]))
b = cdaq.BackendDAQmx()
K = b.K
tc, v = cdaq._canales_activos(cfg)
equipos, modulos = b._buscar(cfg, tc, v)
chasis = equipos[0]["nombre"]
drv = types.SimpleNamespace(Task=b.Task, constants=K)
dev = nidaqmx.system.Device(chasis)
ctrs = list(dev.ci_physical_chans.channel_names) or [f"{chasis}/_ctr{i}" for i in range(4)]   # los del chasis no se listan
print("contadores del chasis:", ctrs)


def separacion(ctr, primero, segundo):
    t = nidaqmx.Task()
    ch = t.ci_channels.add_ci_two_edge_sep_chan(ctr, min_val=1e-7, max_val=5.0, units=TimeUnits.SECONDS,
                                                first_edge=Edge.RISING, second_edge=Edge.RISING)
    ch.ci_two_edge_sep_first_term = primero
    ch.ci_two_edge_sep_second_term = segundo
    return t


for k in range(3):
    ts = {}
    cont = []
    try:
        for rol in ("termopares", "tensiones"):
            ts[rol] = M.crear_tarea(drv, cdaq.NUMERO[rol], modulos[rol], chasis, cdaq.cfg_modelo(cfg, rol))
        ttc, tv = ts["termopares"], ts["tensiones"]
        ttc.control(K.TaskMode.TASK_RESERVE)
        tv.triggers.start_trigger.cfg_dig_edge_start_trig(f"/{chasis}/ai/StartTrigger")
        tv.control(K.TaskMode.TASK_RESERVE)
        # contador 0: inicio -> 1.er reloj de muestreo de los termopares; contador 1: inicio -> 1.er reloj de la tensión
        c0 = separacion(ctrs[0], f"/{chasis}/ai/StartTrigger", f"/{chasis}/ai/SampleClock")
        c1 = separacion(ctrs[1], f"/{chasis}/ai/StartTrigger", f"/{chasis}/te0/SampleClock")
        cont = [c0, c1]
        c0.start(); c1.start()
        tv.start()
        time.sleep(0.3)
        t_ini = time.perf_counter()
        ttc.start()
        def leer(c):
            try:
                return c.read(timeout=2.0)
            except Exception as ex:
                return float("nan")
        d1 = leer(c1)
        d0 = leer(c0)
        # cuándo llega al PC la primera muestra de cada módulo
        lleg = {}
        fin = time.perf_counter() + 2.0
        while time.perf_counter() < fin and len(lleg) < 2:
            for r, t in ts.items():
                if r not in lleg and t.in_stream.avail_samp_per_chan > 0:
                    lleg[r] = time.perf_counter() - t_ini
        print(f"pasada {k + 1}: inicio -> 1.er reloj de muestreo: termopares {d0 * 1000:.3f} ms | tensión {d1 * 1000:.4f} ms"
              f" || 1.ª muestra en el PC tras la orden de inicio: termopares {lleg.get('termopares', float('nan')) * 1000:.1f} ms | tensión {lleg.get('tensiones', float('nan')) * 1000:.1f} ms")
    except Exception as e:
        print(f"pasada {k + 1}: ERROR {type(e).__name__}: {str(e)[:400]}")
    finally:
        for t in cont + list(ts.values()):
            try:
                t.close()
            except Exception:
                pass
    time.sleep(0.5)
