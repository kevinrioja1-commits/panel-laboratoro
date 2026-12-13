"""Datalogger continuo sin huecos con el osciloscopio R&S MXO34 (modo Roll).

PARA QUE SIRVE: registros largos de senales lentas o medias (kSa/s a pocos
MSa/s): consumos, tensiones, envolventes, transitorios de ms.
NO SIRVE para analizar conmutaciones (flancos, cientos de kHz en detalle):
para eso, capturas normales a muestreo alto sin Roll.

Funcionamiento (ver ANALISIS_datalogger_roll.md):
  1. Guarda la configuracion del osciloscopio y lo pone en Roll con el SR y
     la ventana elegidos. En Roll el osciloscopio adquiere sin parar.
  2. Lee en bucle la ventana completa de cada canal (INT16). Leer no detiene
     la adquisicion. Cada lectura se empalma con la anterior del mismo canal
     buscando el solape exacto; si no lo hay, se registra un hueco.
  3. Al terminar (duracion, Ctrl+C o fichero .parar) hace STOP, completa cada
     canal con el registro congelado (comun a todos) y con el calcula la
     alineacion entre canales y la conversion INT16 -> voltios.
  4. Restaura la configuracion previa del osciloscopio.

Uso:
  python datalogger.py --canales 1,2 --sr 500e3 --duracion 3600 --proyecto PR00702-SUNWELD
  python datalogger.py --canales 1,2,3,4 --sr 1e6 --duracion 0      (hasta parar)
  Parar a mano: Ctrl+C, o crear el fichero <salida>.parar

Leer el resultado:
  from datalogger import cargar
  t, v = cargar("fichero.h5", t_ini=10, t_fin=20)   # v = {"C1": array_voltios, ...}
"""
import argparse
import datetime as dt
import json
import math
import os
import signal
import sys
import time

import h5py
import numpy as np

HOST = "mxo34-102098.local"
CARPETA = r"C:\Proyectos Local\Osciloscopio"
SR_ADC = 5e9           # el SR debe dividir exactamente esta frecuencia
SR_MIN_ROLL = 5e3      # 9-nov: medido con el MXO34 real; a 2 y 1 kSa/s el Roll no llena la ventana y el
                       # datalogger se quedaba colgado en «Llenando la ventana» (el panel lo mataba a los 90 s)
MARGEN = 1.5           # ventana / ciclo de lectura objetivo
MARGEN_AVISO = 1.2     # por debajo, aviso durante el registro
K = 64                 # muestras de la huella de empalme
CONFIG_PREVIA = "/home/storage/userData/datalogger_config_previa.set"


def quitar_parar(ruta, espera_s=3.0, avisar=True):
    """Borra el fichero .parar sin que un fallo corte el registro. 2026-11-10 (ensayo LED): os.remove dio
    WinError 32 (otro proceso, antivirus/indexador, lo tenia abierto) y la excepcion se salto el cierre: el .h5 quedo
    sin conversion a V ni hora de inicio. Ahora se reintenta durante espera_s y, si sigue sin poder, se avisa y se
    sigue. OJO: durante el registro NO se puede esperar antes de cerrar (la ventana Roll avanza y el cierre ya no
    empalma la ultima lectura: visto en prueba_parar_bloqueado.py); alli se usa espera_s=0 y se reintenta tras cerrar."""
    fin = time.time() + espera_s
    while True:
        try:
            os.remove(ruta)
            return True
        except FileNotFoundError:
            return True
        except OSError:
            if time.time() >= fin:
                break
            time.sleep(0.1)
    if avisar:
        print(f"AVISO: no se pudo borrar {ruta} (en uso por otro proceso); se sigue igualmente", flush=True)
    return False


def t_lectura(n):
    """Coste estimado (s) de leer un registro de n puntos (medido 2026-10-28)."""
    return min(0.08 + 4e-7 * n, 0.38 + 4.5e-8 * n)


def ventana_auto(n_can, sr):
    """Ventana minima (s) que cumple ventana >= MARGEN * ciclo, o None si no hay."""
    w = 1.0
    while w <= 60:
        if w >= MARGEN * n_can * t_lectura(w * sr):
            return w
        w *= 1.1
    return None


