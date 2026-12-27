"""Regenera el mapa de dengue de San Juan de Miraflores por sector sanitario.

Uso:   python actualizar_sjm.py
Necesita Python 3.10 o posterior, internet, actualizar.py (de ahí toma el lector) y datos/sjm_sectores.json.
Escribe sjm.html y datos/sjm_casos_por_sector.csv. Si algo no cuadra, se detiene y deja el mapa anterior intacto.

Privacidad: el mapa de calor del CDC-Minsa ubica domicilios. Aquí solo se cuentan por sector; ningún punto se guarda.
"""
import csv, io, json, os, random, re, string, sys, time, urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import actualizar as sala
from actualizar import AQUI, Problema, clave, dia, num

RUTA = '/maps2/shiny_dengue_heatmap_web/'
LUGAR = [('fdepa', 'LIMA'), ('fprov', 'LIMA'), ('fdist', 'SAN JUAN DE MIRAFLORES')]
DIR, REF, TOT = 'Puntos - Georreferenciado', 'Puntos - Referencial', 'Puntos - Total'
MINIMO = 10  # con menos casos ubicados por dirección, el índice se muestra como poco fiable


# ---------- Lectura ----------
def periodo_disponible():
    with urllib.request.urlopen(f'https://{sala.HOST}{RUTA}', timeout=30) as r:
        h = r.read().decode('utf8')
    a, b = re.search(r'data-min-date="([\d-]+)"', h), re.search(r'data-max-date="([\d-]+)"', h)
    if not a or not b:
        raise Problema('cambió la página del mapa de calor del CDC-Minsa; hay que adaptar el script.')
    return date.fromisoformat(a[1]), date.fromisoformat(b[1])


def consultar(desde, hasta):
    """Devuelve las capas de puntos y el total notificado de un periodo."""
    sesion = ''.join(random.choices(string.ascii_lowercase, k=8))
    ws = sala.WebSocket(f'{RUTA}__sockjs__/{random.randint(0, 999):03}/{sesion}/websocket', 20)
    mandar = lambda o: ws.enviar(json.dumps(['0|m|' + json.dumps(o)]))
    actualizar = lambda d: mandar({'method': 'update', 'data': d})
    try:
        ws.recibir()
        ws.enviar(json.dumps(['0|o|']))
        inicio = {'fdepa': '0', 'fprov': '0', 'fdist': '0', 'fdate:shiny.date': [desde.isoformat(), hasta.isoformat()],
                  'run:shiny.action': 0, '.clientdata_output_mapa_width': 900, '.clientdata_output_mapa_height': 700}
        for s in ('mapa', 'info_ui', 'radio'):
            inicio[f'.clientdata_output_{s}_hidden'] = False
        mandar({'method': 'init', 'data': inicio})
        paso, capas, info, limite = 0, {}, '', time.time() + 45
        while time.time() < limite:
            m = ws.recibir()
            for x in json.loads(m[1:]) if m[0] == 'a' else []:
                o = json.loads(x.split('|', 2)[2]) if x.startswith('0|m|') else {}
                if 'values' in o and paso < 3:  # cada lista desplegable depende de la anterior
                    actualizar(dict([LUGAR[paso]]))
                    paso += 1
                    if paso == 3:  # elegir distrito no genera respuesta: se procesa enseguida
                        actualizar({'run:shiny.action': 1})
                    continue
                if paso == 3 and o.get('values', {}).get('info_ui'):
                    info = re.sub(r'\s+', ' ', re.sub('<[^>]+>', ' ', o['values']['info_ui']['html']))
                    actualizar({'rheat': 1100})
                for c in o.get('custom', {}).get('leaflet-calls', {}).get('calls', []):
                    if c['method'] in ('addCircleMarkers', 'addMarkers'):
                        nombre = re.sub('[²³]', '', c['args'][4])
                        en_lista = lambda v: v if isinstance(v, list) else [v]
                        capas[nombre] = list(zip(en_lista(c['args'][0]), en_lista(c['args'][1]),
                                                 en_lista(c['args'][10]) if c['args'][10] else [''] * 10 ** 6))
                    elif c['method'] == 'addWebGLHeatmap' and info:
                        t = re.search(r'casos notificados¹? ([\d ,.]+?) Coord', info)
                        if not t:
                            raise Problema('cambió el recuadro de totales del mapa de calor.')
                        return capas, int(re.sub(r'\D', '', t[1]))
        raise TimeoutError('el mapa de calor no terminó de responder')
    finally:
        ws.cerrar()


