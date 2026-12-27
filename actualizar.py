"""Regenera el mapa de dengue de Lima con el último corte de la sala situacional diaria del CDC-Minsa.

Uso:   python actualizar.py
Solo necesita Python 3.10 o posterior e internet. Escribe lima.html y la carpeta datos/.
Si la sala no responde o sus cifras no cuadran, se detiene y deja el mapa anterior intacto.
"""
import base64, csv, io, json, os, random, re, socket, ssl, string, struct, sys, time, unicodedata
from datetime import date, timedelta
from pathlib import Path

from proyeccion import proyectar

AQUI = Path(__file__).resolve().parent
HOST, RUTA = 'app7.dge.gob.pe', '/maps2/shiny_sala_diaria_web/'
MESES = 'enero febrero marzo abril mayo junio julio agosto setiembre octubre noviembre diciembre'.split()
ZONA = {'Norte': 'el norte', 'Sur': 'el sur', 'Centro': 'el centro', 'Este': 'el este'}


class Problema(Exception):
    """Algo impide publicar un mapa fiable."""


# ---------- Lectura de la sala (aplicación Shiny, por websocket) ----------
class WebSocket:
    def __init__(self, ruta, espera=25):
        crudo = socket.create_connection((HOST, 443), espera)
        self.s = ssl.create_default_context().wrap_socket(crudo, server_hostname=HOST)
        clave = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((f'GET {ruta} HTTP/1.1\r\nHost: {HOST}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                        f'Sec-WebSocket-Key: {clave}\r\nSec-WebSocket-Version: 13\r\nOrigin: https://{HOST}\r\n\r\n').encode())
        self.f = self.s.makefile('rb')
        linea = self.f.readline()
        if b' 101 ' not in linea:
            raise ConnectionError(f'la sala rechazó la conexión: {linea.decode(errors="replace").strip()}')
        while self.f.readline() not in (b'\r\n', b''):
            pass

    def leer(self, n):
        d = self.f.read(n)
        if len(d) < n:
            raise ConnectionError('la sala cortó la conexión')
        return d

    def enviar(self, datos, op=1):
        d = datos.encode() if isinstance(datos, str) else datos
        n, m = len(d), os.urandom(4)
        largo = bytes([128 | n]) if n < 126 else bytes([254]) + struct.pack('>H', n) if n < 65536 else bytes([255]) + struct.pack('>Q', n)
        self.s.sendall(bytes([128 | op]) + largo + m + bytes(c ^ m[i % 4] for i, c in enumerate(d)))

    def recibir(self):
        total = b''
        while True:
            a, b = self.leer(2)
            n = b & 127
            if n == 126:
                n = struct.unpack('>H', self.leer(2))[0]
            elif n == 127:
                n = struct.unpack('>Q', self.leer(8))[0]
            d, op = self.leer(n), a & 15
            if op == 9:
                self.enviar(d, 10)
            elif op == 8:
                raise ConnectionError('la sala cerró la conexión')
            elif op != 10:
                total += d
                if a & 128:
                    return total.decode('utf8')

    def cerrar(self):
        self.f.close()
        self.s.close()


def consultar(dep, prov, ambito):
    """Pide un ámbito a la sala y devuelve sus tarjetas y tablas."""
    sesion = ''.join(random.choices(string.ascii_lowercase, k=8))
    ws = WebSocket(f'{RUTA}__sockjs__/{random.randint(0, 999):03}/{sesion}/websocket')
    try:
        ws.recibir()
        mandar = lambda o: ws.enviar(json.dumps(['0|m|' + json.dumps(o)]))
        ws.enviar(json.dumps(['0|o|']))
        lugar = {'tab-sel_dep': dep, 'tab-sel_prov': prov, 'tab-sel_dist': 'TODOS'}
        inicio = {'tab-sel_enf': 'DENGUE', 'tab-sel_ambito': 'DEP', **lugar, 'tab-run:shiny.action': 0,
                  '.clientdata_url_search': '?enf=dengue'}
        for salida in ('kpi_row', 'ctx_ambito', 'tbl_dep', 'tbl_casos_sem', 'foot_tbl_dis'):
            inicio[f'.clientdata_output_tab-{salida}_hidden'] = False
        mandar({'method': 'init', 'data': inicio})
        v, pedido, limite = {}, False, time.time() + 60
        while time.time() < limite:
            m = ws.recibir()
            for x in json.loads(m[1:]) if m[0] == 'a' else []:
                o = json.loads(x.split('|', 2)[2]) if x.startswith('0|m|') else {}
                if 'values' not in o:
                    continue
                v.update(o['values'])
                if not pedido:  # la primera respuesta es la nacional; ahora se pide el ámbito
                    pedido = True
                    mandar({'method': 'update', 'data': lugar})
                    mandar({'method': 'update', 'data': {'tab-run:shiny.action': 1}})
                elif v.get('tab-ctx_ambito') == ambito and 'tab-kpi_row' in o['values']:
                    return v
        raise TimeoutError('la sala no terminó de responder')
    finally:
        ws.cerrar()


def con_reintentos(*args):
    for intento in range(1, 4):
        try:
            return consultar(*args)
        except OSError as e:  # incluye cortes, esperas agotadas y errores TLS
            print(f'  intento {intento} de 3 fallido: {e}')
            if intento == 3:
                raise Problema('no se pudo leer la sala del CDC-Minsa. Prueba de nuevo en unos minutos.')
            time.sleep(4 * intento)


# ---------- Interpretación y controles ----------
def clave(s):
    s = ''.join(c for c in unicodedata.normalize('NFD', s.upper()) if unicodedata.category(c) != 'Mn')
    return ' '.join(s.replace('-', ' ').split())


def tabla(v, nombre):
    d = v[f'tab-{nombre}']['x']['tag']['attribs']['data']
    return [dict(zip(d, fila)) for fila in zip(*d.values())]


def entero(x):
    n = 0 if x in (None, '', 'NA') else float(x)
    if n < 0 or n != int(n):
        raise Problema(f'la sala trae un valor que no es un conteo: {x!r}')
    return int(n)


def tasa(fila, casos):
    x = float(fila.get('Incidencia x 100 mil') or 0)
    if (x > 0) != (casos > 0):
        raise Problema(f'la tasa por 100 mil no corresponde a los casos en {fila.get("Unidad")}: {x} con {casos} casos.')
    return x


def tarjetas(v):
    t = re.sub(r'\s+', ' ', re.sub('<[^>]+>', ' ', v['tab-kpi_row']['html']))
    def busca(p):
        m = re.search(p, t)
        if not m:
            raise Problema('cambiaron las tarjetas de totales de la sala; hay que adaptar el script.')
        return int(re.sub(r'\D', '', m[1]))
    return dict(t=busca(r'([\d ]+) Casos totales'), conf=busca(r'Confirmados ([\d ]+)'),
                f=busca(r'Fallecido por dengue ([\d ]+)'), i=busca(r'En investigación ([\d ]+)'))


def fecha_corte(v):
    m = re.search(r'Hasta el (\d+) de (\w+) del? (\d{4})', re.sub('<[^>]+>', '', str(v['tab-foot_tbl_dis'])))
    mes = m and m[2].lower().replace('septiembre', 'setiembre')
    if mes not in MESES:
        raise Problema('no se encontró la fecha de corte en la sala.')
    return date(int(m[3]), MESES.index(mes) + 1, int(m[1]))


def series(v, n):
    r = {}
    for fila in tabla(v, 'tbl_casos_sem'):
        sem = {int(k): entero(x) for k, x in fila.items() if k.isdigit()}
        if any(k > n and x for k, x in sem.items()):
            raise Problema('la sala trae semanas posteriores a su fecha de corte.')
        r[clave(fila['Distrito'])] = [sem.get(k, 0) for k in range(1, n + 1)]  # la sala omite las semanas sin casos
    return r


def exigir_iguales(que, a, b):
    if a != b:
        raise Problema(f'no cuadra {que}: {a} frente a {b}.')


def armar(lima, callao, region, base):
    corte = fecha_corte(lima)
    exigir_iguales('la fecha de corte de Lima y Callao', corte, fecha_corte(callao))
    exigir_iguales('la fecha de corte de la provincia y la región', corte, fecha_corte(region))
    e4 = date(corte.year, 1, 4)  # la semana epidemiológica 1 (de domingo a sábado) contiene el 4 de enero
    s1 = e4 - timedelta(days=(e4.weekday() + 1) % 7)
    n = (corte - s1).days // 7 + 1
    k = n - 1  # semanas completas
    if k < 4:
        raise Problema(f'el corte ({corte}) solo tiene {max(k, 0)} semanas completas del año; el mapa necesita 4.')

    sem, tot = series(lima, n), tarjetas(lima)
    fila = {clave(r['Unidad']): r for r in tabla(lima, 'tbl_dep')}
    D = []
    for g in base['d']:
        c = clave(g['n'])
        r = fila.pop(c, {})
        o = {**g, 'w': sem.pop(c, [0] * n), 't': entero(r.get('Total de casos')), 'conf': entero(r.get('Confirmados')),
             'f': entero(r.get('Relacionados a dengue')), 'i': entero(r.get('En investigación'))}
        exigir_iguales(f'el total de {g["n"]} con su serie semanal', o['t'], sum(o['w']))
        o['inc'] = tasa(r, o['t']) if r else 0
        # g['p'] es la población (miles) que la sala usaba en 2026; si la tasa se aleja mucho, cambió su definición.
        if o['t'] >= 20 and not 0.8 < o['inc'] / (o['t'] / g['p'] * 100) < 1.25:
            raise Problema(f'la tasa por 100 mil de {g["n"]} ({o["inc"]}) no es coherente con sus {o["t"]} casos.')
        D.append(o)
    if fila or sem:
        raise Problema(f'la sala trae distritos que el mapa no conoce: {sorted({*fila, *sem})}')
    for campo in tot:
        exigir_iguales(f'la suma de distritos con el total oficial ({campo})', sum(o[campo] for o in D), tot[campo])

    prov = next((r for r in tabla(region, 'tbl_dep') if clave(r['Unidad']) == 'LIMA'), {})
    exigir_iguales('el total de la provincia en la tabla regional', entero(prov.get('Total de casos')), tot['t'])

    sc, tc = series(callao, n), tarjetas(callao)
    C = [{**g, 't': sum(sc.pop(clave(g['n']), [0]))} for g in base['c']]
    exigir_iguales('el total del Callao', sum(o['t'] for o in C) + sum(map(sum, sc.values())), tc['t'])
    # Proyección: cada distrito se apoya en la serie de su departamento, igual que en el mapa del Perú.
    dep = [sum(x) for x in zip(*series(region, n).values())]
    dias = (corte - s1).days + 1 - 7 * k
    for o in D:
        o['y'] = proyectar(o['w'], k, dias, dep)
    y = proyectar([sum(x) for x in zip(*(o['w'] for o in D))], k, dias, dep)
    D.sort(key=lambda o: -o['t'])
    return dict(d=D, c=C, k=k, s=s1.isoformat(), inc=tasa(prov, tot['t']), y=y), corte, tot, tc['t']


# ---------- Textos ----------
def num(x):
    return f'{round(x):,}'.replace(',', '\u202f')


def lista(xs):
    xs = list(xs)
    if len(xs) < 2:
        return ''.join(xs)
    return ', '.join(xs[:-1]) + (' e ' if re.match(r'(?i)h?i(?!e)', xs[-1]) else ' y ') + xs[-1]


def dia(d):
    return f'{d.day} de {MESES[d.month - 1]}'


def rango(a, b):
    if a.month == b.month:
        return f'{a.day} al {b.day} de {MESES[b.month - 1]}'
    return f'{dia(a)} al {dia(b)}'


def razon(os, k):
    antes = sum(sum(o['w'][k - 4:k - 2]) for o in os)
    return sum(sum(o['w'][k - 2:k]) for o in os) / antes if antes >= 20 else None


def textos(X, corte, tot, t_callao, hoy):
    D, k, s1 = X['d'], X['k'], date.fromisoformat(X['s'])
    T, M = tot['t'], tot['f'] + tot['i']
    ini = lambda s: s1 + timedelta(weeks=s - 1)
    fin = lambda s: ini(s) + timedelta(days=6)
    pct = lambda a, b=T: round(a / b * 100) if b else 0
    x = lambda v: '×' + f'{v:.1f}'.replace('.', ',')
    suma = lambda os, c='t': sum(o[c] for o in os)
    nom = lambda o: 'Cercado de Lima' if o['n'] == 'Lima' else o['n']
    n = k + 1
    h = {}

    # Encabezado
    con = sum(o['t'] > 0 for o in D)
    zs = {z: [o for o in D if o['z'] == z] for z in ZONA}
    porcarga = sorted(ZONA, key=lambda z: -suma(zs[z]))
    donde = f'los {len(D)} distritos' if con == len(D) else f'{con} de los {len(D)} distritos'
    h['titular'] = f'El dengue ya está en {donde} de Lima, con la mayor carga en {ZONA[porcarga[0]]} y {ZONA[porcarga[1]]}'
    desde = max(1, n - 7)
    reciente = sum(sum(o['w'][desde - 1:]) for o in D)
    h['bajada'] = (f'La provincia de Lima acumula {num(T)} casos confirmados y probables en {corte.year}. '
                   + (f'El {pct(reciente)} % se registró desde el {dia(ini(desde))}. ' if desde > 1 else '')
                   + f'Datos del CDC-Minsa con corte al {dia(corte)} de {corte.year}.')
    h['corte'] = f'{dia(corte)} de {corte.year}'
    h['anio'] = str(corte.year)

    # Zonas
    r = {z: razon(zs[z], k) for z in ZONA}
    rapidas = sorted((z for z in ZONA if r[z] and r[z] > 1), key=lambda z: -r[z])
    inicio = f'Lima {porcarga[0]} y Lima {porcarga[1]} reúnen el {pct(suma(zs[porcarga[0]]) + suma(zs[porcarga[1]]))} % de los casos'
    if len(rapidas) >= 2 and not set(rapidas[:2]) & set(porcarga[:2]):
        h['zonas'] = f'{inicio}, pero {ZONA[rapidas[0]]} y {ZONA[rapidas[1]]} crecen más rápido'
    elif rapidas:
        h['zonas'] = f'{inicio}; {ZONA[rapidas[0]]} es la zona que más crece'
    else:
        h['zonas'] = inicio + (' y ninguna zona crece' if all(r.values()) else '')
    notas = {}
    for z, os in zs.items():
        top = [o for o in os if o['t']][:3]
        t = f'{lista(nom(o) for o in top)} {"suman" if len(top) > 1 else "tiene"} el {pct(suma(top), suma(os))} % de sus casos.' if top else 'Sin casos.'
        m = suma(os, 'f') + suma(os, 'i')
        if m:
            t += f' Tiene {m} de los {M} fallecidos*.' if M > 1 else ' Tiene el único fallecido*.'
        doble = [nom(o) for o in os if (razon([o], k) or 0) >= 2]
        if doble:
            t += (f' {lista(doble)} al menos {"duplicaron" if len(doble) > 1 else "duplicó"} su nivel en dos semanas.'
                  if len(doble) <= 3 else f' {len(doble)} distritos al menos duplicaron su nivel en dos semanas.')
        notas[z] = t
    X['z'] = notas

    # Hallazgos
    tarj = []
    top = D[:7]
    tarj.append((f'Siete distritos concentran el {pct(suma(top))} %', f'{lista(nom(o) for o in top)} suman {num(suma(top))} casos.'))
    inc = lambda o: o['inc']
    grandes = sorted((o for o in D if o['p'] >= 50), key=inc, reverse=True)
    a, b, c = grandes[:3]
    mayor = max(D, key=lambda o: o['p'])
    t = f'Registra unos {num(round(inc(a), -1) if inc(a) >= 1000 else inc(a))} casos por 100 mil habitantes. Le siguen {lista(nom(o) + " (" + num(inc(o)) + ")" for o in (b, c))}.'
    if mayor not in (a, b, c):
        t += f' {nom(mayor)}, el distrito más poblado, tiene {num(inc(mayor))} por 100 mil.'
    if max(map(inc, D)) > inc(a):
        t += ' No se cuentan los distritos de menos de 50 mil habitantes, donde la tasa es inestable.'
    tarj.append((f'{nom(a)} tiene el riesgo más alto por habitante', t))
    ult = sorted(D, key=lambda o: -o['w'][k - 1])
    v = [o['w'][k - 1] for o in ult]
    if v[0]:
        lid = [nom(o) for o in ult if o['w'][k - 1] == v[0]]
        sig = ult[len(lid):len(lid) + 2]
        tarj.append((f'{lista(lid)} {"encabezan" if len(lid) > 1 else "encabeza"} la última semana',
                     f'En la semana del {rango(ini(k), fin(k))} {"registraron" if len(lid) > 1 else "registró"} {num(v[0])} casos{" cada uno" if len(lid) > 1 else ""}. '
                     f'{"Le" if len(lid) == 1 else "Les"} siguen {lista(nom(o) + " (" + num(o["w"][k - 1]) + ")" for o in sig)}.'))
    s = [sum(o['w'][j] for o in D) for j in (k - 3, k - 2, k - 1)]
    if s[2] > s[1] * 1.03:
        modera = s[1] > s[0] and s[2] * s[0] < s[1] * s[1]
        tt = 'El alza se modera, sin confirmar un pico' if modera else 'Los casos semanales siguen en aumento'
    elif s[2] >= s[1] * .97:
        tt = 'Los casos semanales se mantienen, con cifras provisionales'
    else:
        tt = 'La última semana baja, con cifras provisionales'
    tarj.append((tt, f'Las tres últimas semanas completas registraron {num(s[0])}, {num(s[1])} y {num(s[2])} casos. '
                     'La última cifra todavía puede subir por notificación tardía.'))
    if M:
        t = f'{tot["f"]} {"muerte está confirmada" if tot["f"] == 1 else "muertes están confirmadas"} por dengue.'
        mm = sorted(D, key=lambda o: -(o['f'] + o['i']))[:2]
        d2 = [o['f'] + o['i'] for o in mm]
        if M > 2 and d2[1]:
            t += f' {lista(nom(o) for o in mm)} concentran {sum(d2)} de las {M}, contando las que siguen en investigación.'
        tarj.append((f'{M} fallecido{"s" * (M > 1)}' + (f', {tot["i"]} aún en investigación' if tot['i'] else ''), t))
    # Contexto escrito a mano (no viene de la sala): cada nota deja de mostrarse al vencer.
    if hoy <= date(2027, 3, 13):
        t = ('Se declaró el 13 de diciembre de 2026 (DS 021-2026-SA) y alcanza a Lima. El Minsa anunció en diciembre vacunación gratuita '
             'para personas de 6 a 20 años en Lima y Callao')
        t += '; hay jornada el 26 y 27 de diciembre.' if hoy <= date(2026, 12, 27) else '.'
        tarj.append(('Emergencia sanitaria nacional por 90 días', t + ' El serotipo predominante reportado ese mes es DENV-3.'))
        h['fuentes_contexto'] = (
            ' · <a href="https://elperuano.pe/noticia/310925-minsa-declara-emergencia-sanitaria-a-nivel-nacional-por-90-dias-ante-el-fenomeno-el-nino">El Peruano</a> (emergencia)'
            ' · <a href="https://andina.pe/agencia/noticia-minsa-amplia-vacunacion-gratuita-contra-dengue-lima-metropolitana-y-callao-1104929.aspx">Andina</a> (vacunación)'
            ' · <a href="https://gda.com/detalle-de-la-noticia/?article=6245834">El Comercio / GDA</a> (serotipo)')
    else:
        h['fuentes_contexto'] = ''
    h['hallazgos'] = '\n'.join(f'<div><h3>{a}</h3><p>{b}</p></div>' for a, b in tarj)

    # Lectura
    h['confirmados'], h['probables'] = str(pct(tot['conf'])), str(100 - pct(tot['conf']))
    h['ritmo'] = (f'El ritmo compara las dos últimas semanas completas ({rango(ini(k - 1), fin(k))}, SE {k - 1} y {k}) '
                  f'con las dos anteriores ({rango(ini(k - 3), fin(k - 2))}, SE {k - 3} y {k - 2}).')
    h['callao'] = num(t_callao)
    h['semana'], h['se'] = rango(ini(k), fin(k)), str(k)
    marcas = [1 + round((n - 1) * j / 4) for j in range(4)]
    h['eje'] = ''.join(f'<span>{MESES[fin(j).month - 1].capitalize() if n >= 40 else str(ini(j).day) + " " + MESES[ini(j).month - 1][:3]}</span>' for j in marcas) \
        + f'<span>{corte.day} {MESES[corte.month - 1][:3]}</span>'
    return h


# ---------- Escritura ----------
def pagina(X, h):
    s = (AQUI / 'plantilla.html').read_text(encoding='utf8')
    h = {**h, 'datos': json.dumps(X, ensure_ascii=False, separators=(',', ':'))}
    usados = set()
    s = re.sub(r'\{\{(\w+)\}\}', lambda m: usados.add(m[1]) or h[m[1]], s)
    if usados != set(h):
        raise Problema(f'la plantilla no usa {sorted(set(h) - usados)}')
    return s


def hoja(X):
    D, k, n = X['d'], X['k'], X['k'] + 1
    f = io.StringIO(newline='')
    w = csv.writer(f)
    w.writerow(['distrito', 'diris', 'casos', 'confirmados', 'probables', 'fallecidos_por_dengue', 'fallecidos_en_investigacion',
                'casos_por_100mil', f'casos_ultima_semana_SE{k}', f'razon_SE{k - 1}-{k}_vs_SE{k - 3}-{k - 2}']
               + [f'SE{j}' for j in range(1, n + 1)])
    for o in D:
        r = razon([o], k)
        w.writerow([o['n'], o['z'], o['t'], o['conf'], o['t'] - o['conf'], o['f'], o['i'], o['inc'],
                    o['w'][k - 1], '' if r is None else round(r, 2)] + o['w'])
    return '\ufeff' + f.getvalue()


def main():
    sys.stdout.reconfigure(encoding='utf8')
    print('Leyendo la sala situacional diaria del CDC-Minsa...')
    lima = con_reintentos('LIMA', 'LIMA', 'LIMA - LIMA')
    callao = con_reintentos('CALLAO', 'TODAS', 'CALLAO')
    region = con_reintentos('LIMA', 'TODAS', 'LIMA')  # trae la tasa de toda la provincia
    base = json.loads((AQUI / 'datos/limites.json').read_text(encoding='utf8'))
    try:
        X, corte, tot, t_callao = armar(lima, callao, region, base)
    except (KeyError, TypeError, ValueError) as e:
        raise Problema(f'cambió el formato de la sala ({type(e).__name__}: {e}); hay que adaptar el script.')
    h = textos(X, corte, tot, t_callao, date.today())
    previo = AQUI / 'datos/dengue_lima.json'
    antes = json.loads(previo.read_text(encoding='utf8')) if previo.exists() else {}
    if antes.get('corte', '') > corte.isoformat():
        raise Problema(f'la sala muestra un corte más antiguo ({corte}) que tu mapa ({antes["corte"]}).')

    # Todo se prepara antes de tocar un archivo; así un fallo no deja el mapa a medias.
    csv_ = hoja(X)
    salidas = {AQUI / 'datos/casos_por_distrito.csv': csv_,  # primero: es el que podría estar abierto en Excel
               AQUI / f'datos/cortes/{corte}.csv': csv_,
               previo: json.dumps({'corte': corte.isoformat(), **X}, ensure_ascii=False, separators=(',', ':')),
               AQUI / 'lima.html': pagina(X, h)}
    (AQUI / 'datos/cortes').mkdir(exist_ok=True)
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
    print(f'  Casos: {num(tot["t"])}   Fallecidos: {tot["f"]} por dengue y {tot["i"]} en investigación')
    if antes.get('corte') == corte.isoformat():
        print('  Es el mismo corte que ya tenías.')
    elif antes.get('corte', '')[:4] == str(corte.year):
        print(f'  Desde el corte anterior ({antes["corte"]}): {tot["t"] - sum(o["t"] for o in antes["d"]):+} casos')
    print(f'  Abre {AQUI / "lima.html"}')


if __name__ == '__main__':
    try:
        main()
    except Problema as e:
        sys.exit(f'No se actualizó el mapa: {e}')
