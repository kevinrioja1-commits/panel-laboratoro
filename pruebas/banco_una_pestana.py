"""Banco de pruebas de «una sola pestaña» (11-nov-2026): el servidor del panel en el puerto 8766, SIN tocar ningún
equipo (osciloscopio, fuentes, TC-08 y cDAQ real anulados; cDAQ simulado) y sin abrir el navegador de verdad: lo que
habría abierto queda anotado en un fichero. Se lanza desde una COPIA de la carpeta del panel para no tocar ni
config.json ni el registro reales.
Uso: python banco_una_pestana.py <carpeta copia del panel> <fichero de anotaciones>
"""
import os
import sys
import tempfile
import time

PANEL, SALIDA, PUERTO = sys.argv[1], sys.argv[2], 8766
sys.path.insert(0, PANEL)
os.chdir(PANEL)


def no(texto):
    def f(*a, **k):
        raise RuntimeError("banco de pruebas: " + texto)
    return f


import registro
registro.CARPETA = tempfile.mkdtemp(prefix="banco_pestana_")
import osciloscopio
osciloscopio.Osciloscopio.iniciar_sincronizacion = lambda self, *a, **k: None
osciloscopio.Osciloscopio.limpiar_vistas = lambda self, *a, **k: None
osciloscopio.Osciloscopio._conectar = no("sin osciloscopio")
import fuente
fuente.Fuente.conectar = no("sin fuente EA")
import tc08
tc08.TC08.tomar = no("sin TC-08")
import cdaq
cdaq.CDAQ._nuevo_backend = lambda self: cdaq.BackendSimulado()
import siglent_modelo
siglent_modelo.presente_aislado = lambda *a, **k: False
import siglent
siglent.Siglent.conectar = no("sin Siglent")
import uvicorn
import servidor as S

S.al_cerrar = lambda: None                       # el cierre no manda nada a ningún equipo
S.PUERTO = PUERTO


def anotar(txt):
    with open(SALIDA, "a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%H:%M:%S')} {txt}\n")


anotar(f"ARRANCA arranque={S.ARRANQUE:.3f}")
S.abrir_navegador_si_hace_falta(PUERTO, espera_s=6.0, abrir=lambda url: anotar("ABRE_NAVEGADOR " + url))
uvicorn.run(S.app, host="127.0.0.1", port=PUERTO, log_level="warning")
