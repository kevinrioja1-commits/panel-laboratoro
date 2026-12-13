r"""Planes por BLOQUES (mejora del 17-nov-2026, paso 1 de la propuesta «Editor de ensayos por bloques» del 11-nov;
de momento SOLO EN EL BANCO DE MEJORAS, sin pasar al panel real).

Un plan puede traer «bloques» en vez de «etapas». Antes de comprobarlo o ejecutarlo se DESPLIEGA a la lista de etapas de
siempre: el programa que ejecuta el ensayo, las guardas y el registro no cambian.

  "bloques": [
    {"nombre": "Preparar", "pasos": [ <etapas de siempre> ]},
    {"nombre": "Escalones",
     "repetir": {"variable": "I", "valores": [0.05, 0.1]}            una vuelta por valor, o bien
     "repetir": {"variable": "I", "desde": 0.05, "hasta": 1.5, "paso": 0.05},
     "pasos": [
       {"tipo": "consignas", "fuente": "spd.CH1", "V": 12, "I": "$I", "salida": "on", "vueltas": "primera"},
       {"tipo": "consignas", "fuente": "spd.CH1", "I": "$I", "vueltas": "resto"},
       {"tipo": "marca", "texto": "{I×1000} mA: 30 s"},
       {"tipo": "mantener", "duracion_s": 30}]},
    {"nombre": "Terminar", "pasos": [{"tipo": "apagar", "fuente": "todo"}]}]

  - "$I" como valor de un campo = el valor de la vuelta. En los textos, {I} = el valor y {I×1000} = el valor por mil
    (para escribir mA o mV), los dos sin ceros de más.
  - "vueltas": "primera" | "resto" en un paso = solo en la primera vuelta / en todas menos la primera (sin la clave: en todas).
    "no_ultima" (10-dic-2026) = en todas menos la última (p. ej. la espera entre potencias de un barrido, que tras la última sobra).

desplegar(plan) devuelve una copia con «etapas» y «origen» (una entrada por etapa: bloque, vuelta y paso de donde sale),
que es lo que usa el panel para decir «bloque Escalones · vuelta 7 de 30 · paso mantener».
"""
import copy
import re

MAX_VUELTAS = 1000
_TXT = re.compile(r"\{([A-Za-z_]\w*)(×1000)?\}")


def _g(x):
    return ("%.9g" % round(float(x), 9))


def valores(rep):
    """La lista de valores de un «repetir» (ValueError si está mal)."""
    if not isinstance(rep, dict) or not re.fullmatch(r"[A-Za-z_]\w*", str(rep.get("variable", ""))):
        raise ValueError("«repetir» necesita «variable» (una palabra, p. ej. I)")
    if "valores" in rep:
        v = rep["valores"]
        if not isinstance(v, list) or not v:
            raise ValueError("«valores» debe ser una lista con algún valor")
        out = [float(x) for x in v]
    else:
        try:
            d, h, p = float(rep["desde"]), float(rep["hasta"]), float(rep["paso"])
        except (KeyError, TypeError, ValueError):
            raise ValueError("«repetir» necesita «valores» o bien «desde», «hasta» y «paso»")
        if p == 0 or (h - d) / p < 0:
            raise ValueError("«paso» no lleva de «desde» a «hasta»")
        n = int(round((h - d) / p)) + 1
        if abs(d + (n - 1) * p - h) > abs(p) * 1e-6:
            n = int((h - d) / p + 1e-9) + 1                # «hasta» no cae en un paso: se queda en el último que no lo pasa
        out = [round(d + k * p, 9) for k in range(n)]
    if len(out) > MAX_VUELTAS:
        raise ValueError(f"demasiadas vueltas ({len(out)}; máximo {MAX_VUELTAS})")
    return out


def _sustituir(x, var, val):
    if isinstance(x, str):
        if x == "$" + var:
            return val
        return _TXT.sub(lambda m: _g(val * (1000 if m.group(2) else 1)) if m.group(1) == var else m.group(0), x)
    if isinstance(x, dict):
        return {k: _sustituir(v, var, val) for k, v in x.items()}
    if isinstance(x, list):
        return [_sustituir(v, var, val) for v in x]
    return x


