"""Prueba SIN el chasis del arreglo del 11-nov-2026: si Windows cambia la hora, los sellos t0 + i/fs del cDAQ se
recolocan (cdaq.SALTO_RELOJ_S) y queda anotado. Reloj del PC y tarea DAQmx falsos; no se toca la hora del sistema.
Salida: líneas OK / FALLO como las demás pruebas.
"""
import os
import sys
import tempfile
import time
import types

PANEL = r"C:\Proyectos Local\_HERRAMIENTAS\Panel_laboratorio"
sys.path.insert(0, PANEL)
sys.path.insert(0, os.path.join(PANEL, "herramientas"))
TMP = tempfile.mkdtemp(prefix="cdaq_salto_")

import registro
registro.CARPETA = os.path.join(TMP, "registro")
import cdaq

fallos = 0


def ok(nombre, cond, detalle=""):
    global fallos
    fallos += 0 if cond else 1
    print(("OK    " if cond else "FALLO ") + nombre + (f"  [{detalle}]" if detalle else ""), flush=True)


# ------------------------------------------------------------- 1. BackendDAQmx.leer con reloj y tarea falsos
class Reloj:
    real = 0.0             # tiempo que pasa de verdad (lo que cuenta el reloj de muestreo del chasis)
    pared = 1_794_383_000.0  # lo que devuelve time.time() (lo que Windows puede cambiar de golpe)
    retraso = 0.0          # segundos que tardan los datos en llegar al PC (0 = al momento)

    def pasa(self, s):
        self.real += s
        self.pared += s


R = Reloj()
FS = 98.0


class Flujo:
    open_thrmcpl_chans_exist = False
    common_mode_range_error_chans_exist = False
    avail_samp_per_chan = 0


class Tarea:
    def __init__(self, n_canales):
        self.n, self.dadas, self.in_stream = n_canales, 0, Flujo()

    def read(self, number_of_samples_per_channel=None, timeout=0.0):
        k = max(0, int((R.real - R.retraso) * FS) - self.dadas)   # todo lo ENTREGADO (con R.retraso llega tarde)
        self.dadas += k
        return [[20.0 + c] * k for c in range(self.n)]


def backend(vigila=True):
    b = object.__new__(cdaq.BackendDAQmx)
    b.K = types.SimpleNamespace(READ_ALL_AVAILABLE=-1)
    t = Tarea(3)
    t.dadas = int(R.real * FS)
    b.tareas = {"termopares": t}
    b.modos = {"termopares": {"muestreo": "continuo", "fs": FS, "n": 0, "t0": None, "terminada": False, "siguiente": 0.0,
                              "muestras": 1000, "tdms": None, "esperando_disparo": False, "vigila_reloj": vigila}}
    b.canales = [{"modulo": "termopares", "id": f"9213.ai{c}", "virtual": f"tc{c}"} for c in range(3)]
    b.saltos = []
    return b


def ultimo(lect):
    return lect["9213.ai0"][-1][0] if lect.get("9213.ai0") else None


time_real = cdaq.time
cdaq.time = types.SimpleNamespace(time=lambda: R.pared, perf_counter=lambda: R.real, strftime=time_real.strftime,
                                  localtime=time_real.localtime, sleep=time_real.sleep)
