"""Akshay Transport ke chhape hue format: Goods Consignment Note (LR), Invoice aur Truck Report.
Sab naap original copy ki photo ke hisaab se hain (x, y = photo ke pixel)."""
import io, re, os
import datetime as dt
from reportlab.pdfgen import canvas
from reportlab.lib.utils import simpleSplit, ImageReader
from reportlab.pdfbase.pdfmetrics import stringWidth

HERE = os.path.dirname(os.path.abspath(__file__))
LOGO, SIGN = os.path.join(HERE, "logo.png"), os.path.join(HERE, "signature.png")
STAMP, PAYQR = os.path.join(HERE, "stamp.png"), os.path.join(HERE, "payment_qr.png")
A4W, A4H = 842.0, 595.0
B, R, TB, TR = "Helvetica-Bold", "Helvetica", "Times-Bold", "Times-Roman"
RED, BLACK, INK, GREY = (0.91, 0.20, 0.17), (0, 0, 0), (0.09, 0.13, 0.50), (0.25, 0.25, 0.25)

# ---------- rakam ----------
def num(x):
    try:
        return float(str(x).replace(",", "") or 0)
    except ValueError:
        return 0.0

def rs(x, blank=False):
    """51042 -> 51,042 (paise hon tabhi .50)."""
    v = round(num(x) + 1e-9, 2)
    if blank and not v:
        return ""
    neg, v = v < 0, abs(v)
    whole, dec = f"{v:.2f}".split(".")
    if len(whole) > 3:
        h, t = whole[:-3], whole[-3:]
        whole = ",".join([h[max(0, i - 2):i] for i in range(len(h), 0, -2)][::-1]) + "," + t
    return ("-" if neg else "") + whole + ("" if dec == "00" else "." + dec)

_ONES = ("", "ONE", "TWO", "THREE", "FOUR", "FIVE", "SIX", "SEVEN", "EIGHT", "NINE", "TEN", "ELEVEN", "TWELVE", "THIRTEEN",
         "FOURTEEN", "FIFTEEN", "SIXTEEN", "SEVENTEEN", "EIGHTEEN", "NINETEEN")
_TENS = ("", "", "TWENTY", "THIRTY", "FORTY", "FIFTY", "SIXTY", "SEVENTY", "EIGHTY", "NINETY")
def _words(n):
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + ("-" + _ONES[n % 10] if n % 10 else "")
    for div, name in ((10 ** 7, "CRORE"), (10 ** 5, "LAKH"), (1000, "THOUSAND"), (100, "HUNDRED")):
        if n >= div:
            q, r = divmod(n, div)
            return f"{_words(q)} {name}" + (" " + _words(r) if r else "")

def words(x):
    p = int(round(abs(num(x)) * 100)); r, p = divmod(p, 100)
    return ("MINUS " if num(x) < 0 else "") + (_words(r) if r else "ZERO") + (f" AND {_words(p)} PAISE" if p else "") + " ONLY"

def dmy(x, sep="/"):
    try:
        return dt.date.fromisoformat(str(x)).strftime(f"%d{sep}%m{sep}%Y")
    except ValueError:
        return str(x or "")

def wt_parts(d):
    """LR ka weight -> (number, unit)."""
    t = str(d.get("weight") or "").strip()
    m = re.match(r"\s*([\d,]*\.?\d+)\s*(.*)$", t)
    if not m:
        return ("", "FIXED") if "fix" in t.lower() or d.get("wunit") == "Fixed" else (t, "")
    return m.group(1), (m.group(2).strip().upper() or str(d.get("wunit") or "").upper())