def _poner(x, nombre, texto):
    """Cambia {nombre} por texto en todos los textos de x."""
    if isinstance(x, str):
        return x.replace("{%s}" % nombre, texto)
    if isinstance(x, dict):
        return {k: _poner(v, nombre, texto) for k, v in x.items()}
    if isinstance(x, list):
        return [_poner(v, nombre, texto) for v in x]
    return x


def desplegar(plan):
    """Plan con «bloques» -> copia con «etapas» y «origen». Un plan sin bloques se devuelve tal cual."""
    if not isinstance(plan, dict) or "bloques" not in plan:
        return plan
    if plan.get("etapas"):
        raise ValueError("El plan trae «bloques» y «etapas» a la vez: solo una de las dos cosas")
    bl = plan["bloques"]
    if not isinstance(bl, list) or not bl:
        raise ValueError("«bloques» debe ser una lista con algún bloque")
    etapas, origen = [], []
    for nb, b in enumerate(bl):
        nombre = str(b.get("nombre") or f"Bloque {nb + 1}") if isinstance(b, dict) else ""
        donde = f"Bloque {nb + 1} «{nombre}»"
        if not isinstance(b, dict) or not isinstance(b.get("pasos"), list) or not b["pasos"]:
            raise ValueError(f"{donde}: necesita «pasos» (lista de etapas)")
        try:
            var, vals = (b["repetir"]["variable"], valores(b["repetir"])) if "repetir" in b else (None, [None])
        except ValueError as ex:
            raise ValueError(f"{donde}: {ex}")
        # 27-nov: «con» = textos que también cambian en cada vuelta, {nombre: [uno por vuelta]}; en los pasos, {nombre}
        con = (b["repetir"].get("con") or {}) if "repetir" in b else {}
        if not isinstance(con, dict) or any(not isinstance(v, list) or len(v) != len(vals) for v in con.values()):
            raise ValueError(f"{donde}: «con» necesita una lista con un valor por vuelta ({len(vals)}) para cada nombre")
        for k, val in enumerate(vals):
            for np_, p in enumerate(b["pasos"]):
                if not isinstance(p, dict):
                    raise ValueError(f"{donde}, paso {np_ + 1}: debe ser una etapa")
                cuando = p.get("vueltas")
                if cuando not in (None, "primera", "resto", "no_ultima"):
                    raise ValueError(f"{donde}, paso {np_ + 1}: «vueltas» es «primera», «resto» o «no_ultima»")
                if (cuando == "primera" and k > 0) or (cuando == "resto" and k == 0) or (cuando == "no_ultima" and k == len(vals) - 1 and len(vals) > 1):
                    continue
                e = {a: copy.deepcopy(v) for a, v in p.items() if a != "vueltas"}
                if var is not None:
                    e = _sustituir(e, var, val)
                    for nom, lista in con.items():
                        e = _poner(e, nom, str(lista[k]))
                etapas.append(e)
                origen.append({"bloque": nb + 1, "nombre": nombre, "vuelta": k + 1 if var else None,
                               "vueltas": len(vals) if var else None, "variable": var, "valor": val, "paso": np_ + 1})
    out = {k: copy.deepcopy(v) for k, v in plan.items()}
    out["etapas"], out["origen"] = etapas, origen
    return out


def situacion(plan, i):
    """Para el estado del ensayo: dónde cae la etapa i (0…) de un plan desplegado, o None si el plan no es de bloques."""
    o = plan.get("origen") if isinstance(plan, dict) else None
    if not o or not 0 <= i < len(o):
        return None
    return dict(o[i], bloques=len(plan.get("bloques") or []))


# ------------------------------------------------------------------ de lista de etapas a bloques (17-nov-2026)
def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _plantilla_texto(t, var, val):
    """El texto t con el valor de la vuelta cambiado por {var×1000} / {var} (solo números sueltos, no trozos de otro)."""
    for mil in (True, False):
        ficha = _g(val * 1000 if mil else val)
        t = re.sub(r"(?<![\d.,])" + re.escape(ficha) + r"(?![\d]|[.,]\d)", "{%s%s}" % (var, "×1000" if mil else ""), t)
    return t


