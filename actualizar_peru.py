"""Regenera el mapa de dengue de todo el Perú con el último corte de la sala situacional diaria del CDC-Minsa.

Uso:   python actualizar_peru.py
Necesita Python 3.10 o posterior, internet y actualizar.py (de ahí toma el lector de la sala).
Escribe peru.html y los archivos datos/*peru*. Si algo no cuadra, se detiene y deja el mapa anterior intacto.
"""
import csv, io, json, math, os, random, re, string, sys, time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import actualizar as sala
import proyeccion
from actualizar import AQUI, MESES, Problema, clave, dia, entero, exigir_iguales, lista, num, rango, tabla, tarjetas

# Capital de cada departamento (lat, lon): identifica los contornos, que la sala envía sin nombre.
CAPITALES = {
    'Amazonas': (-6.23, -77.87), 'Áncash': (-9.53, -77.53), 'Apurímac': (-13.64, -72.88), 'Arequipa': (-16.40, -71.54),
    'Ayacucho': (-13.16, -74.22), 'Cajamarca': (-7.16, -78.51), 'Callao': (-12.03, -77.11), 'Cusco': (-13.53, -71.97),
    'Huancavelica': (-12.79, -74.97), 'Huánuco': (-9.93, -76.24), 'Ica': (-14.07, -75.73), 'Junín': (-12.07, -75.21),
    'La Libertad': (-8.11, -79.00), 'Lambayeque': (-6.77, -79.84), 'Lima': (-12.05, -76.95), 'Loreto': (-3.75, -73.35),
    'Madre de Dios': (-12.60, -69.20), 'Moquegua': (-17.19, -70.93), 'Pasco': (-10.68, -76.26), 'Piura': (-5.19, -80.63),
    'Puno': (-15.84, -70.05), 'San Martín': (-6.03, -76.97), 'Tacna': (-18.01, -70.25), 'Tumbes': (-3.58, -80.45),
    'Ucayali': (-8.40, -74.60)}
DEPS = {clave(n): n for n in CAPITALES}


# ---------- Lectura ----------
def consultar_pais():
    """La primera respuesta de la sala es la nacional: tablas por departamento y distrito, y polígonos del mapa."""
    sesion = ''.join(random.choices(string.ascii_lowercase, k=8))
    ws = sala.WebSocket(f'{sala.RUTA}__sockjs__/{random.randint(0, 999):03}/{sesion}/websocket', 60)
    try:
        ws.recibir()
        ws.enviar(json.dumps(['0|o|']))
        inicio = {'tab-sel_enf': 'DENGUE', 'tab-sel_ambito': 'DEP', 'tab-sel_dep': 'TODOS', 'tab-sel_prov': 'TODAS',
                  'tab-sel_dist': 'TODOS', 'tab-run:shiny.action': 0, '.clientdata_url_search': '?enf=dengue',
                  '.clientdata_output_tab-mapa_peru_width': 600, '.clientdata_output_tab-mapa_peru_height': 700}
        faltan = {f'tab-{s}' for s in ('kpi_row', 'tbl_dep', 'tbl_dis', 'tbl_casos_sem', 'foot_tbl_dis', 'mapa_peru')}
        for s in faltan:
            inicio[f'.clientdata_output_{s}_hidden'] = False
        ws.enviar(json.dumps(['0|m|' + json.dumps({'method': 'init', 'data': inicio})]))
        v, limite = {}, time.time() + 60
        while time.time() < limite:
            m = ws.recibir()
            for x in json.loads(m[1:]) if m[0] == 'a' else []:
                if x.startswith('0|m|'):
                    v.update(json.loads(x.split('|', 2)[2]).get('values', {}))
            if faltan <= {k for k, x in v.items() if x}:
                return v
        raise TimeoutError('la sala no terminó de responder')
    finally:
        ws.cerrar()