# ---------- draw helper ----------
class Pen:
    """Photo ke pixel (x, y upar se neeche) -> A4 landscape, beech mein aur printer ke kinaron se andar."""
    def __init__(self, c, x0, y0, x1, y1, margin=20):
        self.c = c
        self.k = min((A4W - 2 * margin) / (x1 - x0), (A4H - 2 * margin) / (y1 - y0))
        self.ox = (A4W - (x1 - x0) * self.k) / 2 - x0 * self.k
        self.oy = (A4H - (y1 - y0) * self.k) / 2 - y0 * self.k
    def X(self, x): return self.ox + x * self.k
    def Y(self, y): return A4H - (self.oy + y * self.k)
    def text(self, x, y, s, sz, f=B, col=BLACK, al="l", maxw=None, hs=1.0):
        """sz aur maxw photo ke pixel mein; lamba ho to chhota karke fit; hs = akshar ki chaudai."""
        s = str(s or "")
        if not s:
            return 0
        w = stringWidth(s, f, sz) * hs
        if maxw and w > maxw:
            sz = max(sz * maxw / w, 7); w = stringWidth(s, f, sz) * hs
        px = x - (w / 2 if al == "c" else w if al == "r" else 0)
        t = self.c.beginText(self.X(px), self.Y(y)); t.setFont(f, sz * self.k); t.setFillColorRGB(*col)
        t.setHorizScale(hs * 100); t.textOut(s); self.c.drawText(t)
        return w
    def line(self, x1, y1, x2, y2, w=1.6, col=GREY):
        self.c.setStrokeColorRGB(*col); self.c.setLineWidth(w * self.k); self.c.line(self.X(x1), self.Y(y1), self.X(x2), self.Y(y2))
    def box(self, x1, y1, x2, y2, r=0, w=1.8, col=GREY):
        self.c.setStrokeColorRGB(*col); self.c.setLineWidth(w * self.k)
        self.c.roundRect(self.X(x1), self.Y(y2), (x2 - x1) * self.k, (y2 - y1) * self.k, r * self.k, stroke=1, fill=0)
    def image(self, src, x1, y1, x2, y2):
        try:
            self.c.drawImage(ImageReader(src), self.X(x1), self.Y(y2), (x2 - x1) * self.k, (y2 - y1) * self.k,
                             preserveAspectRatio=True, anchor="c", mask="auto")
        except Exception:
            return False
        return True
    def qr(self, mat, x, y, size):
        n = len(mat); q = size / n
        self.c.setFillColorRGB(1, 1, 1); self.c.rect(self.X(x - 6), self.Y(y + size + 6), (size + 12) * self.k, (size + 12) * self.k, stroke=0, fill=1)
        self.c.setFillColorRGB(0, 0, 0)
        for r, row in enumerate(mat):
            for k, v in enumerate(row):
                if v:
                    self.c.rect(self.X(x + k * q), self.Y(y + (r + 1) * q), q * self.k + 0.06, q * self.k + 0.06, stroke=0, fill=1)

def wrap(s, f, sz, w):
    out = []
    for part in str(s or "").split("\n"):
        out += simpleSplit(part, f, sz, w) or [""]
    return out