def _paso_comun(etapas, var, vals, extras=None):
    """Un solo paso que, con cada valor, dé cada una de las etapas; None si no lo hay. Con extras (dict), los números de
    un texto que cambian de vuelta en vuelta sin seguir a la variable quedan como {x1}, {x2}… (extras: columna -> nombre)."""
    e0 = etapas[0]
    if any(set(e) != set(e0) or e.get("tipo") != e0.get("tipo") for e in etapas):
        return None
    paso = {}
    for k in e0:
        col = [e[k] for e in etapas]
        if all(c == col[0] for c in col):
            paso[k] = copy.deepcopy(col[0])
        elif all(_num(c) for c in col) and all(abs(c - v) < 1e-9 for c, v in zip(col, vals)):
            paso[k] = "$" + var
        elif all(isinstance(c, str) for c in col):
            for c, v in zip(col, vals):                    # la plantilla sale de la primera vuelta que las explique todas
                cand = _plantilla_texto(c, var, v)
                if all(_sustituir(cand, var, w) == d for d, w in zip(col, vals)):
                    paso[k] = cand
                    break
            else:
                cand = _plantilla_por_numeros(col, var, vals, extras)   # 27-nov: número a número (p. ej. «pulso 1 de 3 a 1000 mA»)
                if cand is None:
                    return None
                for i, (d, w) in enumerate(zip(col, vals)):
                    t = _sustituir(cand, var, w)
                    for columna, nom in (extras or {}).items():
                        t = t.replace("{%s}" % nom, columna[i] if i < len(columna) else "")
                    if t != d:
                        return None
                paso[k] = cand
        else:
            return None
    return paso


_NUM_TXT = re.compile(r"\d+(?:[.,]\d+)?")


def _plantilla_por_numeros(col, var, vals, extras=None):
    """Plantilla común de textos que solo difieren en sus números: cada número queda fijo, {var} o {var×1000}; None si no.
    Con extras, un número que cambia por su cuenta (p. ej. el nombre del diodo, D104, D103…) queda como {x1}."""
    partes = [_NUM_TXT.split(c) for c in col]
    if any(p != partes[0] for p in partes):
        return None
    nums = [_NUM_TXT.findall(c) for c in col]
    out = partes[0][0]
    for j in range(len(nums[0])):
        cj = [n[j] for n in nums]
        if all(c == cj[0] for c in cj):
            t = cj[0]
        elif all(c == _g(v) for c, v in zip(cj, vals)):
            t = "{%s}" % var
        elif all(c == _g(v * 1000) for c, v in zip(cj, vals)):
            t = "{%s×1000}" % var
        elif extras is not None:
            t = "{%s}" % extras.setdefault(tuple(cj), "x%d" % (len(extras) + 1))
        else:
            return None
        out += t + partes[0][j + 1]
    return out