def leer_pais():
    for intento in range(1, 4):
        try:
            return consultar_pais()
        except OSError as e:
            print(f'  intento {intento} de 3 fallido: {e}')
            time.sleep(4 * intento)
    raise Problema('no se pudo leer la sala del CDC-Minsa. Prueba de nuevo en unos minutos.')


# ---------- Geometría ----------
def proyectar(lon, lat):
    return (lon + 81.4) * 98.7, -lat * 100


def dentro(lat, lon, forma):
    r = False
    for poligono in forma:
        for anillo in poligono:
            xs, ys = anillo['lng'], anillo['lat']
            for i in range(len(xs)):
                j = i - 1
                if (ys[i] > lat) != (ys[j] > lat) and lon < (xs[j] - xs[i]) * (lat - ys[i]) / (ys[j] - ys[i]) + xs[i]:
                    r = not r
    return r


def trazo(forma):
    """Devuelve el camino SVG, el centro del anillo mayor y la caja envolvente."""
    d, mayor, caja = [], (0, 0, 0), [math.inf, math.inf, -math.inf, -math.inf]
    for poligono in forma:
        for anillo in poligono:
            p = [proyectar(*q) for q in zip(anillo['lng'], anillo['lat'])]
            corto = []
            for x, y in p:
                q = f'{x:.1f} {y:.1f}'.replace('.0', '')
                if not corto or corto[-1] != q:
                    corto.append(q)
            if len(corto) < 4:
                continue
            d.append('M' + 'L'.join(corto[:-1] if corto[0] == corto[-1] else corto) + 'Z')
            a = cx = cy = 0
            for (x0, y0), (x1, y1) in zip(p, p[1:] + p[:1]):
                c = x0 * y1 - x1 * y0
                a, cx, cy = a + c, cx + (x0 + x1) * c, cy + (y0 + y1) * c
            if abs(a) > abs(mayor[0]):
                mayor = (a, cx / (3 * a), cy / (3 * a))
            xs, ys = zip(*p)
            caja = [min(caja[0], *xs), min(caja[1], *ys), max(caja[2], *xs), max(caja[3], *ys)]
    if not d:
        raise Problema('la sala envió un contorno vacío.')
    return ''.join(d), [round(mayor[1]), round(mayor[2])], [round(c, 1) for c in caja]


def capas(v):
    """Separa los contornos de la sala: departamentos, provincias y distritos con casos (estos, con su tasa)."""
    sin_nombre, casos, tasas = [], None, None
    for c in v['tab-mapa_peru']['x']['calls']:
        if c['method'] == 'addPolygons':
            a = c['args']
            if a[2] is None:
                sin_nombre.append(a[0])
            elif a[2] == 'Casos':
                casos = a
            elif a[2] == 'Incidencia acumulada':
                tasas = a
    if len(sin_nombre) != 2 or not casos or not tasas or casos[6] is None or len(casos[0]) != len(tasas[6]):
        raise Problema('cambió el mapa de la sala; hay que adaptar el script.')
    deps, provs = sorted(sin_nombre, key=len)
    distritos = []
    for forma, a, b in zip(casos[0], casos[6], tasas[6]):
        n1, t = re.fullmatch(r'(.+): ([\d ]+) casos', a).groups()
        n2, i = re.fullmatch(r'(.+): ([\d.]+) x 100 mil hab\.', b).groups()
        exigir_iguales('el orden de los distritos en el mapa', n1, n2)
        distritos.append((clave(n1), int(t.replace(' ', '')), float(i), forma))
    return deps, provs, distritos


# ---------- Datos ----------
def titulo(s):
    menores = {'de', 'del', 'la', 'las', 'los', 'el', 'y'}
    ps = s.lower().split()
    return ' '.join(p if i and p in menores else p[:1].upper() + p[1:] for i, p in enumerate(ps))


def semanas(corte):
    e4 = date(corte.year, 1, 4)  # la semana epidemiológica 1 (de domingo a sábado) contiene el 4 de enero
    s1 = e4 - timedelta(days=(e4.weekday() + 1) % 7)
    return s1, (corte - s1).days // 7 + 1


