"""Sonda con la Siglent SPD3303X real (11-nov-2026): ¿a qué ritmo se le puede preguntar y cada cuánto refresca su
medida? El panel debe haberla DESCONECTADO antes. Parte 2 ENCIENDE CH1 sobre la carga que haya (el LED): 0,2 ↔ 0,8 A
unos 35 s, con el tope de tensión que se pase (por defecto 12 V). Al acabar apaga y deja las consignas como estaban.

Documentación: Siglent no publica ni el ritmo máximo ni el refresco de la medida; su nota «SPD programming tips»
(26-dic-2018) dice escribir, esperar 10–100 ms y leer. Por eso NO se baja de 10 ms de pausa (y sin pausa se colgó el
driver USB el 9-nov).

  1) Salida apagada: para cada pausa (100, 50, 30, 20, 10 ms) 60 consultas MEASure:CURRent? CH1: fallos y tiempo de
     ida y vuelta. Se para en la primera pausa que falle.
  2) Salida encendida, con la pausa más corta que no falló: escalones de corriente y lecturas de MEASure:VOLTage?
     lo más seguidas posible. La Vf del LED se mueve de forma continua tras cada escalón: el tiempo mínimo entre dos
     lecturas DISTINTAS dice cada cuánto refresca la fuente su medida.
"""
import json
import os
import statistics as st
import sys
import time

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))
import siglent_modelo as M

V_TOPE = float(sys.argv[1]) if len(sys.argv) > 1 else 12.0
I_BAJA, I_ALTA = 0.2, 0.8
# MEDIDO el 11-nov: 100, 50, 30 y 20 ms sin fallos (ida y vuelta 140, 80, 60 y 60 ms); con 10 ms el driver USB se
# COLGÓ a la primera consulta (se soltó solo a los 2,5 min). No volver a probar por debajo de 20 ms.
PAUSAS = [0.10, 0.05, 0.03, 0.02]
if len(sys.argv) > 2:                       # «solo la parte 2 con esta pausa» (segundos): se salta la parte 1
    PAUSAS = []
    PAUSA_FIJA = max(0.02, float(sys.argv[2]))
res = {"fecha": time.strftime("%Y-%m-%dT%H:%M:%S"), "pausas": []}


def abrir(p):
    e = M.EnlaceProceso(None, pausa_s=p)
    idn = e.consultar("*IDN?")
    if "SPD3303X" not in idn:
        e.cerrar()
        raise RuntimeError(f"no es la SPD3303X: {idn!r}")
    return e


# ---------------------------------------------------------------- 1) pausa mínima (salida apagada)
buena = None
for p in PAUSAS:
    try:
        e = abrir(p)
    except Exception as ex:
        print(f"pausa {p * 1000:.0f} ms: no se puede abrir ({ex})")
        break
    t, fallos, vals = [], 0, []
    try:
        for _ in range(60):
            a = time.perf_counter()
            try:
                r = e.consultar("MEASure:CURRent? CH1")
                float(r)
                vals.append(r)
            except Exception:
                fallos += 1
                if e.muerto:
                    break
            t.append(time.perf_counter() - a)
        fila, f3 = [], 0
        for _ in range(20):                          # una fila completa de un canal: estado + V + I
            a = time.perf_counter()
            try:
                M.estado(e.consultar("SYSTem:STATus?")); float(e.consultar("MEASure:VOLTage? CH1")); float(e.consultar("MEASure:CURRent? CH1"))
            except Exception:
                f3 += 1
                if e.muerto:
                    break
            fila.append(time.perf_counter() - a)
    finally:
        muerto = e.muerto
        e.cerrar()
    d = {"pausa_ms": p * 1000, "consultas": len(t), "fallos": fallos, "ida_vuelta_ms": round(st.median(t) * 1000, 1) if t else None,
         "ida_vuelta_max_ms": round(max(t) * 1000, 1) if t else None, "fila_3_consultas_ms": round(st.median(fila) * 1000, 1) if fila else None,
         "fallos_fila": f3, "colgado": muerto}
    res["pausas"].append(d)
    print(f"pausa {p * 1000:3.0f} ms: {len(t)} consultas, {fallos} fallos | ida y vuelta: mediana {d['ida_vuelta_ms']} ms, máx {d['ida_vuelta_max_ms']} ms"
          f" | fila estado+V+I: {d['fila_3_consultas_ms']} ms ({f3} fallos){' | DRIVER COLGADO' if muerto else ''}", flush=True)
    if fallos or f3 or muerto:
        print("   -> con esta pausa falla: no se baja más")
        if muerto:
            time.sleep(8)
        break
    buena = p
    time.sleep(0.5)
if not PAUSAS:
    buena = PAUSA_FIJA
res["pausa_minima_sin_fallos_ms"] = None if buena is None else buena * 1000
if buena is None:
    print("JSON " + json.dumps(res, ensure_ascii=False))
    sys.exit("ninguna pausa ha funcionado")

