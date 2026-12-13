"""Repara un .h5 del datalogger con HUECOS FALSOS (fallo del empalme corregido el 2026-11-02).

Con una senal recortada o plana al final de una lectura, el empalme antiguo no encontraba el solape y anotaba
un hueco: la lectura nueva se guardaba ENTERA, asi que tras cada hueco falso hay una ventana con datos repetidos.
Los datos no se perdieron: este script vuelve a empalmar cada hueco con el empalme actual, quita lo repetido y
recalcula la alineacion entre canales y la hora del t = 0. Los huecos que siguen sin solape se quedan como huecos.

Uso:
  python reparar_huecos_falsos.py <fichero.h5>
El original se conserva como <fichero>.h5.original_con_huecos_falsos (no se sobrescribe si ya existe).
"""
import os
import shutil
import sys

import h5py
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from datalogger import empalme  # noqa: E402


def reparar_canal(x, huecos, w, avance):
    """Devuelve (datos sin repetidos, huecos que quedan, huecos reparados)."""
    trozos, quedan, reparados, n = [x[:huecos[0]]], [], 0, huecos[0]
    lim = list(huecos[1:]) + [len(x)]
    for h, sig in zip(huecos, lim):
        k = len(trozos)                          # lo ultimo guardado (la lectura anterior): w muestras
        while k > 0 and sum(len(t) for t in trozos[k - 1:]) < w:
            k -= 1
        prev = np.concatenate(trozos[max(k - 1, 0):])[-w:]
        pos, _ = empalme(prev, x[h:h + w], avance) if len(prev) >= w else (None, 0)
        if pos is None:
            quedan.append(n)
            trozos.append(x[h:sig])
        else:
            reparados += 1
            trozos.append(x[h + pos:sig])
        n += len(trozos[-1])
    return np.concatenate(trozos), quedan, reparados


def main(ruta):
    copia = ruta + ".original_con_huecos_falsos"
    if not os.path.exists(copia):
        shutil.copy2(ruta, copia)
    with h5py.File(copia, "r") as f:
        attrs = dict(f.attrs)
        sr, w = float(attrs["srate"]), int(attrs["ventana_puntos"])
        avance = float(attrs["duracion_registro_s"]) / max(int(attrs["ciclos"]), 1) * sr
        canales = [f"C{c}" for c in attrs["canales"]]
        datos, catr = {}, {}
        for c in canales:
            x, catr[c] = f[c][:], dict(f[c].attrs)
            h = [int(v) for v in catr[c].get("huecos_en_muestra", [])]
            if h:
                x, quedan, rep = reparar_canal(x, h, w, avance)
                catr[c]["huecos_en_muestra"] = np.array(quedan, dtype="i8")
                print(f"{c}: {rep} huecos falsos reparados, quedan {len(quedan)}; "
                      f"{len(f[c])} -> {len(x)} muestras")
            datos[c] = x
    # alineacion: todos los canales acaban en la misma muestra (como en datalogger._cerrar)
    ini_ant = max(int(catr[c]["desfase_muestras"]) for c in canales)
    des0_ant = int(catr[canales[0]]["desfase_muestras"])
    largo = max(len(v) for v in datos.values())
    for c in canales:
        catr[c]["desfase_muestras"] = largo - len(datos[c])
    ini, des0 = max(largo - len(v) for v in datos.values()), largo - len(datos[canales[0]])
    if "inicio_unix" in attrs:
        t0 = float(attrs["inicio_unix"]) - (ini_ant - des0_ant) / sr + (ini - des0) / sr
        import datetime as dt
        attrs["inicio_unix"] = t0
        attrs["inicio"] = dt.datetime.fromtimestamp(t0).isoformat(timespec="milliseconds")
    attrs["reparado"] = "huecos falsos del empalme reparados con reparar_huecos_falsos.py (2026-11-02)"
    tmp = ruta + ".tmp"
    with h5py.File(tmp, "w") as g:
        g.attrs.update(attrs)
        for c in canales:
            d = g.create_dataset(c, data=datos[c], maxshape=(None,), chunks=(min(w, 1 << 20),))
            d.attrs.update(catr[c])
    os.replace(tmp, ruta)
    print(f"Reparado: {ruta}\nOriginal: {copia}")


if __name__ == "__main__":
    main(sys.argv[1])
