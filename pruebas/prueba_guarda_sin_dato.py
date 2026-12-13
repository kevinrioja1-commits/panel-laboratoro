r"""Prueba SIN EQUIPOS (17-nov-2026, banco de mejoras): una guarda que se queda SIN DATO tiene que saltar.
Antes: con el termopar abierto o el cDAQ sin medir, la guarda dejaba de vigilar sin avisar (el valor era None y se saltaba).
Ahora: si una medida de una guarda lleva sin dato más de plan.GUARDA_SIN_DATO_S segundos, la guarda se da por cumplida
(apagar todo y parar el plan), con un texto que dice que es por falta de dato.
Uso: python prueba_guarda_sin_dato.py
"""
import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import plan as P


class Falso:
    """Lo mínimo de una Ejecucion para llamar a _guarda."""
    def __init__(self, guardas):
        self.guardas = [P.condicion(g) for g in guardas]
        self._sin_dato = {}
        self.valores = {}

    def _valor(self, m):
        return self.valores.get(m)


ok = mal = 0


def comprueba(que, cond):
    global ok, mal
    ok += bool(cond); mal += not cond
    print(("OK   " if cond else "FALLO") + " " + que)


P.GUARDA_SIN_DATO_S = 0.6
f = Falso(["cdaq.T >= 100", "cdaq.T2 >= 100"])
g = lambda: P.Ejecucion._guarda(f)

f.valores = {"cdaq.T": 50.0, "cdaq.T2": 40.0}
comprueba("con dato y por debajo: no salta", g() is None)
f.valores = {"cdaq.T": 101.0, "cdaq.T2": 40.0}
comprueba("con dato y por encima: salta como siempre", (g() or "").startswith("cdaq.T >= 100 (vale 101"))
f.valores = {"cdaq.T": None, "cdaq.T2": 40.0}                 # termopar abierto
comprueba("recién sin dato: aún no salta (margen)", g() is None)
time.sleep(0.3)
f.valores = {"cdaq.T": 60.0, "cdaq.T2": 40.0}                 # vuelve el dato antes del margen
comprueba("vuelve el dato antes del margen: no salta", g() is None)
f.valores = {"cdaq.T": None, "cdaq.T2": 40.0}
g(); time.sleep(0.4)
comprueba("el margen se cuenta desde la ÚLTIMA pérdida, no desde la primera", g() is None)
time.sleep(0.4)
t = g() or ""
comprueba("sin dato más que el margen: SALTA", "SIN DATO" in t and "cdaq.T " in t)
print("      texto:", t)
f2 = Falso(["cdaq.T >= 100"])
f2.valores = {}                                               # el equipo ha dejado de medir: la medida ni existe
P.Ejecucion._guarda(f2); time.sleep(0.7)
comprueba("equipo sin medir (la medida desaparece): SALTA", "SIN DATO" in (P.Ejecucion._guarda(f2) or ""))
f3 = Falso(["cdaq.T >= 100", "cdaq.T2 >= 100"])
f3.valores = {"cdaq.T": None, "cdaq.T2": 150.0}
comprueba("una sin dato y otra cumplida: salta la cumplida al momento", (P.Ejecucion._guarda(f3) or "").startswith("cdaq.T2 >= 100"))
print(f"{ok} OK, {mal} fallos")
print("FIN" if not mal else "ERROR")
