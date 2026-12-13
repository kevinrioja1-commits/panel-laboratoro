"""Compacta SIN PÉRDIDA la carpeta de un ensayo o registro ya terminado (11-nov-2026, propuesta «Ensayo compacto»
del 10-nov: Contexto Claude\\ensayo_compacto\\PROPUESTA_ENSAYO_COMPACTO_20261110.md).

  osc.h5               -> el mismo fichero (nombres, tipos y atributos iguales) con gzip 4 + shuffle de HDF5.
                          MATLAB (h5read), h5py, el visor osc.m y el panel lo leen igual, sin descomprimir antes.
  cdaq_tensiones.tdms  -> cdaq_tensiones.h5: por canal, «<canal>» = códigos int16 y «<canal>_tabla» = voltios de cada
                          código (el NI 9201 es de 12 bits: pocos valores distintos), con las propiedades del TDMS
                          como atributos. Voltios = tabla[código] (en MATLAB: tabla(codigo + 1)), bit a bit los del
                          TDMS. Si un canal no cabe en la tabla (más de 32767 valores, NaN…), se guarda en float64
                          con gzip + shuffle (atributo «codificacion» = «directa»).

Seguridad: los ficheros nuevos se escriben con otro nombre («.compactando»), se COMPARAN muestra a muestra y
atributo a atributo con el original, y solo si todo coincide el original va a la PAPELERA de Windows (no se
elimina) y el nuevo toma su sitio. Si algo falla o se corta a medias, el ensayo queda como estaba (los
«.compactando» que queden se borran en la pasada siguiente). CSV, JSON y capturas no se tocan; en ensayo.json se
añade «compactado» (tamaños antes y después y la verificación) y se actualiza «ficheros».

Uso:  python compactar_ensayo.py <carpeta del ensayo> [--sin-papelera]
      (--sin-papelera: deja los originales al lado como «<nombre>.original»; para pruebas)
"""
import ctypes
import json
import os
import sys
import time

import h5py
import numpy as np

GZIP, TROZO = 4, 1 << 20            # medido el 10-nov: x2,6 el osciloscopio y x13,8 el cDAQ, ~16-30 M muestras/s
BLOQUE = 8 * TROZO                  # muestras por pasada (memoria acotada)
MIN_COMPRIMIR = 100_000             # los datasets pequeños se copian tal cual
TEMPORAL = ".compactando"
RECIENTE_S = 20                     # no se toca nada que se haya escrito hace menos (podría estar grabándose)


class NoCompactable(Exception):
    pass


# ----------------------------------------------------------------------------- utilidades
def _papelera(ruta):
    """Envía un fichero a la Papelera de Windows (SHFileOperationW con FOF_ALLOWUNDO). Lanza OSError si no puede."""
    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", ctypes.c_void_p), ("wFunc", ctypes.c_uint), ("pFrom", ctypes.c_wchar_p),
                    ("pTo", ctypes.c_wchar_p), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", ctypes.c_int),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", ctypes.c_wchar_p)]
    FO_DELETE, FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO, FOF_NOERRORUI = 3, 0x4, 0x10, 0x40, 0x400
    op = SHFILEOPSTRUCTW(None, FO_DELETE, os.path.abspath(ruta) + "\0\0", None,
                         FOF_SILENT | FOF_NOCONFIRMATION | FOF_ALLOWUNDO | FOF_NOERRORUI, 0, None, None)
    r = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if r or op.fAnyOperationsAborted or os.path.exists(ruta):
        raise OSError(f"no se pudo enviar a la Papelera ({r}): {ruta}")


def _iguales(a, b):
    """Igualdad exacta de dos valores de atributo o bloques de datos (los float, bit a bit: NaN y −0 incluidos)."""
    a, b = np.asarray(a), np.asarray(b)
    if a.shape != b.shape or a.dtype != b.dtype:
        return False
    if a.dtype.kind == "f":
        return a.tobytes() == b.tobytes()
    return bool(np.array_equal(a, b))


