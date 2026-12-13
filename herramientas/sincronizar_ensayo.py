"""Sincronía de tiempos de un ensayo ya terminado y COMPACTADO (11-nov-2026): la mide, la corrige y deja escrito el
error que queda. Método y medidas: Contexto Claude\\sincronia\\SINCRONIA_TIEMPOS_20261111.md.

Qué hace con la carpeta de un ensayo (osc.h5 + cdaq_tensiones.h5 + cdaq.csv + siglent.csv):

  1. OSCILOSCOPIO frente a cDAQ. El osciloscopio no da hora propia: el datalogger estima su inicio con el reloj del
     PC y esa estimación se va decenas de ms, distinto en cada registro. Si un canal del osciloscopio y una tensión
     del cDAQ miden la MISMA señal (p. ej. la Vf del LED), cada cambio de corriente es un flanco que tiene que caer a
     la misma hora en los dos: se emparejan los flancos, se saca el desfase (y la deriva entre relojes) y se corrige
     `inicio_unix` de osc.h5 para que coincidan a mitad del registro. El valor original queda en `inicio_unix_medido`.
     Solo cambian atributos: las muestras no se tocan.
  2. TERMOPARES frente a tensión del cDAQ, solo en ensayos ANTERIORES al inicio común por hardware (11-nov): los
     termopares se sellaban tarde. Con --termopares-ms X se adelantan X ms sus filas de cdaq.csv (el original queda
     como cdaq.csv.sin_corregir) y se anota en la cabecera.
  3. SIGLENT: no se corrige (lee cada ~0,74 s); se mide cuánto tarda cada cambio real en aparecer en sus lecturas.
  4. Todo queda en ensayo.json → «sincronia», con el error estimado de cada pareja de equipos.

Uso: python sincronizar_ensayo.py <carpeta> [--termopares-ms X] [--motivo "texto"] [--solo-medir] [--json]
"""
import csv
import json
import os
import sys
import time

import h5py
import numpy as np

SALTO_MIN_V = 0.03          # flanco: cambio de más de esto en 3 ms (medias de 1 ms)
SALTO_FIABLE_V = 0.10       # para el desfase solo cuentan los flancos grandes
MIN_FLANCOS = 5
TROZO = 20_000_000


class SinSincronia(Exception):
    pass


