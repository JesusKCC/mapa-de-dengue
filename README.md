# Mapas de dengue en el Perú y Lima

Mapas interactivos de los casos de dengue de 2026, hechos con datos públicos del CDC-Minsa.

**Ver los mapas: https://jesuskcc.github.io/mapa-de-dengue/**

> Proyecto independiente, no oficial. Los índices y las proyecciones son cálculos propios, no cifras del Minsa. Ante fiebre con dolor abdominal intenso, vómitos persistentes o sangrado, acuda de inmediato a un establecimiento de salud.

## Qué incluye

| Mapa | Página | Detalle |
|---|---|---|
| Perú | `peru.html` | Departamentos, provincias y distritos; en la provincia de Lima, también sectores |
| Lima por distritos | `lima.html` | Los 43 distritos de la provincia |
| Lima por sectores | `lima_sectores.html` | Todos los sectores sanitarios en un solo mapa |
| Cada distrito de Lima | `sectores/*.html` y `sjm.html` | Un mapa por sectores para cada distrito |

`index.html` reúne los tres primeros y permite ver el Perú y Lima a la vez.

## Abrirlo en su computadora

```
git clone https://github.com/JesusKCC/mapa-de-dengue.git
cd mapa-de-dengue
python -m http.server 8765 --bind 127.0.0.1
```

Luego abra http://127.0.0.1:8765/ en el navegador.

## Actualizar los datos

Necesita Python 3.10 o posterior e internet. No hay que instalar ningún paquete.

```
python actualizar_todo.py
```

Lee los últimos datos del CDC-Minsa y regenera todos los mapas; suele tardar menos de dos minutos. Si una fuente no responde o sus cifras no cuadran, el mapa afectado se queda como estaba.

La web no se actualiza sola: hay que subir los cambios a la rama `main`.

También se puede actualizar una parte:

| Script | Qué regenera |
|---|---|
| `actualizar_peru.py` | Mapa del Perú |
| `actualizar.py` | Lima por distritos |
| `actualizar_sjm.py` | San Juan de Miraflores por sector |
| `actualizar_sectores.py` | Los otros 42 distritos y el mapa único de sectores |

Los dos últimos usan cifras que escribe `actualizar.py`, así que conviene ejecutarlo antes.

Para cambiar los textos, edite los archivos `plantilla*.html`; para cambiar el diseño, `estilo.css`, que comparten todos los mapas. Las demás páginas, salvo `index.html`, se generan a partir de ellos y se sobrescriben en cada actualización.

## Datos para descargar

| Archivo en `datos/` | Contenido |
|---|---|
| `casos_peru_por_distrito.csv` | Casos por distrito del Perú, con el detalle semanal |
| `casos_por_distrito.csv` | Casos por distrito de Lima, con el detalle semanal |
| `casos_por_sector_lima.csv` | Casos e índices por sector de los otros 42 distritos de Lima |
| `sjm_casos_por_sector.csv` | Casos e índices por sector de San Juan de Miraflores |
| `cortes/` y `cortes_peru/` | Una copia de las tablas de Lima y del Perú por cada fecha de corte |

## Cómo leer las cifras

- **Casos:** suman confirmados y probables. El distrito es el lugar probable de contagio, no el domicilio ni el hospital.
- **Últimas semanas:** suelen subir después, porque parte de los casos se notifica tarde.
- **Índice por sector:** compara los casos por habitante de un sector con un promedio. Un índice de 2 significa el doble. El promedio es el del distrito en las páginas de cada distrito y el de Lima en el mapa único.
- **Casos por sector:** solo se puede ubicar una parte de los casos, y su fecha de corte puede ser anterior a la del resto. En los distritos sin límites sanitarios oficiales disponibles, cada sector se aproxima por cercanía al establecimiento de salud.
- **Proyección:** prolonga el crecimiento reciente tras corregir el retraso de notificación. No considera el clima, la vacunación ni el control del mosquito, y no puede anticipar el pico. El método y sus errores están en `proyeccion.py`.

**Privacidad:** el mapa de calor oficial muestra puntos cercanos a domicilios. Aquí solo se cuentan por sector; ningún punto se guarda ni se publica.

## Fuentes

- **Casos:** [sala situacional diaria](https://app7.dge.gob.pe/maps2/shiny_sala_diaria_web/?enf=dengue) y [mapa de calor de dengue](https://app7.dge.gob.pe/maps2/shiny_dengue_heatmap_web/), CDC-Minsa.
- **Sectores y población:** DIRIS Lima Sur, DIRIS Lima Este y [WorldPop](https://www.worldpop.org/).
- **Límites y vías:** CDC-Minsa, © colaboradores de [OpenStreetMap](https://www.openstreetmap.org/copyright) (ODbL) y [peru-geojson](https://github.com/juaneladio/peru-geojson) (MPL 2.0).

Cada página enlaza las fuentes que usa. Los datos de terceros conservan sus propias condiciones de uso.
