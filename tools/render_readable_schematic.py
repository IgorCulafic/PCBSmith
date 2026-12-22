"""Render a human-readable review schematic from a circuit spec and a block description.

    python tools/render_readable_schematic.py SPEC.json OUTPUT_DIR [--sheet SHEET.json]

SPEC is an existing ``pcbsmith-native-project-v1`` design spec (the circuit).
SHEET is an optional ``ReadableSheet``: functional blocks with titles and
explanations. Without it the spec's own sheet is used, or blocks are derived
from the circuit and its part roles.
OUTPUT_DIR must not exist. The result is a review copy only: no project, board
or job is edited. Exit status is 0 only when KiCad's netlist of the drawing
matches the circuit and native ERC reports nothing electrical.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

from pcbsmith.kicad.cli import find_kicad_cli
from pcbsmith.native_project import NativeProjectSpec
from pcbsmith.readable_schematic import render_readable_schematic
from pcbsmith.schematic_autolayout import ReadableSheet

# Raised only because a stand-alone review copy carries no library tables for
# the board's footprint libraries; they say nothing about the circuit.
LIBRARY_CONFIGURATION = {"lib_symbol_issues", "footprint_link_issues"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--sheet", type=Path)
    args = parser.parse_args()
    install = find_kicad_cli()
    if install is None:
        raise SystemExit("KiCad CLI is required")
    spec = NativeProjectSpec.model_validate_json(args.spec.read_bytes())
    sheet = ReadableSheet.model_validate_json(args.sheet.read_bytes()) if args.sheet else None
    symbols = install.path.parent.parent / "share" / "kicad" / "symbols"
    result = render_readable_schematic(spec, sheet, args.output, symbols)
    (args.output / "sheet.json").write_text(result.sheet.model_dump_json(indent=2) + "\n", "utf-8")

    erc_file = args.output / "erc.json"
    subprocess.run(
        [
            str(install.path),
            "sch",
            "erc",
            "--format",
            "json",
            "--severity-all",
            "--output",
            str(erc_file),
            str(result.schematic),
        ],
        capture_output=True,
        check=False,
        timeout=180,
    )
    violations = [
        v
        for s in json.loads(erc_file.read_text("utf-8")).get("sheets", [])
        for v in s.get("violations", [])
    ]
    electrical = [v for v in violations if v["type"] not in LIBRARY_CONFIGURATION]
    for kind in ("svg", "pdf"):
        subprocess.run(
            [
                str(install.path),
                "sch",
                "export",
                kind,
                "--output",
                str(args.output / ("svg" if kind == "svg" else "schematic.pdf")),
                str(result.schematic),
            ],
            capture_output=True,
            check=False,
            timeout=180,
        )
    svg = next((args.output / "svg").glob("*.svg"))
    import resvg_py

    scaled = re.sub(
        r'(width|height)="([0-9.]+)mm"',
        lambda m: f'{m.group(1)}="{float(m.group(2)) * 8:.0f}"',
        svg.read_text("utf-8"),
        count=2,
    )
    (args.output / "preview.png").write_bytes(
        bytes(resvg_py.svg_to_bytes(svg_string=scaled, background="white"))
    )
    summary = {
        "schematic": result.schematic.name,
        "paper": result.paper,
        "netlist_matches_circuit": result.netlist_matches,
        "netlist_findings": result.netlist_findings,
        "nets_drawn_with_labels_only": result.unrouted_nets,
        "nets_wired_between_blocks": result.layout.joined_nets,
        "erc_electrical_findings": [f"{v['type']}: {v['description']}" for v in electrical],
        "erc_library_configuration_warnings": len(violations) - len(electrical),
    }
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", "utf-8")
    print(json.dumps(summary, indent=2))
    return 0 if result.netlist_matches and not electrical else 1


if __name__ == "__main__":
    sys.exit(main())