def series_distritales(filas, corte, n):
    """Serie semanal de cada distrito. La sala las da por departamento y junta los distritos homónimos;
    esos se piden además por provincia."""
    veces = Counter((r['Departamento'], r['Distrito']) for r in filas)
    homonimos = [r for r in filas if veces[r['Departamento'], r['Distrito']] > 1]
    pedidos = [(d, 'TODAS', d) for d in sorted({r['Departamento'] for r in filas})]
    pedidos += sorted({(r['Departamento'], r['Provincia'], f'{r["Departamento"]} - {r["Provincia"]}') for r in homonimos})
    with ThreadPoolExecutor(3) as grupo:  # pocas conexiones a la vez, para no cargar la sala
        R = dict(zip(pedidos, grupo.map(lambda p: sala.con_reintentos(*p), pedidos)))
    S = {}
    for (dep, prov, _), v in R.items():
        exigir_iguales(f'la fecha de corte de {dep}', sala.fecha_corte(v), corte)
        S[dep, prov] = sala.series(v, n)
    r = {}
    for f in filas:
        d, p, x = f['Departamento'], f['Provincia'], f['Distrito']
        w = S[d, p if veces[d, x] > 1 else 'TODAS'].get(clave(x))
        if w is None:
            raise Problema(f'la sala no trae la serie semanal de {x} ({d}).')
        r[d, p, x] = w
    deps = {f['Departamento'] for f in filas}
    provincias = {(clave(d), clave(u['Unidad'].strip('* '))): u for d in deps for u in tabla(R[d, 'TODAS', d], 'tbl_dep')}
    return r, {d: tarjetas(R[d, 'TODAS', d]) for d in deps}, provincias


def ubicar(fp, D, base):
    """Da nombre a los contornos de provincia, que la sala envía sin él, según los distritos que caen dentro,
    y separa los distritos sin casos, que la sala no trae. Devuelve {(dep, prov): forma} y esos distritos."""
    cajas = [trazo(f)[2] for f in fp]

    def donde(c):
        lon, lat = c[0] / 98.7 - 81.4, -c[1] / 100
        return next((i for i, b in enumerate(cajas) if b[0] <= c[0] <= b[2] and b[1] <= c[1] <= b[3] and dentro(lat, lon, fp[i])), None)
    votos, sitio = [Counter() for _ in fp], []
    for o in D:
        i = donde(o['c']) if o['d'] else None
        if i is not None:
            votos[i][clave(o['e']), clave(o['q'])] += 100  # los nombres de la sala mandan sobre los del mapa base
    for d, p, *_, c, _ in base:
        sitio.append(donde(c))
        if sitio[-1] is not None:
            votos[sitio[-1]][clave(d), clave(p)] += 1
    nombre = [v.most_common(1)[0][0] if v else None for v in votos]
    if None in nombre or len(set(nombre)) != len(nombre):
        raise Problema(f'no se pudo dar nombre a todas las provincias del mapa: {[n for n, k in Counter(nombre).items() if k > 1 or not n]}')
    con = {(clave(o['e']), clave(o['q']), clave(o['n'])) for o in D}
    en_base = {(*nombre[i], clave(b[2])) for i, b in zip(sitio, base) if i is not None}
    # Distritos con casos que el mapa base escribe de otro modo: se reconocen porque ocupan el mismo sitio.
    raros = [(o['c'], o['b']) for o in D if o['d'] and (clave(o['e']), clave(o['q']), clave(o['n'])) not in en_base]
    igual = lambda c, b: any(abs(c[0] - x[0]) + abs(c[1] - x[1]) < .25 * (y[2] - y[0] + y[3] - y[1]) and
                             .5 < (b[2] - b[0] + b[3] - b[1]) / (y[2] - y[0] + y[3] - y[1]) < 2 for x, y in raros)
    G = []
    for i, (d, p, n, t, c, b) in zip(sitio, base):
        k = nombre[i] if i is not None else (clave(d), clave(p))
        if (*k, clave(n)) not in con and not igual(c, b):
            G.append((k, dict(n=n, d=t, c=c, b=b)))
    return dict(zip(nombre, fp)), G