# ---------------------------------------------------------------- 2) refresco de la medida (salida ENCENDIDA)
e = abrir(buena)
lect = []                                            # (t_antes, t_despues, valor, magnitud)
pasos = []                                           # (t justo antes de escribir la consigna, corriente)
try:
    v_ant, i_ant = e.numero("CH1:VOLTage?"), e.numero("CH1:CURRent?")
    e.escribir(f"CH1:VOLTage {V_TOPE:.3f}")
    e.escribir(f"CH1:CURRent {I_BAJA:.3f}")
    e.escribir("OUTPut CH1,ON")
    time.sleep(2.5)
    t0 = time.perf_counter()
    for ciclo in range(3):
        mag = "VOLTage" if ciclo < 2 else "CURRent"
        for i in (I_ALTA, I_BAJA):
            pasos.append((time.perf_counter() - t0, i))
            e.escribir(f"CH1:CURRent {i:.3f}")
            fin = time.perf_counter() + 5.0
            while time.perf_counter() < fin:
                a = time.perf_counter()
                try:
                    x = float(e.consultar(f"MEASure:{mag}? CH1"))
                except Exception:
                    x = None
                    if e.muerto:
                        raise
                lect.append((a - t0, time.perf_counter() - t0, x, mag))
finally:
    try:
        e.escribir("OUTPut CH1,OFF")
        time.sleep(0.4)
        e.escribir(f"CH1:CURRent {i_ant:.3f}")
        e.escribir(f"CH1:VOLTage {v_ant:.3f}")
        print("salida CH1 apagada; estado:", M.estado(e.consultar("SYSTem:STATus?"))["CH1"], f"| consignas devueltas a {v_ant} V / {i_ant} A")
    except Exception as ex:
        print("¡OJO! no se ha podido confirmar el apagado:", ex)
    e.cerrar()

per = [b[0] - a[0] for a, b in zip(lect, lect[1:])]
malas = sum(1 for l in lect if l[2] is None)
print(f"\nlecturas seguidas con pausa {buena * 1000:.0f} ms: {len(lect)} ({malas} fallidas) | una cada {st.median(per) * 1000:.1f} ms (mín {min(per) * 1000:.1f}, máx {max(per) * 1000:.1f})")
cambios, primeras = [], []
for k, (tp, i) in enumerate(pasos):
    fin = pasos[k + 1][0] if k + 1 < len(pasos) else tp + 5.0
    tramo = [l for l in lect if tp <= l[0] < fin and l[2] is not None]
    if len(tramo) < 5:
        continue
    umbral = 0.02 if tramo[0][3] == "VOLTage" else 0.05
    prim = next((l for l in tramo if abs(l[2] - tramo[0][2]) > umbral), None)
    if prim:
        primeras.append((prim[1] - tp, tramo[0][3]))
    # instantes en que la lectura cambia de valor, en los 2 s siguientes al primer cambio (la Vf se está moviendo)
    if prim and tramo[0][3] == "VOLTage":
        ult, t_ult = None, None
        for l in tramo:
            if l[0] < prim[0] or l[0] > prim[0] + 2.0:
                continue
            if ult is not None and l[2] != ult:
                cambios.append(l[1] - t_ult)
            if ult is None or l[2] != ult:
                ult, t_ult = l[2], l[1]
res.update(lecturas=len(lect), fallidas=malas, periodo_lectura_ms=round(st.median(per) * 1000, 1))
if primeras:
    x = [p[0] for p in primeras]
    res["orden_a_primera_lectura_cambiada_ms"] = [round(v * 1000) for v in x]
    print(f"desde que se escribe la consigna hasta la 1.ª lectura que ya ha cambiado: " + ", ".join(f"{v * 1000:.0f}" for v in x) + f" ms (mediana {st.median(x) * 1000:.0f})")
if cambios:
    c = sorted(cambios)
    res["entre_lecturas_distintas_ms"] = {"n": len(c), "min": round(c[0] * 1000, 1), "p10": round(c[len(c) // 10] * 1000, 1),
                                          "mediana": round(st.median(c) * 1000, 1), "max": round(c[-1] * 1000, 1)}
    hist = {}
    for v in c:
        b = int(v / max(st.median(per), 1e-3) + 0.5)
        hist[b] = hist.get(b, 0) + 1
    print(f"tiempo entre dos lecturas DISTINTAS de Vf mientras se mueve: n = {len(c)} | mín {c[0] * 1000:.0f} ms | p10 {c[len(c) // 10] * 1000:.0f} | mediana {st.median(c) * 1000:.0f} | máx {c[-1] * 1000:.0f} ms")
    print("   en número de lecturas seguidas iguales (1 = cada lectura trae un valor nuevo): " + ", ".join(f"{k}: {n}" for k, n in sorted(hist.items())))
print("JSON " + json.dumps(res, ensure_ascii=False))
