"""Prueba SIN equipos de la compactación de ensayos (11-nov-2026): herramientas/compactar_ensayo.py y compactador.py.
Ensayos sintéticos en %TEMP% (osc.h5 con la estructura del datalogger y un TDMS escrito con nptdms). No usa la
Papelera (los originales quedan al lado como .original). Salida: líneas OK / FALLO como las demás pruebas.
"""
import json
import os
import shutil
import sys
import tempfile
import time

import h5py
import numpy as np
from nptdms import ChannelObject, TdmsWriter, TdmsFile

PANEL = r"C:\Proyectos Local\_HERRAMIENTAS\Panel_laboratorio"
sys.path.insert(0, PANEL)
sys.path.insert(0, os.path.join(PANEL, "herramientas"))
TMP = tempfile.mkdtemp(prefix="compactar_")

import registro
registro.CARPETA = os.path.join(TMP, "registro")
import compactar_ensayo as C
import compactador as K

C.RECIENTE_S = 0                      # los ficheros de la prueba están recién escritos
K.REPOSO_S = 0.5
fallos = 0


def ok(nombre, cond, detalle=""):
    global fallos
    fallos += 0 if cond else 1
    print(("OK    " if cond else "FALLO ") + nombre + (f"  [{detalle}]" if detalle else ""), flush=True)


def esperar(cond, t=60.0):
    fin = time.time() + t
    while time.time() < fin and not cond():
        time.sleep(0.05)
    return cond()


