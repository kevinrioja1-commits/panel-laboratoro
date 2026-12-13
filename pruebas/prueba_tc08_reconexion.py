r"""Prueba SIN EQUIPOS de la reconexión del TC-08 (30-nov-2026).

Sustituye la DLL de Pico por una falsa que se puede «desenchufar» y «enchufar», y comprueba que el panel:
  - al dejar de responder, cierra el manejador viejo, pasa a «reconectando» y lo dice en claro;
  - reintenta solo y, al volver el equipo, sigue midiendo con la misma historia y el mismo temperaturas.csv;
  - deja apuntado el hueco y el código de error;
  - no abre el TC-08 si PicoLog está abierto, ni acepta otro TC-08 distinto en mitad de un registro;
  - «Usar el TC-08» reintenta al momento y «Soltar» lo deja libre aunque no responda.

    python pruebas\prueba_tc08_reconexion.py        (sale con 0 si todo va bien)
"""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import tc08  # noqa: E402

tc08.REINTENTO_S = 0.4


class DllFalsa:
    """Lo que el panel usa de usbtc08.dll. enchufado=False: no hay equipo (open devuelve 0, leer devuelve -1)."""

    def __init__(self):
        self.enchufado, self.serie, self.abiertos, self.sig = True, b"A0067/685", set(), 1
        self.cerrados, self.t_run, self.dadas, self.canales = [], {}, {}, {}

    def usb_tc08_open_unit(self):
        if not self.enchufado or self.abiertos:      # como la real: con uno ya abierto no encuentra «otro»
            return 0
        h, self.sig = self.sig, self.sig + 1
        self.abiertos.add(h)
        return h

    def usb_tc08_get_unit_info2(self, h, buf, n, linea):
        buf.value = self.serie
        return 1

    def usb_tc08_set_mains(self, h, v):
        return 1

    def usb_tc08_set_channel(self, h, k, tipo):
        self.canales.setdefault(h, {})[k] = tipo
        return 1

    def usb_tc08_run(self, h, ms):
        self.t_run[h], self.dadas[h] = time.time(), {}
        return max(200, ms)

    def usb_tc08_get_temp(self, h, temp, tms, n, ovf, canal, unidades, relleno):
        if not self.enchufado or h not in self.abiertos:
            return -1
        hechas = int((time.time() - self.t_run[h]) / 0.2)
        ya = self.dadas[h].get(canal, 0)
        for i in range(hechas - ya):
            temp[i], tms[i] = 20.0 + canal + 0.01 * (ya + i), (ya + i) * 200
        self.dadas[h][canal] = hechas
        return hechas - ya

    def usb_tc08_get_last_error(self, h):
        return 15 if not self.enchufado else 0

    def usb_tc08_stop(self, h):
        return 1

    def usb_tc08_close_unit(self, h):
        self.abiertos.discard(h)
        self.cerrados.append(h)
        return 1


class Registro:
    def __init__(self):
        self.lista = []

    def anotar(self, autor, equipo, accion, detalle=None):
        self.lista.append((autor, accion, detalle))

    def acciones(self):
        return [a for _, a, _ in self.lista]


ok = []


def c(nombre, cond, detalle=""):
    ok.append(bool(cond))
    print(("OK   " if cond else "MAL  ") + nombre + (f"  [{detalle}]" if detalle and not cond else ""), flush=True)


def espera(cond, s=4.0):
    fin = time.time() + s
    while time.time() < fin:
        if cond():
            return True
        time.sleep(0.05)
    return False


picolog = {"abierto": False}
tc08._picolog_abierto = lambda: picolog["abierto"]
cfg = tc08.config_por_defecto()
cfg["canales"]["2"]["activo"] = True
reg, dll = Registro(), DllFalsa()
tc = tc08.TC08(reg, cfg, lambda: None)
tc._dll = dll

# ---- medir con normalidad
tc.tomar("prueba")
c("toma el TC-08 y mide", tc.estado == "midiendo" and len(tc.canales) == 2)
c("llegan muestras", espera(lambda: all(ch["ultimo"] is not None for ch in tc.canales)))
carpeta = tempfile.mkdtemp(prefix="prueba_tc08_")
fichero = os.path.join(carpeta, "temperaturas.csv")
tc.iniciar_registro(fichero, "prueba", pre_s=0)
time.sleep(0.7)
filas_antes = tc.grab["filas"]
h_viejo = tc._h