def _bloque_repetido(etapas, s, p, k, contador=False, libres=False, cola=0):
    """Bloque que repite k veces los p pasos desde la etapa s, o None. Con contador=True, si ningún número cambia de
    vuelta en vuelta la variable es el número de vuelta (n = 1, 2, 3…), que solo puede salir en los textos.
    cola = m (10-dic-2026): detrás hay una vuelta más a la que le faltan los últimos pasos (solo tiene los m primeros);
    sale un bloque de k + 1 vueltas con esos pasos finales marcados «no_ultima»."""
    vueltas = [etapas[s + i * p: s + (i + 1) * p] for i in range(k)]
    parcial = etapas[s + k * p: s + k * p + cola] if cola else []
    if any(not isinstance(e, dict) for v in vueltas + [parcial] for e in v) or len(parcial) != cola:
        return None
    var = vals = None
    for j in range(p):                                     # la variable: el primer número que cambia de vuelta en vuelta
        for clave, x in vueltas[1][j].items():
            col = [v[j].get(clave) for v in vueltas]
            if _num(x) and all(_num(c) for c in col) and len(set(col[1:])) > 1:
                var, vals = (clave if re.fullmatch(r"[A-Za-z_]\w*", clave) else "x"), [float(c) for c in col]
                break
        if var:
            break
    if not var:
        if not contador:
            return None
        var, vals = "n", [float(i + 1) for i in range(k)]
        libres = True
    extras = {} if libres else None                        # números de los textos que además cambian por su cuenta
    pasos = []
    vals_k = vals
    if cola:                                               # el valor de la vuelta que está a medias sale de sus propios pasos
        ultimo = float(k + 1) if var == "n" else None
        if ultimo is None:
            for j in range(cola):
                for clave, x in parcial[j].items():
                    col = [v[j].get(clave) for v in vueltas]
                    if _num(x) and all(_num(c) for c in col) and all(abs(c - v) < 1e-9 for c, v in zip(col, vals)) and len(set(col)) > 1:
                        ultimo = float(x)
                        break
                if ultimo is not None:
                    break
        if ultimo is None:
            return None
        vals = vals + [ultimo]
    for j in range(p):
        col = [v[j] for v in vueltas]
        if cola:
            paso = _paso_comun(col + [parcial[j]], var, vals, extras) if j < cola else _paso_comun(col, var, vals_k, extras)
            if paso is None:
                return None
            pasos.append(paso if j < cola else dict(paso, vueltas="no_ultima"))
            continue
        paso = _paso_comun(col, var, vals, extras)
        if paso is not None:
            pasos.append(paso)
            continue
        resto = _paso_comun(col[1:], var, vals[1:])        # la primera vuelta es distinta (p. ej. además enciende)
        if resto is None:
            return None
        pasos.append(dict(copy.deepcopy(col[0]), vueltas="primera"))
        pasos.append(dict(resto, vueltas="resto"))
    d = [round(b - a, 9) for a, b in zip(vals, vals[1:])]
    rep = ({"variable": var, "desde": vals[0], "hasta": vals[-1], "paso": d[0]}
           if d[0] != 0 and all(abs(x - d[0]) < 1e-9 for x in d) else {"variable": var, "valores": vals})
    con = {nom: list(columna) + [""] * (len(vals) - len(columna)) for columna, nom in (extras or {}).items()
           if any("{%s}" % nom in x for q in pasos for x in q.values() if isinstance(x, str))}
    if con:
        rep["con"] = con
    return {"nombre": "Repetición", "repetir": rep, "pasos": pasos}