def armar(v, nombres, faltantes, base):
    corte = sala.fecha_corte(v)
    s1, n = semanas(corte)
    k = n - 1
    if k < 4:
        raise Problema(f'el corte ({corte}) solo tiene {max(k, 0)} semanas completas del año; el mapa necesita 4.')
    tot = tarjetas(v)
    # La sala marca con asteriscos los lugares con casos en investigación.
    filas = [{c: x.strip('* ') if isinstance(x, str) else x for c, x in r.items()} for r in tabla(v, 'tbl_dis')]
    W, por_dep, por_prov = series_distritales(filas, corte, n)
    fd, fp, formas = capas(v)

    # Un solo nombre con tildes por provincia: primero el de los distritos con casos y, si no, el del mapa base.
    bonito = {(clave(d), clave(p)): p for d, p, *_ in base}
    bonito |= {tuple(map(clave, c.split('|')[:2])): x.split('|')[1] for c, x in nombres.items()}
    D = []
    libres = defaultdict(list)
    for nombre, t, inc, forma in formas:
        libres[nombre, t, inc].append(forma)
    # El mapa escribe algunos nombres distinto que la tabla (o los deja vacíos): esos se casan por casos y tasa.
    en_tabla = {(clave(r['Distrito']), entero(r['Casos**']), float(r['Incidencia** x100mil'])) for r in filas}
    sueltos = defaultdict(list)
    for c in [c for c in libres if c not in en_tabla]:
        sueltos[c[1:]] += libres.pop(c)
    for r in filas:
        d, p, x = r['Departamento'], r['Provincia'], r['Distrito']
        if clave(d) not in DEPS:
            raise Problema(f'la sala trae un departamento desconocido: {d}')
        t, inc = entero(r['Casos**']), float(r['Incidencia** x100mil'])
        if t < 1 or inc <= 0:
            raise Problema(f'{x} ({d}) trae {t} casos y una tasa de {inc}.')
        exigir_iguales(f'el total de {x} ({d}) con su serie semanal', t, sum(W[d, p, x]))
        exigir_iguales(f'el total de {x} ({d}) por gravedad', t, sum(entero(r[c]) for c in ('Sin signos de alarma', 'Con signos de alarma', 'Grave')))
        opciones = libres[clave(x), t, inc] or sueltos[t, inc]
        if len(opciones) != 1:
            raise Problema(f'{x} ({d}) tiene {len(opciones)} contornos en el mapa de la sala.')
        # La sala no trae el contorno de algunos distritos: se toma de OpenStreetMap y, si tampoco está, se avisa en la página.
        forma = [q for q in opciones.pop() if q] or faltantes.get(f'{d}|{p}|{x}')
        forma, centro, caja = trazo(forma) if forma else ('', None, None)
        _, np, nx = nombres.get(f'{d}|{p}|{x}', f'|{titulo(p)}|{titulo(x)}').split('|')
        np = bonito.setdefault((clave(d), clave(p)), np)
        D.append(dict(n=nx, q=np, e=DEPS[clave(d)], t=t, inc=inc, m=entero(r['Fallecidos***']), g=entero(r['Grave']),
                      a=entero(r['Con signos de alarma']), w=W[d, p, x], d=forma, c=centro, b=caja))
    if any(libres.values()) or any(sueltos.values()):
        raise Problema('el mapa de la sala trae distritos que no están en su tabla.')

    # Población implícita en las tasas oficiales: sirve para las tasas de Lima y del país, que la sala no publica.
    hab, oficial = defaultdict(float), {}
    for r in tabla(v, 'tbl_dep'):
        u = clave(r['Unidad'].strip('*'))
        u = 'LIMA' if 'LIMA' in u else u
        if u not in DEPS:
            raise Problema(f'la sala trae un ámbito desconocido: {r["Unidad"]}')
        oficial[DEPS[u]] = None if DEPS[u] in oficial else float(r['Incidencia x 100 mil'])  # Lima llega en cinco partes
        hab[DEPS[u]] += entero(r['Total de casos']) / float(r['Incidencia x 100 mil'])

    E = []
    for nombre, (lat, lon) in CAPITALES.items():
        suyas = [f for f in fd if dentro(lat, lon, f)]
        exigir_iguales(f'el contorno de {nombre}', len(suyas), 1)
        forma, centro, caja = trazo(suyas[0])
        ds = [o for o in D if o['e'] == nombre]
        for o in ds:
            if not o['d']:
                o['c'], o['b'] = centro, caja
            if any(s * (a - b) > 10 for s, a, b in zip((-1, -1, 1, 1), o['b'], caja)):  # 10 unidades: 0,1 grados
                raise Problema(f'{o["n"]} queda fuera de {nombre} en el mapa.')
        x = por_dep.get(next(c for c in DEPS if DEPS[c] == nombre), dict(t=0, conf=0, f=0, i=0))
        exigir_iguales(f'el total de {nombre}', sum(o['t'] for o in ds), x['t'])
        exigir_iguales(f'los fallecidos de {nombre}', sum(o['m'] for o in ds), x['f'] + x['i'])
        E.append(dict(n=nombre, **x, inc=(oficial[nombre] or round(x['t'] / hab[nombre], 1)) if x['t'] else 0, d=forma, c=centro, b=caja))
    exigir_iguales('el número de departamentos', len({e['d'] for e in E}), len(fd))
    for c in tot:
        exigir_iguales(f'la suma de departamentos con el total oficial ({c})', sum(e[c] for e in E), tot[c])

    dias = (corte - s1).days + 1 - 7 * k
    for e in E:
        ds = [o for o in D if o['e'] == e['n']]
        w = [sum(x) for x in zip(*(o['w'] for o in ds))]
        e['y'] = proyeccion.proyectar(w, k, dias) if ds else None
        for o in ds:
            o['y'] = proyeccion.proyectar(o['w'], k, dias, w)
    y = proyeccion.sumar([e['y'] for e in E if e['y']], [sum(x) for x in zip(*(o['w'] for o in D))], k, dias)
    formas_prov, vacios = ubicar(fp, D, base)
    V = []
    for (d, p), f in formas_prov.items():
        nombre, ds = DEPS[d], [o for o in D if o['e'] == DEPS[d] and clave(o['q']) == p]
        if ds and (d, p) not in por_prov:  # la sala escribe distinto alguna provincia entre tablas (Nasca y Nazca)
            otra = [c for c, x in por_prov.items() if c[0] == d and c not in formas_prov and entero(x['Total de casos']) == sum(o['t'] for o in ds)]
            if len(otra) == 1:
                por_prov[d, p] = por_prov.pop(otra[0])
        x = por_prov.pop((d, p), None)
        t = entero(x['Total de casos']) if x else 0
        exigir_iguales(f'el total de la provincia de {p}', sum(o['t'] for o in ds), t)
        forma, centro, caja = trazo(f)
        o = dict(n=bonito[d, p], e=nombre, t=t, d=forma, c=centro, b=caja, inc=(None if x['Incidencia x 100 mil'] == 'NA' else float(x['Incidencia x 100 mil'])) if x else 0,
                 conf=entero(x['Confirmados']) if x else 0, f=entero(x['Relacionados a dengue']) if x else 0,
                 i=entero(x['En investigación']) if x else 0)
        exigir_iguales(f'los fallecidos de la provincia de {p}', sum(q['m'] for q in ds), o['f'] + o['i'])
        if ds:
            dep = [sum(z) for z in zip(*(q['w'] for q in D if q['e'] == nombre))]
            o['y'] = proyeccion.proyectar([sum(z) for z in zip(*(q['w'] for q in ds))], k, dias, dep)
        V.append(o)
    if por_prov:
        raise Problema(f'la sala trae provincias que no están en el mapa: {sorted(por_prov)}')
    V.sort(key=lambda o: -o['t'])
    G = [dict(q=bonito[c], e=DEPS[c[0]], **o) for c, o in vacios]
    D.sort(key=lambda o: -o['t'])
    E.sort(key=lambda o: -o['t'])
    return dict(d=D, e=E, v=V, g=G, k=k, s=s1.isoformat(), inc=round(tot['t'] / sum(hab.values()), 1), y=y), corte, tot