# ---------- LR (Goods Consignment Note) ----------
def lr_pdf(d, C, copies=("",), qr=None):
    buf = io.BytesIO(); c = canvas.Canvas(buf, pagesize=(A4W, A4H)); c.setTitle(f"LR {d.get('lr_no', '')}")
    freight, adv, load, kata = (num(d.get(k)) for k in ("freight", "advance", "loading", "kata"))
    total = freight + load + kata - adv
    for copy in copies or ("",):
        p = Pen(c, 5, 55, 1553, 1118); T, L, X = p.text, p.line, p.box
        # upar: logo, naam
        X(5, 60, 1306, 566, 12); X(1310, 60, 1553, 88, 6); X(1310, 88, 1553, 136, 6)
        X(1310, 140, 1553, 250, 8); X(1310, 253, 1553, 325, 8); X(1310, 328, 1553, 449, 8); X(1310, 452, 1553, 564, 8)
        if os.path.exists(LOGO):
            p.image(LOGO, 22, 76, 160, 230)
        for i, m in enumerate([m.strip() for m in C["MOBILES"].split(",") if m.strip()][:3]):
            T(1290, 95 + 22 * i, ("Mob: " if i == 0 else ": ") + m, 19, B, al="r")
        T(655, 162, C["COMPANY_NAME"].upper(), 62, B, RED, "c", 860, 1.32)
        T(650, 198, C["LR_TAGLINE"], 31, TB, (0.13, 0.13, 0.13), "c", 850, 1.18)
        T(650, 224, C["DAILY_SERVICE"], 20.5, B, (0.13, 0.13, 0.13), "c", 930)
        L(5, 244, 1306, 244); L(5, 274, 1306, 274)
        T(655, 265, C["COMPANY_ADDRESS"].replace("\n", ", ") + (" | E-Mail: " + C["EMAIL"] if C["EMAIL"] else ""), 18.5, B, al="c", maxw=1275)
        # daayein ke khane
        T(1431, 80, f"Subject to {C['JURISDICTION']} Jurisdiction", 15, B, al="c", maxw=232)
        T(1431, 119, copy, 19, B, RED, "c", 225)
        T(1322, 168, "L.R. No.:", 17); T(1431, 226, d.get("lr_no"), 36, TR, RED, "c", 225)
        T(1322, 314, "Date", 18); L(1366, 317, 1540, 317); T(1453, 309, dmy(d.get("date")), 25, B, INK, "c", 172)
        for y, lab, v in ((353, "From:", d.get("frm")), (478, "To:", d.get("to"))):
            T(1322, y, lab, 18)
            ls = wrap(v, B, 27, 222)[:2]
            for i, s in enumerate(ls):
                T(1431, y + (55 if len(ls) == 1 else 38 + 33 * i), s, 27, B, INK, "c", 222)
        # beech: driver mobile, GST payable by
        L(1060, 274, 1060, 566); L(1060, 354, 1306, 354)
        T(1183, 299, "Driver's Mobile No.", 19, al="c"); T(1183, 336, d.get("driver_mob"), 25, B, INK, "c", 235)
        T(1183, 385, "GST Payable By", 19, al="c")
        for y, lab in ((407, "Consigner"), (460, "Consignee"), (513, "Transporter")):
            X(1088, y, 1143, y + 34); X(1153, y, 1289, y + 34); T(1162, y + 24, lab, 18.5)
            if d.get("gst_by", "Transporter") == lab:
                T(1115.5, y + 29, "X", 35, B, al="c")
        # baayein: lorry, parties, driver
        T(850, 303, "GOODS CONSIGNMENT NOTE", 21.5, al="c"); L(696, 308, 1004, 308, 2)
        T(1035, 336, "At Owner's Risk", 20, al="r")
        T(24, 316, "Lorry No.", 18); L(106, 319, 440, 319); T(116, 312, str(d.get("truck") or "").upper(), 28, B, INK, maxw=320)
        for y, lab, who in ((382, "Consigner Name:", "consignor"), (470, "Consignee Name", "consignee")):
            T(24, y, lab, 19); L(192, y + 4, 1035, y + 4); L(24, y + 47, 1035, y + 47)
            nm = re.sub(r"\s+", " ", str(d.get(who) or "")).strip()
            T(202, y - 3, ("" if not nm or re.match(r"m\s*[./]", nm, re.I) else "M/s. ") + nm, 27, B, INK, maxw=828)
            g = str(d.get(who + "_gst") or "").strip().upper()
            gw = T(1030, y + 39, "GSTIN: " + g, 19, B, INK, "r") if g else 0
            T(202, y + 39, re.sub(r"\s*\n\s*", ", ", str(d.get(who + "_addr") or "").strip()), 22, B, INK, maxw=820 - gw)
        T(24, 553, "Driver Name:", 18); L(150, 556, 608, 556); T(160, 550, d.get("driver"), 22, B, INK, maxw=440)
        T(620, 553, "D.L.No.", 18); L(692, 556, 1035, 556); T(700, 550, d.get("dl_no"), 22, B, INK, maxw=330)
        # table
        X(5, 570, 1553, 926, 10); L(5, 636, 1553, 636)
        for x in (80, 862, 1075, 1306):
            L(x, 570, x, 926)
        T(43, 599, "No.of", 17, al="c"); T(43, 622, "Articles", 17, al="c")
        T(471, 599, "NATURE OF GOODS", 19, al="c"); T(471, 623, "SAID TO CONTAIN", 19, al="c")
        T(968, 610, "WEIGHT", 20, al="c"); T(1190, 610, "RATE", 20, al="c")
        T(1430, 587, "F R E I G H T", 18, al="c"); L(1306, 592, 1553, 592); T(1375, 610, "TO PAY", 18, al="c"); T(1522, 610, "PAID", 18, al="c", maxw=50)
        L(1306, 615, 1553, 615); T(1375, 632, "Rs.", 16, al="c"); T(1522, 632, "P.", 16, al="c"); L(1495, 592, 1495, 926)
        items = [it for it in (d.get("items") or []) if any(it.values())]
        fs, low = 29, 760
        while True:    # items box mein fit hone tak akshar chhote
            rows, y = [], 728 if len(items) <= 1 else 682
            for it in items:
                full = " ".join(x for x in (it.get("packages"), it.get("packing"), it.get("descr")) if x)
                ls = wrap(full, B, fs, 750 if y + fs < low or not qr else 590)
                rows.append((y, it.get("packages"), ls)); y += len(ls) * fs * 1.18 + 7
            if y <= 850 + fs * 0.9 or fs <= 13:
                break
            fs -= 1
        for y, pk, ls in rows:
            T(43, y, pk, min(fs, 24), B, INK, "c", 68)
            for i, s in enumerate(ls):
                T(96, y + i * fs * 1.18, s, fs, B, INK)
        extra = "   ".join(f"{k}: {v}" for k, v in (("Invoice No", d.get("invoice")), ("PO No", d.get("po_no")), ("Value", d.get("value"))) if v)
        T(96, 884, extra, 17, B, INK, maxw=585 if qr else 750)
        T(96, 910, "NOT RESPONSIBLE FOR LEAKAGE & BREAKAGE.", 17.5)
        if qr:
            p.qr(qr, 702, 765, 146); T(775, 923, "Scan to open LR" if len(qr) > 45 else "Scan for LR details", 11, al="c")
        w, u = wt_parts(d)
        T(968, 728, w or u, 31, B, INK, "c", 200); T(968, 770, (u + "." if u in ("MT", "KG") else u) if w else "", 25, B, INK, "c", 200)
        if num(d.get("rate")):
            T(1190, 728, rs(d["rate"]) + "/-", 31, B, INK, "c", 215)
            T(1190, 762, {"MT": "per ton", "KG": "per kg"}.get(d.get("runit"), "Fixed"), 23, B, INK, "c", 215)
        T(1298, 789, "Advance", 19, al="r"); T(1298, 829, "Loading", 19, al="r"); T(1298, 869, "Kata", 19, al="r"); T(1298, 916, "TOTAL", 27, B, al="r")
        for y in (762, 802, 842, 882):
            L(1306, y, 1553, y)
        has = bool(freight or load or adv or kata)
        for y, v, z in ((715, freight, 34), (791, adv, 26), (831, load, 26), (871, kata, 26), (915, total, 34)):
            if not v and not (y == 915 and has):
                if has and y in (791, 831, 871):
                    T(1400, y, "-", z, B, INK, "c")
                continue
            r_, ps = divmod(int(round(abs(v) * 100)), 100)
            T(1487, y, ("-" if v < 0 else "") + rs(r_) + ("" if ps else "/-"), z, B, INK, "r", 172)
            T(1524, y, f"{ps:02d}" if ps else "-", z * 0.85, B, INK, "c", 50)
        # neeche
        X(5, 930, 1553, 984, 8); ft = d.get("ftype")
        T(16, 966, "To PAY Rs.", 19)
        T(130, 966, (f"{rs(total)}/-   ({words(total)})" if has else "") if ft == "To Pay" else {"Paid": "PAID", "TBB": "TO BE BILLED (T.B.B.)"}.get(ft, ""), 22, B, INK, maxw=1080)
        X(5, 986, 1553, 1088, 8)
        for i, s in enumerate(("Destination Octroi if any will be charged extra.",
                               "NOTE-G.C. Note is subject to conditions overleaf. The consignor has expressly declared that the above particulars furnished by him or by",
                               "his representative or his agent are correct. No prohibited goods or articles are included and that he is fully aware",
                               "of and accept the conditions of carriage given on the back side of this consignment receipt")):
            T(14, 1010 + 20 * i, s, 15.5, B, (0.2, 0.2, 0.2), maxw=1160)
        T(1540, 1076, "For " + C["COMPANY_NAME"].upper(), 22, B, RED, "r", 345)
        if d.get("sign", True) and os.path.exists(SIGN):
            p.image(SIGN, 1290, 938, 1470, 1056)
        T(780, 1113, C["LR_FOOTER"], 22, B, al="c", maxw=1520)
        c.showPage()
    c.save(); return buf.getvalue()

