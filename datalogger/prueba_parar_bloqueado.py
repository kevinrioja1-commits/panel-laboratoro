"""Prueba sin osciloscopio (2026-11-10) del arreglo del .parar bloqueado.

Ensayo LED del 10-nov: al parar, os.remove(osc.h5.parar) dio WinError 32 (otro proceso lo tenia abierto) y la
excepcion se salto el cierre: osc.h5 sin conversion a V ni hora de inicio. Esta prueba simula el MXO (ventana Roll
que avanza con el reloj) y comprueba:
  1. quitar_parar: borra aunque el fichero este bloqueado un rato; si sigue bloqueado avisa y NO lanza excepcion.
  2. registro parado con el .parar bloqueado todo el tiempo: el .h5 se cierra bien (sin 'incompleto'), con
     ganancia_V/offset_V del polyfit e inicio_unix.
  3. registro cortado por un error: el .h5 incompleto conserva la conversion leida AL EMPEZAR y la hora de inicio.
Uso: python prueba_parar_bloqueado.py
"""
import os
import sys
import tempfile
import threading
import time
import types

import h5py
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import datalogger as dlm

SR, N = 100_000, 50_000            # 0,5 s de ventana
ESC, OFF, POS = 0.7, 3.255, 0.0
G = ESC * 10 / 65344
rng = np.random.default_rng(1)
SENAL = (rng.integers(-300, 300, SR * 40) + np.repeat(rng.integers(-20000, 20000, 400), SR // 10)).astype(np.int16)


class OscFalso:
    def __init__(self):
        self.t0 = time.perf_counter()
        self.parado = None
        self.fallar_al_cerrar = False

    def puntero(self):
        t = self.parado if self.parado is not None else time.perf_counter()
        return N + int((t - self.t0) * SR)

    def write(self, cmd):
        if cmd == "STOP":
            if self.fallar_al_cerrar:
                raise RuntimeError("fallo simulado al cerrar")
            self.parado = time.perf_counter()

    def query(self, cmd):
        r = {"*OPC?": "1", "CHANnel1:SCALe?": str(ESC), "CHANnel1:OFFSet?": str(OFF),
             "CHANnel1:POSition?": str(POS)}
        return r[cmd]


def preparar(salida):
    a = types.SimpleNamespace(salida=salida, vivo=False, duracion=0, sr=SR, host="falso")
    d = dlm.Datalogger.__new__(dlm.Datalogger)
    d.a, d.can, d.n, d.sr, d.parar, d.etiquetas = a, [1], N, float(SR), False, {1: "Vf"}
    d.osc = OscFalso()
    d.q = lambda cmd, timeout_ms=None: d.osc.query(cmd)
    d.limpiar = lambda: None

    def leer(c, fmt="h"):
        time.sleep(0.05)
        p = d.osc.puntero()
        x = SENAL[p - N:p]
        return x.astype(np.float32) * G + OFF if fmt == "f" else x.copy()
    d.leer = leer
    d.leer_conversion()
    return d


def bloquear(ruta, segundos):
    """Abre el fichero sin compartir el borrado (como el antivirus/indexador) durante unos segundos."""
    f = open(ruta, "w")
    def soltar():
        time.sleep(segundos)
        f.close()
    threading.Thread(target=soltar, daemon=True).start()


fallos = []
def ok(cond, txt):
    print(("OK   " if cond else "FALLO") + " " + txt)
    if not cond:
        fallos.append(txt)


with tempfile.TemporaryDirectory() as tmp:
    # 1. quitar_parar
    r = os.path.join(tmp, "a.parar")
    bloquear(r, 1.0)
    time.sleep(0.05)
    t = time.time(); res = dlm.quitar_parar(r)
    ok(res and not os.path.exists(r), f"bloqueado 1 s: borrado al reintentar ({time.time() - t:.1f} s)")
    bloquear(r, 6.0)
    time.sleep(0.05)
    t = time.time()
    try:
        res = dlm.quitar_parar(r); exc = None
    except Exception as e:
        exc = e
    ok(exc is None and res is False, f"bloqueado 6 s: avisa y sigue sin excepcion ({time.time() - t:.1f} s)")
    time.sleep(6.2)

    # 2. registro parado con el .parar bloqueado
    salida = os.path.join(tmp, "osc.h5")
    d = preparar(salida)
    def pedir_parar():
        time.sleep(3)
        open(salida + ".parar", "w").close()
        bloquear(salida + ".parar", 8.0)
    threading.Thread(target=pedir_parar, daemon=True).start()
    try:
        d.registrar(); exc = None
    except BaseException as e:
        exc = e
        d.cerrar_si_abierto(str(e))
    ok(exc is None, f"registro parado con .parar bloqueado: sin excepcion ({exc})")
    with h5py.File(salida, "r") as f:
        ok("incompleto" not in f.attrs, "h5 cerrado bien (sin 'incompleto')")
        ok("inicio_unix" in f.attrs, "h5 con inicio_unix")
        g, o = f["C1"].attrs["ganancia_V"], f["C1"].attrs["offset_V"]
        ok(abs(g / G - 1) < 1e-4 and abs(o - OFF) < 1e-3, f"conversion del polyfit g={g:.6e} o={o:.4f}")
        x = f["C1"][:]
        p0 = int(round((f.attrs["inicio_unix"] - 0) * 0))  # solo continuidad: el registro es un tramo de SENAL
        i = np.flatnonzero(SENAL[:len(SENAL) - len(x)] == x[0])
        cont = any(np.array_equal(SENAL[k:k + len(x)], x) for k in i[:200])
        ok(cont, f"datos continuos ({len(x) / SR:.1f} s, sin huecos)")
    time.sleep(8.2)

    # 3. registro cortado por un error al cerrar
    salida2 = os.path.join(tmp, "osc2.h5")
    d = preparar(salida2)
    d.osc.fallar_al_cerrar = True
    threading.Thread(target=lambda: (time.sleep(2), open(salida2 + ".parar", "w").close()), daemon=True).start()
    try:
        d.registrar()
    except BaseException as e:
        d.cerrar_si_abierto(f"{type(e).__name__}: {e}")
    with h5py.File(salida2, "r") as f:
        ok("incompleto" in f.attrs, "cortado: marcado incompleto")
        g, o = f["C1"].attrs["ganancia_V"], f["C1"].attrs["offset_V"]
        ok(abs(g - G) < 1e-12 and abs(o - OFF) < 1e-9, f"cortado: conversion de la config del principio (g={g:.6e} o={o})")
        ok(f["C1"].attrs.get("conversion_ref", "").startswith("config"), "cortado: conversion_ref = config al empezar")
        ok("inicio_unix" in f.attrs, f"cortado: inicio_unix presente ({f.attrs.get('inicio_ref', '')})")

print("\nRESULTADO:", "TODO OK" if not fallos else f"{len(fallos)} FALLOS")
sys.exit(1 if fallos else 0)