# ---------- Textos ----------
def textos(X, corte, tot, hoy):
    D, E, k, s1 = X['d'], X['e'], X['k'], date.fromisoformat(X['s'])
    T, M, n = tot['t'], tot['f'] + tot['i'], X['k'] + 1
    ini = lambda s: s1 + timedelta(weeks=s - 1)
    fin = lambda s: ini(s) + timedelta(days=6)
    pct = lambda a, b=T: round(a / b * 100) if b else 0
    suma = lambda os, c='t': sum(o[c] for o in os)
    en = lambda o: f'{o["n"]} ({o["e"]})' if o['n'] != o['e'] else o['n']
    h = {}
    con = [e for e in E if e['t']]
    sin = [e['n'] for e in E if not e['t']]
    deps = [e for e in con if e['n'] != 'Callao']
    h['titular'] = f'{lista(e["n"] for e in E[:3])} concentran el {pct(suma(E[:3]))} % de los casos de dengue del Perú'
    alcance = f'{len(deps)} de los 24 departamentos' if len(deps) < 24 else 'los 24 departamentos'
    if len(con) > len(deps):
        alcance += ' y el Callao'
    h['bajada'] = (f'El país acumula {num(T)} casos confirmados y probables en {corte.year}, registrados en {num(len(D))} distritos de {alcance}. '
                   f'Datos del CDC-Minsa con corte al {dia(corte)} de {corte.year}.')
    h['corte'], h['anio'] = f'{dia(corte)} de {corte.year}', str(corte.year)

    tarj = []
    ac = q = 0
    while ac < T / 2:
        ac, q = ac + D[q]['t'], q + 1
    tarj.append((f'La mitad de los casos está en {q} distritos', f'Los de más casos son {lista(en(o) + ", con " + num(o["t"]) for o in D[:3]).replace(", con", " con")}.'))
    r = sorted(con, key=lambda e: -e['inc'])
    tarj.append((f'{r[0]["n"]} tiene el riesgo más alto por habitante',
                 f'Registra {num(r[0]["inc"])} casos por 100 mil habitantes, frente a unos {num(X["inc"])} en todo el país. '
                 f'Le siguen {lista(e["n"] + " (" + num(e["inc"]) + ")" for e in r[1:4])}.'))
    ritmo = {e['n']: sala.razon([o for o in D if o['e'] == e['n']], k) for e in con}
    x = lambda z: '×' + f'{ritmo[z]:.1f}'.replace('.', ',')
    suben = sorted((z for z in ritmo if ritmo[z] and ritmo[z] >= 1.1), key=lambda z: -ritmo[z])
    bajan = sorted((z for z in ritmo if ritmo[z] and ritmo[z] <= .9), key=lambda z: ritmo[z])
    t = ''
    if suben:
        t += f'El mayor aumento en dos semanas está en {lista(z + " (" + x(z) + ")" for z in suben[:4])}. '
    if bajan:
        t += f'Las cifras bajan en {lista(z + " (" + x(z) + ")" for z in bajan[:4])}, aunque pueden subir por notificación tardía.'
    tarj.append((f'Los casos suben en {len(suben)} departamentos y bajan en {len(bajan)}', t.strip()))
    s = [sum(o['w'][j] for o in D) for j in (k - 3, k - 2, k - 1)]
    tt = ('El país sigue en aumento' if s[2] > s[1] * 1.03 else 'La curva nacional se mantiene' if s[2] >= s[1] * .97 else 'La última semana nacional baja') + ', con cifras provisionales'
    tarj.append((tt, f'Las tres últimas semanas completas registraron {num(s[0])}, {num(s[1])} y {num(s[2])} casos. La última cifra todavía puede subir.'))
    if M:
        mm = sorted(E, key=lambda e: -(e['f'] + e['i']))[:3]
        tarj.append((f'{num(M)} fallecidos, {num(tot["i"])} aún en investigación',
                     f'{num(tot["f"])} muertes están confirmadas por dengue. {lista(e["n"] + " (" + num(e["f"] + e["i"]) + ")" for e in mm)} suman el '
                     f'{pct(sum(e["f"] + e["i"] for e in mm), M)} %, contando las que siguen en investigación.'))
    nuevos = [o for o in D if not sum(o['w'][:k - 4])]
    t = f'Tuvieron su primer caso del año desde el {dia(ini(k - 3))}.'
    if nuevos:
        t += f' El que más suma es {en(nuevos[0])}, con {num(nuevos[0]["t"])}.'
    if sin:
        t += f' {lista(sin)} no {"registran" if len(sin) > 1 else "registra"} casos en {corte.year}.'
    tarj.append((f'{len(nuevos)} distritos se sumaron en el último mes', t))
    h['hallazgos'] = '\n'.join(f'<div><h3>{a}</h3><p>{b}</p></div>' for a, b in tarj)

    # Contexto escrito a mano (no viene de la sala): deja de mostrarse al vencer la emergencia.
    vigente = hoy <= date(2027, 3, 13)
    h['contexto'] = ('<p>Rige una emergencia sanitaria nacional de 90 días, declarada el 13 de diciembre de 2026 (DS 021-2026-SA).</p>' if vigente else '')
    h['fuentes_contexto'] = (' · <a href="https://elperuano.pe/noticia/310925-minsa-declara-emergencia-sanitaria-a-nivel-nacional-por-90-dias-ante-el-fenomeno-el-nino">El Peruano</a> (emergencia)' if vigente else '')

    huecos = [en(o) for o in D if not o['d']]
    h['sin_contorno'] = f'<li>Tienen casos, pero no se dibujan porque falta su contorno: {lista(huecos)}.</li>' if huecos else ''
    h['confirmados'], h['probables'] = str(pct(tot['conf'])), str(100 - pct(tot['conf']))
    h['ritmo'] = (f'El ritmo compara las dos últimas semanas completas ({rango(ini(k - 1), fin(k))}, SE {k - 1} y {k}) '
                  f'con las dos anteriores ({rango(ini(k - 3), fin(k - 2))}, SE {k - 3} y {k - 2}).')
    h['semana'], h['se'] = rango(ini(k), fin(k)), str(k)
    marcas = [1 + round((n - 1) * j / 4) for j in range(4)]
    h['eje'] = ''.join(f'<span>{MESES[fin(j).month - 1].capitalize() if n >= 40 else str(ini(j).day) + " " + MESES[ini(j).month - 1][:3]}</span>' for j in marcas) \
        + f'<span>{corte.day} {MESES[corte.month - 1][:3]}</span>'
    return h