def _medias_ms(leer, n, sr):
    """Medias de 1 ms de un canal largo, leyéndolo por trozos. leer(a, b) -> voltios."""
    B = int(round(sr / 1000))
    out = []
    for a in range(0, n, TROZO - TROZO % B):
        y = leer(a, min(n, a + TROZO - TROZO % B))
        y = y[: (len(y) // B) * B]
        if len(y):
            out.append(y.reshape(-1, B).mean(1))
    return np.concatenate(out) if out else np.zeros(0), B


def _flancos(x):
    dx = x[3:] - x[:-3]
    idx = np.flatnonzero(np.abs(dx) > SALTO_MIN_V)
    gr = []
    for i in idx:
        if not gr or i - gr[-1][1] > 50:
            gr.append([i, i])
        else:
            gr[-1][1] = i
    return [(a + b) // 2 + 1 for a, b in gr]


def _fino(leer, k_ms, B, n):
    """(muestra exacta donde cruza el punto medio, tamaño del salto) de un flanco localizado en el ms k_ms."""
    a = max(0, (k_ms - 30) * B)
    y = leer(a, min(n, a + 60 * B))
    if len(y) < 40 * B:
        return None
    v0, v1 = np.median(y[:10 * B]), np.median(y[-10 * B:])
    if abs(v1 - v0) < SALTO_MIN_V:
        return None
    s = (y > (v0 + v1) / 2) if v1 > v0 else (y < (v0 + v1) / 2)
    q = np.flatnonzero(s)
    return (a + int(q[0]), float(v1 - v0)) if len(q) else None


def _canal_osc(f, nombre):
    d = f[nombre]
    g, o = float(d.attrs["ganancia_V"]), float(d.attrs["offset_V"])
    return d, (lambda a, b: d[a:b] * g + o)


def _canal_daq(f, nombre):
    d = f[nombre]
    if d.attrs.get("codificacion", "tabla") == "tabla":
        tab = f[nombre + "_tabla"][:]
        return d, (lambda a, b: tab[d[a:b]])
    return d, (lambda a, b: d[a:b].astype(float))


def medir_osc_daq(carpeta, ajuste_daq=None):
    """Desfase entre osc.h5 y cdaq_tensiones.h5 por flancos comunes. Devuelve el dict de la medida (o lanza
    SinSincronia). Las horas del osciloscopio se toman SIEMPRE de inicio_unix_medido si existe (lo que estimó el
    datalogger), para que repetir la medida dé lo mismo."""
    fo, fd = os.path.join(carpeta, "osc.h5"), os.path.join(carpeta, "cdaq_tensiones.h5")
    if not (os.path.isfile(fo) and os.path.isfile(fd)):
        raise SinSincronia("faltan osc.h5 o cdaq_tensiones.h5 (¿ensayo sin compactar o sin cDAQ?)")
    mejor = None
    with h5py.File(fo, "r") as o, h5py.File(fd, "r") as q:
        sr = float(o.attrs.get("srate_nominal", o.attrs["srate"]))   # la que declaró el osciloscopio, no la corregida
        t0o = float(o.attrs.get("inicio_unix_medido", o.attrs["inicio_unix"]))
        for nd in [k for k in q if not k.endswith("_tabla")]:
            dd, ld = _canal_daq(q, nd)
            fs, t0d = float(dd.attrs["srate"]), float(dd.attrs["inicio_unix"])
            if ajuste_daq is not None:                             # hora del panel = la del driver + lo medido ahora
                t0d = float(dd.attrs.get("inicio_unix_driver", dd.attrs["inicio_unix"])) + ajuste_daq
            daq, B2 = _medias_ms(ld, dd.shape[0], fs)
            fl_d = np.array(_flancos(daq))
            for no in sorted(k for k in o if k.startswith("C")):
                do, lo = _canal_osc(o, no)
                desf = float(do.attrs.get("desfase_muestras", 0)) / sr
                osc, B = _medias_ms(lo, do.shape[0], sr)
                pares = []
                for k in _flancos(osc):
                    r = _fino(lo, k, B, do.shape[0])
                    if r is None or not len(fl_d):
                        continue
                    to = t0o + desf + r[0] / sr
                    kd = (to - t0d) * 1000
                    j = fl_d[np.argmin(np.abs(fl_d - kd))]
                    if abs(j - kd) > 1500:
                        continue
                    rd = _fino(ld, int(j), B2, dd.shape[0])
                    if rd is None or np.sign(rd[1]) != np.sign(r[1]) or not 0.5 < abs(rd[1] / r[1]) < 2.0:
                        continue                                   # no es el mismo flanco (otro sentido u otro tamaño)
                    pares.append((to, t0d + rd[0] / fs, abs(r[1])))
                p = np.array(pares)
                if len(p) and (p[:, 2] > SALTO_FIABLE_V).sum() >= MIN_FLANCOS:
                    g = p[p[:, 2] > SALTO_FIABLE_V]
                    dif = g[:, 1] - g[:, 0]                        # hora cDAQ − hora osciloscopio
                    med = np.median(dif)
                    b = g[np.abs(dif - med) < 0.02]                # fuera los emparejamientos raros (> 20 ms del resto)
                    if len(b) < MIN_FLANCOS:
                        continue
                    for _ in range(3):                             # recta robusta: fuera lo que se aparta > 3 ms
                        tr = b[:, 0] - t0o
                        dif = b[:, 1] - b[:, 0]
                        pol = np.polyfit(tr, dif, 1) if tr[-1] - tr[0] > 60 else np.array([0.0, np.median(dif)])
                        resid = dif - np.polyval(pol, tr)
                        bien = np.abs(resid - np.median(resid)) < 0.003
                        if bien.all() or bien.sum() < MIN_FLANCOS:
                            break
                        b = b[bien]
                    dur = do.shape[0] / sr
                    m = {"canal_osc": no, "canal_cdaq": nd, "flancos": int(len(b)), "flancos_descartados": int(len(g) - len(b)),
                         "desfase_inicio_s": float(np.polyval(pol, 0)), "desfase_mitad_s": float(np.polyval(pol, dur / 2)),
                         "desfase_final_s": float(np.polyval(pol, dur)), "deriva_ppm": float(pol[0] * 1e6),
                         "residuo_ms": float(resid.std() * 1000), "residuo_max_ms": float(np.abs(resid).max() * 1000),
                         "duracion_s": float(dur), "inicio_osc_medido": t0o, "flancos_t": [(float(a), float(c)) for a, c, _ in b]}
                    if mejor is None or m["flancos"] > mejor["flancos"]:
                        mejor = m
    if mejor is None:
        raise SinSincronia("ningún canal del osciloscopio comparte flancos con una tensión del cDAQ (hacen falta "
                           f"{MIN_FLANCOS} cambios de más de {SALTO_FIABLE_V * 1000:.0f} mV)")
    return mejor


def medir_csv_h5(carpeta):
    """Las muestras completas del cDAQ (cdaq_tensiones.h5) llevan la hora que puso el DRIVER al arrancar la tarea; las
    medias de 0,1 s de cdaq.csv y los termopares llevan la hora del PANEL (la que comparten los dos módulos). Son el
    mismo reloj del chasis, pero el origen puede diferir unos ms (30 ms en un ensayo). Se mide con los flancos: un
    flanco cae dentro de una media de 0,1 s y esa media intermedia dice en qué fracción del intervalo ocurrió.
    Devuelve {desfase_s (hora del panel − hora del driver), flancos, dispersion_ms} o None."""
    fd, fc = os.path.join(carpeta, "cdaq_tensiones.h5"), os.path.join(carpeta, "cdaq.csv")
    if not (os.path.isfile(fd) and os.path.isfile(fc)):
        return None
    rows = [r for r in csv.reader(l for l in open(fc, encoding="utf-8") if not l.startswith("#"))]
    h = {k: j for j, k in enumerate(rows[0])}
    canales = None
    for l in open(fc, encoding="utf-8"):
        if l.startswith("# canales:"):
            canales = l
            break
        if not l.startswith("#"):
            break
    import re
    mapa = dict((f"v{n}", nom.strip()) for nom, n in re.findall(r"([^;=:]+?)\s*=\s*tensiones\s+ai(\d+)", canales or ""))
    with h5py.File(fd, "r") as q:
        for nd in [k for k in q if not k.endswith("_tabla")]:
            col = next((k for k in rows[0] if k.rsplit("_", 1)[0] == mapa.get(nd)), None)
            if col is None:
                continue
            cv = np.array([(float(r[h["t_unix_s"]]), float(r[h[col]])) for r in rows[1:] if len(r) > h[col] and r[h[col]]])
            dd, ld = _canal_daq(q, nd)
            fs = float(dd.attrs["srate"])
            t0d = float(dd.attrs.get("inicio_unix_driver", dd.attrs["inicio_unix"]))
            daq, B2 = _medias_ms(ld, dd.shape[0], fs)
            est = []
            for k in _flancos(daq):
                r = _fino(ld, k, B2, dd.shape[0])
                if r is None or abs(r[1]) < SALTO_FIABLE_V:
                    continue
                td = t0d + r[0] / fs
                i = int(np.searchsorted(cv[:, 0], td))
                if not 4 <= i < len(cv) - 4:
                    continue
                v0, v1 = np.median(cv[i - 4:i - 1, 1]), np.median(cv[i + 2:i + 5, 1])
                if abs(v1 - v0) < SALTO_FIABLE_V / 2:
                    continue
                for j in (i - 1, i, i + 1):
                    fr = (cv[j, 1] - v0) / (v1 - v0)
                    if 0.1 < fr < 0.9:                             # la media que contiene el flanco
                        est.append(cv[j, 0] + 0.05 - fr * 0.1 - td)
                        break
            if len(est) >= MIN_FLANCOS:
                est = np.array(est)
                med = float(np.median(est))
                bien = est[np.abs(est - med) < 0.01]
                return {"canal": nd, "desfase_s": float(np.median(bien)), "flancos": int(len(bien)),
                        "dispersion_ms": float(bien.std() * 1000)}
    return None


def corregir_h5_cdaq(carpeta, c):
    """Pasa cdaq_tensiones.h5 a la hora del panel (la de cdaq.csv y los termopares). Solo atributos."""
    fd = os.path.join(carpeta, "cdaq_tensiones.h5")
    st = os.stat(fd)
    with h5py.File(fd, "r+") as q:
        for nd in [k for k in q if not k.endswith("_tabla")]:
            d = q[nd]
            if "inicio_unix_driver" not in d.attrs:
                d.attrs["inicio_unix_driver"] = float(d.attrs["inicio_unix"])
            d.attrs["inicio_unix"] = float(d.attrs["inicio_unix_driver"]) + c["desfase_s"]
            d.attrs["sincronia"] = (f"inicio_unix pasado a la hora del panel (la de cdaq.csv y los termopares): "
                                    f"{c['desfase_s'] * 1000:+.2f} ms sobre la del driver, por {c['flancos']} flancos")
    os.utime(fd, (st.st_atime, st.st_mtime))


def medir_siglent(carpeta, flancos_t):
    """Cuánto tarda cada cambio real (hora del flanco en el cDAQ) en verse en siglent.csv."""
    f = os.path.join(carpeta, "siglent.csv")
    if not os.path.isfile(f) or not flancos_t:
        return None
    rs = [r for r in csv.reader(l for l in open(f, encoding="utf-8") if not l.startswith("#"))]
    h = {k: j for j, k in enumerate(rs[0])}
    cols = [k for k in rs[0] if k.endswith("_I")]
    mejor = None
    for col in cols:
        sg = np.array([(float(r[h["t_unix_s"]]), float(r[h[col]])) for r in rs[1:] if len(r) > h[col] and r[h[col]] and r[h["t_unix_s"]]])
        if len(sg) < 20:
            continue
        ret = []
        for _, td in flancos_t:
            i = int(np.searchsorted(sg[:, 0], td))
            if not 2 <= i < len(sg) - 1:
                continue
            antes = sg[i - 1, 1]                                    # última lectura anterior al flanco
            j = next((j for j in range(i, min(i + 3, len(sg))) if abs(sg[j, 1] - antes) > 0.03), None)
            if j is not None:
                ret.append(sg[j, 0] - td)
        if len(ret) >= MIN_FLANCOS and (mejor is None or len(ret) > mejor["flancos"]):
            ret = np.array(ret)
            mejor = {"canal": col[:-2], "flancos": int(len(ret)), "periodo_lectura_s": float(np.median(np.diff(sg[:, 0]))),
                     "retraso_p5_s": float(np.percentile(ret, 5)), "retraso_mediana_s": float(np.median(ret)),
                     "retraso_p95_s": float(np.percentile(ret, 95))}
    return mejor


def corregir_osc(carpeta, m):
    """Mueve inicio_unix de osc.h5 para que coincida con el cDAQ a mitad del registro. Solo atributos."""
    fo = os.path.join(carpeta, "osc.h5")
    st = os.stat(fo)
    with h5py.File(fo, "r+") as o:
        if "inicio_unix_medido" not in o.attrs:
            o.attrs["inicio_unix_medido"] = float(o.attrs["inicio_unix"])
            if "inicio_ref" in o.attrs:
                o.attrs["inicio_ref_medido"] = o.attrs["inicio_ref"]
        # 11-nov (propuesta 3): se corrige el INICIO y también la VELOCIDAD de muestreo. El reloj del osciloscopio
        # y el del chasis del cDAQ difieren 1-2 ppm: hora cDAQ de la muestra i = inicio + desfase0 + (1 + ρ)·i/sr.
        # Guardando sr/(1 + ρ) como «srate», todo el que lea el fichero (visor, panel) queda alineado de principio
        # a fin, no solo a mitad del registro. La nominal queda en «srate_nominal».
        if "srate_nominal" not in o.attrs:
            o.attrs["srate_nominal"] = float(o.attrs["srate"])
        rho = m["deriva_ppm"] * 1e-6
        o.attrs["srate"] = float(o.attrs["srate_nominal"]) / (1.0 + rho)
        nuevo = float(o.attrs["inicio_unix_medido"]) + m["desfase_inicio_s"]
        o.attrs["inicio_unix"] = nuevo
        o.attrs["inicio"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(nuevo)) + f".{int(round(nuevo % 1 * 1000)) % 1000:03d}"
        o.attrs["inicio_ref"] = (f"alineado con el cDAQ ({m['canal_cdaq']}) por {m['flancos']} flancos comunes de {m['canal_osc']}: "
                                 f"inicio corregido {m['desfase_inicio_s'] * 1000:+.2f} ms y velocidad de muestreo {m['deriva_ppm']:+.3f} ppm "
                                 f"(residuo {m['residuo_ms']:.3f} ms; sincronizar_ensayo.py)")
        o.attrs["sincronia_desfase_s"] = m["desfase_inicio_s"]
        o.attrs["sincronia_deriva_ppm"] = m["deriva_ppm"]
        o.attrs["sincronia_residuo_ms"] = m["residuo_ms"]
        o.attrs["sincronia_flancos"] = m["flancos"]
    os.utime(fo, (st.st_atime, st.st_mtime))                      # misma fecha: las cachés de niveles siguen valiendo


def corregir_termopares(carpeta, ms, motivo):
    """Adelanta ms milisegundos las filas de termopares de cdaq.csv (las que no llevan tensión). El original queda
    como cdaq.csv.sin_corregir. Devuelve filas movidas. Si ya estaba corregido, parte del original."""
    f = os.path.join(carpeta, "cdaq.csv")
    orig = f + ".sin_corregir"
    if not os.path.isfile(orig):
        os.replace(f, orig)
    st = os.stat(orig)
    cab, filas, nombres = [], [], None
    with open(orig, encoding="utf-8", newline="") as fh:
        for l in fh:
            l = l.rstrip("\r\n")
            if l.startswith("#"):
                if not l.startswith("# sincronia:"):
                    cab.append(l)
            elif nombres is None:
                nombres = l.split(",")
            elif l:
                filas.append(l.split(","))
    it, ir = nombres.index("t_unix_s"), nombres.index("t_rel_s")
    c_tc = [j for j, k in enumerate(nombres) if k.endswith(("_C", "_F", "_K")) and j > ir]
    c_v = [j for j, k in enumerate(nombres) if j > ir and j not in c_tc and k not in ("avisos", "marcas")]
    d = ms / 1000.0
    movidas = 0
    for r in filas:
        if any(r[j] for j in c_tc if j < len(r)) and not any(r[j] for j in c_v if j < len(r)):
            t = float(r[it]) - d
            r[it], r[ir] = f"{t:.3f}", f"{float(r[ir]) - d:.3f}"
            r[0] = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(t)) + f".{int(round(t % 1 * 1000)) % 1000:03d}"
            movidas += 1
    filas.sort(key=lambda r: float(r[it]))                         # siguen intercaladas en orden de tiempo
    cab.append(f"# sincronia: termopares adelantados {ms:.1f} ms respecto a la tension ({motivo}); original en cdaq.csv.sin_corregir")
    with open(f, "w", encoding="utf-8", newline="") as fh:
        fh.write("\r\n".join(cab + [",".join(nombres)] + [",".join(r) for r in filas]) + "\r\n")
    os.utime(f, (st.st_atime, st.st_mtime))
    return movidas


def sincronizar(carpeta, termopares_ms=None, motivo="", solo_medir=False):
    carpeta = os.path.abspath(carpeta)
    ficha = {"fecha": time.strftime("%Y-%m-%dT%H:%M:%S"),
             "referencia": "hora del panel para el cDAQ (la misma para la tension y los termopares); el osciloscopio se alinea a ella"}
    c = None
    try:
        c = medir_csv_h5(carpeta)
        if c:
            ficha["cdaq_muestras_completas"] = dict(c, corregido=not solo_medir,
                                                    nota="cdaq_tensiones.h5 (hora del driver) pasado a la hora del panel")
            if not solo_medir:
                corregir_h5_cdaq(carpeta, c)
    except Exception as e:
        ficha["cdaq_muestras_completas"] = {"corregido": False, "motivo": f"{type(e).__name__}: {e}"}
    try:
        m = medir_osc_daq(carpeta, c["desfase_s"] if c else None)
        fl = m.pop("flancos_t")
        ficha["osciloscopio_cdaq"] = dict(m, corregido=not solo_medir,
                                          error_restante_ms=round(m["residuo_max_ms"], 3),
                                          nota="corregidos el inicio y la velocidad de muestreo: el error que queda es el residuo de los flancos")
        if not solo_medir:
            corregir_osc(carpeta, m)
        sg = medir_siglent(carpeta, fl)
        if sg:
            ficha["siglent"] = dict(sg, corregido=False, nota="el instante real de cada cambio es el flanco de la tension, no la lectura de la fuente")
    except SinSincronia as e:
        ficha["osciloscopio_cdaq"] = {"corregido": False, "motivo": str(e)}
    if termopares_ms is not None:
        ficha["termopares_tension"] = {"corregido": not solo_medir, "adelantados_ms": termopares_ms, "motivo": motivo}
        if not solo_medir:
            ficha["termopares_tension"]["filas"] = corregir_termopares(carpeta, termopares_ms, motivo)
    ej = os.path.join(carpeta, "ensayo.json")
    if not solo_medir and os.path.isfile(ej):
        with open(ej, encoding="utf-8") as fh:
            j = json.load(fh)
        ant = j.get("sincronia") or {}
        if "termopares_tension" in ant and "termopares_tension" not in ficha:
            ficha["termopares_tension"] = ant["termopares_tension"]
        j["sincronia"] = ficha
        if isinstance(j.get("ficheros"), list):
            j["ficheros"] = sorted(os.listdir(carpeta))
        with open(ej + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(j, fh, ensure_ascii=False, indent=1)
        os.replace(ej + ".tmp", ej)
    return ficha


if __name__ == "__main__":
    args = sys.argv[1:]
    def valor(nombre):
        return args[args.index(nombre) + 1] if nombre in args else None
    carpetas = [a for i, a in enumerate(args) if not a.startswith("--") and (i == 0 or args[i - 1] not in ("--termopares-ms", "--motivo"))]
    if len(carpetas) != 1:
        sys.exit(__doc__)
    tms = valor("--termopares-ms")
    r = sincronizar(carpetas[0], float(tms) if tms else None, valor("--motivo") or "", "--solo-medir" in args)
    o = r.get("osciloscopio_cdaq", {})
    if "desfase_mitad_s" in o:
        print(f"osciloscopio ({o['canal_osc']}) vs cDAQ ({o['canal_cdaq']}): {o['flancos']} flancos; desfase {o['desfase_inicio_s'] * 1000:+.1f} ms al empezar, "
              f"{o['desfase_mitad_s'] * 1000:+.1f} a la mitad, {o['desfase_final_s'] * 1000:+.1f} al final (deriva {o['deriva_ppm']:+.2f} ppm); "
              f"residuo {o['residuo_ms']:.3f} ms (máx {o['residuo_max_ms']:.3f}); {'CORREGIDOS inicio y velocidad' if o['corregido'] else 'sin corregir'}; error restante ≤ {o['error_restante_ms']} ms")
    else:
        print("osciloscopio vs cDAQ:", o.get("motivo"))
    cm = r.get("cdaq_muestras_completas", {})
    if "desfase_s" in cm:
        print(f"cDAQ, muestras completas vs cdaq.csv: hora del panel − hora del driver = {cm['desfase_s'] * 1000:+.2f} ms ({cm['flancos']} flancos, dispersión {cm['dispersion_ms']:.2f} ms); {'CORREGIDO' if cm['corregido'] else 'sin corregir'}")
    if "siglent" in r:
        s = r["siglent"]
        print(f"Siglent {s['canal']}: lee cada {s['periodo_lectura_s']:.2f} s; el cambio aparece {s['retraso_p5_s']:+.2f} / {s['retraso_mediana_s']:+.2f} / {s['retraso_p95_s']:+.2f} s después (p5 / mediana / p95, {s['flancos']} flancos)")
    if "termopares_tension" in r:
        t = r["termopares_tension"]
        print(f"termopares: adelantados {t['adelantados_ms']} ms ({t.get('filas', 0)} filas){'' if t['corregido'] else ' [solo medida]'}")
    if "--json" in args:
        print("JSON " + json.dumps(r, ensure_ascii=False))
