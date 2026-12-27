"""Regenera los mapas de dengue por sector sanitario de los otros 42 distritos de Lima.

Uso:   python actualizar_sectores.py      (San Juan de Miraflores tiene el suyo: actualizar_sjm.py)
Necesita Python 3.10 o posterior, internet, actualizar.py, actualizar_sjm.py, datos/sectores_lima.json,
datos/sjm_sectores.json y datos/dengue_lima.json (lo escribe actualizar.py).
Escribe sectores/<distrito>.html, lima_sectores.html (todos los sectores juntos, con San Juan de Miraflores)
y datos/casos_por_sector_lima.csv. Si algo no cuadra, se detiene y deja todo como estaba.

Privacidad: el mapa de calor del CDC-Minsa ubica domicilios. Aquí solo se cuentan por sector; ningún punto se guarda.
"""
import csv, io, json, math, os, re, sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import actualizar_sjm as sjm
from proyeccion import proyectar
from actualizar import AQUI, Problema, clave, dia, num
from actualizar_sjm import DIR, MINIMO, TOT, dentro, intervalo, nivel

SJM = 'San Juan de Miraflores'
CERCA = 300  # metros: un punto fuera de todo sector se asigna al más próximo hasta esta distancia
KY, KX = 110600, 111320 * math.cos(math.radians(12.05))  # metros por grado en Lima


def archivo(n):
    return re.sub('[^a-z]+', '-', clave(n).lower()) + '.html'


# ---------- Asignación ----------
def caja(anillos):
    x, y = [p[0] for a in anillos for p in a], [p[1] for a in anillos for p in a]
    return min(x), min(y), max(x), max(y)


def en_caja(x, y, c, m=0):
    return c[0] - m <= x <= c[2] + m and c[1] - m <= y <= c[3] + m


def distancia(x, y, anillo):
    """Metros del punto al borde de un polígono."""
    mejor = 1e9
    for (ax, ay), (bx, by) in zip(anillo, anillo[1:]):
        ax, ay, bx, by = (ax - x) * KX, (ay - y) * KY, (bx - x) * KX, (by - y) * KY
        dx, dy = bx - ax, by - ay
        t = max(0, min(1, -(ax * dx + ay * dy) / (dx * dx + dy * dy or 1)))
        mejor = min(mejor, math.hypot(ax + t * dx, ay + t * dy))
    return mejor


class Ubicador:
    """Da (distrito, sector) de una coordenada; sector None si está en el distrito pero lejos de todo sector."""
    def __init__(self, L, base_sjm):
        self.D = [(n, d['borde'], caja(d['borde']), [(s['n'], s['poli'], s['hue'], caja(s['poli'])) for s in d['sectores']])
                  for n, d in L.items()]
        self.D.append((SJM, [base_sjm['borde']], caja([base_sjm['borde']]), []))
        self.memo = {}

    def __call__(self, la, lo):
        if (la, lo) not in self.memo:
            self.memo[la, lo] = self.buscar(lo, la)
        return self.memo[la, lo]

    def buscar(self, x, y):
        for n, borde, c, S in self.D:
            if not en_caja(x, y, c) or not any(dentro(x, y, a) for a in borde):
                continue
            for k, poli, hue, cs in S:
                if en_caja(x, y, cs) and any(dentro(x, y, a) for a in poli) and not any(dentro(x, y, a) for a in hue):
                    return n, k
            cerca = min(((min(distancia(x, y, a) for a in poli), k) for k, poli, _, cs in S if en_caja(x, y, cs, .004)), default=(1e9, None))
            return n, cerca[1] if cerca[0] <= CERCA else None
        return None


def contar(capas, u):
    por_dir = Counter(u(la, lo) for la, lo, _ in capas.get(DIR, []))
    # Sin dirección, solo indica sector un establecimiento de atención primaria. Los hospitales atienden a muchos sectores,
    # y el resto de puntos son centros de distrito donde el CDC amontona los casos sin más datos.
    letras = lambda r: clave(re.sub('<[^>]+>', ' ', str(r)))
    primaria = {(la, lo) for la, lo, r in capas.get('Establecimiento - MINSA', [])
                if not re.search('HOSPITAL|MENTAL|INSTITUTO|NACIONAL|HOGAR|OFERTA', letras(r))}
    exactos = Counter((la, lo) for la, lo, _ in capas.get(TOT, []))
    exactos.subtract(Counter((la, lo) for la, lo, _ in capas.get(DIR, [])))
    por_ref = Counter()
    for p, n in exactos.items():
        q = u(*p) if n > 0 else None
        if q:
            por_ref[q if p in primaria else (q[0], None)] += n
    return por_dir, por_ref


