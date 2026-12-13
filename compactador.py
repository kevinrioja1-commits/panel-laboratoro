"""Compactación automática de los ensayos terminados (11-nov-2026, «Ensayo compacto» aprobado por el usuario).

Al terminar un ensayo, su carpeta entra en una cola. Un hilo la va compactando SIN PÉRDIDA con
herramientas/compactar_ensayo.py (osc.h5 con gzip de HDF5; cdaq_tensiones.tdms -> cdaq_tensiones.h5; originales a
la Papelera solo tras comparar muestra a muestra), en un PROCESO APARTE y con prioridad baja.

Regla principal: NUNCA se comprime mientras se graba (un ensayo, un registro, el datalogger o una vista): cargar
el disco y el procesador puede dejar huecos en el registro del osciloscopio. Si empieza una grabación a mitad, el
proceso se mata (es seguro: el original no se retira hasta haber verificado el nuevo, y los restos se limpian en
la pasada siguiente) y la carpeta vuelve a la cola hasta que el banco quede libre.
"""
import json
import os
import subprocess
import sys
import threading
import time

AQUI = os.path.dirname(os.path.abspath(__file__))
HERRAMIENTA = os.path.join(AQUI, "herramientas", "compactar_ensayo.py")
SINCRONIZAR = os.path.join(AQUI, "herramientas", "sincronizar_ensayo.py")
REPOSO_S = 30.0                   # el banco debe llevar este tiempo libre antes de empezar. Más que RECIENTE_S de la
#                                   herramienta (20 s): si no, rechazaría los ficheros recién cerrados del ensayo
PRIORIDAD_BAJA = 0x00000040       # IDLE_PRIORITY_CLASS
SIN_VENTANA = 0x08000000          # CREATE_NO_WINDOW