def _copiar_atributos(src, dst):
    for k in src.attrs:
        dst.attrs.create(k, data=src.attrs[k], dtype=src.attrs.get_id(k).dtype)


def _atributos_iguales(a, b):
    return set(a.attrs) == set(b.attrs) and all(_iguales(a.attrs[k], b.attrs[k]) for k in a.attrs)


# ----------------------------------------------------------------------------- osc.h5
def _ya_compacto(ruta):
    with h5py.File(ruta, "r") as f:
        grandes = []
        f.visititems(lambda n, o: grandes.append(o.compression) if isinstance(o, h5py.Dataset) and o.size >= MIN_COMPRIMIR else None)
    return bool(grandes) and all(c == "gzip" for c in grandes)


def _compactar_h5(src, dst, avance):
    with h5py.File(src, "r") as f, h5py.File(dst, "w") as g:
        _copiar_atributos(f, g)
        total = [0]
        f.visititems(lambda n, o: total.__setitem__(0, total[0] + o.size) if isinstance(o, h5py.Dataset) else None)
        hecho = [0]

        def copiar(nombre, o):
            if isinstance(o, h5py.Group):
                _copiar_atributos(o, g.require_group(nombre))
                return
            if o.size < MIN_COMPRIMIR or o.ndim != 1 or o.dtype.kind not in "iuf":
                f.copy(o, g, name=nombre)                              # pequeño o raro: tal cual, con sus atributos
                hecho[0] += o.size
                return
            d = g.create_dataset(nombre, shape=o.shape, dtype=o.dtype, maxshape=o.maxshape,
                                 chunks=(min(TROZO, max(1, o.shape[0])),), compression="gzip", compression_opts=GZIP,
                                 shuffle=True)
            _copiar_atributos(o, d)
            for i in range(0, o.shape[0], BLOQUE):
                d[i:i + BLOQUE] = o[i:i + BLOQUE]
                hecho[0] += min(BLOQUE, o.shape[0] - i)
                avance("osc.h5: comprimiendo", hecho[0] / max(1, total[0]))
        f.visititems(copiar)


def _verificar_h5(src, dst, avance):
    """Lanza NoCompactable si dst no es idéntico a src (estructura, atributos y todas las muestras)."""
    with h5py.File(src, "r") as f, h5py.File(dst, "r") as g:
        if not _atributos_iguales(f, g):
            raise NoCompactable("osc.h5: los atributos del fichero no coinciden")
        a, b = [], []
        f.visit(a.append)
        g.visit(b.append)
        if sorted(a) != sorted(b):
            raise NoCompactable("osc.h5: la estructura no coincide")
        total = sum(f[n].size for n in a if isinstance(f[n], h5py.Dataset))
        hecho = 0
        for n in a:
            o, c = f[n], g[n]
            if not _atributos_iguales(o, c):
                raise NoCompactable(f"osc.h5: los atributos de {n} no coinciden")
            if isinstance(o, h5py.Group):
                continue
            if o.shape != c.shape or o.dtype != c.dtype:
                raise NoCompactable(f"osc.h5: {n} cambia de tamaño o de tipo")
            if o.ndim == 0:
                if not _iguales(o[()], c[()]):
                    raise NoCompactable(f"osc.h5: {n} no coincide")
                continue
            for i in range(0, o.shape[0], BLOQUE):
                if not _iguales(o[i:i + BLOQUE], c[i:i + BLOQUE]):
                    raise NoCompactable(f"osc.h5: {n} no coincide en la muestra {i}")
                hecho += min(BLOQUE, o.shape[0] - i)
                avance("osc.h5: comparando con el original", hecho / max(1, total))


# ----------------------------------------------------------------------------- cdaq_tensiones.tdms
def _texto(v):
    if isinstance(v, np.datetime64):
        return str(v)
    return v if isinstance(v, (str, int, float, bool, np.integer, np.floating)) else str(v)