def ensayo(nombre, n_osc=3_000_000, n_daq=2_000_000, nan=False):
    d = os.path.join(TMP, nombre)
    os.makedirs(d)
    rng = np.random.default_rng(len(nombre))
    y = ((np.cumsum(rng.integers(-3, 4, n_osc)) + rng.integers(-7, 8, n_osc)) * 16).astype(np.int16)
    with h5py.File(os.path.join(d, "osc.h5"), "w") as f:
        f.attrs["inicio_unix"] = 1794322320.2862315
        f.attrs["inicio"] = "2026-11-10T15:52:00.286"
        f.attrs["srate"] = 500000.0
        f.attrs["canales"] = np.array([1])
        c = f.create_dataset("C1", data=y, maxshape=(None,), chunks=(500000,))
        c.attrs["Label"] = "Vf"
        c.attrs["ganancia_V"] = 7.651811945012236e-05
        c.attrs["huecos_en_muestra"] = "[]"
    v = (rng.integers(0, 400, n_daq) * 0.005143832 + 0.009743464).astype(np.float64)
    if nan:
        v[1234] = np.nan
    with TdmsWriter(os.path.join(d, "cdaq_tensiones.tdms")) as w:
        w.write_segment([ChannelObject("_unnamedTask<1>", "v0", v, properties={
            "NI_ChannelName": "v0", "unit_string": "Volts", "wf_increment": 5e-06,
            "wf_start_time": np.datetime64("2026-11-10T14:51:57.195677"), "NI_Scale[1]_Linear_Slope": 0.005143832})])
    # índice FALSO a propósito: la herramienta no debe fiarse del .tdms_index (lee el TDMS por el fichero abierto)
    open(os.path.join(d, "cdaq_tensiones.tdms_index"), "wb").write(b"indice")
    open(os.path.join(d, "cdaq.csv"), "w").write("t,v\n0,1\n")
    json.dump({"tipo": "ensayo", "nombre": nombre, "ficheros": sorted(os.listdir(d))},
              open(os.path.join(d, "ensayo.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    for f in os.listdir(d):               # como si se hubieran cerrado hace una hora (la herramienta no toca lo reciente)
        os.utime(os.path.join(d, f), (time.time() - 3600, time.time() - 3600))
    return d, y, v


def leer_daq(d):
    with h5py.File(os.path.join(d, "cdaq_tensiones.h5"), "r") as h:
        c = h["v0"]
        return (h["v0_tabla"][:][c[:]] if c.attrs["codificacion"] == "tabla" else c[:]), dict(c.attrs)


# ------------------------------------------------------------- 1. la herramienta
d, y, v = ensayo("e1")
antes = sum(os.path.getsize(os.path.join(d, f)) for f in ("osc.h5", "cdaq_tensiones.tdms"))
csv_antes = open(os.path.join(d, "cdaq.csv"), "rb").read()
r = C.compactar(d, papelera=False)
ok("herramienta: los dos ficheros compactados y verificados",
   all(i["estado"].startswith("compactado y verificado") for i in r["ficheros"].values()) and len(r["ficheros"]) == 2, str({k: i["estado"] for k, i in r["ficheros"].items()}))
with h5py.File(os.path.join(d, "osc.h5"), "r") as f:
    c = f["C1"]
    ok("osc.h5: mismas muestras, tipo y nombre", c.dtype == np.int16 and np.array_equal(c[:], y))
    ok("osc.h5: comprimido con gzip + shuffle y ampliable como el original", c.compression == "gzip" and c.shuffle and c.maxshape == (None,))
    ok("osc.h5: atributos iguales (fichero y canal)", f.attrs["inicio_unix"] == 1794322320.2862315 and f.attrs["inicio"] == "2026-11-10T15:52:00.286"
       and c.attrs["Label"] == "Vf" and c.attrs["ganancia_V"] == 7.651811945012236e-05 and list(f.attrs["canales"]) == [1])
with h5py.File(os.path.join(d, "osc.h5.original"), "r") as f:
    ok("osc.h5: el original quedó intacto al lado", np.array_equal(f["C1"][:], y))
x, at = leer_daq(d)
ok("cDAQ: voltios reconstruidos bit a bit con la tabla", at["codificacion"] == "tabla" and x.tobytes() == v.tobytes())
ok("cDAQ: hora de inicio, paso y propiedades del TDMS", abs(at["inicio_unix"] - 1794322317.195677) < 1e-6 and abs(at["srate"] - 200000) < 1e-3
   and at["unit_string"] == "Volts" and at["canal_tdms"] == "v0" and at["muestras"] == len(v), str({k: at[k] for k in ("inicio_unix", "srate")}))
ok("cDAQ: el TDMS y su índice se retiran; queda cdaq_tensiones.h5", not os.path.exists(os.path.join(d, "cdaq_tensiones.tdms"))
   and not os.path.exists(os.path.join(d, "cdaq_tensiones.tdms_index")) and os.path.exists(os.path.join(d, "cdaq_tensiones.tdms.original")))
ok("ocupa menos", r["despues_bytes"] < antes / 2, f"{antes / 1e6:.1f} -> {r['despues_bytes'] / 1e6:.1f} MB")
j = json.load(open(os.path.join(d, "ensayo.json"), encoding="utf-8"))
ok("ensayo.json: «compactado» anotado y «ficheros» al día", j["compactado"]["hecho"] and "cdaq_tensiones.h5" in j["ficheros"] and j["nombre"] == "e1")
ok("lo demás no se toca (cdaq.csv)", open(os.path.join(d, "cdaq.csv"), "rb").read() == csv_antes)
r2 = C.compactar(d, papelera=False)
ok("segunda pasada: no hace nada", r2["ficheros"].get("osc.h5", {}).get("estado") == "ya estaba compactado" and not r2["hecho"], str(r2["ficheros"]))

# ------------------------------------------------------------- 2. si la comparación falla, el original no se toca
d, y, v = ensayo("e2")
bueno = C._compactar_h5


def malo(src, dst, avance):
    bueno(src, dst, avance)
    with h5py.File(dst, "r+") as f:
        f["C1"][12345] += 16


C._compactar_h5 = malo
r = C.compactar(d, papelera=False)
C._compactar_h5 = bueno
with h5py.File(os.path.join(d, "osc.h5"), "r") as f:
    ok("una muestra distinta: se detecta y el original sigue en su sitio", r["ficheros"]["osc.h5"]["estado"].startswith("SIN COMPACTAR")
       and f["C1"].compression is None and np.array_equal(f["C1"][:], y), r["ficheros"]["osc.h5"]["estado"])
ok("una muestra distinta: no quedan restos", not any(f.endswith(C.TEMPORAL) or f.endswith(".original") and f.startswith("osc") for f in os.listdir(d)), str(os.listdir(d)))

# ------------------------------------------------------------- 3. restos de una pasada cortada
d, y, v = ensayo("e3")
open(os.path.join(d, "osc.h5" + C.TEMPORAL), "wb").write(b"a medias")
r = C.compactar(d, papelera=False)
with h5py.File(os.path.join(d, "osc.h5"), "r") as f:
    ok("resto a medias CON su original: se borra y se repite bien", np.array_equal(f["C1"][:], y) and f["C1"].compression == "gzip")
d, y, v = ensayo("e4")
C.compactar(d, papelera=False)
os.replace(os.path.join(d, "osc.h5"), os.path.join(d, "osc.h5" + C.TEMPORAL))     # como si se cortara tras retirar el original
os.remove(os.path.join(d, "osc.h5.original"))
C.compactar(d, papelera=False)
with h5py.File(os.path.join(d, "osc.h5"), "r") as f:
    ok("resto verificado SIN su original: ocupa su sitio (no se borra el único ejemplar)", np.array_equal(f["C1"][:], y))

# ------------------------------------------------------------- 4. canal que no cabe en la tabla (NaN): directo
d, y, v = ensayo("e5", nan=True)
r = C.compactar(d, papelera=False)
x, at = leer_daq(d)
ok("cDAQ con NaN: se guarda directo y sigue siendo idéntico", at["codificacion"] == "directa" and x.tobytes() == v.tobytes()
   and r["ficheros"]["cdaq_tensiones.tdms"]["estado"].startswith("compactado"), at["codificacion"])

# ------------------------------------------------------------- 5. el compactador del panel
ocupado = {"v": True}
reg = registro.Registro()
k = K.Compactador(reg, lambda: ocupado["v"], argumentos=["--sin-papelera"])
d, y, v = ensayo("e6", n_osc=60_000_000, n_daq=2_000_000)
t0 = time.time()
k.encolar(d)
time.sleep(2.5)
ok("grabando: espera sin tocar nada", k.resumen()["en_curso"] is None and k.resumen()["cola"] == 1 and k.resumen()["esperando"]
   and not any(f.endswith(C.TEMPORAL) for f in os.listdir(d)), str(k.resumen()))
ocupado["v"] = False
ok("banco libre: empieza", esperar(lambda: k.resumen()["en_curso"] is not None, 15), str(k.resumen()))
esperar(lambda: os.path.exists(os.path.join(d, "osc.h5" + C.TEMPORAL)), 20)
time.sleep(0.5)
ocupado["v"] = True                    # empieza una grabación a mitad
ok("empieza una grabación a mitad: se corta y vuelve a la cola", esperar(lambda: k.resumen()["en_curso"] is None and k.resumen()["cola"] == 1, 15)
   and k.resumen()["interrumpidos"] == 1, str(k.resumen()))
with h5py.File(os.path.join(d, "osc.h5"), "r") as f:
    ok("cortado a mitad: el original está intacto y sin comprimir", f["C1"].compression is None and f["C1"].shape[0] == len(y) and np.array_equal(f["C1"][:1_000_000], y[:1_000_000]))
ocupado["v"] = False
ok("al quedar libre otra vez: lo termina", esperar(lambda: (k.resumen()["ultimo"] or {}).get("estado") == "compactado", 180), str(k.resumen()))
with h5py.File(os.path.join(d, "osc.h5"), "r") as f:
    ok("resultado final idéntico al original", f["C1"].compression == "gzip" and np.array_equal(f["C1"][:], y))
ok("sin restos «.compactando»", not any(f.endswith(C.TEMPORAL) for f in os.listdir(d)), str(os.listdir(d)))
txt = "".join(open(os.path.join(registro.CARPETA, f), encoding="utf-8").read() for f in os.listdir(registro.CARPETA))
ok("queda anotado en el registro (interrupción y resultado)", "compactación interrumpida" in txt and "ensayo compactado sin pérdida" in txt)
import importlib
ok("la espera del panel es mayor que el margen de «recién escrito» de la herramienta",
   importlib.reload(K).REPOSO_S > importlib.reload(C).RECIENTE_S)
d7, y7, v7 = ensayo("e7")
os.utime(os.path.join(d7, "osc.h5"), None)        # recién escrito: la herramienta no lo toca
r7 = C.compactar(d7, papelera=False)
C.RECIENTE_S = 0
ok("fichero escrito hace segundos: no se toca", r7["ficheros"]["osc.h5"]["estado"].startswith("SIN COMPACTAR: escrito hace"), r7["ficheros"]["osc.h5"]["estado"])
k2 = K.Compactador(reg, lambda: False, activo=False)
ok("apagado en config: no encola", k2.encolar(d) is False and k2.resumen()["cola"] == 0)
k.cerrar()

shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{'TODO OK' if not fallos else str(fallos) + ' FALLO(S)'}")
sys.exit(1 if fallos else 0)
