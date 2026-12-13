r"""Prueba SIN EQUIPOS (17-nov-2026): plan.comprobar con planes por BLOQUES da lo mismo que con el plan plano guardado
(mismas etapas normalizadas, misma duración, mismo texto), además del resumen por bloques; y los errores se dicen por bloque.
También escribe en la carpeta, para probar el editor, «<plan> (bloques).json» de 500 mA / 30 s.
Uso: python prueba_plan_bloques_servidor.py <carpeta _planes> [--escribir]
"""
import glob, json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import plan as P

PLANES = sys.argv[1]
SPD = {"estado": "conectada", "modo": "independiente", "topes": {"V": 32, "I": 3.2}, "canales": {}}
MED = {"cdaq.TSolderPoint", "cdaq.TSolderTapado"}


def por_bloques(ma, t_esc):
    t_lect = 0.5 if t_esc <= 15 else 2
    t_ini = min(t_esc, 30)
    return [
        {"nombre": "Preparar", "pasos": [
            {"tipo": "consignas", "fuente": "spd.CH1", "V": 12.0, "I": 0.05, "salida": "off"},
            {"tipo": "marca", "texto": f"inicio: 0 mA, LED apagado a temperatura ambiente durante {t_ini} s"},
            {"tipo": "mantener", "duracion_s": t_ini}]},
        {"nombre": "Escalones", "repetir": {"variable": "I", "desde": 0.05, "hasta": 1.5, "paso": 0.05}, "pasos": [
            {"tipo": "consignas", "fuente": "spd.CH1", "V": 12.0, "I": "$I", "salida": "on", "vueltas": "primera"},
            {"tipo": "consignas", "fuente": "spd.CH1", "I": "$I", "vueltas": "resto"},
            {"tipo": "marca", "texto": "{I×1000} mA: %d s" % t_esc},
            {"tipo": "mantener", "duracion_s": t_esc},
            {"tipo": "consignas", "fuente": "spd.CH1", "I": ma / 1000.0},
            {"tipo": "marca", "texto": "%d mA tras {I×1000} mA: Vf a la temperatura de {I×1000} mA" % ma},
            {"tipo": "mantener", "duracion_s": t_lect}]},
        {"nombre": "Terminar", "pasos": [{"tipo": "apagar", "fuente": "todo"}]}]


def comprobar(plan):
    return P.comprobar(plan, {}, {}, {}, False, spd=SPD, medidas=MED, ea_conectada=False)


ok = mal = 0
for f in sorted(glob.glob(os.path.join(PLANES, "D89 Vf frente a T * mA * s.json"))):
    m = re.search(r"T (\d+) mA (\d+) s", f)
    plano = json.load(open(f, encoding="utf-8"))
    q = {k: v for k, v in plano.items() if k != "etapas"}
    q["bloques"] = por_bloques(int(m.group(1)), int(m.group(2)))
    pa, ra = comprobar(plano)
    pb, rb = comprobar(q)
    igual = (pa["etapas"] == pb["etapas"] and ra["duracion_s"] == rb["duracion_s"] and ra["texto"] == rb["texto"]
             and ra["etapas"] == rb["etapas"] and ra["bloques"] is None and len(rb["bloques"]) == 3
             and sum(b["etapas"] for b in rb["bloques"]) == len(pb["etapas"])
             and abs(sum(b["duracion_s"] for b in rb["bloques"]) - rb["duracion_s"]) < 1e-6)
    ok += igual; mal += not igual
    if not igual:
        print("DISTINTO", os.path.basename(f))
    if "--escribir" in sys.argv and m.group(1) == "500" and m.group(2) == "30":
        q["nombre"] = plano["nombre"] + " (bloques)"
        q["descripcion"] = "El mismo plan escrito con 3 bloques (banco de mejoras, 17-nov-2026). " + plano.get("descripcion", "")
        json.dump(q, open(os.path.join(PLANES, q["nombre"] + ".json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("escrito:", q["nombre"])
print(f"planes D89 comprobados por el servidor: {ok} iguales, {mal} distintos")
print("resumen por bloques del último:")
for b in rb["bloques"]:
    print("  ", b["texto"], "| pasos:", len(b["pasos"]))

# los errores se dicen por bloque y una sola vez por paso
q["maximos_spd"] = {"V": 12, "I": 1.0}                    # los escalones pasan de 1 A
try:
    comprobar(q); print("FALLO: no dio error"); mal += 1
except ValueError as ex:
    t = str(ex)
    print(t)
    if "Bloque «Escalones», paso" not in t or t.count("\n- ") > 4:
        print("FALLO: el error no va por bloque o se repite"); mal += 1
try:
    comprobar({"bloques": [{"nombre": "x", "pasos": []}]}); mal += 1
except ValueError as ex:
    if "necesita «pasos»" not in str(ex): mal += 1
print("FIN" if not mal and ok else "ERROR")
