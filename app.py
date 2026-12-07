import io
from pathlib import Path

import pikepdf
import pypdfium2 as pdfium
import streamlit as st
from PIL import ImageDraw

from etichette_core import build_output, detect_content_bbox

MM = 72 / 25.4
st.set_page_config(page_title="Etichette spedizione", layout="wide")
st.title("Etichette spedizione")
f = st.file_uploader("Carica un PDF", type=["pdf"])
if f is None:
    st.stop()

def image(page):
    w, h = page.get_size()
    return page.render(scale=min(2, 1000 / max(w, h))).topil().convert("RGB")

def run(raw):
    with pikepdf.open(io.BytesIO(raw)) as pdf, pdfium.PdfDocument(raw) as doc:
        if not len(doc):
            st.warning("Il PDF non contiene pagine.")
            return
        controls = st.sidebar
        page_no = controls.selectbox("Pagina", range(1, len(doc) + 1))
        idx = page_no - 1
        with doc[idx] as page:
            w, h = page.get_size()
            mode = controls.radio("Ritaglio", ["Auto-rileva", "Pagina intera", "Manuale (mm)"])
            box = (detect_content_bbox(page) if mode != "Pagina intera" else None) or (0, 0, w, h)
            if mode == "Manuale (mm)":
                l, t, r, b = box
                key = f"{f.file_id}-{idx}"
                vals = [l, t, r-l, b-t]
                x, y, cw, ch = [controls.number_input(label, min_value=0.0, value=v/MM, step=0.5, format="%.2f", key=f"{key}-{label}") * MM for label, v in zip(("Sinistra", "Alto", "Larghezza", "Altezza"), vals)]
                box = (x, y, min(w, x+cw), min(h, y+ch))
            if box[2]-box[0] < 1 or box[3]-box[1] < 1:
                st.warning("Il ritaglio è vuoto o fuori dalla pagina.")
                return
            original = image(page)
        sx, sy = original.width/w, original.height/h
        ImageDraw.Draw(original).rectangle(tuple(v*s for v,s in zip(box,(sx,sy,sx,sy))), outline="#ff6800", width=3)
        presets = {"10 × 15 cm": (100,150), "4 × 6 pollici": (101.6,152.4), "10 × 10 cm": (100,100), "A6": (105,148), "A5": (148,210), "A4": (210,297), "Come il ritaglio": None, "Personalizzato": None}
        preset = controls.selectbox("Formato", presets.keys())
        size = presets[preset]
        if preset == "Personalizzato":
            size = tuple(controls.number_input(label, min_value=1.0, value=value) for label,value in [("Larghezza uscita (mm)",100.0),("Altezza uscita (mm)",150.0)])
        if size and controls.checkbox("Scambia larghezza e altezza"):
            size = size[::-1]
        target = tuple(v*MM for v in size) if size else None
        fits = {"Adatta":"fit", "Riempi":"fill", "Stira":"stretch", "Dimensione originale":"orig"}
        fit = fits[controls.selectbox("Adattamento", fits.keys())]
        margin = controls.number_input("Margine (mm)", min_value=0.0, step=0.5)*MM
        rot = controls.selectbox("Rotazione", ["auto",0,90,180,270])
        scope = controls.selectbox("Esporta", ["Pagina corrente", "Tutte: stesso ritaglio", "Tutte: auto-rileva ogni pagina"])
        a,b = st.columns(2)
        a.image(original, caption=f"Pagina {page_no}: area selezionata")
        def make(jobs):
            dest, _ = build_output(pdf,jobs,target,fit,margin,rot)
            with dest:
                buf = io.BytesIO()
                dest.save(buf)
                return buf.getvalue()
        preview = make([(idx,box)])
        with pdfium.PdfDocument(preview) as result, result[0] as page:
            pw,ph = page.get_size()
            b.image(image(page), caption=f"Anteprima: {pw/MM:.1f} × {ph/MM:.1f} mm (pagina corrente)")
        name = f"{Path(f.name).stem}_etichetta.pdf"
        if scope == "Pagina corrente":
            st.download_button("Scarica PDF", preview, name, "application/pdf")
        elif st.button("Prepara PDF multipagina"):
            jobs = []
            for i in range(len(doc)):
                with doc[i] as page:
                    ww, hh = page.get_size()
                    crop = detect_content_bbox(page) if scope.endswith("ogni pagina") else box
                    if crop is not None and min(ww,crop[2])-crop[0]>=1 and min(hh,crop[3])-crop[1]>=1:
                        jobs.append((i,crop))
            if len(jobs) < len(doc):
                st.warning(f"Pagine saltate (vuote o senza un ritaglio valido): {len(doc)-len(jobs)}.")
            if jobs:
                st.download_button("Scarica PDF", make(jobs), name, "application/pdf", on_click="ignore")

try:
    run(f.getvalue())
except (pikepdf.PdfError, pdfium.PdfiumError, ValueError) as exc:
    st.error(f"Impossibile elaborare il PDF: {exc}")
