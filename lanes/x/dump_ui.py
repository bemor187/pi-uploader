"""Print current screen nodes to calibrate x_flow.json.

Usage on the clapper Pi:
    cd /opt/uploader && ./venv/bin/python -m lanes.x.dump_ui
Walk the X compose / reply screens by hand and run this on each.
"""
import asyncio
from lanes.x.app import dump_nodes

async def main():
    for n in await dump_nodes():
        if n["text"] or n["desc"] or n["clickable"]:
            flags = ("C" if n["clickable"] else "-") + ("E" if n["enabled"] else "-")
            print(f"{flags} ({n['x']:4},{n['y']:4}) text={n['text']!r} desc={n['desc']!r} "
                  f"id={n['id']!r} class={n['class'].split('.')[-1]}")

if __name__ == "__main__":
    asyncio.run(main())