# ---- desenchufar
dll.enchufado = False
c("al dejar de responder pasa a «reconectando»", espera(lambda: tc.estado == "reconectando"), tc.estado)
r = tc.resumen()
c("lo dice en claro, con la hora", "sin respuesta desde las" in r["mensaje"] and "Reintentando" in r["mensaje"], r["mensaje"])
c("el resumen lleva desde cuándo no responde", isinstance(r["sin_respuesta_desde"], float))
c("cierra el manejador viejo", h_viejo in dll.cerrados and tc._h == 0)
c("apunta el corte con el código de error", any(a == "TC-08 sin respuesta" and d["error"] == {"codigo": 15, "nombre": "COMMUNICATION"}
                                              and d["registrando"] for _, a, d in reg.lista), str(reg.lista[-1]))
c("los canales y sus últimos valores siguen a la vista", len(r["canales"]) == 2 and r["canales"][0]["ultimo"] is not None)
c("el registro sigue abierto", tc.grab is not None)
try:
    tc.tomar("prueba")
    c("«Usar el TC-08» sin equipo da el mensaje claro", False)
except RuntimeError as e:
    c("«Usar el TC-08» sin equipo da el mensaje claro", "sin respuesta desde las" in str(e), str(e))
try:
    tc.configurar({"canales": {"3": {"activo": True}}}, "prueba")
    c("sin respuesta no deja cambiar canales", False)
except RuntimeError:
    c("sin respuesta no deja cambiar canales", True)
time.sleep(1.0)
c("sigue reintentando sin equipo", tc.estado == "reconectando")

# ---- PicoLog abierto: no se lo quita
picolog["abierto"], dll.enchufado = True, True
time.sleep(1.0)
c("con PicoLog abierto no abre el TC-08 y lo dice", tc.estado == "reconectando" and "PicoLog está abierto" in tc.mensaje, tc.mensaje)
picolog["abierto"] = False

# ---- otro TC-08 distinto
dll.serie = b"ZZ999/001"
time.sleep(1.0)
c("no acepta otro TC-08 distinto y lo dice", tc.estado == "reconectando" and "otro TC-08" in tc.mensaje and not dll.abiertos, tc.mensaje)
dll.serie = b"A0067/685"

# ---- vuelve el equipo
c("al volver, mide otra vez solo", espera(lambda: tc.estado == "midiendo"), tc.estado)
c("vuelven a llegar muestras al mismo registro", espera(lambda: tc.grab["filas"] > filas_antes + 2), f"{tc.grab['filas']} / {filas_antes}")
r = tc.resumen()
c("el hueco queda apuntado", len(r["huecos"]) == 1 and r["huecos"][0]["s"] > 2 and r["sin_respuesta_desde"] is None, str(r["huecos"]))
c("apunta la recuperación", "TC-08 recuperado" in reg.acciones())
c("la historia en memoria no se pierde", all(len(h) > 6 for h in tc.hist.values()))
tiempos = [p[0] for p in tc.hist[tc.canales[0]["id"]]]
c("las horas siguen en orden", tiempos == sorted(tiempos))
c("hay un salto de tiempo donde estuvo sin datos", max(b - a for a, b in zip(tiempos, tiempos[1:])) > 2)
fin = tc.parar_registro("prueba")
filas = [l for l in open(fin, encoding="utf-8") if not l.startswith("#")]
c("temperaturas.csv tiene datos de antes y de después del corte", len(filas) - 1 >= filas_antes + 3)
c("escribe el .picolog", os.path.isfile(os.path.splitext(fin)[0] + ".picolog"))

# ---- un segundo corte y «Usar el TC-08» al volver; soltar sin respuesta
dll.enchufado = False
c("segundo corte detectado", espera(lambda: tc.estado == "reconectando"))
tc08.REINTENTO_S = 60        # que no llegue el reintento automático: lo recupera el botón
time.sleep(0.6)
dll.enchufado = True
tc.tomar("prueba")
c("«Usar el TC-08» lo recupera al momento", tc.estado == "midiendo" and len(tc.resumen()["huecos"]) == 2)
tc08.REINTENTO_S = 0.4
dll.enchufado = False
c("tercer corte detectado", espera(lambda: tc.estado == "reconectando"))
tc.soltar("prueba")
c("«Soltar» sin respuesta lo deja libre", tc.estado == "libre" and tc.resumen()["sin_respuesta_desde"] is None)
time.sleep(1.0)
c("tras soltar no sigue reintentando", tc.estado == "libre" and not dll.abiertos)
dll.enchufado = True
tc.tomar("prueba")
c("se puede volver a tomar después", tc.estado == "midiendo")
tc.cerrar()

print(f"{sum(ok)} de {len(ok)} comprobaciones")
sys.exit(0 if all(ok) else 1)