# ---------- INVOICE ----------
COLS = (107, 172, 310, 471, 605, 772, 925, 1036, 1135, 1223, 1336, 1424, 1543)

def line_calc(x):
    """Ek bill line: (freight, adv, balance, [(label, rakam)...])"""
    f, a = num(x.get("freight")), num(x.get("adv"))
    ex = [(lab, num(x.get(k))) for lab, k in (("KATA", "kata"), ("LOADING", "loading"), (str(x.get("other_lab") or "OTHER").upper(), "other")) if num(x.get(k))]
    return f, a, f - a, ex

def bill_total(lines):
    """(kul freight + charges, kul advance, bill total)"""
    gross = sum(line_calc(x)[0] + sum(v for _, v in line_calc(x)[3]) for x in lines); adv = sum(line_calc(x)[1] for x in lines)
    return round(gross, 2), round(adv, 2), round(gross - adv, 2)

def bill_pdf(b, C, copies=("",), qr=None, tax_note=""):
    buf = io.BytesIO(); c = canvas.Canvas(buf, pagesize=(A4W, A4H)); c.setTitle(f"Invoice {b.get('inv_no', '')}")
    lines = b.get("lines") or []; gross, adv, total = bill_total(lines)
    note_h = 26 if tax_note else 0
    rem = wrap(re.sub(r"\s+", " ", str(b.get("remarks") or "")).strip(), R, 17, 1400)[:2] if b.get("remarks") else []
    last_cap, full_cap = 727 - 534 - note_h - 22 * len(rem), 1060 - 534 - 6
    def build(fs, lh):
        rows = []
        for i, x in enumerate(lines, 1):
            f, a, bal, ex = line_calc(x)
            w, u = wt_parts({"weight": x.get("qty")})
            cells = [str(i), dmy(x.get("lr_date")), x.get("part"), x.get("plr"), x.get("truck"), x.get("frm"), x.get("to"),
                     (w if u in ("MT", "") else f"{w} {u}".strip()), rs(x.get("rate"), True), rs(f), rs(a), rs(bal)]
            ls = [wrap(str(v or "").upper(), TR, fs, COLS[k + 1] - COLS[k] - 8)[:4] if k in (2, 3, 5, 6) else [v] for k, v in enumerate(cells)]
            rows.append((ls, ex, max([len(s) for s in ls] + [1 + len(ex)]) * lh + 6))
        return rows
    for fs, lh in ((23.5, 29), (20, 24), (17.5, 20.5), (15.5, 18)):   # ek hi page par aa jaaye, itna chhota (padhne layak)
        rows = build(fs, lh)
        if sum(r[2] for r in rows) <= last_cap:
            break
    else:
        fs, lh = 20, 24; rows = build(fs, lh)
    pages, cur, used = [], [], 0      # aakhri page par neeche total/bank ki jagah, baaki page poore
    for i, r in enumerate(rows):
        if cur and used + r[2] > full_cap:
            pages.append(cur); cur, used = [], 0
        cur.append(r); used += r[2]
    if used > last_cap and cur:       # total wale page par na aaye to aakhri line agle page par
        k = len(cur)
        while k > 1 and sum(r[2] for r in cur[k - 1:]) <= last_cap:
            k -= 1
        k = k if k < len(cur) else len(cur) - 1
        if k:
            pages.append(cur[:k]); cur = cur[k:]
    pages.append(cur)
    for copy in copies or ("",):
        for pi, pg in enumerate(pages):
            final = pi == len(pages) - 1
            p = Pen(c, 105, 28, 1545, 1097); T, L, X = p.text, p.line, p.box
            X(107, 30, 1543, 1095, 18, 3, BLACK)
            def H(x1, y1, x2, y2, w=2.4):
                L(x1, y1, x2, y2, w, BLACK)
            if os.path.exists(LOGO):
                p.image(LOGO, 128, 44, 270, 168)
            T(825, 97, C["COMPANY_NAME"].upper(), 66, TB, al="c", maxw=1000, hs=1.05)
            T(826, 136, C["TAGLINE"].upper(), 26, TB, al="c", maxw=1100)
            T(822, 184, C["COMPANY_ADDRESS"].replace("\n", ", "), 25, TB, al="c", maxw=1390)
            mob = " / ".join(m.strip() for m in C["MOBILES"].split(",") if m.strip())
            T(822, 216, " ".join(x for x in (f"Mobile : {mob}" if mob else "", f"Tel.No.{C['TEL']}" if C["TEL"] else "", f"Email_id :{C['EMAIL']}" if C["EMAIL"] else "") if x), 25, TB, al="c", maxw=1390)
            T(827, 273, "INVOICE", 32, TB, al="c")
            T(120, 281, ("PAN NO " + C["PAN"]) if C["PAN"] else "", 24, TB)
            if C["GSTIN"]:
                T(1530, 281, "GSTIN " + C["GSTIN"], 24, TB, al="r")
            if copy or len(pages) > 1:
                T(1530, 250, "  ".join(x for x in (copy, f"Page {pi + 1}/{len(pages)}" if len(pages) > 1 else "") if x), 17, TB, al="r")
            H(107, 293, 1543, 293)
            T(120, 337, "M/S.", 27, TB)
            T(219, 335, str(b.get("buyer") or "").upper(), 28, TB, maxw=790)
            for i, s in enumerate(wrap(str(b.get("buyer_addr") or "").upper(), R, 24.5, 780)[:3]):
                T(219, 365 + 29 * i, s, 24.5, R, maxw=780)
            T(1034, 338, "BILL NO.", 30, TB); T(1266, 337, b.get("inv_no"), 29, TR, maxw=265)
            T(1034, 388, "DATE", 30, TB); T(1266, 386, dmy(b.get("inv_date"), "-"), 29, TR)
            T(120, 449, "GST NO.", 23, TB); T(219, 449, str(b.get("buyer_gstin") or "").upper(), 24, TR)
            body = 727 if final else 1060
            H(107, 460, 1543, 460); H(107, 532, 1543, 532)
            for x in COLS[1:-1]:
                H(x, 460, x, body, 2)
            heads = ("SR", "LR DATE", "Particulars", "P.L.R NO.", "Vehicle No.", "From", "To", None, "Rate", "Freight", "Adv.", "Balance")
            for k, h in enumerate(heads):
                mid = (COLS[k] + COLS[k + 1]) / 2
                if h:
                    T(mid, 502, h, 24, TB, al="c", maxw=COLS[k + 1] - COLS[k] - 8)
                else:
                    hh = (C["WT_HEAD"].split() + [""])[:2]
                    T(mid, 489, hh[0], 24, TB, al="c", maxw=94); T(mid, 521, hh[1], 24, TB, al="c", maxw=94)
            y = 534 + lh * 0.95
            for ls, ex, h in pg:
                for k, cell in enumerate(ls):
                    for i, s in enumerate(cell):
                        T((COLS[k] + COLS[k + 1]) / 2, y + i * lh, s, fs, TR, al="c", maxw=COLS[k + 1] - COLS[k] - 8)
                for i, (lab, v) in enumerate(ex, 1):
                    T((COLS[7] + COLS[8]) / 2, y + i * lh, lab, fs, TB, al="c", maxw=94)
                    T((COLS[11] + COLS[12]) / 2, y + i * lh, rs(v), fs, TR, al="c", maxw=112)
                y += h
            if not final:
                H(107, 1060, 1543, 1060); T(1528, 1084, "Continued on next page...", 18, "Times-Italic", al="r"); c.showPage(); continue
            H(107, 733, 1543, 733); H(107, 781, 1543, 781); H(1424, 733, 1424, 781, 2)
            if rem or tax_note:               # lakeeron ke upar safed patti
                top = 727 - note_h - 22 * len(rem)
                c.setFillColorRGB(1, 1, 1); c.rect(p.X(110), p.Y(732), 1430 * p.k, (732 - top) * p.k, stroke=0, fill=1); H(107, top, 1543, top, 1.6)
                for i, s in enumerate(rem):
                    T(120, top + 18 + 22 * i, s, 17, R, maxw=1400)
                T(120, 721, tax_note, 18, B, maxw=1400)
            T(120, 774, "Rupees.", 27, TB); T(237, 768, words(total), 25.5, R, maxw=1090)
            T(1409, 764, "TOTAL", 32, TB, al="r"); T(1484, 764, rs(total), 32, TB, al="c", maxw=112)   # bada aur bold
            # bank
            X(122, 798, 575, 1077, 18, 2.4, BLACK)
            for yb, lab, key in ((855, "Bank Details : ", "BANK_NAME"), (921, "Branch  : ", "BANK_BRANCH"), (987, "A/C.No. : ", "BANK_AC"), (1053, "IFSC CODE : ", "BANK_IFSC")):
                T(141, yb, lab + C[key], 26, TB, maxw=422)
            if os.path.exists(PAYQR) and p.image(PAYQR, 660, 800, 930, 1072):
                pass
            elif qr:
                p.qr(qr, 672, 806, 246); T(795, 1077, "Scan for bill details", 15, R, al="c")
            T(1528, 832, "For " + C["COMPANY_NAME"].upper(), 30, TB, al="r", maxw=520)
            if os.path.exists(STAMP):
                p.image(STAMP, 1080, 850, 1300, 1010)
            if b.get("sign", True) and os.path.exists(SIGN):
                p.image(SIGN, 1235, 850, 1450, 1010)
            T(1335, 1044, "Proprietor /Manager", 26, TB, al="c")
            c.showPage()
    c.save(); return buf.getvalue()