def _candidatos(prev, nuevo, avance_previsto):
    """Posiciones en 'nuevo' de la primera muestra posterior a 'prev' cuyo solape es identico, de la mas cercana
    al avance previsto a la mas lejana (se comprueban como mucho las 20 mas cercanas)."""
    h = prev[-K:]
    cand = np.flatnonzero(nuevo[:len(nuevo) - K + 1] == h[0])
    for k in range(1, K):
        cand = cand[nuevo[cand + k] == h[k]]
        if len(cand) == 0:
            return []
    fin = cand + K
    orden = np.argsort(np.abs((len(nuevo) - fin) - avance_previsto))
    return [int(f) for f in fin[orden[:20]] if np.array_equal(nuevo[:f], prev[len(prev) - f:])]


def tramo_plano_final(x):
    """Cuantas muestras del final de x son iguales a la ultima."""
    d = np.flatnonzero(x != x[-1])
    return len(x) if len(d) == 0 else len(x) - 1 - int(d[-1])


def empalme(prev, nuevo, avance_previsto):
    """Devuelve (posicion en 'nuevo' de la primera muestra posterior a 'prev', n_validas).

    Busca la huella prev[-K:] en 'nuevo' con filtrado progresivo y confirma
    los candidatos comparando todo el solape; entre varios validos (senal
    plana o periodica sin ruido) elige el mas cercano al avance previsto.

    Si 'prev' acaba en un tramo plano (senal recortada en -32768/32767 o constante), esa huella encaja en todo
    el tramo plano de 'nuevo' y la posicion buena podia quedar fuera de las 20 que se comprueban: se anotaba un
    hueco falso y se duplicaba la ventana (ensayo KICOP del 2026-11-02, C2 recortada). Entonces se busca la
    huella de justo antes del tramo plano y se exige que despues venga el tramo plano entero.
    """
    r = tramo_plano_final(prev)
    if r < K:
        validas = _candidatos(prev, nuevo, avance_previsto)
    else:
        validas = []
        if r <= len(prev) - K:
            validas = [g + r for g in _candidatos(prev[:len(prev) - r], nuevo, avance_previsto + r)
                       if g + r <= len(nuevo) and np.all(nuevo[g:g + r] == prev[-1])]
        if not validas:
            # el tramo plano ocupa todo el solape: cualquier posicion dentro de el es identica (empalme ambiguo);
            # se toma la que encaja con el tiempo transcurrido
            d = np.flatnonzero(nuevo != prev[-1])
            hasta = min(len(nuevo) if len(d) == 0 else int(d[0]), r)
            if hasta >= K:
                f = int(min(max(round(len(nuevo) - avance_previsto), K), hasta))
                validas = [f, f]
    if not validas:
        return None, 0
    return validas[0], len(validas)


