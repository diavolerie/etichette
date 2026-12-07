import pikepdf

def _inherited(obj, key):
    node = obj
    while node is not None:
        if key in node:
            return node[key]
        node = node.get("/Parent")
    return None

def page_geometry(pg):
    """Area visibile (CropBox ∩ MediaBox), rotazione e dimensioni a video."""
    mb = [float(x) for x in pg.mediabox]
    mb = [min(mb[0], mb[2]), min(mb[1], mb[3]), max(mb[0], mb[2]), max(mb[1], mb[3])]
    cb = [float(x) for x in pg.cropbox]
    cb = [min(cb[0], cb[2]), min(cb[1], cb[3]), max(cb[0], cb[2]), max(cb[1], cb[3])]
    x0, y0 = max(mb[0], cb[0]), max(mb[1], cb[1])
    x1, y1 = min(mb[2], cb[2]), min(mb[3], cb[3])
    if x1 - x0 < 1 or y1 - y0 < 1:
        x0, y0, x1, y1 = mb
    rot = _inherited(pg.obj, "/Rotate")
    rot = (int(rot) // 90 * 90) % 360 if rot is not None else 0
    w, h = x1 - x0, y1 - y0
    vw, vh = (h, w) if rot in (90, 270) else (w, h)
    return {"x0": x0, "y0": y0, "x1": x1, "y1": y1, "w": w, "h": h,
            "rot": rot, "vw": vw, "vh": vh}

def rot_matrix(rot, w, h):
    """Rotazione oraria di un rettangolo w×h (origine in basso a sinistra)."""
    rot %= 360
    if rot == 0:
        return pikepdf.Matrix()
    if rot == 90:
        return pikepdf.Matrix(0, -1, 1, 0, 0, w)
    if rot == 180:
        return pikepdf.Matrix(-1, 0, 0, -1, w, h)
    return pikepdf.Matrix(0, 1, -1, 0, h, 0)

def detect_content_bbox(pdfium_page, pad=3.0, threshold=245):
    """Rettangolo (l, t, r, b) in punti (origine in alto a sinistra) che contiene
    tutto cio' che non e' bianco. None se la pagina e' vuota."""
    W, H = pdfium_page.get_size()
    scale = min(2.0, 1600.0 / max(W, H))
    img = pdfium_page.render(scale=scale).to_pil().convert("L")
    box = img.point(lambda p: 255 if p < threshold else 0).getbbox()
    if not box:
        return None
    sx, sy = W / img.width, H / img.height
    l, t, r, b = box[0] * sx, box[1] * sy, box[2] * sx, box[3] * sy
    return (max(0, l - pad), max(0, t - pad), min(W, r + pad), min(H, b + pad))

def build_output(pk_src, jobs, target, fit="fit", margin=0.0, rotation="auto"):
    """Crea un nuovo PDF con una pagina per ogni (indice_pagina, ritaglio).

    ritaglio = (l, t, r, b) in punti, origine in alto a sinistra della pagina visibile
    target   = (larghezza, altezza) in punti, oppure None per "come il ritaglio"
    fit      = 'fit' | 'fill' | 'stretch' | 'orig'
    rotation = 'auto' | 0 | 90 | 180 | 270 (rotazione oraria del contenuto)
    Ritorna (pdf, scala della prima pagina).
    """
    dest = pikepdf.new()
    first_scale = None
    for idx, crop in jobs:
        pg = pikepdf.Page(pk_src.pages[idx])
        g = page_geometry(pg)
        W, H = g["vw"], g["vh"]
        l = min(max(crop[0], 0), W)
        r = min(max(crop[2], 0), W)
        t = min(max(crop[1], 0), H)
        b = min(max(crop[3], 0), H)
        cw, ch = r - l, b - t
        if cw < 1 or ch < 1:
            raise ValueError("Il ritaglio è vuoto")

        if rotation == "auto":
            rr = 0
            if target and target[0] != target[1] and abs(cw - ch) > 1e-6:
                if (cw > ch) != (target[0] > target[1]):
                    rr = 90
        else:
            rr = int(rotation) % 360
        rw, rh = (ch, cw) if rr in (90, 270) else (cw, ch)

        if target is None:
            tw, th = rw + 2 * margin, rh + 2 * margin
        else:
            tw, th = target
        ix, iy, iw, ih = margin, margin, tw - 2 * margin, th - 2 * margin
        if iw <= 1 or ih <= 1:
            raise ValueError("Il margine è troppo grande per questo formato")

        if fit == "fit":
            sx = sy = min(iw / rw, ih / rh)
        elif fit == "fill":
            sx = sy = max(iw / rw, ih / rh)
        elif fit == "stretch":
            sx, sy = iw / rw, ih / rh
        else:
            sx = sy = 1.0
        pw_, ph_ = rw * sx, rh * sy
        ox, oy = ix + (iw - pw_) / 2, iy + (ih - ph_) / 2
        if first_scale is None:
            first_scale = sx

        # area in cui il contenuto puo' comparire (margine escluso)
        cx0, cy0 = max(ix, ox), max(iy, oy)
        cx1, cy1 = min(ix + iw, ox + pw_), min(iy + ih, oy + ph_)

        T = (pikepdf.Matrix(1, 0, 0, 1, -g["x0"], -g["y0"])
             @ rot_matrix(g["rot"], g["w"], g["h"])          # spazio pagina -> visibile
             @ pikepdf.Matrix(1, 0, 0, 1, -l, -(H - b))      # origine sul ritaglio
             @ rot_matrix(rr, cw, ch)                        # rotazione scelta
             @ pikepdf.Matrix(sx, 0, 0, sy, ox, oy))         # scala + posizione

        form = dest.copy_foreign(pg.as_form_xobject(handle_transformations=False))
        form.BBox = [g["x0"], g["y0"], g["x1"], g["y1"]]
        if "/Matrix" in form:
            del form["/Matrix"]

        page = dest.add_blank_page(page_size=(tw, th))
        name = page.add_resource(form, pikepdf.Name.XObject, prefix="Src")
        a, b_, c, d, e, f = T.a, T.b, T.c, T.d, T.e, T.f
        content = (
            f"q {cx0:.4f} {cy0:.4f} {cx1 - cx0:.4f} {cy1 - cy0:.4f} re W n "
            f"{a:.6f} {b_:.6f} {c:.6f} {d:.6f} {e:.4f} {f:.4f} cm "
            f"{name} Do Q"
        )
        page.contents_add(dest.make_stream(content.encode()), prepend=False)
    return dest, first_scale