try:
    b = backend()
    for _ in range(50):
        R.pasa(0.1)
        u = ultimo(b.leer())
    ok("sin cambio de hora: ningún salto en 5 s", b.saltos == [], str(b.saltos))
    ok("sin cambio de hora: la última muestra lleva la hora actual", abs(R.pared - u) < 0.05, f"{R.pared - u:+.3f} s")

    R.pared += 152.0                               # lo del 11-nov: Windows adelanta 152 s
    R.pasa(0.1)
    lect = b.leer()
    u = ultimo(lect)
    ok("+152 s: se detecta un salto", len(b.saltos) == 1 and abs(b.saltos[0][1] - 152.0) < 0.05, str(b.saltos))
    ok("+152 s: la última muestra vuelve a llevar la hora actual", abs(R.pared - u) < 0.05, f"{R.pared - u:+.3f} s")
    b.saltos = []
    for _ in range(30):
        R.pasa(0.1)
        u = ultimo(b.leer())
    ok("después del salto: no se repite y sigue al día", b.saltos == [] and abs(R.pared - u) < 0.05, f"{R.pared - u:+.3f} s")

    R.pasa(5.0)                                    # el hilo se retrasa 5 s (sin cambio de hora): llega todo de golpe
    lect = b.leer()
    ts = [s for s, _, _ in lect["9213.ai0"]]
    ok("hilo retrasado 5 s: NO es un salto", b.saltos == [], str(b.saltos))
    ok("hilo retrasado 5 s: llegan las 490 muestras con sus sellos seguidos",
       len(ts) == 490 and abs((ts[-1] - ts[0]) - 489 / FS) < 1e-6 and abs(R.pared - ts[-1]) < 0.05, f"{len(ts)} muestras")

    # lo visto el 11-nov a las 10:41 (PC cargado comprimiendo): los datos de los termopares llegan segundos TARDE.
    # No es un cambio de hora: no se recoloca nada y las muestras conservan su hora real (la de cuando se tomaron)
    R.retraso = 3.0
    for _ in range(40):
        R.pasa(0.1)
        lect = b.leer()
    u = ultimo(lect)
    ok("datos que llegan 3 s tarde (PC cargado): NO es un salto", b.saltos == [], str(b.saltos))
    ok("datos que llegan 3 s tarde: se sellan con su hora real (3 s atrás), no con la de llegada", abs((R.pared - u) - 3.0) < 0.05, f"{R.pared - u:+.3f} s")
    R.retraso = 0.0
    R.pasa(0.1)
    u = ultimo(b.leer())
    ok("al ponerse al día: sin salto y otra vez con la hora actual", b.saltos == [] and abs(R.pared - u) < 0.05, f"{R.pared - u:+.3f} s")

    R.pared -= 30.0                                # hora hacia atrás
    R.pasa(0.1)
    u = ultimo(b.leer())
    ok("−30 s: se detecta y se recoloca",
       len(b.saltos) == 1 and abs(b.saltos[0][1] + 30.0) < 0.05 and abs(R.pared - u) < 0.05, str(b.saltos))
    b.saltos = []

    R.pared += 1.0                                 # corrección pequeña (por debajo del umbral): no se toca
    R.pasa(0.1)
    b.leer()
    ok("+1 s (menos que el umbral): no se recoloca", b.saltos == [], str(b.saltos))

    b2 = backend(vigila=False)                     # reloj externo o pausa por disparo: no se vigila
    R.pasa(0.1); b2.leer()
    R.pared += 152.0
    R.pasa(0.1); b2.leer()
    ok("reloj externo / disparo: no se recoloca", b2.saltos == [], str(b2.saltos))
finally:
    cdaq.time = time_real


# ------------------------------------------------------------- 2. el hilo del panel lo anota (registro y CSV)
class ConSalto(cdaq.BackendSimulado):
    saltos = []


B = {}


def fabrica(cfg):
    B["b"] = ConSalto()
    return B["b"]


def esperar(cond, t=5.0):
    fin = time.time() + t
    while time.time() < fin and not cond():
        time.sleep(0.05)
    return cond()


cfg = {"habilitado": True, "simulado": True, "periodo_s": 0.1}
c = cdaq.CDAQ(registro.Registro(), cfg, lambda: None, fabrica=fabrica)
try:
    c.tomar("prueba")
    ok("panel: el cDAQ (simulado) mide", esperar(lambda: c.estado == "midiendo" and c.lecturas > 2), c.estado + " " + c.mensaje)
    csv = os.path.join(TMP, "cdaq.csv")
    c.iniciar_registro(csv, "prueba", pre_s=0)
    antes = c.lecturas
    c.acum["x"] = [0.0, 1.0, 1]
    B["b"].saltos = [("termopares", 152.0)]
    ok("panel: recoge el salto y sigue midiendo", esperar(lambda: B["b"].saltos == [] and c.lecturas > antes + 2) and c.estado == "midiendo",
       c.estado)
    ok("panel: las medias a medias se descartan", "x" not in c.acum)
    c.parar_registro("prueba")
    txt = open(csv, encoding="utf-8").read()
    ok("panel: el CSV del registro lleva la fila «hueco: cambio de hora»", "hueco:cambio de hora del PC" in txt and "+152.0 s" in txt)
    reg = "".join(open(os.path.join(registro.CARPETA, f), encoding="utf-8").read() for f in os.listdir(registro.CARPETA))
    ok("panel: queda anotado en el registro de cambios", "el reloj del PC ha cambiado" in reg and "152.0" in reg)
finally:
    c.cerrar()

print(f"\n{'TODO OK' if not fallos else str(fallos) + ' FALLO(S)'}")
sys.exit(1 if fallos else 0)