class Datalogger:
    def __init__(self, a):
        import pyvisa
        self.a = a
        self.can = a.canales
        self.osc = pyvisa.ResourceManager().open_resource(f"TCPIP::{a.host}::hislip0")
        self.osc.timeout = 120000
        self.osc.chunk_size = 8 * 1024 * 1024
        self.parar = False
        signal.signal(signal.SIGINT, self._sigint)

    def _sigint(self, *_):
        print("\nParando (Ctrl+C)...")
        self.parar = True

    def q(self, cmd, timeout_ms=None):
        """Consulta. Las de configuracion van con timeout corto: una consulta sin respuesta (p. ej. un error del
        equipo) esperaba los 120 s del timeout de lectura (2026-11-02: con 4 canales se quedo colgado minutos)."""
        if timeout_ms is None:
            return self.osc.query(cmd).strip()
        antes = self.osc.timeout
        self.osc.timeout = timeout_ms
        try:
            return self.osc.query(cmd).strip()
        finally:
            self.osc.timeout = antes

    def limpiar(self):
        """Tras una consulta sin respuesta: vaciar el canal y la cola de errores para que no arrastre nada."""
        try:
            self.osc.clear()
        except Exception:
            pass
        try:
            self.osc.write("*CLS")
        except Exception:
            pass

    def leer_conversion(self):
        """Conversion cuentas -> V de cada canal leida de la configuracion vertical AL EMPEZAR (2026-11-10: se guarda
        en el .h5 desde el principio para que, si el cierre falla, el registro siga teniendo voltios; el polyfit del
        cierre la sustituye si todo va bien). Medido el 2026-11-02 con el polyfit en 4 canales y con posicion != 0:
        V = cuentas * escala * 10 / 65344 + offset - posicion * escala (65344 cuentas = 10 divisiones).
        Las cuentas -32768 / 32767 son senal fuera de la pantalla del osciloscopio (recortada)."""
        self.conv, self.vertical = {}, {}
        for c in self.can:
            try:
                esc = float(self.q(f"CHANnel{c}:SCALe?", 3000))
                off = float(self.q(f"CHANnel{c}:OFFSet?", 3000))
                pos = float(self.q(f"CHANnel{c}:POSition?", 3000))
                self.conv[c] = [esc * 10 / 65344, off - pos * esc]
                self.vertical[c] = (esc, off, pos)
            except Exception:
                self.limpiar()
                self.conv[c] = None
                print(f"  AVISO C{c}: no se pudo leer escala/offset/posicion al empezar", flush=True)

    def info_vivo(self):
        """Linea VIVO_INFO: canales, etiquetas y conversion cuentas -> V de cada canal para la grafica en vivo."""
        conv = self.conv
        print("VIVO_INFO " + json.dumps({"canales": self.can, "etiquetas": self.etiquetas, "conv": conv,
                                         "srate": self.a.sr}), flush=True)

    def vivo(self, c, nuevo, t_pc, salida):
        """Resumen del bloque nuevo de un canal en tramos de 0,1 s: [hora del PC, min, max, media] en cuentas.
        La ultima muestra del bloque es la de cuando se pidio (t_pc): asi se sincroniza con la fuente."""
        n = len(nuevo)
        if not n:
            return
        paso = max(1, int(round(self.sr * 0.1)))
        filas = []
        for j in range(0, n, paso):
            seg = nuevo[j:j + paso]
            t = t_pc - (n - j - len(seg) / 2) / self.sr
            filas.append([round(t, 3), int(seg.min()), int(seg.max()), round(float(seg.mean()), 1)])
        salida[c] = filas

    def comprobar_parar(self, paso):
        if os.path.exists(self.a.salida + ".parar"):
            quitar_parar(self.a.salida + ".parar")
            raise SystemExit(f"Parado a petición durante {paso} (no se ha guardado nada)")

    def leer(self, c, fmt="h"):
        return self.osc.query_binary_values(f"CHANnel{c}:DATA:VALues? 0,{self.n}",
                                            datatype=fmt, container=np.ndarray)

    def configurar(self):
        a = self.a
        print("Configurando: guardando la configuración actual...", flush=True)
        self.osc.write("*CLS")
        if not a.no_restaurar:
            self.osc.write(f"*SAV 99;:MMEMory:STORe:STATe 99,'{CONFIG_PREVIA}'")
            self.q("*OPC?", 30000)
        self.comprobar_parar("la configuración")
        self.estado_previo = {c: self.q(f"CHANnel{c}:STATe?", 5000) for c in self.can}
        # etiqueta de cada canal en el osciloscopio (p. ej. Icab): va al .h5 como atributo Label, igual que en los
        # .h5 que exporta el propio MXO. Un canal sin etiqueta puede no contestar: timeout corto y seguir.
        self.etiquetas = {}
        for c in self.can:
            if self.estado_previo[c] not in ("1", "ON"):   # canal apagado: sin etiqueta y no contesta (-224)
                self.etiquetas[c] = ""
                continue
            try:
                self.etiquetas[c] = self.q(f"DISPlay:SIGNal:LABel? C{c}", 3000).strip('"')
            except Exception:
                self.limpiar()
                self.etiquetas[c] = ""
                print(f"  C{c}: sin etiqueta (el osciloscopio no contesta a DISPlay:SIGNal:LABel?)", flush=True)
        self.comprobar_parar("la configuración")
        self.leer_conversion()
        if a.vivo:
            self.info_vivo()
        if not a.sin_pantalla:
            # Pantalla visible mientras registra (2026-11-02, pedido del usuario: lo validado el 28-oct). Todo el
            # registro va en remoto y con «Display update» en OFF (valor de fabrica) el MXO solo muestra «Remote
            # mode». Se enciende ahora y se devuelve a como estaba ANTES de volver a local (restaurar): con el
            # refresco en ON al volver a local la traza deja de dibujarse (CONTEXTO_LABORATORIO, 2026-11-02).
            self.upd_previo = self.q("SYSTem:DISPlay:UPDate?", 3000)
            self.osc.write("SYSTem:DISPlay:UPDate ON")
            print(f"Pantalla del osciloscopio visible durante el registro (refresco en remoto: ON, "
                  f"antes {'ON' if self.upd_previo == '1' else 'OFF'})", flush=True)
        print("Configurando: modo Roll...", flush=True)
        n_pts = int(round(a.ventana * a.sr))
        self.osc.write(
            # EXPort:WAVeform:SCOPe ALL: CHANnel:DATA? devuelve el registro completo y no solo lo que se ve
            # (con DISPlay solo da la parte en pantalla; la config previa se restaura al acabar)
            # referencia al 50 % y posicion 0: en Roll la ventana llena TODA la pantalla (con la referencia al 0 % del
            # usuario la senal solo ocupaba la mitad izquierda; al 50 y al 100 % llena; el usuario eligio 50 %, 2026-11-02)
            "FORMat:DATA INT,16;:FORMat:BORDer LSBFirst;:EXPort:WAVeform:SCOPe ALL;:TRIGger:MODE AUTO;"
            ":TIMebase:REFerence 50;:TIMebase:HORizontal:POSition 0;"
            ":TIMebase:ROLL:ENABle AUTO;:TIMebase:ROLL:MTIMe 0.5;"
            f":ACQuire:SRATe:MODE MAN;:ACQuire:SRATe {a.sr};"
            f":ACQuire:POINts:MODE MAN;:ACQuire:POINts {n_pts};"
            f":TIMebase:SCALe {a.ventana / 10}")
        for c in self.can:
            self.osc.write(f"CHANnel{c}:STATe ON")
        self.osc.write("RUN")
        self.q("*OPC?")
        self.sr = float(self.q("ACQuire:SRATe?"))
        self.n = int(float(self.q("ACQuire:POINts?")))
        if self.sr != a.sr or self.n != n_pts:
            print(f"AVISO: el osciloscopio ha ajustado SR={self.sr:g}, puntos={self.n}")
        if self.q("TIMebase:ROLL:STATe?") != "1":
            raise SystemExit("El modo Roll no se ha activado (revisar SR / ventana)")
        err = self.q("SYSTem:ERRor:ALL?")
        if not err.startswith("0"):
            print("Errores del osciloscopio al configurar:", err)
        print(f"Llenando la ventana de {self.n / self.sr:.1f} s...")
        # si el registro deja de crecer, el osciloscopio no esta rodando la ventana completa
        # (visto el 2026-10-28 con una ventana de zoom abierta: se queda en una parte y no avanza)
        limite = time.time() + self.n / self.sr + 15
        ultimo, t_ultimo = -1, time.time()
        while True:
            x0, x1, pts = (float(v) for v in self.q(f"CHANnel{self.can[0]}:DATA:HEADer?").split(",")[:3])
            if pts >= self.n:
                break
            if os.path.exists(self.a.salida + ".parar"):
                quitar_parar(self.a.salida + ".parar")
                raise SystemExit("Parado a petición antes de empezar a registrar (no se ha guardado nada)")
            if pts != ultimo:
                ultimo, t_ultimo = pts, time.time()
            if time.time() - t_ultimo > 5 or time.time() > limite:
                raise SystemExit(
                    f"La ventana Roll no se llena: el registro se queda en {int(pts)} de {self.n} puntos "
                    f"({x0:.3f} a {x1:.3f} s) y no avanza. Revisa en el osciloscopio si hay una ventana de ZOOM "
                    "abierta u otra vista que limite la adquisicion. No se ha registrado nada.")
            time.sleep(0.2)

    def registrar(self):
        a = self.a
        self.f = h5py.File(a.salida, "w")
        self.ds = {}
        for c in self.can:
            self.ds[c] = self.f.create_dataset(f"C{c}", shape=(0,), maxshape=(None,), dtype="i2",
                                               chunks=(min(self.n, 1 << 20),))
            self.ds[c].attrs["Label"] = getattr(self, "etiquetas", {}).get(c, "")
            # conversion de la configuracion al empezar: queda en el .h5 aunque el cierre falle
            conv = getattr(self, "conv", {}).get(c)
            if conv:
                esc, off, pos = self.vertical[c]
                self.ds[c].attrs.update(ganancia_V=conv[0], offset_V=conv[1], escala_V_div=esc,
                                        offset_cfg_V=off, posicion_div=pos,
                                        conversion_ref="config vertical al empezar (escala, offset, posicion)")
        self.f.attrs.update(srate=self.sr, srate_pedido=a.sr, ventana_puntos=self.n, canales=self.can,
                            inicio=dt.datetime.now().isoformat(timespec="seconds"),
                            host=a.host, version=1)
        self.huecos = {c: [] for c in self.can}
        self.marcas_t = []
        ult, t_ult = {}, {}
        ambiguos = 0
        t0 = time.perf_counter()
        t_info = t0
        ciclos = 0
        ciclo_max = 0.0
        fich_parar = a.salida + ".parar"
        print(f"Registrando {self.can} a {self.sr:g} Sa/s -> {a.salida}")
        print(f"Parar: Ctrl+C o crear {fich_parar}")
        while not self.parar:
            tc = time.perf_counter()
            bloque_vivo = {}
            for c in self.can:
                t_pc = time.time()
                d = self.leer(c)
                t = time.perf_counter()
                if "primera_lectura_unix" not in self.f.attrs:
                    self.f.attrs["primera_lectura_unix"] = t_pc      # solo diagnostico (ver _hora_inicio)
                if c not in ult:
                    nuevo = d
                else:
                    pos, nv = empalme(ult[c], d, (t - t_ult[c]) * self.sr)
                    if pos is None:
                        self.huecos[c].append(self.ds[c].shape[0])
                        print(f"  HUECO en C{c} a t={t - t0:.1f}s")
                        nuevo = d
                    else:
                        if nv > 1 and not ambiguos:
                            print(f"  AVISO: empalme AMBIGUO en C{c} a t={t - t0:.1f}s (senal sin ruido o plana): "
                                  f"el registro puede no ser fiable")
                        ambiguos += nv > 1
                        nuevo = d[pos:]
                self._anadir(c, nuevo)
                if a.vivo:
                    self.vivo(c, nuevo, t_pc, bloque_vivo)
                ult[c], t_ult[c] = d, t
                if c == self.can[0]:
                    # la ultima muestra recibida es la de cuando se pidio: (hora del PC, muestras guardadas)
                    self.marcas_t.append((t_pc, self.ds[c].shape[0]))
            if bloque_vivo:
                print("VIVO " + json.dumps(bloque_vivo, separators=(",", ":")), flush=True)
            ciclos += 1
            ciclo = time.perf_counter() - tc
            ciclo_max = max(ciclo_max, ciclo)
            if self.n / self.sr < MARGEN_AVISO * ciclo:
                print(f"  AVISO: ciclo {ciclo:.2f}s cerca de la ventana {self.n / self.sr:.2f}s")
            ahora = time.perf_counter()
            if ahora - t_info > 10:
                t_info = ahora
                mb = sum(d.shape[0] for d in self.ds.values()) * 2 / 1e6
                print(f"  {ahora - t0:7.0f}s  {self.ds[self.can[0]].shape[0] / self.sr:7.0f}s registrados  "
                      f"ciclo {ciclo:.2f}s (ventana {self.n / self.sr:.1f}s)  "
                      f"huecos {sum(len(h) for h in self.huecos.values())}  ambiguos {ambiguos}  {mb:.0f} MB")
                self.f.flush()
            if a.duracion and ahora - t0 >= a.duracion:
                break
            if os.path.exists(fich_parar):
                print("Fichero .parar encontrado")
                break
        self.t_registro = time.perf_counter() - t0
        self.ciclos, self.ciclo_max, self.ambiguos = ciclos, ciclo_max, ambiguos
        # borrar el .parar: un intento rapido ahora y, si esta en uso, reintentos DESPUES de cerrar (antes no:
        # la ventana Roll seguiria avanzando y el cierre no empalmaria)
        borrado = quitar_parar(fich_parar, espera_s=0, avisar=False)
        try:
            self._cerrar(ult, t_ult)
        finally:
            if not borrado:
                quitar_parar(fich_parar)

    def _anadir(self, c, x):
        d = self.ds[c]
        i = d.shape[0]
        d.resize((i + len(x),))
        d[i:] = x

    def _cerrar(self, ult, t_ult):
        self.osc.write("STOP")
        self.q("*OPC?")
        t = time.perf_counter()
        fin_global = {}
        for c in self.can:
            cong = self.leer(c)
            pos, _ = empalme(ult[c], cong, (t - t_ult[c]) * self.sr)
            if pos is None:
                raise SystemExit(f"C{c}: la ultima lectura no esta en el registro final; "
                                 "no se puede alinear (ventana demasiado corta)")
            self._anadir(c, cong[pos:])
            # conversion INT16 -> V: mismo registro congelado en REAL,32
            self.osc.write("FORMat:DATA REAL,32")
            volt = self.leer(c, "f")
            self.osc.write("FORMat:DATA INT,16")
            if len(np.unique(cong)) >= 2:
                g, o = np.polyfit(cong.astype(float), volt.astype(float), 1)
                res = np.max(np.abs(g * cong + o - volt))
            else:
                conv = getattr(self, "conv", {}).get(c)
                g, o = conv if conv else (np.nan, np.nan)
                res = float(np.max(np.abs(g * cong + o - volt))) if conv else np.nan
                print(f"  AVISO C{c}: senal constante, conversion a V tomada de la config del principio" if conv else
                      f"  AVISO C{c}: senal constante, no se puede calcular la conversion a V")
            ds = self.ds[c]
            if len(np.unique(cong)) >= 2:
                ds.attrs["conversion_ref"] = "polyfit del registro congelado INT16 frente a REAL32 al cerrar"
            ds.attrs.update(ganancia_V=g, offset_V=o, residuo_conversion_V=res,
                            escala_V_div=float(self.q(f"CHANnel{c}:SCALe?")),
                            huecos_en_muestra=np.array(self.huecos[c], dtype="i8"))
            fin_global[c] = ds.shape[0]
        # todos los canales terminan en la misma muestra (final del registro congelado)
        largo = max(fin_global.values())
        for c in self.can:
            self.ds[c].attrs["desfase_muestras"] = largo - fin_global[c]
        self.f.attrs.update(fin=dt.datetime.now().isoformat(timespec="seconds"),
                            duracion_registro_s=self.t_registro, ciclos=self.ciclos,
                            ciclo_max_s=self.ciclo_max, empalmes_ambiguos=self.ambiguos)
        self._hora_inicio(largo - fin_global[self.can[0]], max(largo - v for v in fin_global.values()))
        self.f.close()
        print(f"\nRegistro cerrado: {largo / self.sr:.1f} s, ciclo max {self.ciclo_max:.2f}s "
              f"(ventana {self.n / self.sr:.1f}s), huecos {sum(len(h) for h in self.huecos.values())}, "
              f"empalmes ambiguos {self.ambiguos}")

    def _hora_inicio(self, desfase_c0, ini):
        """Hora del PC (Unix, ms) del t = 0 del registro (primera muestra comun a todos los canales).
        Cada lectura del primer canal termina en la muestra de cuando se pidio: t_pc - muestras/sr da la hora
        de su muestra 0; se toma la mediana de todas las lecturas salvo la primera. Medido el 2026-11-02: la
        primera lectura NO sirve (con ventana de 1 s su muestra 0 caia en la hora de la lectura y con 3,2 s una
        ventana antes)."""
        est = [t - n / self.sr for t, n in self.marcas_t[1:]] or [t - n / self.sr for t, n in self.marcas_t]
        if not est:
            return
        t0 = float(np.median(est)) + (ini - desfase_c0) / self.sr
        self.f.attrs.update(inicio_unix=t0, inicio_ref="t0 comun; mediana de las lecturas",
                            inicio_dispersion_s=float(np.percentile(est, 90) - np.percentile(est, 10)),
                            inicio=dt.datetime.fromtimestamp(t0).isoformat(timespec="milliseconds"))

    def cerrar_si_abierto(self, motivo):
        """Si un error corto el registro a medias, el .h5 se cierra igualmente y se marca incompleto
        (sin alinear entre canales ni conversion a voltios: datos INT16 tal cual se recibieron)."""
        f = getattr(self, "f", None)
        if f is None or not f.id.valid:
            return
        f.attrs["incompleto"] = f"registro cortado: {motivo}"
        for d in getattr(self, "ds", {}).values():
            d.attrs.setdefault("desfase_muestras", 0)
            d.attrs.setdefault("ganancia_V", np.nan)      # normalmente ya esta: config del principio (registrar)
            d.attrs.setdefault("offset_V", np.nan)
        # hora de inicio con las lecturas hechas (sin alinear canales: aproximada)
        if "inicio_unix" not in f.attrs and getattr(self, "marcas_t", None):
            try:
                self._hora_inicio(0, 0)
                f.attrs["inicio_ref"] = "registro cortado: mediana de las lecturas, sin el ajuste del cierre"
            except Exception as e:
                print(f"  AVISO: no se pudo calcular la hora de inicio ({e})")
        f.close()
        print(f"AVISO: registro incompleto guardado en {self.a.salida} ({motivo})")

    def restaurar(self):
        try:
            if not self.a.no_restaurar:
                self.osc.write(f"*CLS;:MMEMory:RCL '{CONFIG_PREVIA}'")
                self.q("*OPC?")
                print("Configuracion previa del osciloscopio restaurada")
            self.osc.write("FORMat:DATA ASCii")
        finally:
            upd = getattr(self, "upd_previo", None)
            if upd is not None:
                try:   # refresco como estaba y «empujon» del horizontal para que vuelva a dibujar (como la captura)
                    self.osc.write(f"SYSTem:DISPlay:UPDate {'ON' if upd == '1' else 'OFF'}")
                    pos = self.q("TIMebase:HORizontal:POSition?", 3000)
                    self.osc.write(f"TIMebase:HORizontal:POSition {float(pos) + 1e-6!r}")
                    self.q("*OPC?", 5000)
                    self.osc.write(f"TIMebase:HORizontal:POSition {pos}")
                    self.q("*OPC?", 5000)
                    time.sleep(0.5)          # MIN_REMOTO_S: no volver a local justo despues de un cambio
                    print("Refresco de pantalla en remoto devuelto a como estaba", flush=True)
                except Exception as e:
                    print(f"AVISO: no se pudo devolver el refresco de pantalla ({e}): revisa el osciloscopio", flush=True)
            try:   # devolver el osciloscopio a LOCAL (pantalla y ruletas libres) antes de cerrar
                import pyvisa.constants
                self.osc.control_ren(pyvisa.constants.RENLineOperation.address_gtl)
            except Exception:
                pass
            self.osc.close()