def _canales_tdms(t):
    """[(nombre en el h5, canal)]: el nombre del canal; con varios grupos que lo repitan, «g<k>_<canal>»."""
    grupos = t.groups()
    nombres = [c.name for g in grupos for c in g.channels()]
    out = []
    for k, g in enumerate(grupos):
        for c in g.channels():
            n = c.name if nombres.count(c.name) == 1 else f"g{k}_{c.name}"
            out.append((n.replace("/", "_"), g, c))
    return out


def _compactar_tdms(src, dst, avance):
    from nptdms import TdmsFile
    # el TDMS se abre por el fichero ya abierto: así nptdms NO usa el .tdms_index (un índice estropeado o de otro
    # fichero haría leer mal, y la comparación posterior leería igual de mal)
    with open(src, "rb") as fh, TdmsFile.open(fh) as t, h5py.File(dst, "w") as g:
        g.attrs["origen"] = "cdaq_tensiones.tdms (registro del driver NI-DAQmx), compactado sin pérdida por compactar_ensayo.py"
        g.attrs["lectura"] = ("voltios = <canal>_tabla[<canal>] (MATLAB: tabla(double(codigos) + 1)); tiempo de la muestra i = "
                              "inicio_unix + i * wf_increment. Con codificacion = directa, <canal> ya son los voltios")
        for k, v in t.properties.items():
            g.attrs["tdms_" + k] = _texto(v)
        canales = _canales_tdms(t)
        total, hecho = sum(len(c) for _, _, c in canales), 0
        if not total and os.path.getsize(src) > 100_000:
            raise NoCompactable("el TDMS no se puede leer (ningún canal con muestras)")
        for nombre, grupo, c in canales:
            n = len(c)
            directa = c.dtype.kind != "f"
            d = tabla = None
            while d is None:                                           # 1.er intento: tabla; si no cabe, directa
                if nombre in g:
                    del g[nombre]
                if directa:
                    d = g.create_dataset(nombre, shape=(n,), dtype=c.dtype, chunks=(min(TROZO, max(1, n)),),
                                         compression="gzip", compression_opts=GZIP, shuffle=True)
                    for i in range(0, n, BLOQUE):
                        d[i:i + BLOQUE] = c[i:i + BLOQUE]
                        avance(f"cDAQ {nombre}: comprimiendo", (hecho + i) / max(1, total))
                    break
                d = g.create_dataset(nombre, shape=(n,), dtype=np.int16, chunks=(min(TROZO, max(1, n)),),
                                     compression="gzip", compression_opts=GZIP, shuffle=True)
                tabla = np.empty(0, dtype=c.dtype)
                orden, ordenada = np.empty(0, dtype=np.int64), tabla
                for i in range(0, n, BLOQUE):
                    x = c[i:i + BLOQUE]
                    u = np.unique(x)
                    nuevos = u[~np.isin(u, tabla)]
                    if np.isnan(u).any() or len(tabla) + len(nuevos) > 32767 or (np.signbit(x) & (x == 0)).any():
                        d, directa = None, True                        # NaN, −0 o demasiados valores: sin tabla
                        break
                    if len(nuevos):
                        tabla = np.concatenate([tabla, nuevos])        # en orden de aparición: los códigos ya dados valen
                        orden = np.argsort(tabla, kind="stable")
                        ordenada = tabla[orden]
                    d[i:i + BLOQUE] = orden[np.searchsorted(ordenada, x)].astype(np.int16)
                    avance(f"cDAQ {nombre}: comprimiendo", (hecho + i) / max(1, total))
            hecho += n
            d.attrs["codificacion"] = "directa" if directa else "tabla"
            d.attrs["grupo_tdms"] = grupo.name
            d.attrs["canal_tdms"] = c.name
            d.attrs["muestras"] = n
            if not directa:
                g.create_dataset(nombre + "_tabla", data=tabla)
            for k, v in c.properties.items():
                d.attrs[k] = _texto(v)
            ini, inc = c.properties.get("wf_start_time"), c.properties.get("wf_increment")
            if isinstance(ini, np.datetime64):
                d.attrs["inicio_unix"] = float((ini - np.datetime64(0, "s")) / np.timedelta64(1, "us")) / 1e6
            if inc:
                d.attrs["srate"] = 1.0 / float(inc)


