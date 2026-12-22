"""A self-contained page: temperature map per copper layer, parts, rails and findings."""

from __future__ import annotations

import base64
import html
import json
import struct
import zlib
from pathlib import Path
from typing import Any

import numpy as np

from pcbsmith.native_project import NativeProjectSpec
from pcbsmith.operations.file_transaction import atomic_write
from pcbsmith.physics.board import BoardPhysics, analyse_project
from pcbsmith.physics.raster import Grid
from pcbsmith.physics.rules import physics_report
from pcbsmith.predesign_gate import file_sha256

# One light-to-dark warm ramp: pale is ambient, dark is the hottest point.
_RAMP = ((255, 247, 224), (254, 217, 142), (253, 160, 72), (227, 84, 38), (160, 24, 40),
         (84, 6, 40))
_LABELS = 24
_READOUT = 160  # cells along the longer side of the hover grid


def _png(pixels: np.ndarray[Any, np.dtype[np.uint8]]) -> str:
    height, width = pixels.shape[:2]
    raw = b"".join(b"\0" + row.tobytes() for row in pixels)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(
            ">I", zlib.crc32(kind + data))

    data = (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")
    )
    return "data:image/png;base64," + base64.b64encode(data).decode()


def _colours(share: Grid) -> Grid:
    ramp = np.array(_RAMP, dtype=np.float64)
    at = np.clip(share, 0, 1) * (len(ramp) - 1)
    low = np.minimum(at.astype(np.int64), len(ramp) - 2)
    return np.asarray(ramp[low] + (at - low)[..., None] * (ramp[low + 1] - ramp[low]))


def _map(result: BoardPhysics, layer: int, top: float) -> str:
    raster, frame = result.raster, result.raster.frame
    celsius = result.field.temperature_c()[layer]
    ambient = result.field.ambient_c
    pixels = np.zeros((*celsius.shape, 4), dtype=np.uint8)
    colour = _colours((celsius - ambient) / max(top - ambient, 1e-9))
    # Copper is drawn at full strength and laminate slightly lighter, to show the tracks.
    strength = 0.72 + 0.28 * raster.copper[layer][..., None]
    pixels[..., :3] = np.round(255 - (255 - colour) * strength)
    pixels[..., 3] = 255 * (raster.inside > 0)
    width, height = frame.nx * frame.cell, frame.ny * frame.cell
    side = "F" if layer == 0 else "B" if layer == len(raster.layers) - 1 else ""
    size = max(width, height)
    marks = []
    ranked = sorted(result.part_board_c, key=lambda r: -result.part_board_c[r])[:_LABELS]
    for footprint in result.board.footprints:
        if footprint.side != side or footprint.reference not in result.part_board_c:
            continue
        if footprint.courtyard is not None:
            (x0, y0), (x1, y1) = footprint.courtyard
            marks.append(
                f'<rect x="{x0 - frame.x0:.2f}" y="{y0 - frame.y0:.2f}" width="{x1 - x0:.2f}" '
                f'height="{y1 - y0:.2f}" class="part"/>')
        if footprint.reference in ranked:
            marks.append(
                f'<text x="{footprint.x - frame.x0:.2f}" y="{footprint.y - frame.y0:.2f}" '
                f'font-size="{size / 48:.2f}">{html.escape(footprint.reference)}</text>')
    name = raster.layers[layer]
    return (
        f'<figure><figcaption>{html.escape(name)}'
        f'{", seen through the board from the front" if side == "B" else ""}</figcaption>'
        f'<svg viewBox="0 0 {width:.2f} {height:.2f}" data-layer="{layer}" role="img" '
        f'aria-label="Estimated temperature on {html.escape(name)}">'
        f'<image href="{_png(pixels)}" width="{width:.2f}" height="{height:.2f}"/>'
        + "".join(marks) + "</svg></figure>"
    )


def _table(heads: tuple[str, ...], rows: list[tuple[str, ...]]) -> str:
    head = "".join(f"<th>{html.escape(h)}</th>" for h in heads)
    body = "".join(
        "<tr>" + "".join(f"<td>{html.escape(c)}</td>" for c in row) + "</tr>" for row in rows)
    return (f'<div class="scroll"><table><thead><tr>{head}</tr></thead>'
            f"<tbody>{body}</tbody></table></div>")


def render_physics_page(result: BoardPhysics, report: dict[str, Any], title: str) -> str:
    ambient, top = result.field.ambient_c, result.hottest_c
    outer = [0] if len(result.raster.layers) == 1 else [0, len(result.raster.layers) - 1]
    step = max(1, int(np.ceil(max(result.raster.inside.shape) / _READOUT)))
    celsius = np.where(result.raster.inside > 0, result.field.temperature_c(), 0.0)
    readout = {
        str(i): np.round(celsius[i, ::step, ::step], 1).tolist() for i in outer
    }
    ramp = ", ".join(f"rgb{c}" for c in _RAMP)
    findings = "".join(
        f'<li><b>{html.escape(f["severity"])}, rule {html.escape(f["rule"])}:</b> '
        f'{html.escape(f["evidence"])} <i>{html.escape(f["suggested_action"])}</i></li>'
        for f in report["findings"]) or "<li>No finding.</li>"
    unknown = "".join(
        f"<li>{html.escape(k)}: {html.escape(v)}</li>" for k, v in report["unknown"].items())
    heads = ("Part", "Board under it", "Heat in the part", "Where the heat figure is from")
    parts = _table(heads, [
        (p["reference"], f'{p["board_c"]:.1f} °C',
         "unknown" if p["reference"] in report["unknown"] else
         f'{1e3 * (p["power_w"] or 0):.0f} mW', p["basis"]) for p in report["parts"]])
    nets = _table(("Net", "Fed from", "Current", "Largest drop", "Heat in the copper",
                   "Busiest via"), [
        (n["net"], n["source"], f'{n["current_a"]:.3f} A', f'{n["worst_drop_mv"]:.1f} mV',
         f'{1e3 * n["copper_loss_w"]:.1f} mW', f'{n["largest_via_current_a"]:.2f} A')
        for n in report["nets"]]) if report["nets"] else "<p>No supply current is known.</p>"
    maps = "".join(_map(result, i, top) for i in outer)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>{html.escape(title)}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
