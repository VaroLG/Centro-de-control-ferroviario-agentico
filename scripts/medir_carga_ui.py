"""¿Cuántas personas a la vez aguanta el panel? Prueba de carga con navegadores simulados (ADR 0015).

Con el panel en marcha (ccf-todo o Docker) y CCF_UI_MAX_SESIONES sin poner:

    uv run python scripts/medir_carga_ui.py 10 20 40              # personas a la vez, una prueba por número
    uv run python scripts/medir_carga_ui.py 20 --url ws://localhost:8501/_stcore/stream --segundos 60

Cada "persona" habla con Streamlit como lo hace el navegador: abre un WebSocket, pide la página y, cuando el
servidor le dice "vuelve a pedir este fragmento cada N s" (st.fragment(run_every=N)), obedece. Se mide cuánto tarda
cada petición desde que sale hasta que Streamlit da el dibujo por terminado. Si el refresco tarda segundos, el
núcleo que usa Streamlit está lleno y el panel va a tirones para todos.

Lanzar solo contra un panel propio: es, literalmente, saturarlo.

Resultado del 2026-12-29 (2 núcleos Xeon a 2,6 GHz, 700 trenes simulados, 381 alertas; mediana / p95 del refresco):

    refresco 10 s: 20 personas 0,45 / 0,7 s · 30 → 1,6 / 3,3 s · 40 → 7,0 / 19 s
    refresco 30 s: 40 personas 0,26 / 0,43 s · 80 → 7,6 / 16,5 s

El límite es la CPU de Streamlit (un núcleo), no la RAM: sondeo + API + panel suman ~0,6 GB. Compartir las
respuestas de la API entre visitantes no cambia el límite (libera a la API, no a Streamlit), así que no se añadió.
Los simulados comparten CPU con el servidor y llegan todos en 20 s: la cifra es algo pesimista.
"""

from __future__ import annotations

import argparse
import asyncio
import time

import websockets
from streamlit.proto.BackMsg_pb2 import BackMsg
from streamlit.proto.ForwardMsg_pb2 import ForwardMsg

LLEGADA_S = 20  # las personas no entran todas en el mismo instante


async def persona(url: str, espera: float, fin: float, abrir: list[float], refrescar: list[float]) -> None:
    await asyncio.sleep(espera)
    pendientes: dict[str, float] = {}  # fragmento ("" = la página entera) -> cuándo se pidió
    dibujados: set[str] = set()  # fragmentos que trae la respuesta en curso: Streamlit puede juntar varios en una
    relojes: list[asyncio.Task[None]] = []
    pagina = ""
    async with websockets.connect(url, subprotocols=["streamlit"], max_size=None, open_timeout=60, ping_timeout=None) as ws:

        async def pedir(fragmento: str = "") -> None:
            mensaje = BackMsg()
            mensaje.rerun_script.page_script_hash = pagina
            if fragmento:
                mensaje.rerun_script.fragment_id = fragmento
                mensaje.rerun_script.is_auto_rerun = True
            pendientes.setdefault(fragmento, time.monotonic())
            await ws.send(mensaje.SerializeToString())

        async def cada(segundos: float, fragmento: str) -> None:
            while True:
                await asyncio.sleep(segundos)
                await pedir(fragmento)

        await pedir()
        while (queda := fin - time.monotonic()) > 0:
            try:
                datos = await asyncio.wait_for(ws.recv(), queda)
            except TimeoutError:
                break
            mensaje = ForwardMsg()
            mensaje.ParseFromString(datos)
            match mensaje.WhichOneof("type"):
                case "new_session":
                    pagina = mensaje.new_session.page_script_hash
                    dibujados = set()
                case "delta":
                    dibujados.add(mensaje.delta.fragment_id)
                case "auto_rerun":
                    orden = mensaje.auto_rerun
                    relojes.append(asyncio.create_task(cada(orden.interval, orden.fragment_id)))
                case "script_finished":
                    # La página entera incluye todos sus fragmentos.
                    for fragmento in list(pendientes) if "" in pendientes else dibujados & pendientes.keys():
                        (refrescar if fragmento else abrir).append(time.monotonic() - pendientes.pop(fragmento))
        for reloj in relojes:
            reloj.cancel()
    # Lo que sigue sin respuesta también cuenta: si no, un panel atascado parecería rápido.
    refrescar.extend(t for p in pendientes.values() if (t := time.monotonic() - p) > 1)


def resumen(tiempos: list[float]) -> str:
    if not tiempos:
        return "sin datos"
    orden = sorted(tiempos)
    return f"mediana {orden[len(orden) // 2]:.2f} s, p95 {orden[int(0.95 * (len(orden) - 1))]:.2f} s ({len(orden)})"


async def probar(url: str, personas: int, segundos: float) -> None:
    abrir: list[float] = []
    refrescar: list[float] = []
    fin = time.monotonic() + LLEGADA_S + segundos
    tareas = [persona(url, i * LLEGADA_S / personas, fin, abrir, refrescar) for i in range(personas)]
    fallos = [r for r in await asyncio.gather(*tareas, return_exceptions=True) if isinstance(r, Exception)]
    print(f"{personas:4d} personas | abrir: {resumen(abrir)} | refresco: {resumen(refrescar)} | fallos {len(fallos)}")
    if fallos:
        print("     primer fallo:", repr(fallos[0]))


def main() -> None:
    parser = argparse.ArgumentParser(description="Prueba de carga del panel con navegadores simulados")
    parser.add_argument("personas", type=int, nargs="+")
    parser.add_argument("--url", default="ws://127.0.0.1:8501/_stcore/stream")
    parser.add_argument("--segundos", type=float, default=60, help="duración de cada prueba tras llegar todos")
    args = parser.parse_args()
    for n in args.personas:
        asyncio.run(probar(args.url, n, args.segundos))


if __name__ == "__main__":
    main()
