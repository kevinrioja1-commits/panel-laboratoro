r"""Prueba SIN EQUIPOS de plan_bloques.py (17-nov-2026): los planes «D89 Vf frente a T <lectura> mA <escalón> s», escritos
con tres bloques, tienen que desplegarse EXACTAMENTE a las mismas etapas que los planes guardados (lista plana).
Uso: python prueba_plan_bloques.py <carpeta _planes>     (solo lee)
"""
import glob, json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import plan_bloques as B

PLANES = sys.argv[1]
ok = mal = 0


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


for f in sorted(glob.glob(os.path.join(PLANES, "D89 Vf frente a T * mA * s.json"))):
    m = re.search(r"T (\d+) mA (\d+) s", f)
    p = json.load(open(f, encoding="utf-8"))
    q = {k: v for k, v in p.items() if k != "etapas"}
    q["bloques"] = por_bloques(int(m.group(1)), int(m.group(2)))
    d = B.desplegar(q)
    igual = d["etapas"] == p["etapas"] and len(d["origen"]) == len(p["etapas"])
    ok += igual; mal += not igual
    if not igual:
        dif = next((i for i, (a, b) in enumerate(zip(d["etapas"], p["etapas"])) if a != b), None)
        print("DISTINTO", os.path.basename(f), len(d["etapas"]), len(p["etapas"]), dif, d["etapas"][dif] if dif is not None else "", p["etapas"][dif] if dif is not None else "")
print(f"planes D89: {ok} iguales, {mal} distintos")

# situación durante el ensayo
s = B.situacion(d, 20)
print("situación de la etapa 21:", s)
assert s["nombre"] == "Escalones" and s["vuelta"] == 3 and s["vueltas"] == 30 and abs(s["valor"] - 0.15) < 1e-9, s
assert B.desplegar({"etapas": [1]}) == {"etapas": [1]}                      # sin bloques: tal cual
# errores con mensaje
for malo, trozo in (({"bloques": []}, "algún bloque"), ({"bloques": [{"pasos": []}]}, "necesita «pasos»"),
                    ({"bloques": [{"pasos": [{}], "repetir": {"variable": "I"}}]}, "«valores» o bien"),
                    ({"bloques": [{"pasos": [{}], "repetir": {"variable": "I", "desde": 0, "hasta": 1, "paso": -1}}]}, "no lleva"),
                    ({"bloques": [{"pasos": [{"vueltas": "x"}]}]}, "«primera», «resto» o «no_ultima»"),
                    ({"bloques": [{"pasos": [{}]}], "etapas": [{}]}, "a la vez")):
    try:
        B.desplegar(malo); print("FALLO: no dio error", malo); mal += 1
    except ValueError as ex:
        if trozo not in str(ex): print("FALLO: mensaje inesperado:", ex); mal += 1
assert B.valores({"variable": "I", "desde": 50, "hasta": 1300, "paso": 50})[-1] == 1300 and len(B.valores({"variable": "I", "desde": 50, "hasta": 1300, "paso": 50})) == 26
assert B.valores({"variable": "x", "desde": 0, "hasta": 1, "paso": 0.3}) == [0, 0.3, 0.6, 0.9]
print("FIN" if not mal and ok else "ERROR")
