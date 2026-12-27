"""Proyección a corto plazo de los casos semanales de dengue (la usan actualizar.py y actualizar_peru.py).

Método, igual para todos los lugares:
1. Corrige el retraso de notificación. Los totales nacionales publicados el 23/11, 1/12 y 10/12 de 2026 (122 418,
   135 833 y 154 415), frente a lo que la sala suma hoy hasta esas fechas, implican un retraso medio de 2 a 6 días;
   se toma 4,8, dando más peso a los cortes recientes, y se supone exponencial.
2. Mide el crecimiento: tres últimas semanas completas frente a las tres anteriores. En los distritos con pocos
   casos lo acerca al de su departamento.
3. Prolonga ese crecimiento, que se amortigua un 30 % cada semana.
4. El rango sale de los errores del propio método en semanas pasadas de 2026.

No usa clima, población susceptible ni medidas de control: no puede anticipar cuándo llegará el pico.

Uso:   python proyeccion.py     (repite la prueba con datos/dengue_peru.json y muestra la tabla ERRORES)
"""
import json, math, sys
from pathlib import Path

RETRASO = 4.8       # días de retraso medio de notificación
AMORTIGUA = .7      # parte del crecimiento que se conserva cada semana
TOPE = .2           # crecimiento semanal máximo (22 %): tras alzas explosivas, prolongarlas exageraba más del doble
PESO_DEP = 60       # casos en cuatro semanas con los que un distrito pesa tanto como su departamento
MINIMO = 20         # casos en cuatro semanas para proyectar
HORIZONTE = 4       # la semana en curso y las tres siguientes
TRAMOS = (60, 200, 1000)  # casos en cuatro semanas que separan las filas de ERRORES
# Margen del cociente real/proyectado (en logaritmo), por tramo de casos y semana proyectada.
ERRORES = ((0.75, 0.82, 0.9, 1.09), (0.53, 0.61, 0.74, 0.85), (0.36, 0.48, 0.56, 0.69), (0.26, 0.37, 0.5, 0.65))


def completas(dias, retraso=RETRASO):
    """Parte ya notificada de una semana que terminó hace `dias` días."""
    return sum(1 - math.exp(-(dias + j + .5) / retraso) for j in range(7)) / 7


def corregir(w, k, dias, retraso=RETRASO):
    """Semanas completas (las k primeras) con el retraso de notificación corregido."""
    return [x / completas(dias + 7 * (k - 1 - i), retraso) for i, x in enumerate(w[:k])]


def crecimiento(v):
    return math.log((sum(v[-3:]) + 1) / (sum(v[-6:-3]) + 1)) / 3


def centro(v, padre=None):
    """Proyección central a partir de semanas ya corregidas."""
    g = crecimiento(v)
    if padre:
        n = sum(v[-4:])
        a = n / (n + PESO_DEP)
        g = a * g + (1 - a) * crecimiento(padre)
    g = max(-.7, min(TOPE, g))
    nivel = (v[-1] + v[-2]) / 2 * math.exp(g / 2)
    return [nivel * math.exp(g * sum(AMORTIGUA ** j for j in range(1, h + 1))) for h in range(1, HORIZONTE + 1)]


def tramo(v):
    return sum(sum(v[-4:]) >= t for t in TRAMOS)


def rango(c, fila):
    return [[round(x), round(x * math.exp(-e)), round(x * math.exp(e))] for x, e in zip(c, fila)]


def proyectar(w, k, dias, padre=None):
    """[[central, bajo, alto], ...] desde la semana en curso, o None si hay muy pocos casos o semanas."""
    if k < 6 or sum(w[k - 4:k]) < MINIMO:
        return None
    v = corregir(w, k, dias)
    return rango(centro(v, padre and corregir(padre, k, dias)), ERRORES[tramo(v)])


def sumar(partes, w, k, dias):
    """Proyección de un total como suma de sus partes, con el rango que corresponde a su tamaño."""
    if not partes:
        return None
    return rango([sum(p[h][0] for p in partes) for h in range(HORIZONTE)], ERRORES[tramo(corregir(w, k, dias))])


# ---------- Prueba con semanas pasadas ----------
def errores(grupos, desde, hasta, fin, dias=5):
    """Repite la proyección desde cada semana pasada, simulando que faltaban casos por notificar."""
    r = [[[] for _ in range(HORIZONTE)] for _ in range(len(TRAMOS) + 1)]
    for w, padre in grupos:
        for k in range(desde, min(hasta, fin - 1) + 1):
            if sum(w[k - 4:k]) < MINIMO:
                continue
            for real in (2.5, RETRASO, 7):  # el retraso verdadero puede ser menor o mayor que el supuesto
                visto = lambda s: corregir([x * completas(dias + 7 * (k - 1 - i), real) for i, x in enumerate(s[:k])], k, dias)
                v = visto(w)
                for h, x in enumerate(centro(v, padre and visto(padre))):
                    if k + h < fin:
                        r[tramo(v)][h].append((math.log((w[k + h] + .5) / (x + .5)), math.log((w[k + h] + .5) / (w[k - 1] * completas(dias, real) + .5))))
    return r


def percentil(xs, p):
    xs = sorted(xs)
    i = p * (len(xs) - 1)
    a = int(i)
    return xs[a] + (xs[min(a + 1, len(xs) - 1)] - xs[a]) * (i - a)


def tabla(r):
    # Se toma el lado más ancho para ambos: en 2026 casi todo fueron subidas y las caídas están poco representadas.
    return tuple(tuple(round(max(-percentil([e for e, _ in c], .1), percentil([e for e, _ in c], .9)), 2) for c in f) for f in r)


def main():
    sys.stdout.reconfigure(encoding='utf8')
    X = json.loads((Path(__file__).resolve().parent / 'datos/dengue_peru.json').read_text(encoding='utf8'))
    deps = {}
    for o in X['distritos']:
        deps[o['e']] = [a + b for a, b in zip(deps.get(o['e'], [0] * len(o['w'])), o['w'])]
    grupos = [(o['w'], deps[o['e']]) for o in X['distritos']] + [(w, None) for w in deps.values()]
    fin = len(X['distritos'][0]['w']) - 3  # las tres últimas semanas aún no están consolidadas
    medio = (12 + fin) // 2 + 4
    antes, despues = tabla(errores(grupos, 12, medio, medio + 1)), errores(grupos, medio + 1, fin - 1, fin)
    print(f'Calibrado con semanas hasta la {medio} y probado de la {medio + 1} a la {fin}:')
    for i, f in enumerate(despues):
        for h, c in enumerate(f):
            if c:
                dentro = sum(abs(e) <= antes[i][h] for e, _ in c) / len(c)
                mejor = [percentil([abs(x[j]) for x in c], .5) for j in (0, 1)]
                print(f'  tramo {i}, semana {h + 1}: {len(c):5} casos, dentro del rango {dentro:.0%}; error mediano ×{math.exp(mejor[0]):.2f} (repetir la última semana: ×{math.exp(mejor[1]):.2f})')
    print('ERRORES =', tabla(errores(grupos, 12, fin - 1, fin)))


if __name__ == '__main__':
    main()
