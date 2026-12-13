r"""Validación CON EL TC-08 REAL de la reconexión (30-nov-2026). Sin servidor ni página: solo tc08.py y la DLL de Pico.

Toma el TC-08 con los canales de config.json («temperaturas»), graba un temperaturas.csv de prueba y va escribiendo
el estado cada segundo. Hay que DESENCHUFAR el USB del TC-08 cuando lo pida, esperar y VOLVER A ENCHUFARLO.
Termina solo 15 s después de recuperarlo, o a los 5 minutos. No cambia config.json. PicoLog y el panel, cerrados.

    python pruebas\validar_tc08_reconexion.py [segundos máximos]
"""
import copy
import json
import os
import sys
import tempfile
import time

AQUI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, AQUI)
import tc08  # noqa: E402

MAXIMO_S = float(sys.argv[1]) if len(sys.argv) > 1 else 300


def di(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


class Registro:
    def anotar(self, autor, equipo, accion, detalle=None):
        di("REGISTRO:", autor, "|", accion, "|", json.dumps(detalle, ensure_ascii=False))


cfg = copy.deepcopy(json.load(open(os.path.join(AQUI, "config.json"), encoding="utf-8")).get("temperaturas")
                    or tc08.config_por_defecto())
if len(sys.argv) > 2:                              # config.json de otro panel (el real), solo para leer los canales
    cfg = copy.deepcopy(json.load(open(sys.argv[2], encoding="utf-8"))["temperaturas"])
cfg["en_uso"] = False
tc = tc08.TC08(Registro(), cfg, lambda: None)
fichero = os.path.join(tempfile.mkdtemp(prefix="validar_tc08_"), "temperaturas.csv")
visto = {"corte": None, "vuelta": None}
try:
    tc.tomar("validación")
    di("TOMADO:", tc.serie, "| canales:", [c["nombre"] for c in tc.canales], "| cada", tc.intervalo_ms, "ms")
    time.sleep(3)
    tc.iniciar_registro(fichero, "validación", pre_s=0)
    di(">>> YA PUEDES DESENCHUFAR EL USB DEL TC-08 <<<")
    t0 = time.time()
    while time.time() - t0 < MAXIMO_S:
        time.sleep(1)
        r = tc.resumen()
        vals = ", ".join(f"{c['nombre']}={c['ultimo']:.2f}" if c["ultimo"] is not None else f"{c['nombre']}=—" for c in r["canales"])
        edad = min((time.time() - c["t_ultimo"]) for c in r["canales"] if c["t_ultimo"]) if any(c["t_ultimo"] for c in r["canales"]) else None
        di(f"estado={r['estado']} | filas={r['registro']['filas'] if r['registro'] else '-'} | último dato hace "
           f"{edad:.1f} s | {vals}" + (f" | {r['mensaje']}" if r["mensaje"] else ""))
        if r["estado"] == "reconectando" and not visto["corte"]:
            visto["corte"] = time.time()
            di(">>> CORTE DETECTADO. Espera unos 15 s y VUELVE A ENCHUFARLO <<<")
        if visto["corte"] and r["estado"] == "midiendo" and not visto["vuelta"]:
            visto["vuelta"] = time.time()
            di(">>> RECUPERADO SOLO <<<")
        if visto["vuelta"] and time.time() - visto["vuelta"] > 15:
            break
    r = tc.resumen()
    di("HUECOS:", json.dumps(r["huecos"], ensure_ascii=False))
    fin = tc.parar_registro("validación")
    filas = [l.split(",") for l in open(fin, encoding="utf-8") if not l.startswith("#")][1:]
    ts = [float(f[1]) for f in filas]
    saltos = [(round(a, 1), round(b - a, 1)) for a, b in zip(ts, ts[1:]) if b - a > 1.0]
    di(f"CSV: {len(filas)} filas en {fin}; saltos de más de 1 s: {saltos}; horas en orden: {ts == sorted(ts)}")
    di("RESULTADO:", "VALIDADO: corte detectado y recuperado solo" if visto["corte"] and visto["vuelta"]
       else "corte detectado pero NO recuperado" if visto["corte"] else "no se ha visto ningún corte")
except Exception as e:
    di("ERROR:", repr(e))
finally:
    tc.cerrar()
    di("TC-08 soltado. FIN")
