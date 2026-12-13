"""Validación con el cDAQ real del inicio común de los dos módulos (11-nov-2026). Solo LEE; no enciende nada.
Usa el MISMO código que el panel (cdaq.BackendDAQmx.abrir / leer / tdms), leyendo cada 0,1 s como él.
El panel debe haber soltado el cDAQ. Salida: líneas OK / FALLO.
"""
import copy
import json
import os
import sys
import tempfile
import time

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))
import cdaq

fallos = 0


def ok(nombre, cond, detalle=""):
    global fallos
    fallos += 0 if cond else 1
    print(("OK    " if cond else "FALLO ") + nombre + (f"  [{detalle}]" if detalle else ""), flush=True)


cfg = cdaq.completar(copy.deepcopy(json.load(open(os.path.join(os.path.dirname(AQUI), "config.json"), encoding="utf-8"))["cdaq"]))
tmp = tempfile.mkdtemp(prefix="cdaq_sinc_")
b = cdaq.BackendDAQmx()
info = b.abrir(cfg, tmp)
TC = [c["id"] for c in b.canales if c["modulo"] == "termopares"]
V = [c["id"] for c in b.canales if c["modulo"] == "tensiones"]


def ciclos(seg):
    """Lee como el panel durante seg segundos. Devuelve por módulo [(hora del PC al acabar el ciclo, sello de la última muestra)]
    y todos los sellos de un canal de cada módulo."""
    reg = {"tc": [], "v": []}
    sellos = {"tc": [], "v": []}
    fin = time.time() + seg
    while time.time() < fin:
        t_c = time.time()
        lect = b.leer(0.1)
        tl = time.time()
        for k, ids in (("tc", TC), ("v", V)):
            m = lect.get(ids[0]) if ids else None
            if m:
                reg[k].append((tl, m[-1][0]))
                sellos[k] += [s for s, _, _ in m] if k == "tc" else [m[0][0], m[-1][0], len(m)]
        time.sleep(max(0.0, 0.1 - (time.time() - t_c)))
    return reg, sellos


def comprobar(etiqueta, reg, sellos):
    import statistics as st
    ok(f"{etiqueta}: los dos módulos entregan datos", len(reg["tc"]) > 20 and len(reg["v"]) > 20, f"{len(reg['tc'])} y {len(reg['v'])} ciclos")
    rv = [(tl - s) * 1000 for tl, s in reg["v"]]
    rt = [(tl - s) * 1000 for tl, s in reg["tc"]]
    # el reloj del PC se mira al ACABAR el ciclo: incluye los ~30 ms que tarda leer() en pasar 20 000 muestras a Python
    ok(f"{etiqueta}: la última muestra de tensión es de «ahora» (reloj del PC − sello < 70 ms, con ~30 ms de proceso)", st.median(rv) < 70, f"mediana {st.median(rv):.1f} ms, máx {max(rv):.1f}")
    ok(f"{etiqueta}: los termopares van 40–120 ms por detrás de la tensión (su retraso de entrega real, antes escondido)", 40 < st.median(rt) - st.median(rv) < 120,
       f"termopares {st.median(rt):.1f} ms − tensión {st.median(rv):.1f} ms = {st.median(rt) - st.median(rv):.1f} ms")
    d = [b_ - a for a, b_ in zip(sellos["tc"], sellos["tc"][1:])]
    ok(f"{etiqueta}: sellos de termopar seguidos, uno cada 1/fs", abs(st.median(d) - 1 / b.modos["termopares"]["fs"]) < 1e-6 and max(d) < 0.011 and min(d) > 0.009,
       f"paso {st.median(d) * 1000:.3f} ms (mín {min(d) * 1000:.3f}, máx {max(d) * 1000:.3f})")
    ok(f"{etiqueta}: la base de tiempos de los termopares ES la de la tensión", b.modos["termopares"]["t0"] == b.modos["tensiones"]["t0"],
       f"t0 {b.modos['termopares']['t0']:.6f}")
    # coherencia: muestras contadas por cada módulo desde el inicio común, pasadas a segundos, deben coincidir (mismo reloj)
    dur_tc = b.modos["termopares"]["n"] / b.modos["termopares"]["fs"]
    dur_v = b.modos["tensiones"]["n"] / b.modos["tensiones"]["fs"]
    ok(f"{etiqueta}: lo contado por los dos módulos desde el inicio cuadra con ese retraso", 0.03 < dur_v - dur_tc < 0.13, f"tensión − termopares = {(dur_v - dur_tc) * 1000:.1f} ms")


try:
    ok("los dos módulos arrancan con inicio común por hardware", b.sincronizado, getattr(b, "sincro_error", ""))
    ok("la tensión está armada con el disparo de inicio de los termopares",
       "StartTrigger" in str(b.tareas["tensiones"].triggers.start_trigger.dig_edge_src), str(b.tareas["tensiones"].triggers.start_trigger.dig_edge_src))
    reg, sellos = ciclos(8)
    comprobar("arranque", reg, sellos)
    # como al empezar y terminar un registro del panel: TDMS nuevo, y al parar se rearrancan las dos tareas
    ruta = os.path.join(tmp, "cdaq_tensiones.tdms")
    ok("registro: se abre el TDMS sin parar la tarea", b.tdms("tensiones", ruta) is True)
    n_antes = b.modos["termopares"]["n"]
    reg, sellos = ciclos(4)
    ok("registro: durante el registro los termopares siguen sin reiniciarse", b.modos["termopares"]["n"] > n_antes and b.sincronizado)
    ok("registro: al parar, se rearrancan las dos tareas", b.tdms("tensiones", None) is True and b.modos["termopares"]["n"] == 0 and b.modos["tensiones"]["n"] == 0)
    ok("registro: el TDMS tiene las muestras (≈ 4 s a 200 kS/s)", os.path.getsize(ruta) > 2_000_000, f"{os.path.getsize(ruta) / 1e6:.1f} MB")
    reg, sellos = ciclos(6)
    comprobar("tras el registro", reg, sellos)
    ok("sin saltos de reloj falsos", b.saltos == [], str(b.saltos))
except Exception as e:
    ok(f"sin errores ({type(e).__name__}: {str(e)[:300]})", False)
finally:
    b.cerrar()
print(f"\n{'TODO OK' if not fallos else str(fallos) + ' FALLO(S)'}")
sys.exit(1 if fallos else 0)