def semanas_de_mas(lima, hasta):
    """Semanas epidemiológicas (domingo a sábado) de la sala posteriores al corte del mapa de calor."""
    corte = date.fromisoformat(lima['corte'])
    fin = corte + timedelta(days=(5 - corte.weekday()) % 7)
    return max(0, (fin - hasta).days // 7)


def armar(L, base_sjm, lima, hasta, anual, reciente, previo):
    u = Ubicador(L, base_sjm)
    (d, r), (d1, r1), (d0, r0) = (contar(c, u) for c in (anual, reciente, previo))
    puntos = sum(d.values())
    if puntos < 1000 or d[None] > .05 * puntos:
        raise Problema(f'{d[None]} de {puntos} casos con dirección caen fuera de Lima; revisa datos/sectores_lima.json.')
    pob_lima = sum(o['p'] for o in lima['d']) * 1000
    tasa_lima = (puntos - d[None]) / pob_lima
    corte, sobra = date.fromisoformat(lima['corte']), semanas_de_mas(lima, hasta)
    R = {}
    for o in lima['d']:
        n = o['n']
        if n == SJM:
            continue
        b = L[n]
        S = b['sectores']
        g = lambda c, k: c[n, k]
        D, A = sum(g(d, s['n']) for s in S), sum(g(d, s['n']) + g(r, s['n']) for s in S)
        pob, X = sum(s['pob'] for s in S), []
        for s in S:
            k = s['n']
            c, t = g(d, k), g(d, k) + g(r, k)
            esp, el = max(D, 1e-9) * s['pob'] / pob, tasa_lima * s['pob']
            lo, hi = intervalo(c)
            i, il = round(c / esp, 2) if D else 0, round(c / el, 2)
            X.append({**s, 'lab': s['r'], 'd': c, 'r': g(r, k), 'i': i, 'lo': round(lo / esp, 2) if D else 0, 'hi': round(hi / esp, 2) if D else 0,
                      'ia': round(t / (max(A, 1e-9) * s['pob'] / pob), 2), 'il': il, 'll': round(lo / el, 2), 'lh': round(hi / el, 2),
                      'iw': round(c / (max(D, 1e-9) * max(s['w'], 1e-6)), 2) if b['tipo'] == 'oficial' and len(S) > 1 and s['w'] > .002 else None,
                      'u': g(d1, k), 'p': g(d0, k), 'nv': nivel(i if len(S) > 1 else il), 'poco': c < MINIMO})
        X.sort(key=lambda s: -s['i'])
        w = o['w'][:len(o['w']) - sobra]
        T = dict(notif=sum(w), dir=D, ref=A - D, sin=g(d, None) + g(r, None), pob=pob, il=round(D / (tasa_lima * pob), 2),
                 u=sum(s['u'] for s in X), p=sum(s['p'] for s in X))
        R[n] = X, T, dict(t=o['t'], corte=dia(corte), w=o['w'], k=lima['k'], s=lima['s'], y=o.get('y'))  # serie semanal y proyección, de actualizar.py
    return R


# ---------- Mapa único ----------
OESTE, NORTE = -77.2, -11.57  # origen del mapa único, en unidades de 10 m


def xy(lo, la):
    return round((lo - OESTE) * KX / 10), round((NORTE - la) * KY / 10)


def para_peru(U, corte):
    """Los sectores por distrito, para que el mapa del Perú los despliegue. `m` pasa de las unidades del mapa único a las de aquel."""
    d = {f['n']: dict(t=f['t'], d=f['d'], h=f['h'], s=[]) for f in U['d']}
    nombres = [f['n'] for f in U['d']]
    for s in U['s']:
        d[nombres[s['k']]]['s'].append(dict({c: s[c] for c in ('n', 'e', 'pob', 'u', 'p', 'x', 'y', 'r', 'poco', 'lo', 'hi', 'g', 'il', 'aj')}, u4=s['d']))
    m = [987 / KX, 1000 / KY, (OESTE + 81.4) * 98.7, -NORTE * 100]  # inversa de xy() y proyección de actualizar_peru.py
    return 'window.SECTORES=' + json.dumps(dict(m=[round(x, 6) for x in m], corte=corte, minimo=MINIMO, d=d), ensure_ascii=False, separators=(',', ':')) + ';\n'


def trazo(lineas, cierra=True):
    """Líneas de coordenadas como trazo SVG relativo en enteros de 10 m."""
    o = []
    for l in lineas:
        q = [xy(*p) for p in l]
        q = [a for i, a in enumerate(q) if not i or a != q[i - 1]]
        if len(q) < (4 if cierra else 2):
            continue
        o.append(f'M{q[0][0]} {q[0][1]}l' + ' '.join(f'{b[0] - a[0]} {b[1] - a[1]}' for a, b in zip(q, q[1:])) + ('z' if cierra else ''))
    return ''.join(o)


def unico(L, base_sjm, lima, R, capas, semanas):
    """Datos del mapa con todos los sectores: índice frente a Lima, y corregido por la proporción de casos ubicados en cada distrito."""
    u = Ubicador(L, base_sjm)
    cj = []
    for c in capas:  # San Juan de Miraflores tiene sus propios sectores
        cj.append(Counter(sjm.sector_de(la, lo, base_sjm['sectores']) for la, lo, _ in c.get(DIR, []) if (u(la, lo) or ('',))[0] == SJM))
    pob_lima = sum(o['p'] for o in lima['d']) * 1000
    F, E, V = [], [], []
    for o in sorted(lima['d'], key=lambda o: clave(o['n'])):
        n = o['n']
        if n == SJM:
            X = [dict(s, d=cj[0][s['n']], u=cj[1][s['n']], p=cj[2][s['n']], hue=[], iw=None) for s in base_sjm['sectores']]
            m, borde, notif = None, [base_sjm['borde']], sum(o['w'][:semanas])
            vias = [dict(n=v['n'], l=[v['l']]) for v in base_sjm['vias']]
        else:
            X, T, _ = R[n]
            m, borde, vias, notif = L[n]['vista']['m'], L[n]['borde'], L[n]['vias'], T['notif']

        def geo(p):  # de los píxeles del mapa distrital a coordenadas
            (a, b, c), (d, e, f) = m
            x, y, q = p[0] - c, p[1] - f, a * e - b * d
            return (x * e - b * y) / q, (a * y - x * d) / q
        D = sum(s['d'] for s in X)
        k = len(F)
        cx = cy = 0
        for s in X:
            lo, la = geo(s['c']) if m else s['c']
            radio = min(distancia(lo, la, a) for a in s['poli'] + s['hue']) / 10
            x, y = xy(lo, la)
            cx, cy = cx + x * s['pob'], cy + y * s['pob']
            bajo, alto = intervalo(s['d'])
            raro = s['iw'] is not None and s['i'] > 0 and not .55 <= s['iw'] / s['i'] <= 1.8
            E.append(dict(k=k, n=s['n'], e=s['e'], pob=s['pob'], d=s['d'], u=s['u'], p=s['p'], x=x, y=y, r=round(radio), poco=int(s['d'] < MINIMO),
                          du=int(raro), lo=bajo, hi=alto, g=trazo(s['poli'] + s['hue'])))
        pob = sum(s['pob'] for s in X)
        F.append(dict(n=n, z=o['z'], h='sjm.html' if n == SJM else 'sectores/' + archivo(n), p=pob, d=D, t=notif, a=int(n != SJM and L[n]['tipo'] != 'oficial' and len(X) > 1),
                      x=round(cx / pob), y=round(cy / pob), b=trazo(borde), sem=dict(w=o['w'], y=o.get('y'))))
        for v in vias:
            larga = max(v['l'], key=len)
            x, y = xy(*(geo(v['t']) if m and v.get('t') else larga[len(larga) // 2]))
            V.append([v['n'], x, y, trazo(v['l'], False)])
    TD, TN = sum(d['d'] for d in F), sum(d['t'] for d in F)
    for s in E:
        d = F[s['k']]
        esp = TD / pob_lima * s['pob']
        s['il'], s['lo'], s['hi'] = round(s['d'] / esp, 2), round(s['lo'] / esp, 2), round(s['hi'] / esp, 2)
        s['aj'] = round(s['d'] / d['d'] * d['t'] / (TN / pob_lima * s['pob']), 2) if d['d'] else 0
    E.sort(key=lambda s: -s['il'])
    puntos = [xy(*p) for d in L.values() for a in d['borde'] for p in a]
    return dict(d=F, s=E, v=V, sem=por_semana(lima), w=max(p[0] for p in puntos) + 30, h=max(p[1] for p in puntos) + 30, minimo=MINIMO,
                o=[['Callao', *xy(-77.125, -12.03)], ['Océano Pacífico', *xy(-77.08, -12.28)]])


def por_semana(lima):
    """Casos por semana y proyección de Lima y de cada zona; los distritos ya la traen de actualizar.py."""
    sumar = lambda D: [sum(x) for x in zip(*(o['w'] for o in D))]
    corte, k = date.fromisoformat(lima['corte']), lima['k']
    dias = (corte - date.fromisoformat(lima['s'])).days + 1 - 7 * k
    todo, z = sumar(lima['d']), {}
    for n in ('Norte', 'Centro', 'Este', 'Sur'):
        w = sumar([o for o in lima['d'] if o['z'] == n])
        z[n] = dict(w=w, y=proyectar(w, k, dias, todo))
    return dict(k=k, s=lima['s'], corte=dia(corte), l=dict(w=todo, y=lima.get('y')), z=z)


# ---------- Escritura ----------
FUENTES = {
    'Sur': '<a href="https://services3.arcgis.com/7hNOBUpuIRiKutqQ/arcgis/rest/services/JURISDICCIONES_2024/FeatureServer">Jurisdicciones 2024 de los establecimientos de la DIRIS Lima Sur</a> · <a href="https://docs.google.com/spreadsheets/d/1CpPRymAeaOj5QBtWdgAGxa--SMdIfXSK/edit?gid=1010594587">Población 2026 por establecimiento, DIRIS Lima Sur</a> · <a href="https://www.worldpop.org/">WorldPop</a> (población alternativa)',
    'Este': '<a href="https://www.arcgis.com/home/item.html?id=174f882dc7d5430cb37163b151287ea9">Sectores sanitarios de la DIRIS Lima Este</a> (límites y población) · <a href="https://www.worldpop.org/">WorldPop</a> (población alternativa)',
    'cercania': 'Ubicación de establecimientos Minsa: mapa de calor del CDC-Minsa · <a href="https://www.worldpop.org/">Población 2026 en cuadrículas de 100 m, WorldPop</a>'}


def pagina(plantilla, n, b, X, T, hoy, hasta, k, todos):
    datos = dict(n=n, tipo=b['tipo'], z=b['z'], s=X, t=T, vias=b['vias'], borde=b['borde'], otros=b['otros'], vista=b['vista'],
                 minimo=MINIMO, hoy=hoy)
    nav = '<option value="" selected>Ir a otro distrito…</option>' + ''.join(
        f'<option value="{"../sjm.html" if x == SJM else archivo(x)}">{x}</option>' for x in todos if x != n)
    h = {'datos': json.dumps(datos, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/'), 'distrito': n, 'nav': nav,
         'fuentes': FUENTES[b['z'] if b['tipo'] == 'oficial' else 'cercania'], 'corte': f'{dia(hasta)} de {hasta.year}',
         'reciente': f'{dia(k[0])} al {dia(hasta)}', 'anterior': f'{dia(k[1])} al {dia(k[0] - timedelta(days=1))}'}
    return re.sub(r'\{\{(\w+)\}\}', lambda m: h[m[1]], plantilla)


def hoja(R, L):
    f = io.StringIO(newline='')
    w = csv.writer(f)
    w.writerow(['distrito', 'sector', 'establecimiento', 'tipo_de_limite', 'poblacion_2026', 'casos_por_direccion', 'casos_por_referencia',
                'indice_en_el_distrito', 'indice_min_95', 'indice_max_95', 'indice_todos_los_ubicados', 'indice_frente_a_lima',
                'indice_con_poblacion_satelital', 'ultimas_4_semanas', '4_semanas_previas', 'pocos_casos'])
    for n, (X, T, _) in sorted(R.items(), key=lambda x: clave(x[0])):
        uno = len(X) == 1
        for s in X:
            w.writerow([n, s['n'], s['e'], 'jurisdicción oficial' if L[n]['tipo'] == 'oficial' else 'cercanía al establecimiento', s['pob'], s['d'], s['r'],
                        *(['', '', '', ''] if uno else [s['i'], s['lo'], s['hi'], s['ia']]), s['il'], '' if s['iw'] is None else s['iw'],
                        s['u'], s['p'], 'sí' if s['poco'] else 'no'])
    return '\ufeff' + f.getvalue()


def main():
    sys.stdout.reconfigure(encoding='utf8')
    leer = lambda f: json.loads((AQUI / 'datos' / f).read_text(encoding='utf8'))
    L, base_sjm, lima = leer('sectores_lima.json'), leer('sjm_sectores.json'), leer('dengue_lima.json')
    print('Leyendo el mapa de calor del CDC-Minsa (toda la provincia)...')
    sjm.LUGAR[2] = ('fdist', '0')
    try:
        desde, hasta = sjm.periodo_disponible()
    except OSError as e:
        raise Problema(f'no se pudo abrir el mapa de calor del CDC-Minsa: {e}')
    k = hasta - timedelta(days=27), hasta - timedelta(days=55)
    with ThreadPoolExecutor(3) as ex:
        C = list(ex.map(sjm.con_reintentos, [(desde, hasta), (k[0], hasta), (k[1], k[0] - timedelta(days=1))]))
    R = armar(L, base_sjm, lima, hasta, *(c for c, _ in C))
    plantilla = (AQUI / 'plantilla_sectores.html').read_text(encoding='utf8')
    todos = sorted([o['n'] for o in lima['d']], key=clave)
    (AQUI / 'sectores').mkdir(exist_ok=True)
    salidas = {AQUI / 'sectores' / archivo(n): pagina(plantilla, n, L[n], *R[n], hasta, k, todos) for n in R}
    salidas[AQUI / 'datos/casos_por_sector_lima.csv'] = hoja(R, L)
    U = unico(L, base_sjm, lima, R, [c for c, _ in C], len(lima['d'][0]['w']) - semanas_de_mas(lima, hasta))
    h = {'datos': json.dumps(U, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/'), 'minimo': str(MINIMO),
         'fuentes': ' · '.join([FUENTES['Sur'].split(' · <a href="https://www.worldpop')[0], FUENTES['Este'].split(' · ')[0],
                                '<a href="https://www.worldpop.org/">Población 2026 en cuadrículas de 100 m, WorldPop</a> (Lima Norte y Centro)']),
         'corte': f'{dia(hasta)} de {hasta.year}', 'reciente': f'{dia(k[0])} al {dia(hasta)}', 'anterior': f'{dia(k[1])} al {dia(k[0] - timedelta(days=1))}'}
    salidas[AQUI / 'lima_sectores.html'] = re.sub(r'\{\{(\w+)\}\}', lambda m: h[m[1]], (AQUI / 'plantilla_lima_sectores.html').read_text(encoding='utf8'))
    salidas[AQUI / 'datos/sectores_mapa.js'] = para_peru(U, h['corte'])
    tmp = {ruta: ruta.with_name(ruta.name + '.tmp') for ruta in salidas}
    try:
        for ruta, texto in salidas.items():
            tmp[ruta].write_text(texto, encoding='utf8', newline='')
        for ruta, t in tmp.items():
            os.replace(t, ruta)
    except PermissionError as e:
        raise Problema(f'no se pudo escribir {ruta.name}; si está abierto en otro programa, ciérralo y repite.') from e
    finally:
        for t in tmp.values():
            t.unlink(missing_ok=True)
    print(f'{len(R)} mapas y el mapa único ({len(U["s"])} sectores) actualizados. Corte: {dia(hasta)} de {hasta.year}. Casos en la provincia: {num(C[0][1])}.')
    for n, (X, T, _) in sorted(R.items(), key=lambda x: -x[1][1]['notif']):
        altos = [f'{s["n"]} {s["i"]:.2f}' for s in X if s['nv'] == 3 and not s['poco']] if len(X) > 1 else []
        print(f'  {n:24s} {len(X):3d} sect.  notif {T["notif"]:5d}  dir {T["dir"]:5d}  ref {T["ref"]:5d}  sin sector {T["sin"]:4d}  vs Lima {T["il"]:.2f}  {"; ".join(altos)}')


if __name__ == '__main__':
    try:
        main()
    except Problema as e:
        sys.exit(f'No se actualizaron los mapas: {e}')
