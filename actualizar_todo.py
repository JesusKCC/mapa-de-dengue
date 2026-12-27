"""Actualiza todos los mapas de dengue con un solo comando.

Uso:   python actualizar_todo.py
Ejecuta los cuatro scripts en el orden correcto. Perú y Lima se leen a la vez; los mapas por sectores esperan a Lima,
porque usan sus cifras. Si uno falla, su mapa anterior queda intacto y los que no dependen de él se actualizan igual.
Termina con código 1 si algún mapa quedó sin actualizar.
"""
import os, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

AQUI = Path(__file__).resolve().parent
ESPERA = 600  # segundos como máximo por script
# nombre, script, del que depende
PASOS = [('Perú', 'actualizar_peru.py', None),
         ('Lima por distritos', 'actualizar.py', None),
         ('San Juan de Miraflores', 'actualizar_sjm.py', 'Lima por distritos'),
         ('Los otros 42 distritos y el mapa único', 'actualizar_sectores.py', 'Lima por distritos')]
RESUMEN = ('actualizado', 'Es el mismo corte', 'Desde el corte anterior')  # líneas de cada script que vale la pena repetir


def ejecutar(script):
    """Devuelve (salió bien, líneas para mostrar)."""
    try:
        r = subprocess.run([sys.executable, str(AQUI / script)], cwd=AQUI, stdin=subprocess.DEVNULL, capture_output=True,
                           encoding='utf8', errors='replace', timeout=ESPERA, env={**os.environ, 'PYTHONIOENCODING': 'utf8'})
    except subprocess.TimeoutExpired:
        return False, [f'no terminó en {ESPERA // 60} minutos.']
    if r.returncode:
        return False, (r.stderr.strip() or r.stdout.strip() or f'terminó con código {r.returncode}').splitlines()[-1:]
    return True, [x.strip() for x in r.stdout.splitlines() if any(t in x for t in RESUMEN)]


def main(pasos=PASOS):
    sys.stdout.reconfigure(encoding='utf8')
    inicio, bien = time.time(), {}
    print('Actualizando todos los mapas. Suele tardar menos de dos minutos...', flush=True)

    def paso(p):
        nombre, script, previo = p
        if previo and not turnos[previo].result():
            ok, lineas = False, [f'no se intentó, porque necesita las cifras de «{previo}».']
        else:
            ok, lineas = ejecutar(script)
        print('\n'.join([f'{"LISTO" if ok else "FALLÓ"}  {nombre}'] + [f'       {x}' for x in lineas]), flush=True)
        bien[nombre] = ok
        return ok

    with ThreadPoolExecutor(len(pasos)) as ex:  # un hilo por script: ninguno bloquea al que espera
        turnos = {}
        for p in pasos:
            turnos[p[0]] = ex.submit(paso, p)
        for t in turnos.values():
            t.result()
    malos = [n for n, _, _ in pasos if not bien[n]]
    print(f'\nTerminado en {time.time() - inicio:.0f} s. ' + (f'Sin actualizar: {"; ".join(malos)}. Esos mapas quedaron como estaban.' if malos
          else f'Todos los mapas están al día. Abre {AQUI / "index.html"}'))
    return 1 if malos else 0


if __name__ == '__main__':
    sys.exit(main())
