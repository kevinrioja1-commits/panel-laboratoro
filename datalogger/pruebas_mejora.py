r"""Pruebas de mejora del datalogger, automaticas.

Hoy hace D1 (perfil del ciclo). Las demas (D2 a D5) se anaden en PRUEBAS cuando esten preparadas.

D1 usa el datalogger.py REAL sin modificarlo: lo ejecuta tal cual (configurar, registrar, cerrar, restaurar) y por
fuera cronometra cada lectura, cada empalme y cada escritura de cada canal. No guarda los datos del registro: el
.h5 es temporal y se borra al acabar cada configuracion (usa --conservar para quedarte con ellos).

Que datalogger.py mide: el que lanza el panel (la constante DATALOGGER de osciloscopio.py) si existe en este PC;
si no, la copia de esta carpeta. El informe dice cual ha sido y su huella. Se puede forzar con --datalogger.

Preparacion: osciloscopio encendido y en la red, con una SENAL en cada canal que vayas a probar (vale la del
compensador de sonda). El lanzador deja la misma marca que datalogger.py (mxo_datalogger_activo.marca): el panel
no toca el osciloscopio mientras dura, como con cualquier datalogger lanzado fuera del panel.

Se lanza solo con las demas pruebas pendientes (pruebas\pendientes.json, id datalogger_d1_perfil_ciclo):
  python pruebas\lanzar_pendientes.py --solo datalogger_d1_perfil_ciclo
o a mano, desde esta carpeta:
  python pruebas_mejora.py                         D1 completa: matriz por defecto, 600 s cada una (1 h aprox.)
  python pruebas_mejora.py --rapida                60 s por configuracion
  python pruebas_mejora.py --host 10.127.105.105   osciloscopio por IP
  python pruebas_mejora.py --canales "1;1,2" --sr 500e3,1e6 --duracion 300
  python pruebas_mejora.py --con-carga             repite cada configuracion con el PC cargado (CPU y disco)
Parar: Ctrl+C, o crear el fichero pruebas_mejora.parar junto a este script. El informe se escribe igualmente con
lo medido hasta entonces.

Resultado: pruebas\informes\datalogger_D1_<fecha>\ con INFORME_D1.md, resumen.json y un CSV por configuracion
(esa carpeta no se sube al repositorio). Al final imprime una linea OK / AVISO / FALLO / OMITIDA por configuracion,
que es lo que lee lanzar_pendientes.py.
Diseno y razones: docs\MEJORAS_DATALOGGER.md.
"""
import argparse
import csv
import datetime as dt
import hashlib
import importlib.util
import json
import math
import multiprocessing
import os
import re
import shutil
import sys
import tempfile
import threading
import time

import numpy as np

AQUI = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.dirname(AQUI)                       # raiz del panel
DL = None                                          # modulo datalogger medido (lo carga main)
PARAR_GLOBAL = os.path.join(AQUI, "pruebas_mejora.parar")
DESCARTAR_CICLOS = 2          # los primeros ciclos incluyen el arranque: no entran en las estadisticas
UMBRAL_SEGURO = 1.5           # margen = ventana / ciclo maximo (el mismo que usa datalogger.py)
UMBRAL_AVISO = 1.2


# ----------------------------------------------------------------------------------------------------------------
# utilidades
def localizar_datalogger(forzado=None):
    """Ruta del datalogger.py a medir: el forzado; si no, el que lanza el panel; si no, la copia de esta carpeta."""
    candidatos = [forzado] if forzado else []
    try:
        with open(os.path.join(RAIZ, "osciloscopio.py"), encoding="utf-8") as fh:
            m = re.search(r'^DATALOGGER\s*=\s*r?"([^"]+)"', fh.read(), re.M)
        if m:
            candidatos.append(m.group(1))
    except OSError:
        pass
    candidatos.append(os.path.join(AQUI, "datalogger.py"))
    for c in candidatos:
        if c and os.path.isfile(c):
            return os.path.abspath(c)
    raise SystemExit("No encuentro datalogger.py. Busque en: " + "; ".join(str(c) for c in candidatos))