# ---------- TRUCK REPORT ----------
def truck_total(rows):
    t = {"lr": len(rows), "pk": 0.0, "mt": 0.0, "freight": 0.0, "loading": 0.0, "kata": 0.0, "advance": 0.0, "balance": 0.0, "topay": 0.0}
    for r in rows:
        w, u = wt_parts(r)
        t["pk"] += num(r.get("packages")); t["mt"] += num(w) / (1000 if u.startswith("KG") else 1)
        f, l, kt, a = num(r.get("freight")), num(r.get("loading")), num(r.get("kata")), num(r.get("advance"))
        t["freight"] += f; t["loading"] += l; t["kata"] += kt; t["advance"] += a; t["balance"] += f + l + kt - a
        if r.get("ftype") == "To Pay":
            t["topay"] += f + l + kt - a
    return t

TRK_HEAD = ("SR", "LR No.", "Date", "Consigner", "Consignee", "From", "To", "Goods", "Pkgs", "Weight", "Type", "Freight", "Loading", "Kata", "Advance", "Balance")
def truck_row(i, r):
    w, u = wt_parts(r)
    goods = "; ".join(" ".join(x for x in (it.get("packing"), it.get("descr")) if x) for it in (r.get("items") or [])).strip("; ")
    f, l, kt, a = num(r.get("freight")), num(r.get("loading")), num(r.get("kata")), num(r.get("advance"))
    return [str(i), r.get("lr_no", ""), dmy(r.get("date"), "-"), r.get("consignor", ""), r.get("consignee", ""), r.get("frm", ""), r.get("to", ""),
            goods, r.get("packages", ""), f"{w} {u}".strip(), r.get("ftype", ""), rs(f, True), rs(l, True), rs(kt, True), rs(a, True), rs(f + l + kt - a, True)]