# ---------- Escritura ----------
def pagina(X, h):
    s = (AQUI / 'plantilla_peru.html').read_text(encoding='utf8')
    h = {**h, 'datos': json.dumps(X, ensure_ascii=False, separators=(',', ':'))}
    usados = set()
    s = re.sub(r'\{\{(\w+)\}\}', lambda m: usados.add(m[1]) or h[m[1]], s)
    if usados != set(h):
        raise Problema(f'la plantilla no usa {sorted(set(h) - usados)}')
    return s


def hoja(X):
    k = X['k']
    f = io.StringIO(newline='')
    w = csv.writer(f)
    w.writerow(['departamento', 'provincia', 'distrito', 'casos', 'con_signos_de_alarma', 'graves', 'fallecidos_incluye_en_investigacion',
                'casos_por_100mil', f'casos_ultima_semana_SE{k}', f'razon_SE{k - 1}-{k}_vs_SE{k - 3}-{k - 2}'] + [f'SE{j}' for j in range(1, k + 2)])
    for o in X['d']:
        r = sala.razon([o], k)
        w.writerow([o['e'], o['q'], o['n'], o['t'], o['a'], o['g'], o['m'], o['inc'], o['w'][k - 1], '' if r is None else round(r, 2)] + o['w'])
    return '\ufeff' + f.getvalue()