def cargar_datalogger(ruta):
    """Importa ESE fichero como modulo 'datalogger' (sin tocarlo) y devuelve (modulo, huella)."""
    spec = importlib.util.spec_from_file_location("datalogger", ruta)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["datalogger"] = mod
    spec.loader.exec_module(mod)
    with open(ruta, "rb") as fh:
        huella = hashlib.sha256(fh.read()).hexdigest()[:12]
    return mod, huella


def estadisticas(xs, escala=1.0):
    """media, p50, p95, p99 y maximo (por defecto en las unidades de entrada x escala)."""
    a = np.asarray(xs, dtype=float) * escala
    if a.size == 0:
        return {"n": 0, "media": None, "p50": None, "p95": None, "p99": None, "max": None}
    return {"n": int(a.size), "media": float(a.mean()), "p50": float(np.percentile(a, 50)),
            "p95": float(np.percentile(a, 95)), "p99": float(np.percentile(a, 99)), "max": float(a.max())}


def f(x, dec=1):
    return "-" if x is None else f"{x:.{dec}f}"


def nombre_config(canales, sr, carga):
    return f"C{''.join(map(str, canales))}_{sr / 1e3:g}kSa_s" + ("_carga" if carga else "")


def esperar_osciloscopio(host, segundos):
    """Intenta abrir el osciloscopio hasta 'segundos' s (0 = un solo intento). Devuelve su *IDN? o lanza error."""
    import pyvisa
    fin = time.time() + segundos
    ultimo = None
    while True:
        try:
            o = pyvisa.ResourceManager().open_resource(f"TCPIP::{host}::hislip0")
            o.timeout = 8000
            idn = o.query("*IDN?").strip()
            o.close()
            return idn
        except Exception as e:
            ultimo = e
            if time.time() >= fin:
                raise RuntimeError(f"No se pudo conectar con el osciloscopio en {host}: {ultimo}. Comprueba la "
                                   "direccion (--host) y que el panel no lo tiene ocupado.")
            print(f"  esperando al osciloscopio en {host}...", flush=True)
            time.sleep(5)


# ----------------------------------------------------------------------------------------------------------------
# carga artificial del PC (opcional)
def _quemar(parar):
    x = 1
    while not parar.is_set():
        for _ in range(300000):
            x = (x * 1103515245 + 12345) & 0xFFFFFFFF