:root {{ color-scheme: light dark; --bg: #ffffff; --ink: #191919; --soft: #666666;
  --line: #dddddd; }}
@media (prefers-color-scheme: dark) {{
  :root {{ --bg: #191919; --ink: #efefef; --soft: #9c9c9c; --line: #383838; }} }}
body {{ margin: 0 auto; max-width: 1200px; padding: 24px 16px; background: var(--bg);
  color: var(--ink); font: 15px/1.5 system-ui, sans-serif; }}
h1 {{ font-size: 22px; margin: 0; }} h2 {{ font-size: 17px; margin: 32px 0 8px; }}
.lead {{ color: var(--soft); margin: 4px 0 20px; }}
.maps {{ display: flex; flex-wrap: wrap; gap: 20px; }}
figure {{ flex: 1 1 380px; margin: 0; min-width: 0; }} figcaption {{ color: var(--soft); }}
svg {{ width: 100%; max-height: 78vh; display: block; }} image {{ image-rendering: pixelated; }}
.part {{ fill: none; stroke: #191919; stroke-opacity: .45; stroke-width: 1px;
  vector-effect: non-scaling-stroke; }}
svg text {{ fill: #191919; text-anchor: middle; dominant-baseline: central; font-weight: 600;
  paint-order: stroke; stroke: #ffffff; stroke-width: .35px; }}
.key {{ display: flex; align-items: center; gap: 10px; margin: 0 0 12px; }}
.bar {{ flex: 0 1 280px; height: 12px; background: linear-gradient(90deg, {ramp}); }}
#read {{ margin-left: auto; font-variant-numeric: tabular-nums; }}
.scroll {{ overflow-x: auto; }} table {{ border-collapse: collapse; width: 100%; }}
th, td {{ text-align: left; padding: 5px 14px 5px 0; border-bottom: 1px solid var(--line); }}
th {{ color: var(--soft); font-weight: 500; }} td {{ font-variant-numeric: tabular-nums; }}
</style></head><body>
<h1>{html.escape(title)}</h1>
<p class="lead">Estimated for {ambient:g} °C still air. Hottest point {top:.1f} °C, total heat
{report["heat_w"]:.2f} W.</p>
<div class="key"><span>{ambient:g} °C</span><span class="bar"></span><span>{top:.1f} °C</span>
<span id="read" aria-live="polite">Point at the board to read a temperature</span></div>
<div class="maps">{maps}</div>
<h2>Findings</h2><ul>{findings}</ul>
{f"<h2>Not known, so not counted</h2><ul>{unknown}</ul>" if unknown else ""}
<h2>Supply nets</h2>{nets}
<h2>Parts, hottest first</h2>{parts}
<p class="lead">{html.escape(report["scope"])}</p>
<script>
const grid = {json.dumps(readout, separators=(",", ":"))};
const read = document.getElementById("read"), idle = read.textContent;
for (const svg of document.querySelectorAll("svg[data-layer]")) {{
  const rows = grid[svg.dataset.layer], box = svg.viewBox.baseVal;
  svg.addEventListener("pointermove", e => {{
    const p = new DOMPoint(e.clientX, e.clientY).matrixTransform(svg.getScreenCTM().inverse());
    const r = rows[Math.floor(p.y / box.height * rows.length)];
    const t = r && r[Math.floor(p.x / box.width * r.length)];
    read.textContent = t ?
      `${{t.toFixed(1)}} °C at ${{p.x.toFixed(1)}}, ${{p.y.toFixed(1)}} mm` : idle;
  }});
  svg.addEventListener("pointerleave", () => {{ read.textContent = idle; }});
}}
</script></body></html>
"""


def write_physics_report(result: BoardPhysics, board: Path, folder: Path) -> dict[str, Any]:
    """Save ``board-physics.json`` and ``heat-map.html``; return the report."""
    report = {"board": board.name, "board_sha256": file_sha256(board)} | physics_report(result)
    folder.mkdir(parents=True, exist_ok=True)
    atomic_write(folder / "board-physics.json", (json.dumps(report, indent=2) + "\n").encode())
    atomic_write(folder / "heat-map.html", render_physics_page(
        result, report, f"{board.stem}: heat and voltage drop").encode())
    return report


def release_physics(board: Path, spec_file: Path | None, folder: Path) -> list[str]:
    """Physics evidence beside a release's other checks; returns its blockers.

    An estimate that cannot be made (no native specification, no copper process) is
    recorded with its reason. It stops nothing: only a finished estimate can block.
    """
    try:
        if spec_file is None:
            raise ValueError("no design specification is bound to this release")
        spec = NativeProjectSpec.model_validate_json(spec_file.read_bytes())
        report = write_physics_report(analyse_project(board, spec), board, folder)
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        folder.mkdir(parents=True, exist_ok=True)
        atomic_write(folder / "board-physics.json", (json.dumps(
            {"board": board.name, "board_sha256": file_sha256(board), "status": "not_run",
             "reason": str(exc)[:500]}, indent=2) + "\n").encode())
        return []
    return [str(item) for item in report["blockers"]]