def main():
    sys.stdout.reconfigure(encoding='utf8')
    print('Leyendo la sala situacional diaria del CDC-Minsa (todo el país)...')
    ruta_nombres = AQUI / 'datos/nombres_peru.json'
    nombres = json.loads(ruta_nombres.read_text(encoding='utf8')) if ruta_nombres.exists() else {}
    faltantes = json.loads((AQUI / 'datos/limites_peru_faltantes.json').read_text(encoding='utf8'))['distritos']
    base = json.loads((AQUI / 'datos/distritos_peru.json').read_text(encoding='utf8'))['distritos']
    try:
        X, corte, tot = armar(leer_pais(), nombres, faltantes, base)
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as e:
        raise Problema(f'cambió el formato de la sala ({type(e).__name__}: {e}); hay que adaptar el script.')
    previo = AQUI / 'datos/dengue_peru.json'
    antes = json.loads(previo.read_text(encoding='utf8')) if previo.exists() else {}
    if antes.get('corte', '') > corte.isoformat():
        raise Problema(f'la sala muestra un corte más antiguo ({corte}) que tu mapa ({antes["corte"]}).')
    h = textos(X, corte, tot, date.today())

    # Todo se prepara antes de tocar un archivo; así un fallo no deja el mapa a medias.
    csv_ = hoja(X)
    resumen = {'corte': corte.isoformat(), 'total': tot, 'distritos': [{c: x for c, x in o.items() if c not in 'dcb'} for o in X['d']],
               'provincias': [{c: x for c, x in o.items() if c not in 'dcb'} for o in X['v']]}
    salidas = {AQUI / 'datos/casos_peru_por_distrito.csv': csv_,  # primero: es el que podría estar abierto en Excel
               AQUI / f'datos/cortes_peru/{corte}.csv': csv_,
               previo: json.dumps(resumen, ensure_ascii=False, separators=(',', ':')),
               AQUI / 'peru.html': pagina(X, h)}
    (AQUI / 'datos/cortes_peru').mkdir(exist_ok=True)
    temporales = {ruta: ruta.with_name(ruta.name + '.tmp') for ruta in salidas}
    try:
        for ruta, texto in salidas.items():
            temporales[ruta].write_text(texto, encoding='utf8', newline='')
        for ruta, tmp in temporales.items():
            os.replace(tmp, ruta)
    except PermissionError as e:
        raise Problema(f'no se pudo escribir {ruta.name}; si está abierto en Excel u otro programa, ciérralo y repite.') from e
    finally:
        for tmp in temporales.values():
            tmp.unlink(missing_ok=True)

    print(f'Mapa actualizado. Corte: {dia(corte)} de {corte.year}.')
    print(f'  Casos: {num(tot["t"])} en {len(X["d"])} distritos   Fallecidos: {tot["f"]} por dengue y {tot["i"]} en investigación')
    if antes.get('corte', '')[:4] == str(corte.year) and antes['corte'] != corte.isoformat():
        print(f'  Desde el corte anterior ({antes["corte"]}): {tot["t"] - antes["total"]["t"]:+} casos')
    print(f'  Abre {AQUI / "peru.html"}')


if __name__ == '__main__':
    try:
        main()
    except Problema as e:
        sys.exit(f'No se actualizó el mapa: {e}')