class Compactador:
    def __init__(self, registro, ocupado, activo=True, argumentos=()):
        """ocupado(): True si se está grabando algo. argumentos: extra para la herramienta (las pruebas pasan
        «--sin-papelera»)."""
        self.reg, self.ocupado, self.activo, self.args = registro, ocupado, bool(activo), list(argumentos)
        self.sincronizar = True               # tras compactar, alinear el osciloscopio con el cDAQ (no en las pruebas)
        self.lock = threading.Lock()
        self.cola = []
        self.en_curso = None              # {carpeta, desde, avance}
        self.ultimo = None                # resultado de la última carpeta
        self.interrumpidos = 0
        self._parar = threading.Event()
        self._hilo = None

    # ------------------------------------------------------------ interfaz
    def encolar(self, carpeta):
        if not self.activo or not carpeta:
            return False
        with self.lock:
            if carpeta not in self.cola and not (self.en_curso and self.en_curso["carpeta"] == carpeta):
                self.cola.append(carpeta)
            if not (self._hilo and self._hilo.is_alive()):
                self._parar.clear()
                self._hilo = threading.Thread(target=self._bucle, name="compactador", daemon=True)
                self._hilo.start()
        return True

    def resumen(self):
        with self.lock:
            c = self.en_curso
            return {"activo": self.activo, "cola": len(self.cola),
                    "en_curso": None if not c else {"carpeta": c["carpeta"], "avance": c["avance"], "segundos": round(time.time() - c["desde"])},
                    "esperando": bool(self.cola) and not c and bool(self._ocupado()),
                    "ultimo": self.ultimo, "interrumpidos": self.interrumpidos}

    def cerrar(self):
        """Al cerrar el panel: se corta lo que esté a medias (queda para la próxima vez que se pida)."""
        self._parar.set()
        h = self._hilo
        if h and h.is_alive():
            h.join(timeout=10)

    # ------------------------------------------------------------ hilo
    def _ocupado(self):
        try:
            return bool(self.ocupado())
        except Exception:
            return True                   # ante la duda, no se comprime

    def _bucle(self):
        libre_desde = None
        while not self._parar.is_set():
            with self.lock:
                if not self.cola:
                    return
            if self._ocupado():
                libre_desde = None
                self._parar.wait(1.0)
                continue
            libre_desde = libre_desde or time.time()
            if time.time() - libre_desde < REPOSO_S:
                self._parar.wait(0.5)
                continue
            with self.lock:
                carpeta = self.cola.pop(0)
                self.en_curso = {"carpeta": carpeta, "desde": time.time(), "avance": "empezando"}
            res = self._una(carpeta)
            with self.lock:
                self.en_curso = None
                if res is None:           # interrumpido por una grabación (o por el cierre): otra vez a la cola
                    self.interrumpidos += 1
                    if not self._parar.is_set():
                        self.cola.insert(0, carpeta)
                else:
                    self.ultimo = res
            libre_desde = None

    def _una(self, carpeta):
        """Compacta una carpeta en un proceso aparte. None = interrumpido; si no, la ficha del resultado."""
        if not os.path.isdir(carpeta):
            return {"carpeta": carpeta, "estado": "la carpeta ya no existe"}
        try:
            p = subprocess.Popen([sys.executable, "-u", HERRAMIENTA, carpeta, "--json"] + self.args,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                 errors="replace", creationflags=PRIORIDAD_BAJA | SIN_VENTANA,
                                 env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        except Exception as e:
            res = {"carpeta": carpeta, "estado": f"no se pudo lanzar: {type(e).__name__}: {e}"}
            self.reg.anotar("panel (automático)", "ensayo", "ensayo SIN compactar", res)
            return res
        lineas = []

        def leer():
            for l in p.stdout:
                l = l.strip()
                if not l:
                    continue
                lineas.append(l)
                if not l.startswith("JSON "):
                    with self.lock:
                        if self.en_curso:
                            self.en_curso["avance"] = l
        t = threading.Thread(target=leer, daemon=True)
        t.start()
        while p.poll() is None:
            if self._parar.is_set() or self._ocupado():
                p.kill()
                p.wait(timeout=10)
                t.join(timeout=5)
                self.reg.anotar("panel (automático)", "ensayo", "compactación interrumpida (se está grabando): se repetirá",
                                {"carpeta": carpeta})
                return None
            time.sleep(0.3)
        t.join(timeout=5)
        ficha = None
        for l in lineas:
            if l.startswith("JSON "):
                try:
                    ficha = json.loads(l[5:])
                except ValueError:
                    pass
        if p.returncode != 0 or ficha is None:
            res = {"carpeta": carpeta, "estado": "ERROR al compactar: " + (lineas[-1] if lineas else f"código {p.returncode}")}
            self.reg.anotar("panel (automático)", "ensayo", "ensayo SIN compactar", res)
            return res
        res = {"carpeta": carpeta, "fecha": ficha.get("fecha"), "antes_bytes": ficha.get("antes_bytes"),
               "despues_bytes": ficha.get("despues_bytes"), "segundos": ficha.get("segundos"),
               "ficheros": {n: i.get("estado") for n, i in ficha.get("ficheros", {}).items()},
               "estado": "compactado" if ficha.get("hecho") else "nada que compactar"}
        if any(str(e).startswith("SIN COMPACTAR") for e in res["ficheros"].values()):
            res["estado"] = "compactado en parte" if ficha.get("hecho") else "SIN compactar"
        if res["ficheros"]:
            self.reg.anotar("panel (automático)", "ensayo",
                            "ensayo compactado sin pérdida" if res["estado"] == "compactado" else "compactación: " + res["estado"], res)
        if self.sincronizar and not self.args:
            res["sincronia"] = self._sincronia(carpeta)
        return res

    def _sincronia(self, carpeta):
        """11-nov: tras compactar, la sincronía de tiempos del ensayo (herramientas/sincronizar_ensayo.py): alinea el
        osciloscopio con el cDAQ por los flancos comunes (inicio y velocidad de muestreo) y lo deja en ensayo.json.
        NO se corta aunque empiece una grabación: casi todo es lectura y dura segundos, y cortarla mientras escribe
        los atributos podría estropear el fichero."""
        try:
            p = subprocess.run([sys.executable, "-u", SINCRONIZAR, carpeta, "--json"], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=900,
                               creationflags=PRIORIDAD_BAJA | SIN_VENTANA, env=dict(os.environ, PYTHONIOENCODING="utf-8"))
            ficha = next((json.loads(l[5:]) for l in (p.stdout or "").splitlines() if l.startswith("JSON ")), None)
            if p.returncode != 0 or ficha is None:
                raise RuntimeError(((p.stderr or p.stdout or "").strip().splitlines() or [f"código {p.returncode}"])[-1])
            o = ficha.get("osciloscopio_cdaq", {})
            if "desfase_inicio_s" in o:
                r = {"osciloscopio_cdaq": {"flancos": o["flancos"], "inicio_corregido_ms": round(o["desfase_inicio_s"] * 1000, 2),
                                           "velocidad_ppm": round(o["deriva_ppm"], 3), "residuo_ms": round(o["residuo_ms"], 3),
                                           "residuo_max_ms": round(o["residuo_max_ms"], 3)}}
                self.reg.anotar("panel (automático)", "ensayo", "ensayo sincronizado (osciloscopio alineado con el cDAQ por flancos)",
                                dict(r, carpeta=carpeta))
            else:
                r = {"osciloscopio_cdaq": o.get("motivo", "sin medir")}
                self.reg.anotar("panel (automático)", "ensayo", "sincronía: el osciloscopio NO se ha podido alinear con el cDAQ",
                                dict(r, carpeta=carpeta))
            return r
        except Exception as e:
            self.reg.anotar("panel (automático)", "ensayo", "sincronía: error", {"carpeta": carpeta, "error": f"{type(e).__name__}: {e}"})
            return {"error": f"{type(e).__name__}: {e}"}