def _verificar_tdms(src, dst, avance):
    from nptdms import TdmsFile
    with open(src, "rb") as fh, TdmsFile.open(fh) as t, h5py.File(dst, "r") as g:
        canales = _canales_tdms(t)
        total, hecho = sum(len(c) for _, _, c in canales), 0
        for nombre, _, c in canales:
            d = g[nombre]
            if d.shape[0] != len(c):
                raise NoCompactable(f"cDAQ {nombre}: {d.shape[0]} muestras en lugar de {len(c)}")
            tabla = g[nombre + "_tabla"][:] if d.attrs["codificacion"] == "tabla" else None
            for i in range(0, len(c), BLOQUE):
                x = c[i:i + BLOQUE]
                y = d[i:i + BLOQUE] if tabla is None else tabla[d[i:i + BLOQUE]]
                if not _iguales(x, y):
                    raise NoCompactable(f"cDAQ {nombre}: no coincide en la muestra {i}")
                hecho += len(x)
                avance(f"cDAQ {nombre}: comparando con el original", hecho / max(1, total))
            for k, v in c.properties.items():
                if str(d.attrs[k]) != str(_texto(v)):
                    raise NoCompactable(f"cDAQ {nombre}: la propiedad {k} no coincide")


# ----------------------------------------------------------------------------- la carpeta
def compactar(carpeta, papelera=True, avance=None):
    """Compacta lo que haya en la carpeta. Devuelve la ficha {ficheros: {...}, antes_bytes, despues_bytes, ...}.
    avance(texto, fracción) se llama mientras trabaja. No lanza por un fichero que no se pueda compactar: lo anota."""
    avance = avance or (lambda texto, fr: None)
    carpeta = os.path.abspath(carpeta)
    if not os.path.isdir(carpeta):
        raise NoCompactable(f"No existe la carpeta {carpeta}")
    # Restos de una pasada cortada. Un «.compactando» solo existe a la vez que SU original mientras se escribe o se
    # compara: se borra y se repite. Si el original ya no está, es que se cortó justo después de retirarlo (ya
    # verificado): ese fichero ES el bueno y ocupa su sitio. Nunca se borra el único ejemplar de los datos.
    origen_de = {"osc.h5": "osc.h5", "cdaq_tensiones.h5": "cdaq_tensiones.tdms", "ensayo.json": "ensayo.json"}
    for f in os.listdir(carpeta):
        if not f.endswith(TEMPORAL):
            continue
        final = f[:-len(TEMPORAL)]
        origen = origen_de.get(final, final)
        if os.path.exists(os.path.join(carpeta, origen)) or os.path.exists(os.path.join(carpeta, origen + ".original")):
            os.remove(os.path.join(carpeta, f))
        elif not os.path.exists(os.path.join(carpeta, final)):
            os.replace(os.path.join(carpeta, f), os.path.join(carpeta, final))
    if os.path.isfile(os.path.join(carpeta, "cdaq_tensiones.h5")) and not os.path.exists(os.path.join(carpeta, "cdaq_tensiones.tdms")) \
            and os.path.isfile(os.path.join(carpeta, "cdaq_tensiones.tdms_index")):
        (_papelera if papelera else os.remove)(os.path.join(carpeta, "cdaq_tensiones.tdms_index"))   # índice sin su TDMS
    ficha = {"fecha": time.strftime("%Y-%m-%dT%H:%M:%S"), "metodo": f"HDF5 gzip {GZIP} + shuffle, sin pérdida",
             "originales": "Papelera de Windows" if papelera else "al lado, como <nombre>.original", "ficheros": {}}
    t_ini = time.time()

    def retirar(ruta):
        if papelera:
            _papelera(ruta)
        else:
            os.replace(ruta, ruta + ".original")

    def uno(nombre, destino, hacer, verificar, extra=()):
        src, dst = os.path.join(carpeta, nombre), os.path.join(carpeta, destino)
        if not os.path.isfile(src):
            return
        tmp = dst + TEMPORAL
        antes = os.path.getsize(src) + sum(os.path.getsize(os.path.join(carpeta, e)) for e in extra if os.path.isfile(os.path.join(carpeta, e)))
        info = {"antes_bytes": antes}
        ficha["ficheros"][nombre] = info
        try:
            if time.time() - os.path.getmtime(src) < RECIENTE_S:
                raise NoCompactable("escrito hace unos segundos: puede estar grabándose")
            if destino == nombre and _ya_compacto(src):
                info.update(estado="ya estaba compactado", despues_bytes=antes)
                return
            if destino != nombre and os.path.exists(dst):
                raise NoCompactable(f"ya existe {destino}")
            t = time.time()
            st = os.stat(src)
            hacer(src, tmp, avance)
            verificar(src, tmp, avance)
            os.utime(tmp, (st.st_atime, st.st_mtime))                  # la fecha del original
            retirar(src)
            for e in extra:
                if os.path.isfile(os.path.join(carpeta, e)):
                    retirar(os.path.join(carpeta, e))
            os.replace(tmp, dst)
            info.update(estado="compactado y verificado (idéntico al original)", fichero=destino,
                        despues_bytes=os.path.getsize(dst), segundos=round(time.time() - t, 1))
        except Exception as e:
            info.update(estado="SIN COMPACTAR: " + (str(e) if isinstance(e, NoCompactable) else f"{type(e).__name__}: {e}"),
                        despues_bytes=antes)
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass

    uno("osc.h5", "osc.h5", _compactar_h5, _verificar_h5)
    uno("cdaq_tensiones.tdms", "cdaq_tensiones.h5", _compactar_tdms, _verificar_tdms, extra=("cdaq_tensiones.tdms_index",))
    ficha["antes_bytes"] = sum(i["antes_bytes"] for i in ficha["ficheros"].values())
    ficha["despues_bytes"] = sum(i["despues_bytes"] for i in ficha["ficheros"].values())
    ficha["segundos"] = round(time.time() - t_ini, 1)
    ficha["hecho"] = any(i["estado"].startswith("compactado") for i in ficha["ficheros"].values())
    ej = os.path.join(carpeta, "ensayo.json")
    if ficha["hecho"] and os.path.isfile(ej):                         # se deja constancia en la ficha del ensayo
        try:
            with open(ej, encoding="utf-8") as fh:
                j = json.load(fh)
            j["compactado"] = ficha
            if isinstance(j.get("ficheros"), list):
                j["ficheros"] = sorted(os.listdir(carpeta))
            with open(ej + TEMPORAL, "w", encoding="utf-8") as fh:
                json.dump(j, fh, ensure_ascii=False, indent=1)
            os.replace(ej + TEMPORAL, ej)
        except Exception as e:
            ficha["aviso"] = f"no se pudo anotar en ensayo.json: {type(e).__name__}: {e}"
    return ficha


def _mb(b):
    return f"{b / 1e6:,.0f} MB".replace(",", ".")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) != 1:
        sys.exit(__doc__)
    ult = [0.0]

    def _avance(texto, fr):
        if time.time() - ult[0] > 2:
            ult[0] = time.time()
            print(f"  {texto}: {fr * 100:3.0f} %", flush=True)
    try:
        r = compactar(args[0], papelera="--sin-papelera" not in sys.argv, avance=_avance)
    except NoCompactable as e:
        sys.exit(str(e))
    for n, i in r["ficheros"].items():
        print(f"{n}: {i['estado']} · {_mb(i['antes_bytes'])} -> {_mb(i['despues_bytes'])}" + (f" · {i['segundos']} s" if "segundos" in i else ""))
    print(f"TOTAL: {_mb(r['antes_bytes'])} -> {_mb(r['despues_bytes'])} en {r['segundos']} s" if r["ficheros"] else "Nada que compactar en esa carpeta")
    if "--json" in sys.argv:
        print("JSON " + json.dumps(r, ensure_ascii=False))