class Carga:
    """CPU (la mitad de los nucleos) y disco (escritura continua de bloques de 32 MB) mientras dura el with."""

    def __init__(self, carpeta):
        self.carpeta = carpeta
        self.parar = multiprocessing.Event()
        self.procs = []
        self.hilo = None

    def __enter__(self):
        for _ in range(max(1, (os.cpu_count() or 2) // 2)):
            p = multiprocessing.Process(target=_quemar, args=(self.parar,), daemon=True)
            p.start()
            self.procs.append(p)
        self.hilo = threading.Thread(target=self._disco, daemon=True)
        self.hilo.start()
        return self

    def _disco(self):
        ruta = os.path.join(self.carpeta, "carga_disco.tmp")
        bloque = os.urandom(32 * 1024 * 1024)
        try:
            while not self.parar.is_set():
                with open(ruta, "wb") as fh:
                    fh.write(bloque)
                    fh.flush()
                    os.fsync(fh.fileno())
        except OSError:
            pass
        finally:
            try:
                os.remove(ruta)
            except OSError:
                pass

    def __exit__(self, *_):
        self.parar.set()
        for p in self.procs:
            p.join(timeout=5)
            if p.is_alive():
                p.terminate()
        if self.hilo:
            self.hilo.join(timeout=10)


# ----------------------------------------------------------------------------------------------------------------
# cronometraje por fuera del datalogger
class Medidor:
    """Envuelve leer / empalme / _anadir del Datalogger para cronometrarlos sin tocar datalogger.py."""

    def __init__(self, DL, dl):
        self.DL, self.dl = DL, dl
        self.activo = True
        self.cur = None
        self.registros = []
        self._empalme_orig = DL.empalme
        leer, anadir, cerrar = dl.leer, dl._anadir, dl._cerrar

        def leer_t(c, fmt="h"):
            t0 = time.perf_counter()
            d = leer(c, fmt)
            t1 = time.perf_counter()
            if self.activo:
                self.cur = {"canal": c, "t_ini": t0, "t_fin": t1, "leer": t1 - t0, "empalme": 0.0, "anadir": 0.0,
                            "pos": None, "nv": 0, "hueco": False, "nuevas": 0, "con_empalme": False}
            return d

        def empalme_t(*a):
            t0 = time.perf_counter()
            r = self._empalme_orig(*a)
            dtm = time.perf_counter() - t0
            if self.activo and self.cur is not None:
                self.cur.update(empalme=dtm, pos=r[0], nv=r[1], con_empalme=True, hueco=r[0] is None)
            return r

        def anadir_t(c, x):
            t0 = time.perf_counter()
            anadir(c, x)
            dtm = time.perf_counter() - t0
            if self.activo and self.cur is not None:
                self.cur.update(anadir=dtm, nuevas=len(x))
                self.registros.append(self.cur)
                self.cur = None

        def cerrar_t(*a):
            self.activo = False           # lo que viene es el cierre (STOP y registro congelado): no cuenta
            return cerrar(*a)

        dl.leer, dl._anadir, dl._cerrar = leer_t, anadir_t, cerrar_t
        DL.empalme = empalme_t

    def quitar(self):
        self.DL.empalme = self._empalme_orig


def analizar(registros, canales, sr, ventana_s, n_ventana):
    """De los registros por lectura saca ciclos, fases y residuo de avance. Descarta los primeros ciclos."""
    primero = canales[0]
    inicios = [i for i, r in enumerate(registros) if r["canal"] == primero]
    ciclos = []
    for k in range(len(inicios) - 1):
        a, b = inicios[k], inicios[k + 1]
        rs = registros[a:b]
        dur = registros[b]["t_ini"] - registros[a]["t_ini"]
        suma = {"leer": sum(r["leer"] for r in rs), "empalme": sum(r["empalme"] for r in rs),
                "anadir": sum(r["anadir"] for r in rs)}
        suma["otros"] = max(0.0, dur - sum(suma.values()))
        ciclos.append({"ciclo": dur, **suma, "registros": rs})
    usados = ciclos[DESCARTAR_CICLOS:]
    ciclo_ms = [c["ciclo"] * 1e3 for c in usados]
    res = {"ciclos_total": len(ciclos), "ciclos_usados": len(usados), "descartados": min(DESCARTAR_CICLOS, len(ciclos)),
           "ventana_s": ventana_s, "ventana_puntos": n_ventana, "muestreo_Sa_s": sr}
    res["ciclo_ms"] = estadisticas(ciclo_ms)
    for fase in ("leer", "empalme", "anadir", "otros"):
        res[f"{fase}_por_ciclo_ms"] = estadisticas([c[fase] * 1e3 for c in usados])
    res["leer_por_lectura_ms"] = estadisticas([r["leer"] * 1e3 for c in usados for r in c["registros"]])
    res["empalme_por_lectura_ms"] = estadisticas([r["empalme"] * 1e3 for c in usados for r in c["registros"]
                                                  if r["con_empalme"]])
    res["anadir_por_lectura_ms"] = estadisticas([r["anadir"] * 1e3 for c in usados for r in c["registros"]])
    medias = {fase: res[f"{fase}_por_ciclo_ms"]["media"] for fase in ("leer", "empalme", "anadir", "otros")}
    if ciclo_ms and all(v is not None for v in medias.values()):
        res["fase_dominante"] = max(medias, key=medias.get)
        tot = sum(medias.values()) or 1.0
        res["reparto_medio_pct"] = {k: round(100 * v / tot, 1) for k, v in medias.items()}
    else:
        res["fase_dominante"], res["reparto_medio_pct"] = None, None
    if ciclo_ms:
        res["margen_sobre_maximo"] = ventana_s * 1e3 / max(ciclo_ms)
        res["margen_sobre_p99"] = ventana_s * 1e3 / res["ciclo_ms"]["p99"]
        res["margen_sobre_media"] = ventana_s * 1e3 / res["ciclo_ms"]["media"]
    else:
        res["margen_sobre_maximo"] = res["margen_sobre_p99"] = res["margen_sobre_media"] = None
    # residuo de avance: muestras nuevas de la lectura k frente al tiempo entre el final de las lecturas k-1 y k.
    # Solo con empalme unico (nv == 1): ahi las muestras nuevas son exactas. Sirve para la idea 1 (hora por lectura).
    resid, ultimo = [], {}
    desde = usados[0]["registros"][0]["t_ini"] if usados else float("inf")
    for r in registros:
        c = r["canal"]
        if c in ultimo and r["t_ini"] >= desde and r["con_empalme"] and r["nv"] == 1 and not r["hueco"]:
            resid.append((r["nuevas"] / sr - (r["t_fin"] - ultimo[c])) * 1e3)
        ultimo[c] = r["t_fin"]
    res["residuo_avance_ms"] = estadisticas(resid)
    res["residuo_avance_std_ms"] = float(np.std(resid)) if resid else None
    res["residuo_avance_abs_max_ms"] = float(np.max(np.abs(resid))) if resid else None
    res["hay_ambiguos_en_lecturas"] = sum(1 for r in registros if r["nv"] > 1)
    res["huecos_en_lecturas"] = sum(1 for r in registros if r["hueco"])
    return res, ciclos


def veredicto(res, huecos):
    if res.get("margen_sobre_maximo") is None:
        return "SIN DATOS"
    m = res["margen_sobre_maximo"]
    if huecos or m < UMBRAL_AVISO:
        return "INSEGURO"
    if m < UMBRAL_SEGURO:
        return "JUSTO"
    return "SEGURO"


def guardar_csv(ruta, registros, ciclos, sr):
    t0 = registros[0]["t_ini"] if registros else 0.0
    resid = {}
    ultimo = {}
    for r in registros:
        c = r["canal"]
        if c in ultimo and r["con_empalme"] and r["nv"] == 1 and not r["hueco"]:
            resid[id(r)] = (r["nuevas"] / sr - (r["t_fin"] - ultimo[c])) * 1e3
        ultimo[c] = r["t_fin"]
    with open(ruta, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["ciclo", "canal", "t_inicio_s", "leer_ms", "empalme_ms", "anadir_ms", "muestras_nuevas",
                    "candidatos_empalme", "hueco", "residuo_avance_ms"])
        for k, c in enumerate(ciclos):
            for r in c["registros"]:
                w.writerow([k, r["canal"], f"{r['t_ini'] - t0:.4f}", f"{r['leer'] * 1e3:.3f}",
                            f"{r['empalme'] * 1e3:.3f}", f"{r['anadir'] * 1e3:.3f}", r["nuevas"], r["nv"],
                            int(r["hueco"]), f"{resid[id(r)]:.4f}" if id(r) in resid else ""])


# ----------------------------------------------------------------------------------------------------------------
# D1
def prueba_d1(a, carpeta_res, estado):
    configs = []
    for carga in ([False, True] if a.con_carga else [False]):
        for canales in a.lista_canales:
            for sr in a.lista_sr:
                configs.append((canales, sr, carga))
    total_s = len(configs) * (a.duracion + 40)
    print(f"D1: {len(configs)} configuraciones x {a.duracion:g} s (+ arranque y cierre) = unos "
          f"{total_s / 60:.0f} min. Parar: Ctrl+C o crear {PARAR_GLOBAL}", flush=True)
    resultados = []
    marca = os.path.join(os.environ.get("TEMP", r"C:\Windows\Temp"), "mxo_datalogger_activo.marca")
    if os.path.exists(marca) and not a.forzar:
        raise SystemExit(f"Hay una marca de datalogger activo ({marca}): otro datalogger o el panel esta "
                         "registrando. Si no es asi, borrala o usa --forzar.")
    for i, (canales, sr, carga) in enumerate(configs, 1):
        if estado["abortar"]:
            break
        nombre = nombre_config(canales, sr, carga)
        print(f"\n=== [{i}/{len(configs)}] {nombre} ===", flush=True)
        r = {"nombre": nombre, "canales": canales, "sr": sr, "carga": carga}
        resultados.append(r)
        div = DL.SR_ADC / sr
        if abs(div - round(div)) > 1e-9:
            r["omitida"] = f"{sr:g} Sa/s no divide exactamente 5 GSa/s"
        elif sr < DL.SR_MIN_ROLL:
            r["omitida"] = f"{sr:g} Sa/s por debajo del minimo en Roll ({DL.SR_MIN_ROLL:g})"
        elif sr * len(canales) > 12.5e6:
            r["omitida"] = f"{sr * len(canales) / 1e6:g} MSa/s en total supera el maximo medido (12,5 MSa/s)"
        if "omitida" not in r:
            ventana = a.ventana
            if ventana is None:
                ventana = DL.ventana_auto(len(canales), sr)
                if ventana is None:
                    r["omitida"] = "no hay ventana que cumpla el margen con este muestreo y estos canales"
                else:
                    ventana = math.ceil(ventana * 10) / 10
                    ventana = max(ventana, math.ceil(2000 / sr * 10) / 10)
            r["ventana_pedida_s"] = ventana
        if "omitida" not in r:
            necesario = sr * len(canales) * 2 * a.duracion * 1.1
            libre = shutil.disk_usage(a.temporal).free
            if necesario > libre * 0.9:
                r["omitida"] = f"falta disco: hacen falta {necesario / 1e9:.1f} GB y hay {libre / 1e9:.1f} GB libres"
        if "omitida" in r:
            print(f"  OMITIDA: {r['omitida']}", flush=True)
            continue
        salida = os.path.join(a.temporal, f"d1_{nombre}.h5")
        args = argparse.Namespace(canales=canales, sr=sr, ventana=r["ventana_pedida_s"], duracion=a.duracion,
                                  proyecto="", salida=salida, host=a.host, no_restaurar=False,
                                  sin_pantalla=a.sin_pantalla, vivo=False)
        estado["salida_actual"] = salida
        dl = med = None
        t_inicio = time.time()
        try:
            with open(marca, "w") as fh:
                fh.write(f"{os.getpid()} {salida}\n")
            ctx = Carga(a.temporal) if carga else None
            try:
                dl = DL.Datalogger(args)
                med = Medidor(DL, dl)
                dl.configurar()
                if ctx:
                    ctx.__enter__()
                dl.registrar()
            finally:
                if ctx:
                    ctx.__exit__(None, None, None)
        except BaseException as e:
            r["error"] = f"{type(e).__name__}: {e}"
            print(f"  ERROR: {r['error']}", flush=True)
            if dl is not None:
                try:
                    dl.cerrar_si_abierto(r["error"])
                except Exception:
                    pass
            if isinstance(e, KeyboardInterrupt):
                estado["abortar"] = True
        finally:
            if med is not None:
                med.quitar()
            if dl is not None:
                try:
                    dl.restaurar()
                except Exception as e:
                    print(f"  AVISO: no se pudo restaurar la configuracion del osciloscopio ({e}): revisalo", flush=True)
                if dl.parar:
                    estado["abortar"] = True
            DL.quitar_marca(marca)
            if not a.conservar:
                for p in (salida, salida + ".parar"):
                    try:
                        os.remove(p)
                    except OSError:
                        pass
        r["duracion_real_s"] = round(time.time() - t_inicio, 1)
        if med is not None and med.registros and dl is not None:
            huecos = sum(len(h) for h in getattr(dl, "huecos", {}).values())
            ambiguos = getattr(dl, "ambiguos", None)
            ventana_real = dl.n / dl.sr
            res, ciclos = analizar(med.registros, canales, dl.sr, ventana_real, dl.n)
            res["huecos"], res["empalmes_ambiguos"] = huecos, ambiguos
            res["ciclo_max_datalogger_ms"] = getattr(dl, "ciclo_max", None) and dl.ciclo_max * 1e3
            n_can = len(canales)
            res["modelo_octubre_ms_por_ciclo"] = DL.t_lectura(dl.n) * n_can * 1e3
            lm = res["leer_por_ciclo_ms"]["media"]
            res["real_sobre_modelo"] = (lm / res["modelo_octubre_ms_por_ciclo"]) if lm else None
            res["veredicto"] = veredicto(res, huecos)
            r["resultado"] = res
            guardar_csv(os.path.join(carpeta_res, f"ciclos_{nombre}.csv"), med.registros, ciclos, dl.sr)
            print(f"  ciclo medio {f(res['ciclo_ms']['media'])} ms, p99 {f(res['ciclo_ms']['p99'])} ms, "
                  f"max {f(res['ciclo_ms']['max'])} ms | ventana {ventana_real:g} s | margen (maximo) "
                  f"{f(res['margen_sobre_maximo'], 2)} | huecos {huecos} | ambiguos {ambiguos} -> {res['veredicto']}",
                  flush=True)
        elif "error" not in r:
            r["error"] = "no se obtuvo ninguna lectura"
    return resultados


def tabla(filas, cabecera):
    out = ["| " + " | ".join(cabecera) + " |", "|" + "|".join(["---"] * len(cabecera)) + "|"]
    out += ["| " + " | ".join(str(x) for x in fila) + " |" for fila in filas]
    return "\n".join(out)


def informe_d1(resultados, a, carpeta_res, idn, interrumpida=False, medido=''):
    L = [f"# Informe D1: perfil del ciclo del datalogger",
         "",
         f"- Fecha: {dt.datetime.now().strftime('%Y-%m-%d %H:%M')}",
         f"- Osciloscopio: {idn}  (host {a.host})",
         f"- datalogger.py medido: {medido}",
         f"- Duracion por configuracion: {a.duracion:g} s. Se descartan los {DESCARTAR_CICLOS} primeros ciclos.",
         f"- Umbrales: margen = ventana / ciclo MAXIMO. Seguro >= {UMBRAL_SEGURO}, justo >= {UMBRAL_AVISO}, "
         "inseguro por debajo o con algun hueco.",
         ""]
    if interrumpida:
        L[2:2] = ["- **Ejecucion interrumpida**: faltan las configuraciones posteriores a las que aparecen.",]
    filas = []
    for r in resultados:
        if "resultado" in r:
            s = r["resultado"]
            filas.append([r["nombre"], f(s["ventana_s"], 2), s["ciclos_usados"], f(s["ciclo_ms"]["media"]),
                          f(s["ciclo_ms"]["p99"]), f(s["ciclo_ms"]["max"]), f(s["margen_sobre_maximo"], 2),
                          s["fase_dominante"], s["huecos"], s["empalmes_ambiguos"], s["veredicto"]])
        else:
            filas.append([r["nombre"], "-", "-", "-", "-", "-", "-", "-", "-", "-",
                          r.get("omitida") or r.get("error") or "sin datos"])
    L += ["## Resumen", "",
          tabla(filas, ["Configuracion", "Ventana (s)", "Ciclos", "Ciclo medio (ms)", "p99 (ms)", "Maximo (ms)",
                        "Margen (maximo)", "Fase dominante", "Huecos", "Ambiguos", "Veredicto"]), ""]
    for r in resultados:
        if "resultado" not in r:
            continue
        s = r["resultado"]
        L += [f"## {r['nombre']}", "",
              f"Canales {r['canales']}, {r['sr']:g} Sa/s, ventana {s['ventana_s']:g} s "
              f"({s['ventana_puntos']} puntos), {'con carga artificial del PC' if r['carga'] else 'sin carga'}.", ""]
        filas = []
        for etiqueta, clave in (("Ciclo completo", "ciclo_ms"), ("Lectura (suma de canales)", "leer_por_ciclo_ms"),
                                ("Empalme (suma de canales)", "empalme_por_ciclo_ms"),
                                ("Escritura en el .h5 (suma de canales)", "anadir_por_ciclo_ms"),
                                ("Otros (volcado a disco, mensajes)", "otros_por_ciclo_ms")):
            e = s[clave]
            filas.append([etiqueta, f(e["media"]), f(e["p50"]), f(e["p95"]), f(e["p99"]), f(e["max"])])
        L += [tabla(filas, ["Fase por ciclo", "Media (ms)", "p50", "p95", "p99", "Maximo"]), ""]
        if s["reparto_medio_pct"]:
            L.append("Reparto del ciclo medio: " + ", ".join(f"{k} {v} %" for k, v in s["reparto_medio_pct"].items())
                     + f". Fase dominante: **{s['fase_dominante']}**.")
        L.append(f"Margen sobre el ciclo maximo {f(s['margen_sobre_maximo'], 2)}, sobre el p99 "
                 f"{f(s['margen_sobre_p99'], 2)}, sobre la media {f(s['margen_sobre_media'], 2)}.")
        if s.get("real_sobre_modelo"):
            L.append(f"Modelo de coste de lectura de octubre: {f(s['modelo_octubre_ms_por_ciclo'])} ms por ciclo. "
                     f"Lectura real media: {f(s['leer_por_ciclo_ms']['media'])} ms (real / modelo = "
                     f"{s['real_sobre_modelo']:.2f}).")
        ra = s["residuo_avance_ms"]
        if ra["n"]:
            L.append(f"Residuo de avance (idea 1): {ra['n']} lecturas con empalme unico; desviacion tipica "
                     f"{f(s['residuo_avance_std_ms'], 3)} ms, maximo absoluto {f(s['residuo_avance_abs_max_ms'], 3)} ms. "
                     f"Una muestra dura {1e3 / r['sr']:.4f} ms.")
        L.append(f"Huecos: {s['huecos']}. Empalmes ambiguos (contador de datalogger.py): {s['empalmes_ambiguos']}.")
        if s["ciclos_usados"] < 30:
            L.append(f"**Aviso:** solo {s['ciclos_usados']} ciclos con estadistica (el registro se corto o los ciclos "
                     "son muy largos). Las cifras son poco fiables: repetir con mas duracion.")
        if "error" in r:
            L.append(f"**Aviso:** la configuracion termino con error: {r['error']}")
        L.append("")
    L += ["## Como leerlo", "",
          "- El **margen sobre el ciclo maximo** es lo que decide: un ciclo atascado una sola vez ya puede dejar sin "
          "solape. La media engana.",
          "- La **fase dominante** dice que acelerar primero (idea 4). Si domina la lectura, el limite es el enlace con "
          "el osciloscopio; si domina la escritura, bloques o hilo aparte; si domina el empalme, optimizar la busqueda.",
          "- **Real / modelo** cerca de 1 significa que el modelo de octubre sigue valiendo; muy por encima, que la "
          "ventana automatica se queda corta en este equipo.",
          "- El **residuo de avance** es cuanto se equivoca el reloj del PC al predecir cuantas muestras nuevas entraron. "
          "Si es mucho menor que el periodo de la senal, el reloj basta para elegir bien entre candidatos; si no, no.",
          "- Una configuracion **INSEGURA** o **JUSTA** no es un fallo del programa: es la ventana la que hay que "
          "ampliar o el ciclo el que hay que acortar.", ""]
    ruta = os.path.join(carpeta_res, "INFORME_D1.md")
    with open(ruta, "w", encoding="utf-8") as fh:
        fh.write("\n".join(L))
    return ruta


def lineas_para_lanzador(resultados):
    """Una linea OK / AVISO / FALLO / OMITIDA por configuracion, en el formato que lee lanzar_pendientes.py.
    D1 mide, no valida: una configuracion JUSTA o INSEGURA es un AVISO (dato para decidir), no un FALLO."""
    print("\nRESUMEN D1", flush=True)
    for r in resultados:
        if "omitida" in r:
            print(f"OMITIDA  {r['nombre']}: {r['omitida']}", flush=True)
        elif "resultado" not in r:
            print(f"FALLO    {r['nombre']}: {r.get('error', 'sin datos')}", flush=True)
        else:
            s = r["resultado"]
            txt = (f"{r['nombre']}: ciclo medio {f(s['ciclo_ms']['media'])} ms, max {f(s['ciclo_ms']['max'])} ms, "
                   f"ventana {s['ventana_s']:g} s, margen {f(s['margen_sobre_maximo'], 2)}, fase dominante "
                   f"{s['fase_dominante']}, huecos {s['huecos']}, ambiguos {s['empalmes_ambiguos']}")
            if "error" in r:
                print(f"FALLO    {txt} (termino con error: {r['error']})", flush=True)
            elif s["veredicto"] == "SEGURO":
                print(f"OK       {txt}", flush=True)
            else:
                print(f"AVISO    {txt} -> {s['veredicto']}", flush=True)


PRUEBAS = {"D1": prueba_d1}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--pruebas", default="D1", help="cuales ejecutar, separadas por comas (hoy solo D1)")
    p.add_argument("--host", default=None, help="osciloscopio (por defecto, el de datalogger.py)")
    p.add_argument("--duracion", type=float, default=600, help="s de registro por configuracion (600)")
    p.add_argument("--rapida", action="store_true", help="60 s por configuracion")
    p.add_argument("--canales", default="1;1,2;1,2,3,4", help="conjuntos de canales separados por ';'")
    p.add_argument("--sr", default="100e3,1e6", help="muestreos por canal separados por ','")
    p.add_argument("--ventana", type=float, default=None, help="fijar la ventana (s); por defecto la automatica")
    p.add_argument("--con-carga", action="store_true", help="repetir cada configuracion con el PC cargado")
    p.add_argument("--sin-pantalla", action="store_true", help="como datalogger.py --sin-pantalla")
    p.add_argument("--esperar", type=float, default=0, help="s esperando a que el osciloscopio responda")
    p.add_argument("--salida", default=None, help="carpeta de resultados (por defecto, pruebas\\informes\\datalogger_D1_<fecha>)")
    p.add_argument("--temporal", default=None, help="carpeta de los .h5 temporales")
    p.add_argument("--conservar", action="store_true", help="no borrar los .h5 temporales")
    p.add_argument("--forzar", action="store_true", help="ignorar una marca de datalogger activo")
    p.add_argument("--datalogger", default=None, help="ruta de un datalogger.py concreto que medir")
    a = p.parse_args()
    if a.rapida:
        a.duracion = 60
    a.lista_canales = [[int(c) for c in grupo.split(",")] for grupo in a.canales.split(";") if grupo.strip()]
    a.lista_sr = [float(s) for s in a.sr.split(",") if s.strip()]
    global DL
    ruta_dl = localizar_datalogger(a.datalogger)
    DL, huella = cargar_datalogger(ruta_dl)
    a.medido = f"{ruta_dl} (sha256 {huella})"
    print(f"Midiendo: {a.medido}", flush=True)
    a.host = a.host or DL.HOST
    a.temporal = a.temporal or tempfile.gettempdir()
    os.makedirs(a.temporal, exist_ok=True)
    sel = [x.strip().upper() for x in a.pruebas.split(",") if x.strip()]
    for x in sel:
        if x not in PRUEBAS:
            sys.exit(f"La prueba {x} aun no esta preparada. Disponibles: {', '.join(PRUEBAS)}")
    try:
        os.remove(PARAR_GLOBAL)
    except OSError:
        pass
    print("Comprobando el osciloscopio...", flush=True)
    try:
        idn = esperar_osciloscopio(a.host, a.esperar)
    except RuntimeError as e:
        sys.exit(str(e))
    print(f"Conectado: {idn}", flush=True)
    carpeta_res = a.salida or os.path.join(RAIZ, "pruebas", "informes",
                                           "datalogger_D1_" + dt.datetime.now().strftime("%Y%m%d_%H%M%S"))
    os.makedirs(carpeta_res, exist_ok=True)
    estado = {"abortar": False, "salida_actual": None}

    def vigilante():                      # fichero .parar global: se traduce al .parar del datalogger en curso
        while not estado.get("fin"):
            if os.path.exists(PARAR_GLOBAL):
                estado["abortar"] = True
                if estado["salida_actual"]:
                    try:
                        open(estado["salida_actual"] + ".parar", "w").close()
                    except OSError:
                        pass
            time.sleep(1)

    threading.Thread(target=vigilante, daemon=True).start()
    resultados = []
    try:
        for x in sel:
            resultados += PRUEBAS[x](a, carpeta_res, estado)
    finally:
        estado["fin"] = True
        with open(os.path.join(carpeta_res, "resumen.json"), "w", encoding="utf-8") as fh:
            json.dump(resultados, fh, ensure_ascii=False, indent=1, default=str)
        ruta = informe_d1(resultados, a, carpeta_res, idn, estado['abortar'], a.medido)
        try:
            os.remove(PARAR_GLOBAL)
        except OSError:
            pass
        print(f"\nInforme: {ruta}", flush=True)
        lineas_para_lanzador(resultados)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