def agrupar(etapas, libres=False):
    """Lista de etapas -> «bloques» (antes / lo que se repite / después), o None si no hay nada que se repita 3 veces o más.
    Solo devuelve bloques si al desplegarlos salen EXACTAMENTE las mismas etapas."""
    n = len(etapas or [])
    tipos = [e.get("tipo") if isinstance(e, dict) else None for e in etapas or []]
    cand = []
    for p in range(1, n // 3 + 1):
        s = 0
        while s + 3 * p <= n:
            k = 1
            while s + (k + 1) * p <= n and tipos[s + k * p: s + (k + 1) * p] == tipos[s: s + p]:
                k += 1
            if k >= 3:
                cand.append((-(k * p), p, s, k))
                for q in range(1, p):                      # la misma repetición empezando un poco después
                    k2 = (n - s - q) // p
                    if k2 >= 3 and all(tipos[s + q + i * p: s + q + (i + 1) * p] == tipos[s + q: s + q + p] for i in range(k2)):
                        cand.append((-(k2 * p), p, s + q, k2))
                s += k * p
            else:
                s += 1
    validos = []
    for _, p, s, k in sorted(set(cand))[:400]:
        formas = [(_bloque_repetido(etapas, s, p, k, libres=libres), 0)]
        for m in range(p - 1, 0, -1):                      # 10-dic: la última vuelta puede estar a medias (sin la espera final)
            if s + k * p + m <= n and tipos[s + k * p: s + k * p + m] == tipos[s: s + m]:
                formas.append((_bloque_repetido(etapas, s, p, k, libres=libres, cola=m), m))
        for b, m in formas:
            if b is None:
                continue
            fin = s + k * p + m
            bloques = ([{"nombre": "Preparar", "pasos": copy.deepcopy(etapas[:s])}] if s else []) + [b] \
                + ([{"nombre": "Terminar", "pasos": copy.deepcopy(etapas[fin:])}] if fin < n else [])
            try:
                if desplegar({"bloques": bloques})["etapas"] == etapas:
                    validos.append((sum(len(x["pasos"]) for x in bloques), len(validos), bloques))
            except ValueError:
                pass
    if validos:
        return min(validos)[2]                             # de las formas válidas, la que deja menos pasos a la vista
    r = _agrupar_por_tramos(etapas, libres)
    # 27-nov: último intento, dejando que los textos cambien también por su cuenta (ronda 1, 2, 3; del 1 al 24 / del 24 al 1)
    return r if r is not None or libres else agrupar(etapas, True)


# ------------------------------------------------------------------ varios bloques repetidos seguidos (27-nov-2026)
def _nombre_de(bloque, k):
    """Nombre legible sacado de la primera marca del bloque («barrido: {I×1000} mA: …» -> «Barrido»)."""
    for p in bloque["pasos"]:
        t = p.get("texto")
        if isinstance(t, str) and ":" in t:
            t = re.sub(r"\(?(?:\b\w)?\{\w+(×1000)?\}\)?( de \d+)?( m?[AVW]\b)?", " ", t.split(":")[0])
            t = re.sub(r"\s+", " ", t).strip(" ,.-")
            if 2 < len(t) <= 40:
                return t[0].upper() + t[1:]
            break
    return "Repetición %d" % k


def _agrupar_por_tramos(etapas, libres=False):
    """Para los planes con VARIAS repeticiones seguidas (p. ej. 3 pulsos a 500 mA, 3 a 1000 mA y un barrido): recorre la
    lista y en cada punto se queda con el bloque repetido (3 vueltas o más) que más pasos ahorra; lo que no se repite queda
    en bloques de una vez. None si no ahorra al menos un 40 % de los pasos o si al desplegar no salen las mismas etapas."""
    n = len(etapas or [])
    if n < 6 or n > 2000 or any(not isinstance(e, dict) for e in etapas):
        return None
    tipos = [e.get("tipo") for e in etapas]
    bloques, sueltas, s, nrep = [], [], 0, 0

    def cerrar_sueltas(nombre):
        if sueltas:
            bloques.append({"nombre": nombre, "pasos": copy.deepcopy(sueltas)})
            sueltas.clear()

    def mejor_en(s):
        mejor = None
        for p in range(1, (n - s) // 3 + 1):
            k = 1
            while s + (k + 1) * p <= n and tipos[s + k * p: s + (k + 1) * p] == tipos[s: s + p]:
                k += 1
            while k >= 3:
                b = _bloque_repetido(etapas, s, p, k, contador=True, libres=libres)
                if b is not None:
                    ahorro = k * p - len(b["pasos"])
                    if mejor is None or ahorro > mejor[0]:
                        mejor = (ahorro, p, k, b)
                    break
                k -= 1
        return mejor if mejor and mejor[0] > 0 else None

    limpio = lambda m: m is not None and not any("vueltas" in x for x in m[3]["pasos"])
    while s < n:
        mejor = mejor_en(s)
        # si el bloque de aquí necesita «primera / resto» y empezando un poco después sale uno limpio, se espera a ese
        if mejor and not limpio(mejor) and any(limpio(mejor_en(s + q)) for q in range(1, min(mejor[1], n - s))):
            mejor = None
        if mejor:
            _, p, k, b = mejor
            cerrar_sueltas("Etapas" if bloques else "Preparar")
            nrep += 1
            b["nombre"] = _nombre_de(b, nrep)
            bloques.append(b)
            s += k * p
        else:
            sueltas.append(etapas[s])
            s += 1
    cerrar_sueltas("Terminar" if bloques else "Etapas")
    if not nrep or sum(len(b["pasos"]) for b in bloques) > 0.6 * n:
        return None
    try:
        return bloques if desplegar({"bloques": bloques})["etapas"] == etapas else None
    except ValueError:
        return None