def cargar(ruta, canales=None, t_ini=0.0, t_fin=None, voltios=True):
    """Lee un registro alineado. Devuelve (t, {"C1": datos, ...}).

    t = 0 es la primera muestra comun a todos los canales.
    """
    with h5py.File(ruta, "r") as f:
        sr = f.attrs["srate"]
        nombres = canales or [k for k in f if k.startswith("C")]
        # indice global de la primera muestra de cada canal; todos acaban en el mismo indice
        base = {k: int(f[k].attrs["desfase_muestras"]) for k in nombres}
        largo = f[nombres[0]].shape[0] + base[nombres[0]]
        inicio = max(base.values())  # primera muestra comun a todos los canales
        i0 = inicio + int(t_ini * sr)
        i1 = largo if t_fin is None else min(largo, inicio + int(t_fin * sr))
        out = {}
        for k in nombres:
            d = f[k]
            x = d[i0 - base[k]:i1 - base[k]]
            out[k] = x * d.attrs["ganancia_V"] + d.attrs["offset_V"] if voltios else x
        t = (np.arange(i0, i1) - inicio) / sr
    return t, out


def quitar_marca(marca):
    """Borra la marca. Si el panel la esta leyendo en ese instante, Windows no deja borrarla (WinError 32,
    visto el 2026-11-02): se reintenta un momento y, si no, se avisa sin dar el registro por fallido (el panel
    borra las marcas huerfanas al ver que el proceso ya no existe)."""
    for _ in range(20):
        try:
            if os.path.exists(marca):
                os.remove(marca)
            return
        except PermissionError:
            time.sleep(0.1)
    print(f"AVISO: no se pudo borrar {marca} (en uso); el panel la quitará al ver que el proceso terminó")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--canales", default="1", help="p.ej. 1,2,3,4")
    p.add_argument("--sr", type=float, required=True, help="Sa/s por canal (divisor exacto de 5 GSa/s)")
    p.add_argument("--ventana", type=float, help="s de ventana Roll (por defecto, automatica)")
    p.add_argument("--duracion", type=float, default=60, help="s de registro; 0 = hasta parar")
    p.add_argument("--proyecto", default="", help="subcarpeta en C:\\Proyectos Local\\Osciloscopio")
    p.add_argument("--salida", help="ruta .h5 (por defecto, en la carpeta del proyecto)")
    p.add_argument("--host", default=HOST)
    p.add_argument("--no-restaurar", action="store_true", help="no guardar/restaurar la config previa")
    p.add_argument("--sin-pantalla", action="store_true",
                   help="no encender el refresco de pantalla en remoto (el MXO muestra «Remote mode» mientras registra)")
    p.add_argument("--vivo", action="store_true",
                   help="emitir por la salida estandar un resumen de cada bloque (lineas VIVO): lo usa el panel "
                        "para la grafica en vivo; no cambia el .h5")
    a = p.parse_args()
    a.canales = [int(c) for c in a.canales.split(",")]

    div = SR_ADC / a.sr
    if abs(div - round(div)) > 1e-9:
        raise SystemExit(f"SR {a.sr:g} no divide exactamente 5 GSa/s: el osciloscopio interpolaria "
                         "y no se puede garantizar la continuidad. Validos: 100e3, 500e3, 1e6, 2e6, "
                         "2.5e6, 3.125e6, 4e6, 5e6, 6.25e6, 10e6, 12.5e6...")
    if a.sr < SR_MIN_ROLL:
        raise SystemExit(f"SR {a.sr:g} Sa/s por debajo del minimo medido en Roll ({SR_MIN_ROLL:g} Sa/s): "
                         "el osciloscopio no llena la ventana y el registro no arrancaria")
    total = a.sr * len(a.canales)
    if total > 12.5e6:
        raise SystemExit(f"{total / 1e6:g} MSa/s en total supera el maximo medido (~12,5 MSa/s)")
    if a.sr > 1e6:
        print("AVISO: datalogger pensado para senales lentas; para conmutaciones usar capturas normales.")
    if a.ventana is None:
        a.ventana = ventana_auto(len(a.canales), a.sr)
        if a.ventana is None:
            raise SystemExit("No hay ventana que cumpla el margen con este SR y numero de canales")
        a.ventana = math.ceil(a.ventana * 10) / 10   # hacia arriba: redondear abajo bajaria del margen
        # muestreos bajos (1-50 kSa/s, 2026-11-04): al menos 2000 puntos por ventana (el MXO no baja de 1000)
        a.ventana = max(a.ventana, math.ceil(2000 / a.sr * 10) / 10)
    elif a.ventana < MARGEN * len(a.canales) * t_lectura(a.ventana * a.sr):
        print(f"AVISO: ventana {a.ventana}s por debajo del margen recomendado")
    if not a.salida:
        carpeta = os.path.join(CARPETA, a.proyecto)
        os.makedirs(carpeta, exist_ok=True)
        a.salida = os.path.join(carpeta, dt.datetime.now().strftime("datalogger_%Y%m%d_%H%M%S.h5"))
    print(f"Canales {a.canales}, {a.sr:g} Sa/s, ventana {a.ventana} s, "
          f"duracion {'hasta parar' if not a.duracion else f'{a.duracion:g} s'}, "
          f"~{total * 2 * 3600 / 1e9:.1f} GB/h")

    dl = Datalogger(a)
    # marca mientras registra: el panel de laboratorio deja de leer el osciloscopio
    marca = os.path.join(os.environ.get("TEMP", r"C:\Windows\Temp"), "mxo_datalogger_activo.marca")
    with open(marca, "w") as f:
        f.write(f"{os.getpid()} {a.salida}\n")
    try:
        dl.configurar()
        dl.registrar()
    except BaseException as e:
        dl.cerrar_si_abierto(f"{type(e).__name__}: {e}")
        raise
    finally:
        try:
            dl.restaurar()
        finally:
            quitar_marca(marca)


if __name__ == "__main__":
    sys.exit(main())
