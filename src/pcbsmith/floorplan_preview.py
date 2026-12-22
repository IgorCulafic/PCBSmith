"""Deliver exact preview bytes. A display acknowledgement never grants design approval."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pcbsmith.kicad.floorplan import digest


@dataclass(frozen=True)
class Preview:
    manifest_sha256: str
    svg_sha256: str
    png: bytes

    @classmethod
    def load(cls, root: Path) -> Preview:
        raw = (root / "floorplan.json").read_bytes()
        plan = json.loads(raw)
        png = (root / "floorplan.png").read_bytes()
        svg = (root / "floorplan.svg").read_bytes()
        if (
            plan["schema"] != "pcbsmith-vector-floorplan-v1"
            or hashlib.sha256(png).hexdigest() != plan["png_sha256"]
            or hashlib.sha256(svg).hexdigest() != plan["svg_sha256"]
            or digest(plan["geometry"]) != plan["geometry_sha256"]
        ):
            raise ValueError("preview inputs changed")
        return cls(hashlib.sha256(raw).hexdigest(), plan["svg_sha256"], png)

    @property
    def identity(self) -> dict[str, str]:
        return dict(
            manifest_sha256=self.manifest_sha256,
            svg_sha256=self.svg_sha256,
            png_sha256=hashlib.sha256(self.png).hexdigest(),
        )

    def require_reference(self, reference: str) -> None:
        if reference != "display-v1/" + "/".join(self.identity.values()):
            raise ValueError("display reference differs from the reviewed preview")

    def page(self) -> str:
        # Only hex strings and PNG base64 enter the page. Never embed executable SVG.
        return (
            _PAGE.replace("MANIFEST_HASH", self.manifest_sha256)
            .replace("SVG_HASH", self.svg_sha256)
            .replace("PNG_HASH", self.identity["png_sha256"])
            .replace("PNG_DATA", base64.b64encode(self.png).decode("ascii"))
        )


def handoff(root: Path, evidence: Path) -> dict[str, Any]:
    preview = Preview.load(root)
    page = (evidence / "floorplan-preview.html").resolve()
    with page.open("x", encoding="utf-8") as output:
        output.write(preview.page())
    mode = os.getenv("PCBSMITH_PREVIEW", "auto")
    opened = False
    if mode == "browser" or (mode == "auto" and sys.stdout.isatty()):
        try:
            opened = webbrowser.open(page.as_uri(), new=2)
        except (webbrowser.Error, OSError):
            pass
    return {
        **preview.identity,
        "floorplan_svg": str((root / "floorplan.svg").resolve()),
        "floorplan_preview": str((root / "floorplan.png").resolve()),
        "preview_page": str(page),
        "browser_launch_requested": opened,
        "next": "Show the preview and review placement. Opening a page does not approve the plan.",
    }


_PAGE = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:;
 style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>PCBSmith | Placement review</title>
<style>
body{background:#101418;color:#eef5f3;max-width:1440px;margin:auto;padding:2vw;
font:16px system-ui}h1{font-size:24px}img{width:100%;display:block}
button,input{font:inherit;padding:.6em;border:0;border-radius:5px}
button{background:#88e5cb}input{width:96%;font:14px monospace;margin-top:1em}
</style>
<h1>Placement review</h1>
<p>Check orientations, pad 1, edge access and routing corridors. Zoom in to read labels.</p>
<img alt="Dimensioned placement floorplan" src="data:image/png;base64,PNG_DATA">
<p id="status">Checking preview…</p>
<button disabled>Record display</button>
<input hidden readonly aria-label="Display reference" onclick="this.select()">
<script>
const img=document.querySelector('img'), button=document.querySelector('button'),
field=document.querySelector('input'), statusText=document.getElementById('status');
async function ready(){
 await img.decode();
 const bytes=Uint8Array.from(atob(img.src.split(',')[1]),c=>c.charCodeAt(0));
 const sha=await crypto.subtle.digest('SHA-256',bytes);
 const hex=Array.from(new Uint8Array(sha),b=>b.toString(16).padStart(2,'0')).join('');
 if(hex!=='PNG_HASH')throw Error();
 await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
 statusText.textContent='Display acknowledgement only. Engineering review is separate.';
 button.disabled=false;
 button.onclick=()=>{
  if(document.visibilityState!=='visible'||!img.naturalWidth)return;
  field.value='display-v1/MANIFEST_HASH/SVG_HASH/'+hex;
  field.hidden=false;field.select();
  statusText.textContent='Copy this value into presentation_reference for this revision.';
 };
}
ready().catch(()=>{statusText.textContent='Cannot verify image. Use the original PNG.'});
</script></html>"""