def truck_pdf(truck, period, rows, C):
    buf = io.BytesIO(); c = canvas.Canvas(buf, pagesize=(A4W, A4H)); c.setTitle(f"Truck Report {truck}")
    cx = [24, 41, 79, 125, 213, 301, 346, 391, 487, 515, 565, 596, 645, 685, 722, 769, 818]
    p = Pen(c, 0, 0, A4W, A4H, 0); t = truck_total(rows)
    drv = next((r for r in reversed(rows) if r.get("driver") or r.get("driver_mob")), {})
    data = []
    for i, r in enumerate(rows, 1):
        cells = [wrap(str(v), R, 7.6, cx[k + 1] - cx[k] - 5) for k, v in enumerate(truck_row(i, r))]
        cells = [x[:34] if k in (3, 4, 5, 6, 7) else [" ".join(x)] for k, x in enumerate(cells)]
        data.append((cells, max(len(x) for x in cells) * 9.4 + 6))
    pages, cur, used = [], [], 0
    for x in data:
        if cur and used + x[1] > 360:
            pages.append(cur); cur, used = [], 0
        cur.append(x); used += x[1]
    pages.append(cur)
    for pi, pg in enumerate(pages):
        if os.path.exists(LOGO):
            p.image(LOGO, 26, 20, 72, 70)
        p.text(421, 42, C["COMPANY_NAME"].upper(), 24, B, RED, "c", 600)
        p.text(421, 56, C["COMPANY_ADDRESS"].replace("\n", ", "), 8.5, R, al="c", maxw=640)
        p.text(421, 68, "  |  ".join(x for x in ("Mob: " + C["MOBILES"] if C["MOBILES"] else "", C["EMAIL"]) if x), 8.5, R, al="c", maxw=640)
        p.line(24, 76, 818, 76, 1)
        p.text(24, 94, "TRUCK LOADING REPORT", 13, B); p.text(421, 94, f"Truck No. {truck}", 15, B, INK, "c", 300); p.text(818, 94, period, 10, B, al="r")
        p.text(24, 110, "   ".join(x for x in ("Driver: " + drv["driver"] if drv.get("driver") else "", "Mob: " + drv["driver_mob"] if drv.get("driver_mob") else "",
                                               "D.L. No: " + drv["dl_no"] if drv.get("dl_no") else "") if x), 9, R, maxw=560)
        p.text(818, 110, f"Page {pi + 1}/{len(pages)}", 8.5, R, al="r")
        y = 118
        c.setFillColorRGB(0.91, 0.20, 0.17); c.rect(24, p.Y(y + 18), 794, 18, stroke=0, fill=1)
        for k, h in enumerate(TRK_HEAD):
            p.text((cx[k] + cx[k + 1]) / 2, y + 12, h, 8, B, (1, 1, 1), "c", cx[k + 1] - cx[k] - 3)
        top = y; y += 18
        for cells, h in pg:
            for k, ls in enumerate(cells):
                for i, s in enumerate(ls):
                    if k >= 11:
                        p.text(cx[k + 1] - 3, y + 10 + 9.4 * i, s, 7.6, R, al="r", maxw=cx[k + 1] - cx[k] - 4)
                    elif k in (3, 4, 5, 6, 7):
                        p.text(cx[k] + 3, y + 10 + 9.4 * i, s, 7.6, R, maxw=cx[k + 1] - cx[k] - 4)
                    else:
                        p.text((cx[k] + cx[k + 1]) / 2, y + 10 + 9.4 * i, s, 7.6, R, al="c", maxw=cx[k + 1] - cx[k] - 4)
            y += h; p.line(24, y, 818, y, 0.5)
        bot = y
        if pi == len(pages) - 1:
            c.setFillColorRGB(1, 0.94, 0.92); c.rect(24, p.Y(y + 18), 794, 18, stroke=0, fill=1)
            p.text(30, y + 12, f"TOTAL ({t['lr']} LR)", 8.5, B)
            for k, v in ((8, f"{t['pk']:g}" if t["pk"] else ""), (9, f"{t['mt']:.3f} MT"), (11, rs(t["freight"])), (12, rs(t["loading"])), (13, rs(t["kata"])), (14, rs(t["advance"])), (15, rs(t["balance"]))):
                p.text(cx[k + 1] - 3, y + 12, v, 8, B, al="r", maxw=cx[k + 1] - cx[k] - 4)
            bot = y + 18
        for k, x in enumerate(cx):
            p.line(x, top, x, y if 0 < k < len(cx) - 1 else bot, 0.5)
        p.line(24, bot, 818, bot, 0.8)
        if pi == len(pages) - 1:
            p.text(24, bot + 20, f"To Pay LR ka kul (party se lena hai): Rs. {rs(t['topay'])}", 10, B)
            p.text(818, bot + 60, "For " + C["COMPANY_NAME"].upper(), 10, B, RED, "r")
        c.showPage()
    c.save(); return buf.getvalue()