def con_reintentos(par):
    for intento in range(1, 4):
        try:
            return consultar(*par)
        except OSError as e:
            print(f'  {par[0]} a {par[1]}: intento {intento} de 3 fallido: {e}')
            if intento == 3:
                raise Problema('no se pudo leer el mapa de calor del CDC-Minsa. Prueba de nuevo en unos minutos.')
            time.sleep(3 * intento)


# ---------- Asignación a sectores ----------
def dentro(x, y, anillo):
    r, j = False, len(anillo) - 1
    for i, (xi, yi) in enumerate(anillo):
        xj, yj = anillo[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            r = not r
        j = i
    return r


def sector_de(lat, lon, S):
    return next((s['n'] for s in S if any(dentro(lon, lat, a) for a in s['poli'])), None)


def contar(capas, S):
    """Casos por sector: ubicados por dirección, y ubicados solo por referencia (establecimiento o centro poblado)."""
    por_dir = Counter(sector_de(la, lo, S) for la, lo, _ in capas.get(DIR, []))
    # Un caso puesto en la coordenada de un establecimiento es de ese sector, aunque la coordenada esté mal.
    letras = lambda s: re.sub('[^A-Z0-9]', '', clave(s))
    sitio = {}
    for la, lo, rotulo in capas.get('Establecimiento - MINSA', []):
        r = letras(re.sub('<[^>]+>', ' ', str(rotulo)))
        if 'HOSPITAL' in r or 'MENTAL' in r:
            sitio.setdefault((la, lo), None)  # atienden a todo el distrito: no indican sector
        else:
            s = next((s['n'] for s in S if letras(s.get('m', s['n'])) in r), None)
            if s:
                sitio[la, lo] = s
    exactos = Counter((la, lo) for la, lo, _ in capas.get(TOT, []))
    exactos.subtract(Counter((la, lo) for la, lo, _ in capas.get(DIR, [])))
    por_ref = Counter()
    for (la, lo), n in exactos.items():
        if n > 0:
            por_ref[sitio[la, lo] if (la, lo) in sitio else sector_de(la, lo, S)] += n
    return por_dir, por_ref


def intervalo(n):
    """Intervalo de 95 % para un conteo de Poisson (aproximación de Byar)."""
    bajo = n * (1 - 1 / (9 * n) - 1.96 / (3 * n ** .5)) ** 3 if n else 0
    m = n + 1
    return bajo, m * (1 - 1 / (9 * m) + 1.96 / (3 * m ** .5)) ** 3


def nivel(i):
    return 3 if i >= 2 else 2 if i >= 1.25 else 1 if i >= .75 else 0  # mismos cortes que lv() en la plantilla


def armar(base, anual, reciente, previo):
    S = base['sectores']
    (d, r), (d1, r1), (d0, r0) = (contar(c, S) for c, _ in (anual, reciente, previo))
    pob, D, A = sum(s['pob'] for s in S), sum(d[s['n']] for s in S), sum(d[s['n']] + r[s['n']] for s in S)
    if D < 100:
        raise Problema(f'solo hay {D} casos ubicados por dirección; no alcanza para comparar sectores.')
    fuera = d[None]
    if fuera > .05 * (D + fuera):
        raise Problema(f'{fuera} casos por dirección no caen en ningún sector; revisa datos/sjm_sectores.json.')
    X = []
    for s in S:
        k = s['n']
        n, t = d[k], d[k] + r[k]
        esp = D * s['pob'] / pob  # casos que tendría con la tasa media del distrito
        lo, hi = intervalo(n)
        X.append({**s, 'd': n, 'r': r[k], 'i': round(n / esp, 2), 'lo': round(lo / esp, 2), 'hi': round(hi / esp, 2),
                  'ia': round(t / (A * s['pob'] / pob), 2), 'tasa': round(n / s['pob'] * 1e5, 1),
                  'u': d1[k], 'p': d0[k], 'nv': nivel(round(n / esp, 2)), 'poco': n < MINIMO})
    X.sort(key=lambda s: -s['i'])
    return X, dict(notif=anual[1], dir=D, ref=A - D, fuera=fuera, sin=r[None], pob=pob, tasa=round(D / pob * 1e5, 1),
                   u=sum(s['u'] for s in X), p=sum(s['p'] for s in X), nu=reciente[1], np=previo[1])


# ---------- Escritura ----------
def pagina(base, X, T, desde, hasta, k):
    previo = AQUI / 'datos/dengue_lima.json'
    lima = json.loads(previo.read_text(encoding='utf8')) if previo.exists() else {}
    dist = next((o for o in lima.get('d', []) if o['n'] == 'San Juan de Miraflores'), None)
    datos = dict(s=X, t=T, vias=base['vias'], borde=base['borde'], minimo=MINIMO)
    if dist:
        c = date.fromisoformat(lima['corte'])
        datos['hoy'] = dict(t=dist['t'], inc=dist['inc'], corte=f'{dia(c)}',
                            w=dist.get('w'), k=lima.get('k'), s=lima.get('s'), y=dist.get('y'))  # serie semanal y proyección, de actualizar.py
    h = {'datos': json.dumps(datos, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/'),
         'corte': f'{dia(hasta)} de {hasta.year}', 'corte_corto': dia(hasta), 'anio': str(hasta.year),
         'reciente': f'{dia(k[0])} al {dia(hasta)}', 'anterior': f'{dia(k[1])} al {dia(k[0] - timedelta(days=1))}'}
    s = (AQUI / 'plantilla_sjm.html').read_text(encoding='utf8')
    return re.sub(r'\{\{(\w+)\}\}', lambda m: h[m[1]], s)


def hoja(X):
    f = io.StringIO(newline='')
    w = csv.writer(f)
    w.writerow(['sector', 'establecimiento', 'renipress', 'zona_municipal', 'poblacion_2026', 'casos_por_direccion', 'casos_por_referencia',
                'indice_relativo', 'indice_min_95', 'indice_max_95', 'nivel', 'indice_todos_los_ubicados', 'casos_por_100mil_ubicados',
                'ultimas_4_semanas', '4_semanas_previas', 'pocos_casos'])
    for s in X:
        w.writerow([s['n'], s['e'], s['cod'], s['zona'], s['pob'], s['d'], s['r'], s['i'], s['lo'], s['hi'],
                    ['Bajo', 'Medio', 'Alto', 'Muy alto'][s['nv']], s['ia'], s['tasa'], s['u'], s['p'], 'sí' if s['poco'] else 'no'])
    return '\ufeff' + f.getvalue()


def main():
    sys.stdout.reconfigure(encoding='utf8')
    print('Leyendo el mapa de calor del CDC-Minsa...')
    base = json.loads((AQUI / 'datos/sjm_sectores.json').read_text(encoding='utf8'))
    try:
        desde, hasta = periodo_disponible()
    except OSError as e:
        raise Problema(f'no se pudo abrir el mapa de calor del CDC-Minsa: {e}')
    k = hasta - timedelta(days=27), hasta - timedelta(days=55)
    pares = [(desde, hasta), (k[0], hasta), (k[1], k[0] - timedelta(days=1))]
    with ThreadPoolExecutor(3) as ex:
        anual, reciente, previo = ex.map(con_reintentos, pares)
    X, T = armar(base, anual, reciente, previo)
    salidas = {AQUI / 'datos/sjm_casos_por_sector.csv': hoja(X), AQUI / 'sjm.html': pagina(base, X, T, desde, hasta, k)}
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
    print(f'Mapa actualizado. Corte: {dia(hasta)} de {hasta.year}.')
    print(f'  Notificados: {num(T["notif"])}; por dirección en un sector: {T["dir"]}; por referencia: {T["ref"]}; '
          f'sin sector: {T["fuera"] + T["sin"]}')
    for s in X:
        print(f'  {s["i"]:5.2f} ({s["lo"]:.2f}-{s["hi"]:.2f}) {s["n"]:28s} {s["d"]:4d} dir {s["r"]:4d} ref {s["pob"]:7d} hab  '
              f'todos {s["ia"]:.2f}  4 sem {s["p"]}->{s["u"]}{"  pocos casos" if s["poco"] else ""}')


if __name__ == '__main__':
    try:
        main()
    except Problema as e:
        sys.exit(f'No se actualizó el mapa: {e}')
