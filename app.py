"""Akshay Transport - Voice LR, Invoice aur Truck Report (SSG Softech Solution).
Mic -> Whisper (Hindi) -> Claude (fields) -> editable form -> SQLite -> PDF."""
import io, json, re, sqlite3, difflib, datetime as dt
import pandas as pd
import streamlit as st
import formats as F

st.set_page_config(page_title="Akshay Transport - Voice LR", page_icon="🚚", layout="centered")
try:
    S = dict(st.secrets)
except Exception:
    S = {}
# Akshay Transport ki details (Company Details page ya secrets.toml se badal sakte hain)
DEFAULTS = {
    "COMPANY_NAME": "Akshay Transport",
    "LR_TAGLINE": "Commission Agents & Transport Contractors",
    "TAGLINE": "COMMISSION AGENT & TRANSPORT CONTRACTORS",
    "DAILY_SERVICE": "DAILY SERVICE: LATUR, USMANABAD, NANDED, SOLAPUR, BEED, PARBHANI",
    "COMPANY_ADDRESS": "102, Agrawal Chamber, Plot No. 10, Above Nityanand Hotel, Sector 19C, Vashi, Navi Mumbai - 400 705",
    "MOBILES": "9167637222, 9167639222", "TEL": "022 2783 306 / 27843006", "EMAIL": "akshaytransport123@gmail.com",
    "PAN": "AAZFA8653Q", "GSTIN": "", "JURISDICTION": "Mumbai",
    "LR_FOOTER": "Please acknowledge Receipt returned within 8 days, otherwise we will charge Rs. 300/- per day.",
    "LR_PREFIX": "", "LR_START": "11257", "BILL_PREFIX": "", "BILL_START": "1693",
    "LR_COPIES": "CONSIGNEE COPY,CONSIGNOR COPY,DRIVER COPY,TRANSPORTER COPY", "BILL_COPIES": "",
    "WT_HEAD": "Weight Kgs", "LR_QR": "Yes", "WA_TO": "919167637222",
    "BANK_NAME": "ICICI BANK", "BANK_BRANCH": "SECTOR 19 C VASHI", "BANK_AC": "699005600081", "BANK_IFSC": "ICIC0006990",
}
import os
PW_ROW = "__APP_PASSWORD__"   # Supabase mein password ka hash isi naam ki row mein (LR list mein nahi dikhti)
DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lr.db")

# ---------- database ----------
def db():
    c = sqlite3.connect(DB)
    c.execute("create table if not exists parties(name text primary key)")
    c.execute("create table if not exists settings(k text primary key, v text)")
    c.execute("""create table if not exists lr(id integer primary key autoincrement,
        lr_no text, date text, consignor text, consignee text, frm text, to_ text,
        truck text, packages text, packing text, descr text, weight text, cweight text,
        ftype text, freight text, advance text, created text)""")
    have = [r[1] for r in c.execute("pragma table_info(lr)")]
    for col in ("rate", "stch", "gench", "value", "invoice", "items", "data", "updated"):
        if col not in have:
            c.execute(f"alter table lr add column {col} text")
    return c

def parties():
    with db() as c:
        return [r[0] for r in c.execute("select name from parties order by name")]

def cfg(key, default=""):
    """Pehle app ki Company Details (database), phir secrets.toml, phir default."""
    with db() as c:
        r = c.execute("select v from settings where k=?", (key,)).fetchone()
    if r and r[0] is not None and (r[0] != "" or key != "COMPANY_NAME"):
        return r[0]      # app mein khaali karke save kiya ho to khaali hi rahe
    return str(S.get(key, DEFAULTS.get(key, default)))

def company():
    """PDF ke liye saari company details."""
    return {k: cfg(k) for k in DEFAULTS}

# ---------- LR storage (laptop: SQLite file | online: Supabase, taaki restart par LR na mitein) ----------
def _sb():
    u, k = str(S.get("SUPABASE_URL", "")).strip().rstrip("/"), str(S.get("SUPABASE_KEY", "")).strip()
    if not (u and k):
        return None
    h = {"apikey": k, "Content-Type": "application/json"}
    if not k.startswith("sb_"):   # purani (JWT) keys ko Authorization bhi chahiye; naye sb_secret_/sb_publishable_ keys ko nahi
        h["Authorization"] = "Bearer " + k
    return u, h

def _tbl():
    """Har customer ka apna Supabase table, taaki doosri company ki LR isme na mile."""
    t = re.sub(r"[^A-Za-z0-9_]", "", str(S.get("SUPABASE_TABLE", "")))
    return t or "lr_akshay"

def storage_mode():
    return "Supabase (online, surakshit)" if _sb() else "Is computer ki file (lr.db)"

def _chk(r):
    if r.status_code >= 400:
        raise RuntimeError(f"Supabase {r.status_code}: {r.text[:300]}")

def lr_pack(d):
    o = {k: d.get(k, "") for k in KEYS + ["cweight", "date", "ftype", "wunit", "cunit", "consignor_gst", "consignee_gst", "consignor_addr", "consignee_addr", "po_no", "rate", "runit", "gst_by"]}
    o["sign"] = bool(d.get("sign", True)); o["items"] = d.get("items") or []
    if d.get("bill"):
        o["bill"] = d["bill"]
    if d.get("billed_in"):   # ye LR kisi doosri LR ke bill mein juda hai
        o["billed_in"] = d["billed_in"]
    if d.get("no_lr"):       # bina LR ka bill (sirf invoice)
        o["no_lr"] = True
    return o

def _from_row(r):
    if r.get("data"):
        d = json.loads(r["data"])
    else:   # purane LR (jo naye format se pehle save hue)
        d = {k: r.get(k) or "" for k in KEYS + ["date", "ftype"]}
        d["frm"], d["to"] = r.get("frm") or "", r.get("to_") or ""
        d["items"] = json.loads(r["items"]) if r.get("items") else [{"packages": r.get("packages") or "", "packing": r.get("packing") or "", "descr": r.get("descr") or ""}]
        d["sign"] = True
    d.setdefault("wunit", "KG"); d.setdefault("cunit", "KG")
    for k in KEYS + ["date", "ftype"]:
        d.setdefault(k, "")
    d["packages"], d["packing"], d["descr"] = items_summary(d["items"])
    d["_updated"] = r.get("updated") or r.get("created") or ""
    return d

def _lr_all_raw():
    """Saare saved LR, sabse naya pehle."""
    sb = _sb()
    if sb:
        import requests
        r = requests.get(sb[0] + f"/rest/v1/{_tbl()}?select=lr_no,data,updated&order=updated.desc&limit=2000", headers=sb[1], timeout=20)
        _chk(r)
        return [_from_row({"data": x["data"], "updated": x.get("updated")}) for x in r.json() if not str(x.get("lr_no", "")).startswith("__")]
    with db() as c:
        c.row_factory = sqlite3.Row
        rows = [dict(x) for x in c.execute("select * from lr order by coalesce(updated, created) desc, id desc")]
    return [_from_row(x) for x in rows]

NOLR_PRE = "BINA-LR-"   # bina LR wale bill ki andar ki entry (LR list / register mein nahi dikhti)

def is_nolr(x):
    return bool((x or {}).get("no_lr")) or str((x or {}).get("lr_no", "")).startswith(NOLR_PRE)

def lr_show(no):
    """Bill / PDF par LR number; bina LR wale bill mein khaali."""
    return "" if str(no or "").startswith(NOLR_PRE) else str(no or "")

def lr_all(with_nolr=False):
    """Saare saved LR, sabse naya pehle. with_nolr=True: bina LR wale bill bhi."""
    out = _lr_all_raw()
    return out if with_nolr else [x for x in out if not is_nolr(x)]

def _norm_no(no):
    return str(no or "").strip().upper()

def lr_exists(no):
    n = _norm_no(no)
    return bool(n) and any(_norm_no(x["lr_no"]) == n for x in lr_all(True))

@st.cache_data(ttl=60, show_spinner=False)
def lr_numbers():
    """Live duplicate warning ke liye saved LR numbers (1 min cache, save par turant refresh)."""
    try:
        return {_norm_no(x["lr_no"]) for x in lr_all()}
    except Exception:
        return set()

def lr_get(no):
    """Ek saved LR (ya None)."""
    n = _norm_no(no)
    try:
        return next((x for x in lr_all(True) if _norm_no(x["lr_no"]) == n), None)
    except Exception:
        return None

def lr_save(d):
    """Naya LR jodta hai ya wahi LR number ho to usi ko update karta hai."""
    if "bill" not in d or "billed_in" not in d:   # LR edit karne par uska bill / bill ka link na mite
        old = lr_get(d.get("lr_no")) or {}
        d = dict(d)
        if "bill" not in d and old.get("bill"):
            d["bill"] = old["bill"]
        if "billed_in" not in d and old.get("billed_in"):
            d["billed_in"] = old["billed_in"]
    data = json.dumps(lr_pack(d), ensure_ascii=False)
    now = dt.datetime.now().isoformat(timespec="seconds")
    with db() as c:
        for p in (d["consignor"], d["consignee"]):
            c.execute("insert or ignore into parties values(?)", (p,))
    sb = _sb()
    if sb:
        import requests
        h = dict(sb[1]); h["Prefer"] = "resolution=merge-duplicates"
        r = requests.post(sb[0] + f"/rest/v1/{_tbl()}?on_conflict=lr_no", headers=h, timeout=20,
                          json={"lr_no": d["lr_no"], "data": data, "updated": dt.datetime.utcnow().isoformat(timespec="seconds") + "Z"})
        _chk(r)
        lr_numbers.clear()
        party_names.clear(); place_names.clear(); truck_names.clear()
        remember_gst(d)
        return
    cols = ["lr_no", "date", "consignor", "consignee", "frm", "to_", "truck", "packages", "packing", "descr",
            "weight", "cweight", "ftype", "freight", "advance", "value", "invoice"]
    vals = [wtxt(d, "weight") if c_ == "weight" else wtxt(d, "cweight") if c_ == "cweight" else d.get("to" if c_ == "to_" else c_, "") for c_ in cols]
    vals += [json.dumps(d.get("items") or [], ensure_ascii=False), data, now]
    with db() as c:
        row = c.execute("select id from lr where lr_no=?", (d["lr_no"],)).fetchone()
        if row:
            c.execute("update lr set " + ",".join(f"{x}=?" for x in cols + ["items", "data", "updated"]) + " where id=?", vals + [row[0]])
        else:
            c.execute(f"insert into lr({','.join(cols)},items,data,updated,created) values({','.join('?' * (len(cols) + 4))})", vals + [now])
    lr_numbers.clear()
    party_names.clear(); place_names.clear(); truck_names.clear()
    remember_gst(d)

def next_lr_no():
    pre = cfg("LR_PREFIX", "LR")
    try:
        nums = [int(m.group(1)) for x in lr_all() if x["lr_no"].startswith(pre) and (m := re.search(r"(\d+)$", x["lr_no"]))]
    except Exception:
        nums = []
    try:
        start = int(cfg("LR_START") or 1)
    except ValueError:
        start = 1
    return f"{pre}{max(max(nums) + 1 if nums else start, start)}"

def match_party(name):
    if not name:
        return name
    p = parties()
    low = {x.lower(): x for x in p}
    m = difflib.get_close_matches(name.lower(), list(low), n=1, cutoff=0.75)
    return low[m[0]] if m else name

# ---------- voice + AI ----------
# Model band ho jaaye (404) to agle model par apne aap chala jaata hai
GEM_MODELS = [m for m in [S.get("GEMINI_MODEL"), "gemini-3.5-flash-lite", "gemini-flash-latest"] if m]

@st.cache_resource
def _gem():
    # client ko cache mein sambhal ke rakhte hain, warna request ke beech band ho jaata hai
    from google import genai
    return genai.Client(api_key=S["GEMINI_API_KEY"])

def _gen(**kw):
    last = None
    for m in GEM_MODELS:
        try:
            return _gem().models.generate_content(model=m, **kw)
        except Exception as e:
            last = e
            if "404" in str(e) or "NOT_FOUND" in str(e):
                continue
            raise
    raise last

def transcribe(audio_bytes, mime="audio/wav", name="voice.wav"):
    if S.get("GEMINI_API_KEY"):
        from google.genai import types
        r = _gen(contents=[
            "Transcribe this Hindi/Hinglish/Marathi transport LR dictation exactly. "
            "Write names in English letters, numbers as digits. Return only the text.",
            types.Part.from_bytes(data=audio_bytes, mime_type=mime)])
        return r.text.strip()
    from openai import OpenAI
    cl = OpenAI(api_key=S["OPENAI_API_KEY"])
    r = cl.audio.transcriptions.create(
        model="whisper-1", file=(name, audio_bytes), language="hi",
        prompt="Transport LR bilty: from, to, consignor, consignee, packages, wooden box, "
               "weight kg, freight, TBB, To Pay, Paid, truck number, advance")
    return r.text

PROMPT = """Extract transport LR (consignment note) fields from the spoken text (Hindi/Hinglish/Marathi/English).
Return ONLY a JSON object with these keys; use "" if not said, never guess:
lr_no, date (YYYY-MM-DD or ""), consignor, consignee, frm, to, truck (lorry number, uppercase, no spaces, e.g. MH31AB1234), consignor_addr (city/address of the consignor, only if said as part of the party name, else ""), consignee_addr (same for the consignee), driver (driver name), driver_mob (driver mobile number, digits only), dl_no (driving licence number),
rate (freight rate number), runit ("MT" if rate is per ton, "KG" if per kg, "FIXED" if lump sum, "" if not said), loading (loading charge rupees, number), kata (kata / dharam kanta / weighbridge weighing charge rupees, number), gst_by ("Consigner", "Consignee" or "Transporter" if said who pays GST, else ""),
items (LIST, one entry per different goods/item mentioned; each entry is an object with: packages (number), packing (e.g. wooden box, bori, drum), descr (goods name); example: "2 wooden box copper rod aur 5 bori chawal" gives two entries), weight (actual weight, number exactly as said, do NOT convert), wunit (unit of actual weight: "KG", "MT" (ton/tonne/metric ton) or "Fixed" if the weight is said to be fixed; "" if not said), cweight (charged weight, number exactly as said), cunit (unit of charged weight: "KG", "MT" or "Fixed"; "" if not said),
ftype (one of TBB, To Pay, Paid, or ""), freight (rupees number), advance (rupees number), value (declared value of goods as said, text, e.g. "As per challan" or an amount), invoice (INVOICE NUMBER(S) / bill number as text, exactly as said, e.g. INV-2456; several invoices separated by comma).
Charged weight is not needed: put the weight in weight and leave cweight empty. If a weight has no unit said, leave its unit "". Write names in English letters. Text: """

def extract(text):
    if S.get("GEMINI_API_KEY"):
        from google.genai import types
        r = _gen(contents=PROMPT + text,
            config=types.GenerateContentConfig(response_mime_type="application/json"))
        raw = r.text
    else:
        import anthropic
        cl = anthropic.Anthropic(api_key=S["ANTHROPIC_API_KEY"])
        m = cl.messages.create(model=S.get("CLAUDE_MODEL", "claude-haiku-5-5"), max_tokens=1200,
                               messages=[{"role": "user", "content": PROMPT + text}])
        raw = m.content[0].text
    raw = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.M).strip()
    return json.loads(raw)

# ---------- Party GST (ek baar daala to yaad rehta hai) ----------
GSTIN_RE = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")

def _pkey(name):
    return re.sub(r"\s+", " ", str(name or "")).strip().upper()

def gst_master():
    """{PARTY NAAM: GSTIN} - bill wali party list se."""
    try:
        return {k: v.get("gstin", "") for k, v in bill_parties().items() if v.get("gstin")}
    except Exception:
        return {}

def remember_gst(d):
    """LR save hone par Consignor/Consignee ka GSTIN party list mein yaad rakho (address/GST type wahi rehte hain)."""
    try:
        p = bill_parties(); changed = False
        for who in ("consignor", "consignee"):
            nm, g = str(d.get(who, "") or "").strip(), str(d.get(who + "_gst", "") or "").strip().upper()
            ad = str(d.get(who + "_addr", "") or "").strip()
            if not nm or not (g or ad):
                continue
            rec = p.get(_pkey(nm), {"name": nm, "addr": "", "gstin": "", "tax": "NONE"})
            if ad and rec.get("lr_addr") != ad:   # LR wala shehar/address alag yaad rahta hai, bill ka address nahi badalta
                rec["lr_addr"] = ad; p[_pkey(nm)] = rec; changed = True
            if g and rec.get("gstin") != g:
                rec["gstin"] = g
                code = state_of(g)[0]
                if code in GST_STATES:
                    rec["state"] = code
                p[_pkey(nm)] = rec; changed = True
        if changed:
            kv_set(PARTY_KEY, json.dumps(p, ensure_ascii=False)); party_names.clear(); place_names.clear()
    except Exception:
        pass   # GST yaad na rahe to bhi LR save ho jaana chahiye

def _party_gst_cb(who):
    """Consignor/Consignee ka naam badla to uska saved GSTIN bhar do (na mile to khaali)."""
    ss = st.session_state
    k = "f_cnor_gst" if who == "consignor" else "f_cnee_gst"
    gm = gst_master()
    g = gm.get(_pkey(ss.get("f_" + who)), "")
    cur = str(ss.get(k, "")).strip().upper()
    if g:
        ss[k] = g
    elif cur and cur in set(gm.values()):   # pichhli (doosri) party ka GSTIN tha - hatao; haath se daala naya GSTIN rehne do
        ss[k] = ""
    ak = "f_cnor_addr" if who == "consignor" else "f_cnee_addr"
    rec = bill_parties().get(_pkey(ss.get("f_" + who)))
    if rec and (rec.get("lr_addr") or rec.get("addr")):
        ss[ak] = rec.get("lr_addr") or re.sub(r"\s*\n\s*", ", ", rec["addr"])
    elif ss.get(ak) and ss.get("_auto_" + ak) == ss[ak]:
        ss[ak] = ""      # pichhli party ka address tha
    ss["_auto_" + ak] = ss.get(ak, "") if rec else ""

@st.cache_data(ttl=60, show_spinner=False)
def party_names():
    """Dropdown ke liye saved Consignor/Consignee naam: Parties list + purane LR + laptop ki list."""
    seen = {}
    def add(n):
        n = re.sub(r"\s+", " ", str(n or "")).strip()
        if n and _pkey(n) not in seen:
            seen[_pkey(n)] = n
    try:
        for v in bill_parties().values():
            add(v.get("name"))
    except Exception:
        pass
    try:
        for x in lr_all():
            add(x.get("consignor")); add(x.get("consignee"))
    except Exception:
        pass
    try:
        for n in parties():
            add(n)
    except Exception:
        pass
    return sorted(seen.values(), key=str.upper)

@st.cache_data(ttl=60, show_spinner=False)
def place_names():
    """From / To dropdown: daily service ke shehar + purane LR ki jagah."""
    seen = {_pkey(x): x for x in ("Mumbai", "Navi Mumbai", "Kalamboli", "Latur", "Usmanabad", "Nanded", "Solapur", "Beed", "Parbhani")}
    try:
        for x in lr_all():
            for n in (x.get("frm"), x.get("to")):
                n = re.sub(r"\s+", " ", str(n or "")).strip()
                if n and _pkey(n) not in seen:
                    seen[_pkey(n)] = n
    except Exception:
        pass
    return sorted(seen.values(), key=str.upper)

def truck_key(t):
    """MH-25-U-4201, MH25 U 4201, mh25u4201 = ek hi truck."""
    return re.sub(r"[^A-Z0-9]", "", str(t or "").upper())

@st.cache_data(ttl=60, show_spinner=False)
def truck_names():
    seen = {}
    try:
        for r in reg_rows(True):
            if truck_key(r.get("truck")):
                seen.setdefault(truck_key(r["truck"]), str(r["truck"]).strip().upper())
    except Exception:
        pass
    return sorted(seen.values())

def _place_pick_cb(k):
    ss = st.session_state
    if ss.get("pick_" + k):
        ss["f_" + k] = ss["pick_" + k]

def _party_pick_cb(who):
    """Dropdown se party chuni to naam aur saved GSTIN form mein bhar do."""
    ss = st.session_state
    v = ss.get("pick_" + who)
    if v:
        ss["f_" + who] = v
        _party_gst_cb(who)

def _gst_upper_cb(k):
    st.session_state[k] = re.sub(r"\s+", "", str(st.session_state.get(k, ""))).upper()

# ---------- LR copies: 1 ya 4 (user ki choice, yaad rehti hai) ----------
def lr_all_copies():
    return [x.strip().upper() for x in str(cfg("LR_COPIES", "CONSIGNEE COPY,CONSIGNOR COPY,DRIVER COPY,TRANSPORTER COPY")).split(",") if x.strip()]

def lr_copy_mode():
    m = st.session_state.get("lr_ncopy") or cfg("LR_COPY_MODE", "all")
    return "1" if str(m) == "1" else "all"

def lr_copy_list():
    allc = lr_all_copies()
    return [""] if lr_copy_mode() == "1" or not allc else allc

def _ncopy_cb(wkey):
    v = st.session_state.get(wkey, "all")
    st.session_state["lr_ncopy"] = v
    try:
        with db() as c:
            c.execute("insert or replace into settings values('LR_COPY_MODE', ?)", (v,))
    except Exception:
        pass

def copy_choice(wkey):
    """LR PDF ki copies chunne ka option (Naya LR aur Saved LR dono jagah, ek hi choice)."""
    n = len(lr_all_copies()) or 1
    st.session_state[wkey] = lr_copy_mode()
    st.radio("LR PDF mein kitni copies?", ["1", "all"], key=wkey, horizontal=True, on_change=_ncopy_cb, args=(wkey,),
             format_func=lambda v: "1 copy" if v == "1" else f"{n} copies ({', '.join(x.title() for x in lr_all_copies())})")

# ---------- form state ----------
MAXI = 8   # ek LR mein max item lines
KEYS = ["lr_no", "consignor", "consignee", "frm", "to", "truck",
        "weight", "freight", "advance", "loading", "kata", "driver", "driver_mob", "dl_no", "value", "invoice"]
def init():
    if "f_lr_no" not in st.session_state:   # doosre page se laute: form naya hai, purana edit mode band
        st.session_state["edit_lr"] = None
    for k in KEYS:
        st.session_state.setdefault("f_" + k, "")
    st.session_state.setdefault("n_items", 1)
    for i in range(MAXI):
        for p in ("ipk", "ipack", "idesc"):
            st.session_state.setdefault(f"f_{p}_{i}", "")
    st.session_state.setdefault("f_ftype", "TBB")
    st.session_state.setdefault("f_date", dt.date.today())
    st.session_state.setdefault("f_cnor_gst", ""); st.session_state.setdefault("f_cnee_gst", ""); st.session_state.setdefault("f_po", "")
    st.session_state.setdefault("f_cnor_addr", ""); st.session_state.setdefault("f_cnee_addr", ""); st.session_state.setdefault("f_gst_by", "Transporter")
    st.session_state.setdefault("f_rate", ""); st.session_state.setdefault("f_runit", "MT")
    if not st.session_state["f_lr_no"]:
        st.session_state["f_lr_no"] = next_lr_no()

LABEL = {"lr_no": "LR No.", "consignor": "Consignor", "consignee": "Consignee", "frm": "From", "to": "To",
         "truck": "Lorry No.", "loading": "Loading", "kata": "Kata", "driver": "Driver", "driver_mob": "Driver Mobile", "dl_no": "D.L. No.",
         "weight": "Weight Actual", "cweight": "Weight Charged", "freight": "Freight Rs.", "advance": "Advance",
         "value": "Value", "invoice": "Invoice No."}

def apply(d):
    """Sirf wahi fields bharta hai jo bole gaye; baaki jaise hain waise rehte hain."""
    filled = []
    for k in KEYS:
        v = str(d.get(k, "") or "").strip()
        if k in ("consignor", "consignee"):
            v = match_party(v)
        if v:
            st.session_state["f_" + k] = v
            filled.append(LABEL[k])
    items = d.get("items")
    if not isinstance(items, list):
        items = []
    if not items and any(d.get(x) for x in ("packages", "packing", "descr")):
        items = [{"packages": d.get("packages", ""), "packing": d.get("packing", ""), "descr": d.get("descr", "")}]
    items = [it for it in items if isinstance(it, dict) and any(str(it.get(x, "") or "").strip() for x in ("packages", "packing", "descr"))][:MAXI]
    if items:
        st.session_state["n_items"] = len(items)
        for i in range(MAXI):
            it = items[i] if i < len(items) else {}
            st.session_state[f"f_ipk_{i}"] = str(it.get("packages", "") or "").strip()
            st.session_state[f"f_ipack_{i}"] = str(it.get("packing", "") or "").strip()
            st.session_state[f"f_idesc_{i}"] = str(it.get("descr", "") or "").strip()
        filled.append(f"Items ({len(items)})")
    w = str(d.get("weight", "") or "").strip() or str(d.get("cweight", "") or "").strip()
    u = str(d.get("wunit", "") or "").strip() or str(d.get("cunit", "") or "").strip()
    if w or u:
        st.session_state["f_weight"] = parse_wt(f"{w} {u}")[0]
        if "Weight Actual" not in filled:
            filled.append("Weight Actual")
    if d.get("ftype") in ("TBB", "To Pay", "Paid"):
        st.session_state["f_ftype"] = d["ftype"]
        filled.append("Freight type")
    try:
        if d.get("date"):
            st.session_state["f_date"] = dt.date.fromisoformat(d["date"])
    except ValueError:
        pass
    for who in ("consignor", "consignee"):
        if str(d.get(who, "") or "").strip():
            _party_gst_cb(who)
        ad = str(d.get(who + "_addr", "") or "").strip()
        if ad:
            st.session_state["f_cnor_addr" if who == "consignor" else "f_cnee_addr"] = ad
    if d.get("gst_by") in GST_BY:
        st.session_state["f_gst_by"] = d["gst_by"]; filled.append("GST Payable By")
    if num(d.get("rate")):
        st.session_state["f_rate"] = str(d["rate"]); filled.append("Rate")
        if str(d.get("runit") or "").upper() in RATE_UNITS:
            st.session_state["f_runit"] = str(d["runit"]).upper()
        if not num(d.get("freight")):
            _lr_rate_cb()
    return filled

GST_BY = ["Consigner", "Consignee", "Transporter"]

def num(x):
    try:
        return float(str(x).replace(",", "") or 0)
    except ValueError:
        return 0.0

def get_items(ss):
    out = []
    for i in range(int(ss.get("n_items", 1))):
        it = {"packages": str(ss.get(f"f_ipk_{i}", "")).strip(), "packing": str(ss.get(f"f_ipack_{i}", "")).strip(),
              "descr": re.sub(r"\s*\n\s*", " ", str(ss.get(f"f_idesc_{i}", ""))).strip()}
        if any(it.values()):
            out.append(it)
    return out

def parse_wt(text):
    """Actual Wt box ka text ('2 MT', '500 kg', '2.5 ton', 'Fixed', '5 MT fixed') ->
    (chhapne wala text, unit 'KG'/'MT'/'Fixed'). Unit na likha ho to 100 se kam = MT (ton), warna KG."""
    t = str(text or "").strip()
    if not t:
        return "", "MT"
    low = t.lower()
    m = re.search(r"\d[\d,]*(?:\.\d+)?", t)
    n = m.group(0).replace(",", "") if m else ""
    fixed = "fix" in low
    low = re.sub(r"fix(ed)?", " ", low)   # '3mtfixed' jaisa likha ho to bhi MT pakde
    # number se chipka unit bhi chalega: 3MT, 3mt, 2.5ton, 500kg
    if re.search(r"(?<![a-z])(mt|m\.\s*t\.?|tons?|tonnes?|tn)(?![a-z])|टन", low):
        base = "MT"
    elif re.search(r"(kg|kgs|kilo|किलो)", low):
        base = "KG"
    else:
        base = ("MT" if num(n) < 100 else "KG") if n else ""
    if fixed:
        return (f"{n} {base} FIXED".replace("  ", " ") if n else "FIXED"), "Fixed"
    return (f"{n} {base}" if n else t), (base or "MT")

def wtxt(d, which="weight"):
    """Chhapa jaane wala text. Actual: '2 MT', '500 KG', 'Fixed'. Charged: sirf unit - 'MT', 'KG' ya 'FIXED'."""
    wunit = d.get("wunit") or "KG"
    v = str(d.get("weight", "") or "").strip()
    if which == "weight":
        if wunit == "Fixed" and not v:
            return "FIXED"
        if v and not re.search(r"[A-Za-z\u0900-\u097F]", v):   # purane LR: sirf number + alag unit
            return f"{v} {wunit}"
        return v
    unit = d.get("cunit") or wunit
    if not v and unit != "Fixed":
        return ""
    return {"Fixed": "FIXED"}.get(unit, unit)

def items_summary(items):
    """DB / list / WhatsApp ke liye chhota saar."""
    pk = [it["packages"] for it in items if it["packages"]]
    try:
        total = f"{sum(float(x) for x in pk):g}" if pk else ""
    except ValueError:
        total = " + ".join(pk)
    packing = ", ".join(dict.fromkeys(it["packing"] for it in items if it["packing"]))
    descr = "; ".join(it["descr"] for it in items if it["descr"])
    return total, packing, descr

# ---------- QR code ----------
def lr_qr_text(d):
    """QR mein LR ki zaroori details (scan karne par text dikhta hai)."""
    try:
        dd = dt.date.fromisoformat(d["date"]).strftime("%d-%m-%Y")
    except ValueError:
        dd = d["date"]
    goods = "; ".join(" ".join(x for x in (it["packages"], it["packing"], it["descr"]) if x) for it in (d.get("items") or []))
    rows = [("LR No", d["lr_no"]), ("Date", dd), ("From", d["frm"]), ("To", d["to"]), ("Consignor", d["consignor"]),
            ("Consignee", d["consignee"]), ("Lorry", d["truck"]), ("Goods", goods[:70]),
            ("Wt", wtxt(d)), ("Freight", (d["ftype"] + " " + d["freight"]).strip()),
            ("Inv", d.get("invoice", "")[:40])]
    return "\n".join(f"{k}: {v}" for k, v in rows if v)

import re, base64, hmac, hashlib, zlib

_F = ["lr_no", "date", "frm", "to", "consignor", "consignee", "truck", "weight", "cweight", "ftype",
      "freight", "advance", "rate", "runit", "loading", "driver", "driver_mob", "dl_no", "gst_by", "consignor_addr", "consignee_addr", "value", "invoice"]

def _qr_secret():
    return str(S.get("QR_SECRET") or "akshay-transport-lr").encode()

def _clean(x):
    return str(x or "").replace("\x1f", " ").replace("\x1e", " ").replace("\x1d", " ")

def lr_token(d, descr_max=None):
    """LR ki saari details ek chhote, signed token mein (database ke bina link se LR wapas ban jaata hai)."""
    items = d.get("items") or []
    rows = []
    for it in items:
        ds = _clean(it["descr"])
        rows.append("\x1f".join([_clean(it["packages"]), _clean(it["packing"]), ds[:descr_max] if descr_max else ds]))
    head = "\x1f".join(_clean(d.get(k, "")) for k in _F) + "\x1f" + ("1" if d.get("sign", True) else "0") + "\x1f" + _clean(d.get("wunit") or "KG") + "\x1f" + _clean(d.get("cunit") or "KG")
    head += "\x1f" + _clean(d.get("consignor_gst", "")) + "\x1f" + _clean(d.get("consignee_gst", "")) + "\x1f" + _clean(d.get("po_no", "")) + "\x1f" + _clean(d.get("kata", ""))   # purane QR mein ye nahi the - koi dikkat nahi
    raw = (head + "\x1d" + "\x1e".join(rows)).encode("utf-8")
    co = zlib.compressobj(9, zlib.DEFLATED, -15)
    comp = co.compress(raw) + co.flush()
    sig = hmac.new(_qr_secret(), comp, hashlib.sha256).digest()[:6]
    return base64.urlsafe_b64encode(sig + comp).decode().rstrip("=")

def lr_from_token(tok):
    b = base64.urlsafe_b64decode(tok + "=" * (-len(tok) % 4))
    sig, comp = b[:6], b[6:]
    if not hmac.compare_digest(sig, hmac.new(_qr_secret(), comp, hashlib.sha256).digest()[:6]):
        raise ValueError("signature galat")
    do = zlib.decompressobj(-15)
    raw = do.decompress(comp, 20000).decode("utf-8")
    head, _, rest = raw.partition("\x1d")
    p = head.split("\x1f")
    d = {k: p[i] if i < len(p) else "" for i, k in enumerate(_F)}
    d["sign"] = (p[len(_F)] != "0") if len(p) > len(_F) else True
    d["wunit"] = p[len(_F) + 1] if len(p) > len(_F) + 1 and p[len(_F) + 1] else "KG"
    d["cunit"] = p[len(_F) + 2] if len(p) > len(_F) + 2 and p[len(_F) + 2] else "KG"
    d["consignor_gst"] = p[len(_F) + 3] if len(p) > len(_F) + 3 else ""
    d["consignee_gst"] = p[len(_F) + 4] if len(p) > len(_F) + 4 else ""
    d["po_no"] = p[len(_F) + 5] if len(p) > len(_F) + 5 else ""
    d["kata"] = p[len(_F) + 6] if len(p) > len(_F) + 6 else ""   # purane QR mein kata nahi tha
    items = []
    for r in rest.split("\x1e") if rest else []:
        q = (r.split("\x1f") + ["", "", ""])[:3]
        items.append({"packages": q[0], "packing": q[1], "descr": q[2]})
    d["items"] = items
    d["packages"], d["packing"], d["descr"] = items_summary(items)
    return d

def lr_qr_payload(d):
    """APP_URL ho to QR mein LR kholne ka link, warna LR ki details ka text."""
    base = str(cfg("APP_URL")).strip().rstrip("/")
    if base:
        if not base.startswith("http"):
            base = "https://" + base
        url = base + "/?lr=" + lr_token(d)
        if len(url) > 520:
            url = base + "/?lr=" + lr_token(d, descr_max=40)
        return url
    return lr_qr_text(d)

def pdf_name(d):
    """PDF ki file ka naam = Consignor + LR number + date (search karna aasaan)."""
    import unicodedata
    def clean(x, n):
        t = "".join(ch if (unicodedata.category(ch)[0] in "LMN" or ch in " .-_") else " " for ch in str(x or ""))
        return re.sub(r"\s+", " ", t).strip(" .")[:n]
    try:
        ds = dt.date.fromisoformat(str(d.get("date"))).strftime("%d-%m-%Y")
    except Exception:
        ds = ""
    return " ".join(x for x in (clean(d.get("consignor"), 50), clean(d.get("lr_no"), 20), ds) if x) + ".pdf"

def _auto_dl(data, fname, mime="application/pdf"):
    """Save ke baad PDF apne aap download (browser mein)."""
    import streamlit.components.v1 as components, time as _t
    b64 = base64.b64encode(data).decode()
    components.html(f"""<!-- {_t.time()} --><script>
(function(){{ const s = atob("{b64}"); const a = new Uint8Array(s.length); for (let i = 0; i < s.length; i++) a[i] = s.charCodeAt(i);
let W = window; try {{ if (window.parent && window.parent.document) W = window.parent; }} catch (e) {{}}
const l = W.document.createElement("a"); l.href = W.URL.createObjectURL(new W.Blob([a], {{type: "{mime}"}})); l.download = {json.dumps(fname)};
l.style.display = "none"; W.document.body.appendChild(l); l.click(); setTimeout(() => l.remove(), 2000); }})();
</script>""", height=0)

def _defer_cb(key):
    """Button ka kaam agle run mein (taaza details ke saath) - taaki aakhri bhara box bhi save/PDF mein aaye."""
    st.session_state["_defer"] = key

def _run_defer(key, cb, args=(), dl=None):
    ss = st.session_state
    if dl is not None and ss.get("_autodl") == key:
        ss.pop("_autodl", None)
        _auto_dl(dl[0], dl[1])
        st.download_button("⬇️ PDF download na hui ho to yahan dabayein", dl[0], file_name=dl[1], mime="application/pdf",
                           use_container_width=True, key="again_" + key)
    if ss.get("_defer") != key:
        return
    ss.pop("_defer", None)
    for m in ("msg2", "bmsg"):
        ss.pop(m, None)
    _before = {k: ss[k] for k in list(ss.keys()) if str(k).startswith(("msg", "bmsg"))}
    g = globals()
    _ob = g.get("open_bill_cb")
    if _ob:   # bill page kholna agle run ki shuruaat mein (menu ban chuka hai)
        g["open_bill_cb"] = lambda no, *a, **k: ss.__setitem__("_open_bill_next", no)
    try:
        r = cb(*args)
    finally:
        if _ob:
            g["open_bill_cb"] = _ob
    ok = r is True or (r is None and any(str(k).startswith(("msg", "bmsg")) and isinstance(v, (tuple, list)) and v and v[0] == "success"
                                         and _before.get(k) is not v for k, v in ss.items()))
    if dl is not None and ok:
        ss["_autodl"] = key
    st.rerun()

def print_button(pdf_bytes, label="🖨️ Print", key="p", auto=False):
    """Button dabate hi browser ka Print dialog khulta hai (PDF chhupi frame mein load hoti hai).
    Mobile par PDF naye tab mein khulti hai, wahan se Share > Print karein."""
    import streamlit.components.v1 as components
    b64 = base64.b64encode(pdf_bytes).decode()
    components.html(f"""
<style>
 body{{margin:0;font-family:"Source Sans Pro",sans-serif}}
 button{{width:100%;height:40px;border-radius:8px;border:1px solid rgba(49,51,63,.25);background:#fff;
   font-size:15px;cursor:pointer;color:#31333F}}
 button:hover{{border-color:#ff4b4b;color:#ff4b4b}}
</style>
<button id="b">{label}</button>
<script>
const b64 = "{b64}";
function blobUrl(){{
  const bin = atob(b64); const arr = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
  return URL.createObjectURL(new Blob([arr], {{type: "application/pdf"}}));
}}
document.getElementById("b").onclick = function(){{
  const url = blobUrl();
  if (/Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent)) {{ window.open(url, "_blank"); return; }}
  let f = document.getElementById("pf");
  if (f) f.remove();
  f = document.createElement("iframe");
  f.id = "pf"; f.style.position = "fixed"; f.style.width = "1px"; f.style.height = "1px";
  f.style.border = "0"; f.style.opacity = "0"; f.src = url;
  f.onload = function(){{
    setTimeout(function(){{
      try {{ f.contentWindow.focus(); f.contentWindow.print(); }}
      catch (e) {{ window.open(url, "_blank"); }}
    }}, 300);
  }};
  document.body.appendChild(f);
}};
if ({'true' if auto else 'false'} && !/Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent)) {{ document.getElementById("b").click(); }}
</script>""", height=44)

def pdf_to_png(pdf_bytes):
    try:
        try:
            import pymupdf as fz
        except ImportError:
            import fitz as fz
        doc = fz.open(stream=pdf_bytes, filetype="pdf")
        return doc[0].get_pixmap(dpi=140).tobytes("png")
    except Exception:
        return None

def _qr(text):
    """QR banata hai reportlab ke apne encoder se (koi extra library nahi chahiye)."""
    from reportlab.graphics.barcode import qrencoder
    q = qrencoder.QRCode(None, qrencoder.QRErrorCorrectLevel.L)
    q.addData(text)
    q.make()
    return q

def qr_matrix(text):
    q = _qr(text)
    n = q.getModuleCount()
    return [[bool(q.isDark(r, c)) for c in range(n)] for r in range(n)]

def qr_png(text, box=12, border=4):
    from PIL import Image
    m = qr_matrix(text)
    n = len(m)
    im = Image.new("1", ((n + 2 * border) * box,) * 2, 1)
    px = im.load()
    for r, row in enumerate(m):
        for c, v in enumerate(row):
            if v:
                for y in range((r + border) * box, (r + border + 1) * box):
                    for x in range((c + border) * box, (c + border + 1) * box):
                        px[x, y] = 0
    buf = io.BytesIO()
    im.convert("L").save(buf, "PNG")
    return buf.getvalue()

# ---------- PDF (Akshay Transport ka chhapa hua format - formats.py mein) ----------
LOGO, SIGN, STAMP, PAYQR = F.LOGO, F.SIGN, F.STAMP, F.PAYQR

def make_pdf(d):
    mat = None
    if str(cfg("LR_QR")).strip().lower() not in ("no", "nahi", "0"):
        try:
            mat = qr_matrix(lr_qr_payload(d))
        except Exception:
            mat = None
    return F.lr_pdf(d, company(), lr_copy_list(), mat)

def prep_png(data, ink=None, max_w=700):
    """Logo/signature ki photo ko transparent PNG banata hai (light ya kaale background se)."""
    from PIL import Image, ImageFilter, ImageDraw
    im = Image.open(io.BytesIO(data))
    im.load()
    if im.width > 1100:
        im = im.resize((1100, int(im.height * 1100 / im.width)), Image.LANCZOS)
    if im.mode in ("RGBA", "LA") and im.getchannel("A").getextrema()[0] < 250:
        out = im.convert("RGBA")
    else:
        g = im.convert("L")
        mean = g.resize((1, 1), Image.BOX).getpixel((0, 0))
        if mean > 100:      # halka background (safed/copy ka kaagaz), gehri lakeer
            import numpy as np
            a = np.asarray(im.convert("RGB")).astype(np.float32)
            gg = a.mean(axis=2)
            gi = Image.fromarray(gg.astype(np.uint8))
            bg = np.asarray(gi.filter(ImageFilter.MaxFilter(23)).filter(ImageFilter.GaussianBlur(18))).astype(np.float32)
            al = np.clip((np.clip(bg - gg, 0, 255) - 38) / 45.0, 0, 1)
            al = al ** 0.7                               # halki lakeer thodi gehri
            strong = al > 0.8
            if ink:
                col = tuple(ink)                         # signature: tay kiya hua ink rang
            else:                                        # logo: photo ka apna rang (aam taur par kaala)
                col = tuple(int(x) for x in (np.median(a[strong], axis=0) if strong.sum() > 50 else (0, 0, 0)))
            out = Image.new("RGBA", im.size, col + (0,))
            out.putalpha(Image.fromarray((al * 255).astype(np.uint8)))
        else:               # kaala background, patli outline wali lakeer
            mask = g.point(lambda v: 255 if v > 8 else 0).filter(ImageFilter.MaxFilter(3))
            fl = mask.copy()
            ImageDraw.floodfill(fl, (0, 0), 128)
            filled = fl.point(lambda v: 0 if v == 128 else 255).filter(ImageFilter.MinFilter(3))
            alpha = filled.filter(ImageFilter.GaussianBlur(1.2))
            out = Image.new("RGBA", im.size, tuple(ink or (10, 25, 140)) + (0,))
            out.putalpha(alpha)
    box = out.getchannel("A").point(lambda v: 255 if v > 20 else 0).getbbox()
    if box:
        m = 6
        out = out.crop((max(0, box[0] - m), max(0, box[1] - m), min(out.width, box[2] + m), min(out.height, box[3] + m)))
    if out.width > max_w:
        out = out.resize((max_w, int(out.height * max_w / out.width)), Image.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, "PNG")
    return buf.getvalue()

# ---------- WhatsApp par PDF bhejna (Meta WhatsApp Cloud API) ----------
def wa_ready():
    return bool(S.get("WA_TOKEN") and S.get("WA_PHONE_ID"))

def wa_number(raw):
    n = "".join(ch for ch in str(raw or "") if ch.isdigit())
    return "91" + n if len(n) == 10 else n

def send_wa(pdf_bytes, fname, to, caption, summary):
    """PDF ko WhatsApp par bhejta hai. WA_TEMPLATE ho to approved template (kabhi bhi chalta hai),
    warna seedha document (sirf tab jab samne wale ne pichhle 24 ghante mein business number ko message kiya ho)."""
    import requests
    ver = S.get("WA_API_VERSION", "v25.0")
    base = f"https://graph.facebook.com/{ver}/{S['WA_PHONE_ID']}"
    head = {"Authorization": "Bearer " + str(S["WA_TOKEN"])}
    r = requests.post(base + "/media", headers=head, timeout=60,
                      data={"messaging_product": "whatsapp", "type": "application/pdf"},
                      files={"file": (fname, pdf_bytes, "application/pdf")})
    if r.status_code >= 300:
        raise RuntimeError("PDF upload fail: " + r.text[:300])
    media_id = r.json()["id"]
    to = wa_number(to)
    if S.get("WA_TEMPLATE"):
        msg = {"messaging_product": "whatsapp", "to": to, "type": "template",
               "template": {"name": S["WA_TEMPLATE"], "language": {"code": S.get("WA_LANG", "en")},
                            "components": [
                                {"type": "header", "parameters": [{"type": "document", "document": {"id": media_id, "filename": fname}}]},
                                {"type": "body", "parameters": [{"type": "text", "text": summary}]}]}}
    else:
        msg = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to, "type": "document",
               "document": {"id": media_id, "filename": fname, "caption": caption}}
    r = requests.post(base + "/messages", headers=head, json=msg, timeout=60)
    if r.status_code >= 300:
        raise RuntimeError(r.text[:400])
    return r.json()

def wa_after_download(pdf_bytes, fname, to, caption, summary):
    try:
        send_wa(pdf_bytes, fname, to, caption, summary)
        st.session_state["msg2"] = ("success", f"PDF WhatsApp par {wa_number(to)} ko bhej diya gaya.")
    except Exception as e:
        st.session_state["msg2"] = ("error", f"WhatsApp par nahi gaya: {e}")

MIME = {"wav": "audio/wav", "mp3": "audio/mp3", "m4a": "audio/aac", "aac": "audio/aac",
        "ogg": "audio/ogg", "opus": "audio/ogg", "oga": "audio/ogg", "flac": "audio/flac"}

def do_fill():
    ss = st.session_state
    text = ss.get("spoken", "").strip()
    g = ss.get("audio_gen", 0)
    up, mic = ss.get(f"upl_{g}"), ss.get(f"mic_{g}")
    src = up or mic
    try:
        if not (S.get("GEMINI_API_KEY") or S.get("ANTHROPIC_API_KEY")):
            ss["msg"] = ("error", "API key nahi mili. .streamlit/secrets.toml mein GEMINI_API_KEY daalein, phir app dobara chalayein. Tab tak form haath se bhar sakte hain.")
            return
        if src is not None:
            data = src.getvalue()
            h = hash(data)
            if ss.get("last_audio") != h or not text:
                ext = (src.name.rsplit(".", 1)[-1].lower() if up else "wav")
                mime = MIME.get(ext, "audio/wav")
                fname = "voice." + ("ogg" if ext in ("opus", "oga") else ext)
                ss["spoken"] = text = transcribe(data, mime, fname)
                ss["last_audio"] = h
        if not text:
            ss["msg"] = ("warning", "Pehle bolein, audio file upload karein ya likhein.")
            return
        filled = apply(extract(text))
        empty = [LABEL[k] for k in KEYS if not ss["f_" + k] and k != "lr_no"]
        if not get_items(ss):
            empty.insert(0, "Items")
        if filled:
            m = f"{len(filled)} field bhare: " + ", ".join(filled) + "."
            if empty:
                m += " Baaki haath se bharein: " + ", ".join(empty) + "."
            ss["msg"] = ("success", m + " Check karke theek karein.")
        else:
            ss["msg"] = ("warning", "Awaaz/text mein koi field nahi mila. Form haath se bhar sakte hain, ya dobara bolkar dekhein.")
    except Exception as e:
        ss["msg"] = ("error", f"Error: {e}")

def add_item():
    if st.session_state["n_items"] < MAXI:
        st.session_state["n_items"] += 1

def del_item():
    n = st.session_state["n_items"]
    if n > 1:
        for p in ("ipk", "ipack", "idesc"):
            st.session_state[f"f_{p}_{n - 1}"] = ""
        st.session_state["n_items"] = n - 1

def _lr_key_del(key):
    """Edit mein LR ka number badla (ya purane number mein space tha) to purani entry hatao."""
    sb = _sb()
    if sb:
        import requests
        _chk(requests.delete(sb[0] + "/rest/v1/" + _tbl(), headers=sb[1], params={"lr_no": "eq." + str(key)}, timeout=20))
    else:
        with db() as c:
            c.execute("delete from lr where lr_no=?", (str(key),))
    st.cache_data.clear()


def save_current(d, auto=False):
    """LR ko save/update karta hai. auto=True: PDF download par apne aap."""
    ss = st.session_state
    no = str(d.get("lr_no", "")).strip()
    d = dict(d, lr_no=no)   # LR number ke aage-peeche ka space hata do
    _old_edit = ss.get("edit_lr")
    if not no or not d["consignor"] or not d["consignee"]:
        ss["msg2"] = ("warning" if auto else "error", "LR No, Consignor aur Consignee zaroori hain" + (" - isliye LR save nahi hua." if auto else "."))
        return False
    try:
        if lr_exists(no) and _norm_no(_old_edit) != _norm_no(no):
            ss["msg2"] = ("error", f"LR {no} pehle se saved hai, naya save nahi hua. LR number badlein, ya 'Saved LR' se use edit karein.")
            return False
        was = _norm_no(_old_edit) == _norm_no(no)
        lr_save(d)
        if str(_old_edit or "").strip() and str(_old_edit) != no:   # number badla / purane mein space tha
            try:
                _lr_key_del(_old_edit)
            except Exception:
                pass
        ss["edit_lr"] = no
        ss["msg2"] = ("success", f"LR {no} " + ("update ho gaya." if was else "save ho gaya."))
        return True
    except Exception as e:
        ss["msg2"] = ("error", f"LR save nahi hua: {e}")
        return False

def save_print_cb(d):
    """Save + Print: pehle LR save, phir print khulega."""
    if save_current(d):
        st.session_state["do_print_lr"] = True

def dl_cb(d, *wa):
    save_current(d, auto=True)
    if wa:
        wa_after_download(*wa)

def edit_lr_cb(d):
    for _pick_clear_ in ("consignor", "consignee", "frm", "to"):
        st.session_state["pick_" + _pick_clear_] = None
    ss = st.session_state
    for k in KEYS:
        ss["f_" + k] = str(d.get(k, "") or "")
    items = d.get("items") or []
    ss["n_items"] = max(1, min(len(items), MAXI))
    for i in range(MAXI):
        it = items[i] if i < len(items) else {}
        ss[f"f_ipk_{i}"] = str(it.get("packages", "") or "")
        ss[f"f_ipack_{i}"] = str(it.get("packing", "") or "")
        ss[f"f_idesc_{i}"] = str(it.get("descr", "") or "")
    ss["f_ftype"] = d.get("ftype") if d.get("ftype") in ("TBB", "To Pay", "Paid") else "TBB"
    ss["f_weight"] = wtxt(d, "weight")
    ss["f_sign"] = bool(d.get("sign", True))
    gm = gst_master()
    ss["f_cnor_gst"] = d.get("consignor_gst") or gm.get(_pkey(d.get("consignor")), "")
    ss["f_cnee_gst"] = d.get("consignee_gst") or gm.get(_pkey(d.get("consignee")), "")
    ss["f_po"] = d.get("po_no", "")
    ss["f_cnor_addr"] = d.get("consignor_addr", ""); ss["f_cnee_addr"] = d.get("consignee_addr", "")
    ss["f_gst_by"] = d.get("gst_by") if d.get("gst_by") in GST_BY else "Transporter"
    ss["f_rate"] = str(d.get("rate", "") or "")
    ss["f_runit"] = d.get("runit") if d.get("runit") in RATE_UNITS else "MT"
    try:
        ss["f_date"] = dt.date.fromisoformat(str(d.get("date")))
    except ValueError:
        ss["f_date"] = dt.date.today()
    ss["edit_lr"] = d["lr_no"]
    ss["page"] = "Naya LR"

def _lr_rate_cb():
    """LR form: Rate ya unit badla to Freight = Weight x Rate."""
    ss = st.session_state
    w, wu = parse_wt(ss.get("f_weight", ""))
    a = rate_amount(f"{w} {wu}" if w else "", ss.get("f_rate"), ss.get("f_runit"))
    if a is not None:
        ss["f_freight"] = f"{a:.2f}".rstrip("0").rstrip(".")

@st.fragment
def _party_block():
    """Consignor/Consignee aur From/To: dropdown chunne par sirf ye hissa dobara chalta hai - jaldi select hota hai."""
    for who, gk in (("consignor", "f_cnor_gst"), ("consignee", "f_cnee_gst")):
        st.selectbox(f"📋 Saved {who} chunein", party_names(), index=None, key="pick_" + who,
                     placeholder="Naam type karke dhoondhein, ya neeche naya naam likhein",
                     on_change=_party_pick_cb, args=(who,))
        n1, n2 = st.columns([2, 1])
        n1.text_input(who.capitalize(), key="f_" + who, on_change=_party_gst_cb, args=(who,))
        n2.text_input(f"{who.capitalize()} GSTIN", key=gk, on_change=_gst_upper_cb, args=(gk,),
                      placeholder="ek baar daalne par yaad rahega")
        g = str(st.session_state.get(gk, "")).strip()
        if g and not GSTIN_RE.match(g):
            n2.caption("⚠️ GSTIN sahi nahi lag raha (15 akshar, jaise 27AAACJ7097D1ZQ)")
        st.text_input(f"{who.capitalize()} - Address / Shehar", key="f_cnor_addr" if who == "consignor" else "f_cnee_addr",
                      placeholder="jaise Kolhapur (LR ki doosri line par chhapega, yaad rahega)")
    c1, c2 = st.columns(2)
    _pl = place_names()
    for col_, k, lab in ((c1, "frm", "From"), (c2, "to", "To")):
        col_.selectbox(f"📋 {lab} chunein", _pl, index=None, key="pick_" + k,
                       placeholder="Jagah type karke dhoondhein", on_change=_place_pick_cb, args=(k,))
        col_.text_input(lab, key="f_" + k)
    _okp = all(str(st.session_state.get("f_" + _w) or "").strip() for _w in ("consignor", "consignee"))
    if not st.session_state.get("_pb_full") and st.session_state.get("_pb_okp") != _okp:
        st.session_state["_pb_okp"] = _okp
        st.rerun()   # dono party bhar gaye/khaali hue: poora page taaza (Save button chalu/band)
    st.session_state["_pb_okp"] = _okp

def reset_form():
    for _pick_clear_ in ("consignor", "consignee", "frm", "to"):
        st.session_state["pick_" + _pick_clear_] = None
    st.session_state["edit_lr"] = None
    st.session_state["n_items"] = 1
    for i in range(MAXI):
        for p in ("ipk", "ipack", "idesc"):
            st.session_state[f"f_{p}_{i}"] = ""
    for k in KEYS:
        st.session_state["f_" + k] = ""
    st.session_state["f_ftype"] = "TBB"
    st.session_state["f_cnor_gst"] = ""; st.session_state["f_cnee_gst"] = ""; st.session_state["f_po"] = ""
    st.session_state["f_cnor_addr"] = ""; st.session_state["f_cnee_addr"] = ""; st.session_state["f_gst_by"] = "Transporter"
    st.session_state["f_rate"] = ""; st.session_state["f_runit"] = "MT"
    st.session_state["spoken"] = ""
    st.session_state["last_audio"] = None
    # mic recording aur upload ki hui file bhi hatao: naya key = naya khaali widget
    _g = st.session_state.get("audio_gen", 0)
    for _k in (f"mic_{_g}", f"upl_{_g}"):
        st.session_state.pop(_k, None)
    st.session_state["audio_gen"] = _g + 1

# ---------- BILL / INVOICE (har LR ka ek bill, GST invoice format) ----------
GST_STATES = {"01": "Jammu & Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh", "05": "Uttarakhand",
    "06": "Haryana", "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh", "10": "Bihar", "11": "Sikkim",
    "12": "Arunachal Pradesh", "13": "Nagaland", "14": "Manipur", "15": "Mizoram", "16": "Tripura", "17": "Meghalaya",
    "18": "Assam", "19": "West Bengal", "20": "Jharkhand", "21": "Odisha", "22": "Chhattisgarh", "23": "Madhya Pradesh",
    "24": "Gujarat", "26": "Dadra & Nagar Haveli and Daman & Diu", "27": "Maharashtra", "29": "Karnataka", "30": "Goa",
    "31": "Lakshadweep", "32": "Kerala", "33": "Tamil Nadu", "34": "Puducherry", "35": "Andaman & Nicobar Islands",
    "36": "Telangana", "37": "Andhra Pradesh", "38": "Ladakh", "97": "Other Territory"}
TAX_OPTS = {   # GST: RCM 5% ki table dikhe (total mein nahi judta) | Non GST: tax ka kuch nahi chhapta
    "RCM5": "GST (RCM 5%)",
    "NONE": "Non GST",
}

def tax_mode(v):
    """Purane bill/party mein 5%/12%/18% wala option tha - ab GST matlab RCM 5%."""
    v = str(v or "")
    return "RCM5" if v.startswith(("RCM", "FCM")) else "NONE"
TAX_RATE = {"NONE": 0, "RCM5": 5, "FCM5": 5, "FCM12": 12, "FCM18": 18}

def state_of(gstin, fallback=""):
    """GSTIN ke pehle 2 ank se state code. Na ho to fallback code."""
    g = str(gstin or "").strip()
    code = g[:2] if len(g) >= 2 and g[:2].isdigit() else str(fallback or "")
    return code, GST_STATES.get(code, "")

def inr(x):
    """Indian style: 1,23,456.00"""
    v = round(float(x or 0) + 1e-9, 2)
    neg = v < 0; v = abs(v)
    whole, dec = f"{v:.2f}".split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        head = ",".join([head[max(0, i - 2):i] for i in range(len(head), 0, -2)][::-1])
        whole = head + "," + tail
    return ("-" if neg else "") + whole + "." + dec

def bill_net(b):
    """Bill ka asli total (advance ghatakar)."""
    return F.bill_total(b.get("lines") or [])[2]

def tax_calc(b):
    """(rate, igst?, taxable, total tax, bill total). GST RCM par sirf jaankari ke liye hai, total mein nahi judta."""
    rate = TAX_RATE.get(tax_mode(b.get("tax")), 0)
    taxable, _adv, net = F.bill_total(b.get("lines") or [])
    comp = state_of(cfg("GSTIN"), "27")[0] or "27"
    return rate, (b.get("buyer_state") or comp) != comp, taxable, round(taxable * rate / 100, 2), net

def fmt_d(x):
    try:
        return dt.date.fromisoformat(str(x)).strftime("%d-%b-%y")
    except ValueError:
        return str(x or "")

# ---- chhoti key-value jagah (online: Supabase special row, laptop: settings) ----
def kv_get(key):
    sb = _sb()
    if sb:
        import requests
        r = requests.get(sb[0] + f"/rest/v1/{_tbl()}?select=data&lr_no=eq.{key}", headers=sb[1], timeout=20)
        _chk(r)
        rows = r.json()
        return rows[0]["data"] if rows else ""
    with db() as c:
        r = c.execute("select v from settings where k=?", (key,)).fetchone()
    return r[0] if r and r[0] else ""

def kv_set(key, val):
    sb = _sb()
    if sb:
        import requests
        h = dict(sb[1]); h["Prefer"] = "resolution=merge-duplicates"
        r = requests.post(sb[0] + f"/rest/v1/{_tbl()}?on_conflict=lr_no", headers=h, timeout=20,
                          json={"lr_no": key, "data": val, "updated": "2000-01-01T00:00:00Z"})
        _chk(r)
        return
    with db() as c:
        c.execute("insert or replace into settings values(?,?)", (key, val))

PARTY_KEY = "__BILL_PARTIES__"
def bill_parties():
    try:
        return json.loads(kv_get(PARTY_KEY) or "{}")
    except Exception:
        return {}

def bill_party_save(name, addr, gstin, state, tax):
    if not str(name).strip():
        return
    p = bill_parties()
    rec = dict(p.get(_pkey(name), {}))
    rec.update({"name": str(name).strip(), "addr": addr, "gstin": str(gstin).strip().upper(), "state": state, "tax": tax})
    p[_pkey(name)] = rec
    kv_set(PARTY_KEY, json.dumps(p, ensure_ascii=False)); party_names.clear(); place_names.clear()

def bill_party_delete(name):
    p = bill_parties()
    if p.pop(_pkey(name), None) is not None:
        kv_set(PARTY_KEY, json.dumps(p, ensure_ascii=False)); party_names.clear(); place_names.clear()

def bill_numbers(skip_lr=None, rows=None):
    out = {}
    try:
        for x in (rows if rows is not None else lr_all(True)):
            b = x.get("bill") or {}
            if b.get("inv_no") and _norm_no(x["lr_no"]) != _norm_no(skip_lr):
                out[_norm_no(b["inv_no"])] = x["lr_no"]
    except Exception:
        pass
    return out

def next_bill_no():
    pre = cfg("BILL_PREFIX", "INV/")
    try:
        start = int(cfg("BILL_START", "1") or 1)
    except ValueError:
        start = 1
    best = None   # sabse bada (aakhri) bill number - prefix chahe jo ho
    for k in bill_numbers():
        m = re.search(r"(\d+)$", k)
        if m and (best is None or int(m.group(1)) > best[0]):
            best = (int(m.group(1)), k[:m.start()], len(m.group(1)))
    if best is None or best[0] < start:
        return f"{pre}{start}"
    n, p, w = best   # jaise aakhri 234 tha to 235 (aage ke 0 bhi wahi rahenge: 009 -> 010)
    return f"{p}{str(n + 1).zfill(w)}"

def lr_line(d):
    """Ek LR se bill ki ek line (Akshay Transport ke invoice ke khane)."""
    goods = ", ".join(dict.fromkeys(it.get("descr") or it.get("packing") or "" for it in (d.get("items") or []))).strip(", ")
    return {"lr_no": str(d.get("lr_no", "")), "lr_date": str(d.get("date", "")), "part": goods, "plr": str(d.get("lr_no", "")),
            "truck": str(d.get("truck", "") or "").upper(), "frm": d.get("frm", ""), "to": d.get("to", ""), "qty": wtxt(d),
            "rate": str(d.get("rate", "") or ""), "runit": d.get("runit") if d.get("runit") in RATE_UNITS else "MT",
            "freight": str(d.get("freight", "") or ""), "adv": str(d.get("advance", "") or ""), "kata": str(d.get("kata", "") or ""),
            "loading": str(d.get("loading", "") or ""), "other_lab": "", "other": ""}

RATE_UNITS = {"MT": "Per MT", "KG": "Per KG", "FIXED": "Fixed"}

def r_half(x):
    """Poore rupaye mein: 51041.50 -> 51042 (jaise invoice par)."""
    from decimal import Decimal, ROUND_HALF_UP
    return float(Decimal(str(round(x, 4))).quantize(Decimal("1"), rounding=ROUND_HALF_UP))

def rate_amount(qty, rate, unit):
    """Quantity x Rate (MT/KG badal kar). Fixed ho to rate hi amount. Na bane to None."""
    r = num(rate)
    if not r:
        return None
    unit = str(unit or "").upper()
    if unit == "FIXED":
        return r_half(r)
    m = re.match(r"\s*([\d,]*\.?\d+)\s*([A-Za-z]*)", str(qty or ""))
    if not m:
        return None
    q = float(m.group(1).replace(",", "")); qu = m.group(2).upper()
    if qu == "MT" and unit == "KG":
        q *= 1000
    elif qu == "KG" and unit == "MT":
        q /= 1000
    return r_half(q * r)

def make_bill_pdf(d, b):
    rate, igst, taxable, tax, net = tax_calc(b)
    note = ""
    if rate:
        t = f"IGST {rate}%: Rs. {F.rs(tax)}" if igst else f"CGST {rate / 2:g}%: Rs. {F.rs(tax / 2)} + SGST {rate / 2:g}%: Rs. {F.rs(tax - round(tax / 2, 2))}"
        note = f"GST payable by recipient under Reverse Charge (RCM) on Rs. {F.rs(taxable)}  -  {t}"
    try:
        mat = qr_matrix(bill_qr_payload(d, b))
    except Exception:
        mat = None
    copies = [x.strip().upper() for x in cfg("BILL_COPIES").split(",") if x.strip()] or [""]
    return F.bill_pdf(b, company(), copies, mat, note)

# ---- Bill ka QR: scan karne par yahi bill khulta hai (LR wale QR jaisa) ----
_BF = ["inv_no", "inv_date", "buyer", "buyer_addr", "buyer_gstin", "buyer_state", "tax", "remarks"]
_LF = ["lr_no", "lr_date", "part", "plr", "truck", "frm", "to", "qty", "rate", "runit", "freight", "adv", "kata", "loading", "other_lab", "other"]

def bill_token(d, b):
    raw = json.dumps([d.get("lr_no", ""), [b.get(k, "") for k in _BF], 1 if b.get("sign", True) else 0,
                      [[x.get(k, "") for k in _LF] for x in b.get("lines") or []]], ensure_ascii=False, separators=(",", ":")).encode()
    co = zlib.compressobj(9, zlib.DEFLATED, -15); comp = co.compress(raw) + co.flush()
    sig = hmac.new(_qr_secret() + b"/bill", comp, hashlib.sha256).digest()[:6]
    return base64.urlsafe_b64encode(sig + comp).decode().rstrip("=")

def bill_from_token(tok):
    raw = base64.urlsafe_b64decode(tok + "=" * (-len(tok) % 4)); sig, comp = raw[:6], raw[6:]
    if not hmac.compare_digest(sig, hmac.new(_qr_secret() + b"/bill", comp, hashlib.sha256).digest()[:6]):
        raise ValueError("signature galat")
    no, vals, sign, ls = json.loads(zlib.decompressobj(-15).decompress(comp, 40000).decode())
    b = dict(zip(_BF, vals)); b["sign"] = bool(sign); b["lines"] = [dict(zip(_LF, x)) for x in ls]
    return {"lr_no": no}, b

def bill_qr_payload(d, b):
    """APP_URL ho to bill kholne ka link, warna bill + bank ki details ka text."""
    base = str(cfg("APP_URL")).strip().rstrip("/")
    if base:
        url = (base if base.startswith("http") else "https://" + base) + "/?bill=" + bill_token(d, b)
        if len(url) <= 700:   # isse lamba link ho to QR saaf scan nahi hota
            return url
    lrs = [x.get("lr_no", "") for x in b.get("lines") or []]
    rows = [("Invoice", b.get("inv_no")), ("Date", F.dmy(b.get("inv_date"), "-")), ("Party", b.get("buyer")),
            ("LR", "Bina LR" if any(str(x).startswith(NOLR_PRE) for x in lrs) else ", ".join(lrs) if len(lrs) <= 5 else f"{lrs[0]} ... {lrs[-1]} ({len(lrs)} LR)"), ("Amount", "Rs " + F.rs(bill_net(b))),
            ("From", cfg("COMPANY_NAME")), ("Bank", cfg("BANK_NAME")), ("A/c", cfg("BANK_AC")), ("IFSC", cfg("BANK_IFSC"))]
    return "\n".join(f"{k}: {v}" for k, v in rows if v)

def bill_pdf_name(d, b):
    s = re.sub(r"[^A-Za-z0-9 ._-]+", " ", f"Bill {b.get('inv_no', '')} {b.get('buyer', '')}" + (f" LR {d.get('lr_no', '')}" if lr_show(d.get("lr_no")) else ""))
    return re.sub(r"\s+", "_", s.strip())[:120] + ".pdf"

def save_bill_print_cb(d, b):
    if save_bill(d, b):
        st.session_state["do_print_bill"] = True

def save_bill(d, b, auto=False):
    """Bill ko usi LR ke saath save karta hai, aur party ke details yaad rakhta hai."""
    ss = st.session_state
    if not str(b.get("inv_no", "")).strip():
        ss["bmsg"] = ("error", "Invoice No zaroori hai."); return False
    if not str(b.get("buyer", "")).strip():
        ss["bmsg"] = ("error", "Party (M/s.) ka naam zaroori hai."); return False
    used = bill_numbers(skip_lr=d["lr_no"])
    if _norm_no(b["inv_no"]) in used:
        ss["bmsg"] = ("error", f"Invoice No {b['inv_no']} pehle se LR {used[_norm_no(b['inv_no'])]} ke bill mein hai. Bill save nahi hua.")
        return False
    try:
        lrs = [x for x in (b.get("lrs") or [d["lr_no"]]) if x]
        prev = ((lr_get(d["lr_no"]) or {}).get("bill") or {}).get("lrs") or []
        for o in lrs[1:]:   # pakka karo ki ye LR kisi aur bill mein na ho
            od = lr_get(o) or {}
            bi = od.get("billed_in") or {}
            if od.get("bill") or (bi and _norm_no(bi.get("lr")) != _norm_no(d["lr_no"])):
                ss["bmsg"] = ("error", f"LR {o} pehle se doosre bill ({(od.get('bill') or bi).get('inv_no')}) mein hai. Bill save nahi hua.")
                return False
        nd = dict(d); nd["bill"] = b; nd["billed_in"] = None
        lr_save(nd)
        for o in lrs[1:]:
            od = lr_get(o)
            if od:
                od = dict(od); od["billed_in"] = {"inv_no": b["inv_no"], "lr": d["lr_no"]}; lr_save(od)
        for o in prev:   # bill se hatai gayi LR ka link hatao
            if o not in lrs and _norm_no(o) != _norm_no(d["lr_no"]):
                od = lr_get(o)
                if od and od.get("billed_in"):
                    od = dict(od); od["billed_in"] = None; lr_save(od)
        bill_party_save(b["buyer"], b.get("buyer_addr", ""), b.get("buyer_gstin", ""), b.get("buyer_state", ""), b.get("tax", "NONE"))
        ss["bmsg"] = ("success", f"Bill {b['inv_no']} " + ("(bina LR)" if is_nolr(d) else f"(LR {', '.join(lrs)})") + " save ho gaya.")
        if is_nolr(d):
            ss["_nolr_next"] = d["lr_no"]; ss.pop("b_nolr_new", None)
        return True
    except Exception as e:
        ss["bmsg"] = ("error", f"Bill save nahi hua: {e}")
        return False

def open_bill_cb(lr_no):
    bi = (lr_get(lr_no) or {}).get("billed_in") or {}
    if bi.get("lr"):
        lr_no = bi["lr"]   # ye LR kisi aur LR ke bill mein hai - wahi bill kholo
    st.session_state["bill_lr"] = lr_no
    st.session_state["b_for"] = None
    st.session_state["page"] = "🧾 Bill"

def bill_from_form_cb(d):
    """Naya LR page se: LR save karke uska bill kholo."""
    ss = st.session_state
    if not (_norm_no(d.get("lr_no")) in lr_numbers() and _norm_no(ss.get("edit_lr")) == _norm_no(d.get("lr_no"))):
        if not save_current(d):
            return
    open_bill_cb(d["lr_no"])

def _fill_party():
    """Party ka naam badla to uske yaad rakhe hue address/GSTIN/tax bhar do."""
    ss = st.session_state
    p = bill_parties().get(_pkey(ss.get("b_buyer", "")))
    if p:
        ss["b_buyer"] = p.get("name") or ss["b_buyer"]
        ss["b_buyer_addr"] = p.get("addr") or p.get("lr_addr", ""); ss["b_buyer_gstin"] = p.get("gstin", "")
        if p.get("state") in GST_STATES:
            ss["b_buyer_state"] = p["state"]
        if p.get("tax"):
            ss["b_tax"] = tax_mode(p["tax"])

def _lr_party_into(d, who):
    """LR mein likha GSTIN / address bill mein (GSTIN se state bhi)."""
    ss = st.session_state
    g = str(d.get(who + "_gst") or "").strip().upper()
    if g:
        ss["b_buyer_gstin"] = g
        if state_of(g)[0] in GST_STATES:
            ss["b_buyer_state"] = state_of(g)[0]
    if not ss.get("b_buyer_addr"):
        ss["b_buyer_addr"] = d.get(who + "_addr", "") or ""

def _bill_to_cb(d):
    ss = st.session_state
    ch = ss.get("b_bill_to")
    if ch in ("Consignor", "Consignee"):
        ss["b_buyer"] = d.get(ch.lower(), "")
        ss["b_buyer_addr"] = ss["b_buyer_gstin"] = ""
        _fill_party(); _lr_party_into(d, ch.lower())
    else:   # teesri party: naam khud likhein (ya saved party chunein)
        ss["b_buyer"] = ss["b_buyer_addr"] = ss["b_buyer_gstin"] = ""

def _buyer_pick_cb():
    ss = st.session_state
    if ss.get("b_buyer_pick"):
        ss["b_buyer"] = ss["b_buyer_pick"]; ss["b_buyer_addr"] = ss["b_buyer_gstin"] = ""
        ss["b_bill_to"] = "Doosri party"; _fill_party()
    ss["b_buyer_pick"] = None

def _set_line_state(x):
    ss = st.session_state; k = str(x.get("lr_no", ""))
    for f in _LF[2:]:
        ss[f"bl_{f}_{k}"] = str(x.get(f, "") or "")
    if ss[f"bl_runit_{k}"] not in RATE_UNITS:
        ss[f"bl_runit_{k}"] = "MT"
    try:
        ss[f"bl_lr_date_{k}"] = dt.date.fromisoformat(str(x.get("lr_date")))
    except ValueError:
        ss[f"bl_lr_date_{k}"] = dt.date.today()

def _rate_cb(k):
    """Weight / Rate badla to Freight apne aap: Weight x Rate."""
    ss = st.session_state
    q, qu = parse_wt(ss.get(f"bl_qty_{k}", ""))
    ss[f"bl_qty_{k}"] = q
    a = rate_amount(q, ss.get(f"bl_rate_{k}"), ss.get(f"bl_runit_{k}"))
    if a is not None:
        ss[f"bl_freight_{k}"] = f"{a:.0f}"

def _load_bill_state(d):
    ss = st.session_state
    for k_ in [k_ for k_ in list(ss.keys()) if str(k_).startswith("bl_")]:
        del ss[k_]   # pichhle bill ki lines saaf
    b = {"inv_no": next_bill_no() if not d.get("bill") else "", "bill_to": "Consignor", "buyer": d.get("consignor", ""), "lines": [lr_line(d)]}
    b.update(d.get("bill") or {})
    for k in ("inv_no", "bill_to", "buyer", "buyer_addr", "buyer_gstin", "remarks"):
        ss["b_" + k] = str(b.get(k, "") or "")
    try:
        ss["b_inv_date"] = dt.date.fromisoformat(str(b.get("inv_date")))
    except ValueError:
        ss["b_inv_date"] = dt.date.today()
    ss["b_sign"] = bool(b.get("sign", True))
    if ss["b_bill_to"] not in ("Consignor", "Consignee", "Doosri party"):
        ss["b_bill_to"] = "Consignor"
    if is_nolr(d):   # bina LR ka bill: party khud likhein
        ss["b_bill_to"] = "Doosri party"
    ss["b_buyer_state"] = b.get("buyer_state") if b.get("buyer_state") in GST_STATES else (state_of(cfg("GSTIN"), "27")[0] or "27")
    ss["b_tax"] = tax_mode(b.get("tax"))
    ss["b_more"] = [str(x.get("lr_no")) for x in b["lines"][1:] if x.get("lr_no")]
    for x in b["lines"]:
        _set_line_state(x)
    if is_nolr(d):   # bina LR: P.L.R No. mein andar wala number na dikhe
        ss[f"bl_plr_{d['lr_no']}"] = ss.get(f"bl_plr_{d['lr_no']}", "") if d.get("bill") else ""
    if not d.get("bill") and not is_nolr(d):   # naya bill: party master se details, GSTIN/address LR se
        _fill_party(); _lr_party_into(d, "consignor")
    ss["b_for"] = d["lr_no"]

def _gst_state_cb():
    ss = st.session_state
    g = re.sub(r"\s+", "", str(ss.get("b_buyer_gstin", ""))).upper()
    ss["b_buyer_gstin"] = g
    if state_of(g)[0] in GST_STATES:
        ss["b_buyer_state"] = state_of(g)[0]

B_MODE_LR, B_MODE_NOLR = "🚚 LR se bill", "📝 Bina LR ka bill (sirf Invoice)"

def _nolr_new_cb():
    st.session_state["b_nolr_new"] = NOLR_PRE + dt.datetime.now().strftime("%Y%m%d%H%M%S%f")
    st.session_state["b_nolr_pick"] = "__new__"; st.session_state["b_for"] = None

def _nolr_pick(nl):
    """Bina LR ka bill: naya ya pehle bana hua chunein."""
    ss = st.session_state
    opts = ["__new__"] + sorted(nl, key=lambda k: str((nl[k].get("bill") or {}).get("inv_date", "")), reverse=True)
    if ss.get("_nolr_next") in opts:   # abhi save hua bill hi chuna rahe
        ss["b_nolr_pick"] = ss.pop("_nolr_next")
    if ss.get("b_nolr_pick") not in opts:
        ss["b_nolr_pick"] = "__new__"
    if ss["b_nolr_pick"] == "__new__" and not ss.get("b_nolr_new"):
        ss["b_nolr_new"] = NOLR_PRE + dt.datetime.now().strftime("%Y%m%d%H%M%S%f")
    def _lb(k):
        if k == "__new__":
            return "➕ Naya bill (bina LR)"
        b_ = nl[k].get("bill") or {}
        return f"{b_.get('inv_no', '')} | {b_.get('buyer', '')} | {b_.get('inv_date', '')}"
    c1, c2 = st.columns([3, 1])
    c1.selectbox("Kaunsa bill?", opts, key="b_nolr_pick", format_func=_lb)
    c2.button("➕ Naya", use_container_width=True, on_click=_nolr_new_cb, key="b_nolr_newbtn")
    k = ss["b_nolr_pick"]
    if k != "__new__":
        return nl[k]
    d = {kk: "" for kk in KEYS}
    d.update({"lr_no": ss["b_nolr_new"], "no_lr": True, "items": [], "date": str(dt.date.today()), "sign": True})
    return d

def bill_page():
    ss = st.session_state
    try:
        rows_all = lr_all(True)
    except Exception as e:
        st.error(f"Saved LR nahi mil paye: {e}"); return
    nl = {r["lr_no"]: r for r in rows_all if is_nolr(r)}
    if ss.get("bill_lr") in nl:   # Saved Bills se bina LR wala bill khola
        ss["b_mode"] = B_MODE_NOLR; ss["b_nolr_pick"] = ss["bill_lr"]; ss["bill_lr"] = None; ss["b_for"] = None
    st.radio("Bill kaise banayein?", [B_MODE_LR, B_MODE_NOLR], key="b_mode", horizontal=True,
             help="Kuch party ko LR nahi chahiye, sirf invoice - unke liye 'Bina LR ka bill' chunein.")
    nolr = ss.get("b_mode") == B_MODE_NOLR
    if nolr:
        rows = [_nolr_pick(nl)]; ss["bill_lr"] = None
    else:
        rows = [r for r in rows_all if not is_nolr(r)]
    if not rows:
        st.info("Pehle LR save karein, phir uska invoice yahan banega. Bina LR ka bill banana ho to upar '📝 Bina LR ka bill' chunein."); return
    nos = [r["lr_no"] for r in rows]
    want = ss.get("bill_lr")
    if want in nos:
        ss["b_pick"] = want; ss["bill_lr"] = None
    if nolr or ss.get("b_pick") not in nos:
        ss["b_pick"] = nos[0]
    byno = {r["lr_no"]: r for r in rows}
    if not nolr:
      st.selectbox("Kis LR ka invoice?", nos, key="b_pick",
                 format_func=lambda n: f"{n} | {byno[n]['truck']} | {byno[n]['consignor']} → {byno[n]['consignee']} | Rs {byno[n]['freight']}"
                                       + ("  ✅ Bill: " + str(byno[n]['bill'].get('inv_no')) if byno[n].get('bill') else "")
                                       + ("  🔗 Bill: " + str(byno[n]['billed_in'].get('inv_no')) if byno[n].get('billed_in') else ""))
    d = byno[ss["b_pick"]]
    bi = d.get("billed_in") or {}
    if bi.get("lr") in byno:
        st.info(f"LR {d['lr_no']} pehle se bill {bi.get('inv_no')} mein hai (LR {bi['lr']} ke saath).")
        st.button(f"🧾 Bill {bi.get('inv_no')} kholein", type="primary", on_click=open_bill_cb, args=(bi["lr"],))
        return
    if ss.get("b_for") != d["lr_no"] or f"bl_qty_{d['lr_no']}" not in ss:
        _load_bill_state(d)
    if d.get("bill"):
        st.caption(f"Is LR ka bill {d['bill'].get('inv_no')} pehle se bana hai - badlaav karke dobara save/download kar sakte hain.")
    # kai LR ka ek bill: wahi LR jinka apna bill nahi hai aur jo kisi aur bill mein nahi judi
    def _free(r):
        if r["lr_no"] == d["lr_no"] or r.get("bill"):
            return False
        bi_ = r.get("billed_in") or {}
        return not bi_ or _norm_no(bi_.get("lr")) == _norm_no(d["lr_no"])
    free = [r["lr_no"] for r in rows if _free(r)]
    ss["b_more"] = [x for x in ss.get("b_more", []) if x in free] if not nolr else []
    if not nolr:
      st.multiselect("➕ Is bill mein aur LR jodein (ek se zyada LR ka ek bill)", free, key="b_more",
                   format_func=lambda n: f"{n} | {fmt_d(byno[n]['date'])} | {byno[n]['truck']} | {byno[n]['consignor']} → {byno[n]['consignee']} | Rs {byno[n]['freight']}")
    lrs = [d["lr_no"]] + list(ss.get("b_more", []))
    for k in lrs:
        if f"bl_qty_{k}" not in ss:
            _set_line_state(lr_line(byno[k]))

    c1, c2 = st.columns(2)
    c1.text_input("Bill No.", key="b_inv_no")
    c2.date_input("Bill Date", key="b_inv_date", format="DD-MM-YYYY")
    used = bill_numbers(skip_lr=d["lr_no"], rows=rows)
    if _norm_no(ss["b_inv_no"]) in used:
        st.warning(f"⚠️ Bill No {ss['b_inv_no']} pehle se LR {used[_norm_no(ss['b_inv_no'])]} ke bill mein hai! Doosra number daalein.")

    st.markdown("**M/s. (Bill kiske naam)**")
    if nolr:
        ss["b_bill_to"] = "Doosri party"
    else:
        st.radio("Bill kiske naam?", ["Consignor", "Consignee", "Doosri party"], key="b_bill_to", horizontal=True,
                 format_func=lambda o: "Teesri party (naam likhein)" if o == "Doosri party" else o,
                 on_change=_bill_to_cb, args=(d,), label_visibility="collapsed")
    st.selectbox("📋 Saved party chunein", party_names(), index=None, key="b_buyer_pick", placeholder="Naam type karke dhoondhein", on_change=_buyer_pick_cb)
    st.text_input("Party ka naam", key="b_buyer", on_change=_fill_party)
    st.text_area("Address (max 3 line)", key="b_buyer_addr", height=80)
    g1, g2 = st.columns(2)
    g1.text_input("GST No.", key="b_buyer_gstin", on_change=_gst_state_cb, placeholder="na ho to khaali")
    g2.selectbox("State", list(GST_STATES), key="b_buyer_state", format_func=lambda k: f"{GST_STATES[k]} ({k})")

    st.markdown("**Bill ki line** (jo kaam / maal ka bill hai wo likhein)" if nolr else f"**Bill ki lines** ({len(lrs)} LR) - LR se apne aap bhari hain")
    for i, k in enumerate(lrs):
        with st.expander(f"{i + 1}. " + ("Line" if nolr else f"LR {k}") + f" | {ss.get(f'bl_truck_{k}', '')} | Rs {ss.get(f'bl_freight_{k}', '')}", expanded=len(lrs) <= 3):
            a, b_, c = st.columns(3)
            a.date_input("LR Date", key=f"bl_lr_date_{k}", format="DD-MM-YYYY")
            b_.text_input("Particulars", key=f"bl_part_{k}"); c.text_input("P.L.R No.", key=f"bl_plr_{k}")
            a.text_input("Vehicle No.", key=f"bl_truck_{k}"); b_.text_input("From", key=f"bl_frm_{k}"); c.text_input("To", key=f"bl_to_{k}")
            a.text_input("Weight", key=f"bl_qty_{k}", on_change=_rate_cb, args=(k,), placeholder="27.590 MT")
            b_.text_input("Rate Rs.", key=f"bl_rate_{k}", on_change=_rate_cb, args=(k,), help="Rate daalte hi Freight apne aap ban jaata hai (Weight x Rate, poore rupaye mein).")
            c.selectbox("Rate kis par", list(RATE_UNITS), key=f"bl_runit_{k}", format_func=RATE_UNITS.get, on_change=_rate_cb, args=(k,))
            a.text_input("Freight Rs.", key=f"bl_freight_{k}"); b_.text_input("Advance Rs.", key=f"bl_adv_{k}")
            c.text_input("Kata Rs.", key=f"bl_kata_{k}", placeholder="jaise 300")
            a.text_input("Loading Rs.", key=f"bl_loading_{k}"); b_.text_input("Doosra charge - naam", key=f"bl_other_lab_{k}", placeholder="jaise Halting")
            c.text_input("Doosra charge Rs.", key=f"bl_other_{k}")
    st.text_input("Remarks (bill par chhapega, na ho to khaali)", key="b_remarks")
    st.radio("GST", list(TAX_OPTS), key="b_tax", format_func=lambda k: TAX_OPTS[k], horizontal=True,
             help="GST: bill par RCM 5% ki line chhapegi (total mein nahi judta). Non GST: tax ka kuch nahi chhapega.")
    st.checkbox("✍️ Digital signature lagayein", key="b_sign")

    b = {k: ss["b_" + k] for k in ("bill_to", "buyer", "buyer_addr", "buyer_gstin", "buyer_state", "tax", "sign", "remarks")}
    b["inv_no"] = str(ss["b_inv_no"]).strip(); b["inv_date"] = str(ss["b_inv_date"])
    b["lines"] = [dict({"lr_no": k}, **{f: str(ss.get(f"bl_{f}_{k}", "") or "").strip() for f in _LF[1:]}) for k in lrs]
    b["lrs"] = lrs
    b["vehicle"] = ", ".join(dict.fromkeys(x["truck"] for x in b["lines"] if x["truck"]))
    gross, adv, net = F.bill_total(b["lines"])
    rate, igst, taxable, tax, _n = tax_calc(b)
    msg = f"Freight + charges: Rs {F.rs(gross)}  |  Advance: Rs {F.rs(adv)}  |  **Bill Total: Rs {F.rs(net)}**"
    if rate:
        msg += f"  |  {'IGST' if igst else 'CGST+SGST'} {rate}%: Rs {F.rs(tax)} (RCM - total mein nahi juda)"
    st.write(msg)

    pdf = make_bill_pdf(d, b)
    k1, k2 = st.columns(2)
    k1.button("💾 Save + 🧾 Bill PDF", use_container_width=True, type="primary", key='dfr1420', on_click=_defer_cb, args=('dfr1420',))
    _run_defer('dfr1420', save_bill, (d, b, True), dl=(pdf, bill_pdf_name(d, b)))
    k2.button("💾 Save + 🖨️ Print", use_container_width=True, key='dfr1422', on_click=_defer_cb, args=('dfr1422',))
    _run_defer('dfr1422', save_bill_print_cb, (d, b))
    if ss.pop("do_print_bill", False):
        st.caption("Bill save ho gaya. Print window na khule (mobile par) to ye button dabayein:")
        print_button(pdf, "🖨️ Bill Print karein", "pbill", auto=True)
    if "bmsg" in ss:
        kind, txt = ss.pop("bmsg")
        getattr(st, kind)(txt)
    with st.expander("👁️ Bill ka preview", expanded=True):
        png = pdf_to_png(pdf)
        if png:
            st.image(png, use_container_width=True)
        else:
            st.caption("Preview nahi bana.")

# ---------- TRUCK REPORT: ek truck mein jitni LR ka maal hai ----------
def truck_rows():
    """Software ki LR + register mein haath se jodi LR."""
    out = [r for r in lr_all() if truck_key(r.get("truck"))]
    seen = {_norm_no(r["lr_no"]) for r in lr_all()}
    for m in reg_manual():
        if truck_key(m.get("truck")) and _norm_no(m.get("lr_no")) not in seen:
            out.append(dict(m, items=[{"packages": "", "packing": "", "descr": "(register entry)"}], weight="", packages=""))
    def k(r):
        return (_lr_date(r) or dt.date.min, (0, int(r["lr_no"]), "") if str(r["lr_no"]).isdigit() else (1, 0, str(r["lr_no"])))
    return sorted(out, key=k)

def truck_xlsx(truck, period, rows):
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    from openpyxl.utils import get_column_letter as CL
    wb = Workbook(); ws = wb.active; ws.title = "Truck Report"
    thin = Side(style="thin", color="9E9E9E"); box = Border(left=thin, right=thin, top=thin, bottom=thin)
    heads = ["SR", "LR No.", "Date", "Consigner", "Consignee", "From", "To", "Goods", "Pkgs", "Weight (MT)", "Freight Type", "Freight", "Loading", "Kata", "Advance", "Balance"]
    widths = (5, 10, 12, 28, 28, 14, 14, 34, 9, 12, 11, 13, 11, 10, 12, 13); n = len(heads)
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[CL(i)].width = w
    for r, (t, z, col) in enumerate(((cfg("COMPANY_NAME").upper(), 18, "E53935"), (cfg("COMPANY_ADDRESS"), 10, "333333"),
                                     (f"TRUCK LOADING REPORT  -  {truck}   ({period})", 13, "0D47A1")), 1):
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=n)
        c = ws.cell(r, 1, t); c.font = Font(name="Arial", size=z, bold=r != 2, color=col); c.alignment = Alignment(horizontal="center", vertical="center")
        ws.row_dimensions[r].height = 26 if r != 2 else 16
    for i, h in enumerate(heads, 1):
        c = ws.cell(5, i, h); c.font = Font(name="Arial", size=10, bold=True, color="FFFFFF"); c.fill = PatternFill("solid", fgColor="E53935")
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True); c.border = box
    for i, r in enumerate(rows):
        x = 6 + i; t = F.truck_row(i + 1, r); w, u = F.wt_parts(r)
        vals = [i + 1, t[1], _lr_date(r), t[3], t[4], t[5], t[6], t[7], num(t[8]) or None,
                num(w) / (1000 if u.startswith("KG") else 1) or None, t[10], num(r.get("freight")), num(r.get("loading")), num(r.get("kata")), num(r.get("advance")), f"=L{x}+M{x}+N{x}-O{x}"]
        for k, v in enumerate(vals, 1):
            c = ws.cell(x, k, v); c.border = box; c.font = Font(name="Arial", size=10)
            c.alignment = Alignment(vertical="center", wrap_text=k in (4, 5, 6, 7, 8), horizontal="center" if k in (1, 2, 3, 9, 11) else None)
            c.number_format = {3: "dd-mm-yyyy", 10: "0.000"}.get(k, "#,##0.00" if k >= 12 else "General")
        _xl_wrap_row(ws, x, [(4, 28), (5, 28), (8, 34)])
    e = 5 + len(rows); t = e + 1
    ws.cell(t, 1, f"TOTAL ({len(rows)} LR)"); ws.merge_cells(start_row=t, start_column=1, end_row=t, end_column=8)
    for k in (9, 10, 12, 13, 14, 15, 16):
        ws.cell(t, k, f"=SUM({CL(k)}6:{CL(k)}{e})").number_format = "0.000" if k == 10 else "#,##0.00" if k >= 12 else "General"
    for k in range(1, n + 1):
        c = ws.cell(t, k); c.border = box; c.font = Font(name="Arial", size=10, bold=True); c.fill = PatternFill("solid", fgColor="FFEBEE")
    ws.freeze_panes = "A6"; ws.page_setup.orientation = "landscape"; ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1; ws.page_setup.fitToHeight = 0; ws.sheet_properties.pageSetUpPr.fitToPage = True
    buf = io.BytesIO(); wb.save(buf); return buf.getvalue()

def truck_page():
    ss = st.session_state
    st.subheader("🚛 Truck Report")
    st.caption("Truck number chunein - us truck mein jitni LR ka maal load hua hai, sab ek saath dikhega.")
    try:
        allr = truck_rows()
    except Exception as e:
        st.error(f"LR nahi mil paye: {e}"); return
    if not allr:
        st.info("Abhi kisi LR mein Lorry No. nahi hai. LR form mein Lorry No. daalkar save karein."); return
    names, last = {}, {}
    for r in allr:
        k = truck_key(r["truck"]); names[k] = str(r["truck"]).strip().upper(); last[k] = _lr_date(r) or dt.date.min
    opts = sorted(names, key=lambda k: (last[k], k), reverse=True)     # jo truck abhi load hua wo upar
    if ss.get("tr_pick") not in opts:
        ss["tr_pick"] = opts[0]
    tk = st.selectbox("Lorry / Truck No. (type karke dhoondhein, jaise 4201)", opts, key="tr_pick",
                      format_func=lambda k: f"{names[k]}  ({sum(1 for r in allr if truck_key(r['truck']) == k)} LR)")
    mine = [r for r in allr if truck_key(r["truck"]) == tk]
    mode = st.radio("Kaunsa samay?", ["Ek din ki loading", "Apni dates", "Shuru se ab tak"], horizontal=True, key="tr_mode")
    if mode == "Ek din ki loading":
        days = sorted({_lr_date(r) for r in mine if _lr_date(r)}, reverse=True)
        if not days:
            st.info("Is truck ki LR mein date nahi hai."); return
        if ss.get("tr_day") not in days:
            ss["tr_day"] = days[0]
        day = st.selectbox("Loading ki date", days, key="tr_day",
                           format_func=lambda x: f"{x.strftime('%d-%m-%Y')}  ({sum(1 for r in mine if _lr_date(r) == x)} LR)")
        rows = [r for r in mine if _lr_date(r) == day]; period = day.strftime("%d-%m-%Y")
    elif mode == "Apni dates":
        c1, c2 = st.columns(2)
        a = c1.date_input("Kab se", value=dt.date.today().replace(day=1), format="DD-MM-YYYY", key="tr_from")
        z = c2.date_input("Kab tak", value=dt.date.today(), format="DD-MM-YYYY", key="tr_to")
        rows = [r for r in mine if _lr_date(r) and a <= _lr_date(r) <= z]; period = f"{a.strftime('%d-%m-%Y')} se {z.strftime('%d-%m-%Y')}"
    else:
        rows = mine; period = "Shuru se ab tak"
    if not rows:
        st.info("Is samay mein is truck ki koi LR nahi hai."); return
    t = F.truck_total(rows)
    st.markdown(f"### {names[tk]}  ·  {period}")
    m = st.columns(4)
    m[0].metric("Kul LR", t["lr"]); m[1].metric("Packages", f"{t['pk']:g}"); m[2].metric("Kul weight", f"{t['mt']:.3f} MT"); m[3].metric("Freight", f"₹ {F.rs(t['freight'])}")
    m = st.columns(4)
    m[0].metric("Loading + Kata", f"₹ {F.rs(t['loading'] + t['kata'])}"); m[1].metric("Advance", f"₹ {F.rs(t['advance'])}"); m[2].metric("Balance", f"₹ {F.rs(t['balance'])}")
    m[3].metric("To Pay (party se lena)", f"₹ {F.rs(t['topay'])}")
    st.dataframe(pd.DataFrame([dict(zip(F.TRK_HEAD, F.truck_row(i, r))) for i, r in enumerate(rows, 1)]), hide_index=True, use_container_width=True)
    pdf = F.truck_pdf(names[tk], period, rows, company())
    fn = re.sub(r"[^A-Za-z0-9_-]+", "_", f"Truck_{names[tk]}_{period}")
    c1, c2, c3 = st.columns(3)
    c1.download_button("📄 PDF", pdf, file_name=fn + ".pdf", mime="application/pdf", type="primary", use_container_width=True)
    c2.download_button("📥 Excel", truck_xlsx(names[tk], period, rows), file_name=fn + ".xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", use_container_width=True)
    with c3:
        print_button(pdf, "🖨️ Print", "ptruck")

# ---------- PARTIES: naam, GSTIN, address ek baar - LR aur Bill dono mein apne aap ----------
def _pt_load_cb():
    ss = st.session_state
    k = ss.get("pt_pick")
    p = bill_parties().get(k) if k and k != "__new__" else None
    ss["pt_name"] = (p or {}).get("name", ""); ss["pt_gstin"] = (p or {}).get("gstin", "")
    ss["pt_addr"] = (p or {}).get("addr", ""); ss["pt_tax"] = tax_mode((p or {}).get("tax"))

def _pt_save_cb():
    ss = st.session_state
    nm = str(ss.get("pt_name", "")).strip()
    g = re.sub(r"\s+", "", str(ss.get("pt_gstin", ""))).upper()
    if not nm:
        ss["ptmsg"] = ("error", "Party ka naam zaroori hai."); return
    if g and not GSTIN_RE.match(g):
        ss["ptmsg"] = ("error", f"GSTIN {g} sahi nahi lag raha (15 akshar, jaise 27AAACJ7097D1ZQ)."); return
    old = ss.get("pt_pick")
    try:
        if old and old not in ("__new__", _pkey(nm)):   # naam badla
            bill_party_delete(old)
        code = state_of(g)[0]
        prev = bill_parties().get(_pkey(nm), {})
        bill_party_save(nm, str(ss.get("pt_addr", "")).strip(), g, code if code in GST_STATES else prev.get("state", ""), ss.get("pt_tax", "NONE"))
        ss["ptmsg"] = ("success", f"Party '{nm}' save ho gayi. Ab LR aur Bill mein iska GSTIN/address apne aap aayega.")
        ss["pt_pick"] = _pkey(nm)
    except Exception as e:
        ss["ptmsg"] = ("error", f"Save nahi hua: {e}")

def _pt_del_cb():
    ss = st.session_state
    k = ss.get("pt_pick")
    if k and k != "__new__":
        try:
            bill_party_delete(k); ss["ptmsg"] = ("success", "Party hata di.")
            ss["pt_pick"] = "__new__"; _pt_load_cb()
        except Exception as e:
            ss["ptmsg"] = ("error", f"Nahi hati: {e}")

def parties_page():
    import pandas as pd
    ss = st.session_state
    st.subheader("🏢 Parties (Consignor / Consignee / Bill wali party)")
    st.caption("Party ka naam, GSTIN aur address yahan ek baar daalein. LR form mein naam likhte hi GSTIN, aur Bill mein address + GSTIN apne aap aa jaayega. "
               "LR ya Bill save karne par bhi party yahan apne aap jud jaati hai.")
    try:
        parties = bill_parties()
    except Exception as e:
        st.error(f"Parties nahi mil payi: {e}"); return
    keys = sorted(parties, key=lambda k: parties[k].get("name", k))
    q = st.text_input("🔍 Party dhoondhein", key="pt_q").strip().lower()
    shown = [k for k in keys if not q or q in (parties[k].get("name", "") + " " + parties[k].get("gstin", "")).lower()]
    if shown:
        st.dataframe(pd.DataFrame([{"Party": parties[k].get("name", k), "GSTIN": parties[k].get("gstin", ""),
                                    "State": GST_STATES.get(parties[k].get("state", ""), ""),
                                    "Address": str(parties[k].get("addr", "")).replace("\n", ", "),
                                    "Bill GST": TAX_OPTS.get(tax_mode(parties[k].get("tax")), "")} for k in shown]),
                     hide_index=True, use_container_width=True)
    st.write(f"**{len(keys)} party**")
    opts = ["__new__"] + keys
    if ss.get("pt_pick") not in opts:
        ss["pt_pick"] = "__new__"; _pt_load_cb()
    for k_ in ("pt_name", "pt_gstin", "pt_addr"):
        ss.setdefault(k_, "")
    ss.setdefault("pt_tax", "NONE")
    st.selectbox("Nayi party jodein ya purani badlein", opts, key="pt_pick", on_change=_pt_load_cb,
                 format_func=lambda k: "➕ Nayi party" if k == "__new__" else f"✏️ {parties[k].get('name', k)}")
    with st.form("pt_form"):
        a, b = st.columns(2)
        a.text_input("Party ka naam", key="pt_name")
        b.text_input("GSTIN", key="pt_gstin", placeholder="na ho to khaali")
        st.text_area("Address (bill par chhapega)", key="pt_addr", height=80)
        st.radio("Bill mein GST", list(TAX_OPTS), key="pt_tax", format_func=lambda k: TAX_OPTS[k], horizontal=True)
        st.form_submit_button("💾 Party save karein", type="primary", use_container_width=True, on_click=_pt_save_cb)
    if ss.get("pt_pick") not in (None, "__new__"):
        st.button("🗑️ Ye party hatayein", on_click=_pt_del_cb)
    if "ptmsg" in ss:
        kind, txt = ss.pop("ptmsg"); getattr(st, kind)(txt)

# ---------- LR REGISTER (form se entry + software ki LR -> professional Excel) ----------
REG_KEY = "__LR_REGISTER__"

def reg_manual():
    try:
        return json.loads(kv_get(REG_KEY) or "[]")
    except Exception:
        return []

def reg_manual_save(rows):
    kv_set(REG_KEY, json.dumps(rows, ensure_ascii=False))

def reg_rows(include_saved=True):
    """Register ki saari lines: haath se jodi hui + software mein bani LR (ek LR do baar nahi)."""
    out, seen = [], set()
    if include_saved:
        try:
            for x in lr_all():
                out.append({"date": str(x.get("date", "")), "lr_no": x["lr_no"], "consignor": x.get("consignor", ""),
                            "consignee": x.get("consignee", ""), "frm": x.get("frm", ""), "to": x.get("to", ""),
                            "truck": x.get("truck", ""), "src": "Software"})
                seen.add(_norm_no(x["lr_no"]))
        except Exception:
            pass
    for i, m in enumerate(reg_manual()):
        if _norm_no(m.get("lr_no")) in seen:
            continue
        out.append(dict(m, src="Form", idx=i)); seen.add(_norm_no(m.get("lr_no")))
    def k(r):
        try:
            return (dt.date.fromisoformat(r["date"]), r["lr_no"])
        except ValueError:
            return (dt.date.max, r["lr_no"])
    return sorted(out, key=k)

def _xl_wrap_row(ws, r, cols_widths, base=18):
    """Lambe naam (jaise ek se zyada Consignor) agli line mein aa jaayein: wrap + row ki oonchai badhao."""
    import textwrap
    from openpyxl.styles import Alignment
    lines = 1
    for col, w in cols_widths:
        c = ws.cell(r, col)
        txt = str(c.value or "")
        if not txt:
            continue
        c.alignment = Alignment(horizontal=c.alignment.horizontal, vertical="center", wrap_text=True, indent=c.alignment.indent)
        cpl = max(4, int(w * 1.05) - 2)   # Arial 10 mein lagbhag itne akshar ek line mein
        n = sum(max(1, len(textwrap.wrap(part, cpl))) for part in txt.split("\n"))
        lines = max(lines, n)
    ws.row_dimensions[r].height = max(base, 13.5 * lines + 4)

def reg_xlsx(rows, period=""):
    """LR Register ki professional Excel (company naam, address, GSTIN ke saath)."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    from openpyxl.worksheet.datavalidation import DataValidation
    ORANGE, BLUE, BAND = "E65100", "0D47A1", "F7F9FC"
    thin = Side(style="thin", color="9E9E9E"); box = Border(left=thin, right=thin, top=thin, bottom=thin)
    F = lambda **k: Font(name="Arial", **k)
    wb = Workbook(); ws = wb.active; ws.title = "LR Register"
    HEADS = ["SN", "Date", "LR Number", "Name of Consignor", "Name of Consignee", "From", "To", "Truck Number"]
    KEYS_ = [None, "date", "lr_no", "consignor", "consignee", "frm", "to", "truck"]
    COLS = "ABCDEFGH"; LC = COLS[len(HEADS) - 1]; CENTER = (1, 2, 3, 8)
    for col, w in zip(COLS, (6, 12, 12, 32, 32, 16, 16, 15)):
        ws.column_dimensions[col].width = w
    def band(row, text, size, color, bold=True, fill=None, h=None):
        ws.merge_cells(f"A{row}:{LC}{row}"); c = ws[f"A{row}"]; c.value = text
        c.font = F(size=size, bold=bold, color=color); c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        if fill:
            for col in COLS:
                ws[f"{col}{row}"].fill = PatternFill("solid", fgColor=fill)
        if h:
            ws.row_dimensions[row].height = h
    band(1, cfg("COMPANY_NAME", "Transport Company").upper(), 18, ORANGE, h=30)
    band(2, cfg("COMPANY_ADDRESS").replace("\n", ", "), 10, "333333", bold=False, h=16)
    info = [x for x in (f"GSTIN: {cfg('GSTIN')}" if cfg("GSTIN") else "", f"Mob: {cfg('MOBILES')}" if cfg("MOBILES") else "", cfg("EMAIL")) if x]
    band(3, "     |     ".join(info), 9.5, "333333", bold=False, h=16)
    band(4, "LR REGISTER" + (f"   ({period})" if period else ""), 13, "FFFFFF", fill=BLUE, h=24)
    ws.row_dimensions[5].height = 6
    HDR, FIRST = 6, 7
    for i, h in enumerate(HEADS):
        c = ws.cell(HDR, i + 1, h)
        c.font = F(size=10.5, bold=True, color="FFFFFF"); c.fill = PatternFill("solid", fgColor=ORANGE)
        c.alignment = Alignment(horizontal="center", vertical="center"); c.border = box
    ws.row_dimensions[HDR].height = 22
    extra = 50   # aage haath se likhne ke liye khaali lines
    LAST = FIRST + len(rows) + extra - 1
    for n in range(len(rows) + extra):
        r = FIRST + n
        if n < len(rows):
            x = rows[n]
            ws.cell(r, 1, n + 1)
            try:
                ws.cell(r, 2, dt.date.fromisoformat(str(x.get("date"))))
            except ValueError:
                ws.cell(r, 2, str(x.get("date") or ""))
            for col in range(3, len(HEADS) + 1):
                ws.cell(r, col, str(x.get(KEYS_[col - 1]) or ""))
        else:
            ws.cell(r, 1, f'=IF(C{r}="","",MAX($A${FIRST}:A{r - 1})+1)')
        for col in range(1, len(HEADS) + 1):
            c = ws.cell(r, col); c.border = box; c.font = F(size=10)
            c.alignment = Alignment(horizontal="center" if col in CENTER else "left", vertical="center", indent=0 if col in CENTER else 1)
            if n % 2:
                c.fill = PatternFill("solid", fgColor=BAND)
            if col >= 3:
                c.number_format = "@"
        ws.cell(r, 2).number_format = "dd-mm-yyyy"
        ws.row_dimensions[r].height = 18
        if n < len(rows):
            _xl_wrap_row(ws, r, [(4, 32), (5, 32), (6, 16), (7, 16), (8, 15)])
    dv = DataValidation(type="date", operator="greaterThan", formula1="DATE(2000,1,1)", allow_blank=True, showErrorMessage=True,
                        errorTitle="Date galat hai", error="Date dd-mm-yyyy mein likhein, jaise 10-12-2026")
    ws.add_data_validation(dv); dv.add(f"B{FIRST}:B{LAST}")
    ws.freeze_panes = f"A{FIRST}"; ws.auto_filter.ref = f"A{HDR}:{LC}{LAST}"
    ws.print_title_rows = f"{HDR}:{HDR}"; ws.print_area = f"A1:{LC}{LAST}"
    ws.page_setup.orientation = "landscape"; ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1; ws.page_setup.fitToHeight = 0; ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_options.horizontalCentered = True
    ws.page_margins.left = ws.page_margins.right = 0.4; ws.page_margins.top = 0.5; ws.page_margins.bottom = 0.6
    ws.oddFooter.center.text = "Page &P of &N"; ws.oddFooter.right.text = cfg("COMPANY_NAME"); ws.oddFooter.right.size = 8
    ws.sheet_view.showGridLines = False
    buf = io.BytesIO(); wb.save(buf)
    return buf.getvalue()

def _reg_add_cb():
    ss = st.session_state
    no = str(ss.get("rg_lr", "")).strip()
    if not no:
        ss["rgmsg"] = ("error", "LR Number zaroori hai."); return
    if not (str(ss.get("rg_cnor", "")).strip() or str(ss.get("rg_cnee", "")).strip()):
        ss["rgmsg"] = ("error", "Consignor ya Consignee ka naam daalein."); return
    if any(_norm_no(r["lr_no"]) == _norm_no(no) for r in reg_rows(True)):
        ss["rgmsg"] = ("error", f"LR {no} pehle se register mein hai. Dobara nahi joda."); return
    rows = reg_manual()
    rows.append({"date": str(ss["rg_date"]), "lr_no": no, "consignor": str(ss.get("rg_cnor", "")).strip(),
                 "consignee": str(ss.get("rg_cnee", "")).strip(), "frm": str(ss.get("rg_frm", "")).strip(),
                 "to": str(ss.get("rg_place_to", "")).strip(), "truck": str(ss.get("rg_truck", "")).strip().upper()})
    try:
        reg_manual_save(rows)
        ss["rgmsg"] = ("success", f"LR {no} register mein jud gayi.")
        for k in ("rg_lr", "rg_cnor", "rg_cnee", "rg_frm", "rg_place_to", "rg_truck"):
            ss[k] = ""
    except Exception as e:
        ss["rgmsg"] = ("error", f"Save nahi hua: {e}")

def _reg_del_cb(idx):
    rows = reg_manual()
    if 0 <= idx < len(rows):
        gone = rows.pop(idx)
        reg_manual_save(rows)
        st.session_state["rgmsg"] = ("success", f"LR {gone.get('lr_no')} register se hata di.")

def register_page():
    ss = st.session_state
    st.subheader("📒 LR Register")
    st.caption("Software mein bani LR apne aap register mein aati hain. Bahar (haath se) bani LR neeche form se jodein.")
    ss.setdefault("rg_date", dt.date.today())
    with st.form("rg_form"):
        a, b = st.columns(2)
        a.date_input("Date", key="rg_date", format="DD-MM-YYYY")
        b.text_input("LR Number", key="rg_lr")
        a.text_input("Name of Consignor", key="rg_cnor")
        b.text_input("Name of Consignee", key="rg_cnee")
        a.text_input("From", key="rg_frm")
        b.text_input("To", key="rg_place_to")
        a.text_input("Truck Number", key="rg_truck")
        st.form_submit_button("➕ Register mein jodein", type="primary", use_container_width=True, on_click=_reg_add_cb)
    if "rgmsg" in ss:
        kind, txt = ss.pop("rgmsg"); getattr(st, kind)(txt)

    rows_all = reg_rows(st.checkbox("Software mein bani LR bhi register mein dikhayein", value=True, key="rg_inc"))
    dates = []
    for r in rows_all:
        try:
            dates.append(dt.date.fromisoformat(r["date"]))
        except ValueError:
            pass
    f1, f2 = st.columns(2)
    d_from = f1.date_input("Kab se", value=min(dates) if dates else dt.date.today(), format="DD-MM-YYYY", key="rg_from")
    d_to = f2.date_input("Kab tak", value=max(dates + [dt.date.today()]), format="DD-MM-YYYY", key="rg_to")
    def inrange(r):
        try:
            return d_from <= dt.date.fromisoformat(r["date"]) <= d_to
        except ValueError:
            return True
    rows = [r for r in rows_all if inrange(r)]
    st.write(f"**{len(rows)} LR**  ({d_from.strftime('%d-%m-%Y')} se {d_to.strftime('%d-%m-%Y')})")
    if rows:
        import pandas as pd
        st.dataframe(pd.DataFrame([{"SN": i + 1, "Date": fmt_d(r["date"]), "LR Number": r["lr_no"], "Name of Consignor": r["consignor"],
                                    "Name of Consignee": r["consignee"], "From": r.get("frm", ""), "To": r.get("to", ""),
                                    "Truck Number": r["truck"], "Kahan se": r["src"]}
                                   for i, r in enumerate(rows)]), hide_index=True, use_container_width=True)
    period = f"{d_from.strftime('%d-%m-%Y')} to {d_to.strftime('%d-%m-%Y')}" if rows else ""
    st.download_button("📥 Excel Register download karein", reg_xlsx(rows, period),
                       file_name=f"LR_Register_{d_from.strftime('%d-%m-%Y')}_to_{d_to.strftime('%d-%m-%Y')}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       type="primary", use_container_width=True)
    manual = [r for r in rows if r["src"] == "Form"]
    if manual:
        with st.expander("🗑️ Form se jodi galat entry hatayein"):
            pick = st.selectbox("Kaunsi entry?", manual, format_func=lambda r: f"{r['lr_no']} | {fmt_d(r['date'])} | {r['consignor']} → {r['consignee']}", key="rg_del")
            st.button("Hatayein", on_click=_reg_del_cb, args=(pick["idx"],))

def _bill_table(df):
    """Saved Bills list: line par click karke bill chunein."""
    st.caption("👇 List mein kisi bhi bill ki line par click karein, neeche uske Edit / PDF / Print button aa jayenge.")
    try:
        ev = st.dataframe(df, hide_index=True, use_container_width=True, on_select="rerun",
                          selection_mode="single-row", key="sb_table")
        return list(ev.selection.rows) if ev is not None else []
    except TypeError:
        st.dataframe(df, hide_index=True, use_container_width=True)
        return []


def _bill_pick_ui(shown, sel):
    """List click ya Bill number se ek bill chunein; kuch na chuna ho to None."""
    j1, _j2 = st.columns([3, 1])
    jn = j1.text_input("Ya Bill number likhein", key="sb_jump", placeholder="Bill number").strip().upper()
    if jn:
        hit = [i for i, r in enumerate(shown) if str((r.get("bill") or {}).get("inv_no", "")).strip().upper() == jn]
        if not hit:
            j1.caption("Ye Bill number list mein nahi mila.")
            return None
        pick = hit[0]
    elif sel and sel[0] < len(shown):
        pick = sel[0]
    else:
        st.info("Upar list mein bill par click karein (ya Bill number likhein).")
        return None
    r_ = shown[pick]; b_ = r_.get("bill") or {}
    st.markdown(f"**Chuna gaya Bill: {b_.get('inv_no', '')}** | {b_.get('buyer', '')} | LR {r_.get('lr_no', '')}")
    return pick


def saved_bills_page():
    ss = st.session_state
    st.subheader("🗂️ Saved Bills")
    try:
        rows = [r for r in lr_all(True) if (r.get("bill") or {}).get("inv_no")]
    except Exception as e:
        st.error(f"Bills nahi mil paye: {e}"); return
    if not rows:
        st.info("Abhi koi bill save nahi hua. LR ka bill '🧾 Bill' section se banayein."); return
    def bdate(r):
        try:
            return dt.date.fromisoformat(str(r["bill"].get("inv_date")))
        except ValueError:
            return None
    q = st.text_input("🔍 Dhoondhein (Invoice No / Party / GSTIN / LR No / Truck)", key="sb_q").strip().lower()
    ds = [x for x in (bdate(r) for r in rows) if x]
    f1, f2 = st.columns(2)
    d_from = f1.date_input("Kab se", value=min(ds) if ds else dt.date.today(), format="DD-MM-YYYY", key="sb_from")
    d_to = f2.date_input("Kab tak", value=max(ds + [dt.date.today()]), format="DD-MM-YYYY", key="sb_to")
    def keep(r):
        b = r["bill"]; dd = bdate(r)
        if dd and not (d_from <= dd <= d_to):
            return False
        hay = " ".join(str(x) for x in (b.get("inv_no"), b.get("buyer"), b.get("buyer_gstin"), r["lr_no"], " ".join(b.get("lrs") or []), b.get("vehicle"), r.get("truck"))).lower()
        return q in hay if q else True
    shown = sorted([r for r in rows if keep(r)], key=lambda r: (bdate(r) or dt.date.min, str(r["bill"].get("inv_no"))), reverse=True)
    tot_t = tot_g = 0.0
    table = []
    for r in shown:
        b = r["bill"]; rate, igst, taxable, tax, grand = tax_calc(b)
        tot_t += taxable; tot_g += grand
        table.append({"Invoice No": b.get("inv_no"), "Date": fmt_d(b.get("inv_date")), "LR No": "Bina LR" if is_nolr(r) else ", ".join(b.get("lrs") or [r["lr_no"]]),
                      "Party (Bill to)": b.get("buyer"), "GSTIN": b.get("buyer_gstin", ""),
                      "GST": TAX_OPTS.get(tax_mode(b.get("tax")), ""), "Lorry": b.get("vehicle", ""), "Freight + charges": F.rs(taxable),
                      "Tax (RCM)": F.rs(tax) if tax else "", "Bill Total": F.rs(grand)})
    st.write(f"**{len(shown)} bill**  |  Freight + charges: Rs {inr(tot_t)}  |  Bill Total: Rs {inr(tot_g)}")
    if not shown:
        st.info("In filters mein koi bill nahi mila."); return
    import pandas as pd
    _sel = _bill_table(pd.DataFrame(table))
    idx = _bill_pick_ui(shown, _sel)
    if idx is None:
        return
    r = shown[idx]; b = r["bill"]
    try:
        pdf = make_bill_pdf(r, b)
    except Exception as e:
        st.error(f"Bill PDF nahi bani: {e}"); return
    c1, c2 = st.columns(2)
    c1.button("✏️ Bill kholein / badlein", type="primary", use_container_width=True, on_click=open_bill_cb, args=(r["lr_no"],))
    c2.download_button("📄 Bill PDF download", pdf, file_name=bill_pdf_name(r, b), mime="application/pdf", use_container_width=True)
    p1, p2 = st.columns(2)
    with p1:
        print_button(pdf, f"🖨️ Bill {b.get('inv_no', '')} Print", "sbp")
    with p2:
        try:
            print_button(make_pdf(r), f"🖨️ LR {r['lr_no']} Print", "sbl")
        except Exception:
            pass
    with st.expander("👁️ Bill ka preview"):
        try:
            st.image(pdf_to_png(pdf), use_container_width=True)
        except Exception as e:
            st.caption(f"Preview nahi bana: {e}")

# ---------- REPORTS: din-wise / mahine-wise LR report (screen + Excel) ----------
def _lr_date(r):
    try:
        return dt.date.fromisoformat(str(r.get("date")))
    except ValueError:
        return None

def report_data(d_from, d_to):
    rows = []
    for r in lr_all():
        dd = _lr_date(r)
        if dd and d_from <= dd <= d_to:
            rows.append(r)
    return sorted(rows, key=lambda r: (_lr_date(r), str(r["lr_no"])))

FTYPES = (("TBB", "TBB (To be billed)"), ("To Pay", "To Pay"), ("Paid", "Paid"))

def lr_bill_no(r):
    """Is LR ka invoice number ('' = abhi bill nahi bana)."""
    return str((r.get("bill") or r.get("billed_in") or {}).get("inv_no") or "")

def lr_amt(r):
    """(freight, loading + kata, advance, balance)"""
    f, x, a = num(r.get("freight")), num(r.get("loading")) + num(r.get("kata")), num(r.get("advance"))
    return f, x, a, f + x - a

def invoice_data(d_from, d_to):
    """Bill ki date ke hisaab se saare invoice, ek line = ek invoice."""
    out = []
    for r in lr_all(True):
        b = r.get("bill") or {}
        try:
            dd = dt.date.fromisoformat(str(b.get("inv_date")))
        except ValueError:
            continue
        if not b.get("inv_no") or not d_from <= dd <= d_to:
            continue
        ls = b.get("lines") or []
        tot = lambda k: sum(num(x.get(k)) for x in ls)
        rate, _i, _t, tax, net = tax_calc(b)
        out.append({"date": dd, "inv_no": str(b["inv_no"]), "party": str(b.get("buyer") or ""), "gstin": b.get("buyer_gstin", ""),
                    "lrs": [str(x.get("lr_no")) for x in ls], "lorry": b.get("vehicle", ""), "freight": tot("freight"), "kata": tot("kata"),
                    "loading": tot("loading"), "other": tot("other"), "adv": tot("adv"), "total": net, "tax": tax})
    return sorted(out, key=lambda x: (x["date"], x["inv_no"]))

def _months(d_from, d_to):
    out, y, m = [], d_from.year, d_from.month
    while (y, m) <= (d_to.year, d_to.month):
        out.append(dt.date(y, m, 1)); m += 1
        if m == 13:
            y, m = y + 1, 1
    return out

def report_xlsx(rows, d_from, d_to, invs=()):
    """5 sheet: Summary (LR + Invoice), Day-wise, Month-wise, LR Details, Invoice Details. Summary formulas se banti hai."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    ORANGE, BLUE, BAND, TOT = "E65100", "0D47A1", "F7F9FC", "FFF3E0"
    thin = Side(style="thin", color="9E9E9E"); box = Border(left=thin, right=thin, top=thin, bottom=thin)
    F = lambda **k: Font(name="Arial", **k)
    MONEY = '#,##0.00;-#,##0.00;"-"'; CNT = '0;-0;"-"'
    period = f"{d_from.strftime('%d-%m-%Y')} to {d_to.strftime('%d-%m-%Y')}"
    wb = Workbook()

    def header(ws, title, ncol, widths):
        cols = [chr(65 + i) for i in range(ncol)]; lc = cols[-1]
        for col, w in zip(cols, widths):
            ws.column_dimensions[col].width = w
        def band(row, text, size, color, bold=True, fill=None, h=None):
            ws.merge_cells(f"A{row}:{lc}{row}"); c = ws[f"A{row}"]; c.value = text
            c.font = F(size=size, bold=bold, color=color); c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            if fill:
                for col in cols:
                    ws[f"{col}{row}"].fill = PatternFill("solid", fgColor=fill)
            if h:
                ws.row_dimensions[row].height = h
        band(1, cfg("COMPANY_NAME", "Transport Company").upper(), 16, ORANGE, h=26)
        band(2, cfg("COMPANY_ADDRESS").replace("\n", ", "), 9.5, "333333", bold=False, h=15)
        info = [x for x in (f"GSTIN: {cfg('GSTIN')}" if cfg("GSTIN") else "", f"Mob: {cfg('MOBILES')}" if cfg("MOBILES") else "") if x]
        band(3, "     |     ".join(info), 9, "333333", bold=False, h=15)
        band(4, f"{title}   ({period})", 12.5, "FFFFFF", fill=BLUE, h=22)
        ws.row_dimensions[5].height = 6
        ws.sheet_view.showGridLines = False
        ws.page_setup.paperSize = ws.PAPERSIZE_A4; ws.page_setup.fitToWidth = 1; ws.page_setup.fitToHeight = 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True; ws.print_options.horizontalCentered = True
        ws.page_margins.left = ws.page_margins.right = 0.4
        ws.oddFooter.center.text = "Page &P of &N"; ws.oddFooter.right.text = cfg("COMPANY_NAME"); ws.oddFooter.right.size = 8
        return cols

    def head_row(ws, heads, r=6):
        for i, h in enumerate(heads):
            c = ws.cell(r, i + 1, h); c.font = F(size=10, bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor=ORANGE); c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True); c.border = box
        ws.row_dimensions[r].height = 30

    def style_row(ws, r, n, ncol, center=(), fmt=None, total=False):
        for col in range(1, ncol + 1):
            c = ws.cell(r, col); c.border = box; c.font = F(size=10, bold=total)
            c.alignment = Alignment(horizontal="center" if col in center else ("right" if fmt and col in fmt else "left"), vertical="center", indent=0 if (col in center or (fmt and col in fmt)) else 1)
            if total:
                c.fill = PatternFill("solid", fgColor=TOT)
            elif n % 2:
                c.fill = PatternFill("solid", fgColor=BAND)
            if fmt and col in fmt:
                c.number_format = fmt[col]

    # ---- LR Details (pehle bana lete hain, baaki sheet isse formulas lete hain) ----
    det = wb.active; det.title = "LR Details"
    header(det, "LR DETAILS", 15, (6, 11, 11, 26, 26, 13, 13, 13, 11, 10, 13, 12, 13, 13, 12))
    head_row(det, ["SN", "Date", "LR Number", "Consignor", "Consignee", "From", "To", "Truck No.", "Weight", "Freight Type",
                   "Freight (Rs)", "Loading + Kata (Rs)", "Advance (Rs)", "Balance (Rs)", "Invoice No."])
    FIRST = 7
    for n, r in enumerate(rows):
        i = FIRST + n
        vals = [n + 1, _lr_date(r), str(r["lr_no"]), r.get("consignor", ""), r.get("consignee", ""), r.get("frm", ""), r.get("to", ""),
                r.get("truck", ""), wtxt(r), r.get("ftype", ""), num(r.get("freight")), num(r.get("loading")) + num(r.get("kata")), num(r.get("advance"))]
        for col, v in enumerate(vals, 1):
            det.cell(i, col, v)
        det.cell(i, 14, f"=K{i}+L{i}-M{i}")
        det.cell(i, 15, lr_bill_no(r))
        style_row(det, i, n, 15, center=(1, 2, 3, 8, 10, 15), fmt={11: MONEY, 12: MONEY, 13: MONEY, 14: MONEY})
        det.cell(i, 2).number_format = "dd-mm-yyyy"
        _xl_wrap_row(det, i, [(4, 26), (5, 26), (6, 13), (7, 13), (8, 13), (9, 11)])
    last = FIRST + max(len(rows), 1) - 1
    tr = last + 1
    det.cell(tr, 1, "Total"); det.merge_cells(f"A{tr}:J{tr}")
    for col, L in ((11, "K"), (12, "L"), (13, "M"), (14, "N")):
        det.cell(tr, col, f"=SUM({L}{FIRST}:{L}{last})")
    style_row(det, tr, 0, 15, center=(1,), fmt={11: MONEY, 12: MONEY, 13: MONEY, 14: MONEY}, total=True)
    det.freeze_panes = f"A{FIRST}"; det.auto_filter.ref = f"A6:O{last}"; det.print_title_rows = "6:6"
    det.page_setup.orientation = "landscape"
    RNG = lambda col: f"'LR Details'!${col}${FIRST}:${col}${last}"

    # ---- Day-wise ----
    dw = wb.create_sheet("Day-wise", 0)
    header(dw, "DAY-WISE LR REPORT", 8, (6, 13, 12, 10, 16, 14, 16, 16))
    head_row(dw, ["SN", "Date", "Day", "No. of LR", "Freight (Rs)", "Loading + Kata (Rs)", "Advance (Rs)", "Balance (Rs)"])
    days = [d_from + dt.timedelta(days=k) for k in range((d_to - d_from).days + 1)]
    for n, day in enumerate(days):
        i = FIRST + n
        dw.cell(i, 1, n + 1); dw.cell(i, 2, day); dw.cell(i, 3, day.strftime("%A"))
        dw.cell(i, 4, f"=COUNTIFS({RNG('B')},B{i})")
        dw.cell(i, 5, f"=SUMIFS({RNG('K')},{RNG('B')},B{i})")
        dw.cell(i, 6, f"=SUMIFS({RNG('L')},{RNG('B')},B{i})")
        dw.cell(i, 7, f"=SUMIFS({RNG('M')},{RNG('B')},B{i})"); dw.cell(i, 8, f"=E{i}+F{i}-G{i}")
        style_row(dw, i, n, 8, center=(1, 2, 3, 4), fmt={4: CNT, 5: MONEY, 6: MONEY, 7: MONEY, 8: MONEY})
        dw.cell(i, 2).number_format = "dd-mm-yyyy"
    dl = FIRST + len(days) - 1; t = dl + 1
    dw.cell(t, 1, "Total"); dw.merge_cells(f"A{t}:C{t}")
    for col, L in ((4, "D"), (5, "E"), (6, "F"), (7, "G"), (8, "H")):
        dw.cell(t, col, f"=SUM({L}{FIRST}:{L}{dl})")
    style_row(dw, t, 0, 8, center=(1, 4), fmt={4: CNT, 5: MONEY, 6: MONEY, 7: MONEY, 8: MONEY}, total=True)
    dw.freeze_panes = f"A{FIRST}"; dw.print_title_rows = "6:6"; dw.page_setup.orientation = "portrait"

    # ---- Month-wise ----
    mw = wb.create_sheet("Month-wise", 1)
    header(mw, "MONTH-WISE LR REPORT", 7, (6, 16, 10, 17, 14, 17, 17))
    head_row(mw, ["SN", "Month", "No. of LR", "Freight (Rs)", "Loading + Kata (Rs)", "Advance (Rs)", "Balance (Rs)"])
    months = _months(d_from, d_to)
    for n, m1 in enumerate(months):
        i = FIRST + n
        nxt = dt.date(m1.year + (m1.month == 12), m1.month % 12 + 1, 1)
        lo, hi = max(m1, d_from), min(nxt - dt.timedelta(days=1), d_to)
        mw.cell(i, 1, n + 1); mw.cell(i, 2, m1.strftime("%B %Y"))
        cond = f'{RNG("B")},">="&DATE({lo.year},{lo.month},{lo.day}),{RNG("B")},"<="&DATE({hi.year},{hi.month},{hi.day})'
        mw.cell(i, 3, f"=COUNTIFS({cond})")
        mw.cell(i, 4, f"=SUMIFS({RNG('K')},{cond})")
        mw.cell(i, 5, f"=SUMIFS({RNG('L')},{cond})")
        mw.cell(i, 6, f"=SUMIFS({RNG('M')},{cond})"); mw.cell(i, 7, f"=D{i}+E{i}-F{i}")
        style_row(mw, i, n, 7, center=(1, 2, 3), fmt={3: CNT, 4: MONEY, 5: MONEY, 6: MONEY, 7: MONEY})
    ml = FIRST + len(months) - 1; t = ml + 1
    mw.cell(t, 1, "Total"); mw.merge_cells(f"A{t}:B{t}")
    for col, L in ((3, "C"), (4, "D"), (5, "E"), (6, "F"), (7, "G")):
        mw.cell(t, col, f"=SUM({L}{FIRST}:{L}{ml})")
    style_row(mw, t, 0, 7, center=(1, 3), fmt={3: CNT, 4: MONEY, 5: MONEY, 6: MONEY, 7: MONEY}, total=True)
    mw.freeze_panes = f"A{FIRST}"; mw.page_setup.orientation = "portrait"

    # ---- Invoice Details ----
    iv = wb.create_sheet("Invoice Details")
    header(iv, "INVOICE DETAILS", 12, (6, 12, 12, 32, 20, 22, 14, 12, 12, 12, 13, 15))
    head_row(iv, ["SN", "Bill Date", "Invoice No.", "Party (M/s.)", "LR No.", "Lorry No.", "Freight (Rs)", "Kata (Rs)", "Loading (Rs)", "Other (Rs)", "Advance (Rs)", "Invoice Total (Rs)"])
    M12 = {k: MONEY for k in range(7, 13)}
    for n, x in enumerate(invs):
        i = FIRST + n
        for col, v in enumerate([n + 1, x["date"], x["inv_no"], x["party"], ", ".join(x["lrs"]), x["lorry"], x["freight"], x["kata"], x["loading"], x["other"], x["adv"],
                                 f"=G{i}+H{i}+I{i}+J{i}-K{i}"], 1):
            iv.cell(i, col, v)
        style_row(iv, i, n, 12, center=(1, 2, 3), fmt=M12)
        iv.cell(i, 2).number_format = "dd-mm-yyyy"
        _xl_wrap_row(iv, i, [(4, 32), (5, 20), (6, 22)])
    il = FIRST + max(len(invs), 1) - 1; t = il + 1
    iv.cell(t, 1, f"Total ({len(invs)} Invoice)"); iv.merge_cells(f"A{t}:F{t}")
    for col in range(7, 13):
        L = chr(64 + col); iv.cell(t, col, f"=SUM({L}{FIRST}:{L}{il})")
    style_row(iv, t, 0, 12, center=(1,), fmt=M12, total=True)
    iv.freeze_panes = f"A{FIRST}"; iv.auto_filter.ref = f"A6:L{il}"; iv.print_title_rows = "6:6"; iv.page_setup.orientation = "landscape"
    IR = lambda col: f"'Invoice Details'!${col}${FIRST}:${col}${il}"

    # ---- Summary (LR + Invoice) ----
    sm = wb.create_sheet("Summary", 0)
    header(sm, "LR & INVOICE SUMMARY", 6, (36, 12, 17, 17, 17, 18))
    M6 = {2: CNT, 3: MONEY, 4: MONEY, 5: MONEY, 6: MONEY}
    def title(r, text):
        sm.merge_cells(f"A{r}:F{r}"); c = sm.cell(r, 1, text); c.font = F(size=12, bold=True, color=BLUE)
        c.alignment = Alignment(vertical="center"); sm.row_dimensions[r].height = 24
    def block(r, heads, lines, total_label):
        """lines = [(naam, [5 formula])]; neeche Total. Agli khaali row lautata hai."""
        head_row(sm, heads, r); a = r + 1
        for n, (lab, fs) in enumerate(lines):
            sm.cell(a + n, 1, lab)
            for k, f in enumerate(fs, 2):
                sm.cell(a + n, k, f)
            style_row(sm, a + n, n, 6, center=(2,), fmt=M6); _xl_wrap_row(sm, a + n, [(1, 36)])
        z = a + len(lines)
        sm.cell(z, 1, total_label)
        for k in range(2, 7):
            L = chr(64 + k); sm.cell(z, k, f"=SUM({L}{a}:{L}{z - 1})" if lines else 0)
        style_row(sm, z, 0, 6, center=(2,), fmt=M6, total=True)
        return z + 2
    q = lambda v: str(v).replace('"', '""').replace("~", "~~").replace("*", "~*").replace("?", "~?")
    LH = ["No. of LR", "Freight (Rs)", "Loading + Kata (Rs)", "Advance (Rs)", "Balance (Rs)"]
    def lrf(rng, crit):
        return [f"=COUNTIFS({RNG('C')},\"?*\",{rng},{crit})"] + [f"=SUMIFS({RNG(L)},{RNG('C')},\"?*\",{rng},{crit})" for L in "KLMN"]
    title(6, "1. LR SUMMARY")
    r_ = block(7, ["Freight type"] + LH, [(lab, lrf(RNG("J"), f'"{k}"')) for k, lab in FTYPES], "Total LR")
    r_ = block(r_, ["Invoice bana ya nahi"] + LH, [("Invoice ban gaya", lrf(RNG("O"), '"?*"')), ("Invoice baaki hai", lrf(RNG("O"), '""'))], "Total LR")
    title(r_, "2. INVOICE SUMMARY")
    parties_ = {}
    for x in invs:
        parties_.setdefault(_pkey(x["party"]), x["party"])
    def ivf(name):
        c = f'{IR("D")},"{q(name)}"'
        return [f"=COUNTIFS({c})", f"=SUMIFS({IR('G')},{c})", "=" + "+".join(f"SUMIFS({IR(L)},{c})" for L in "HIJ"), f"=SUMIFS({IR('K')},{c})", f"=SUMIFS({IR('L')},{c})"]
    r_ = block(r_ + 1, ["Party (M/s.)", "No. of Invoice", "Freight (Rs)", "Kata + Loading + Other (Rs)", "Advance (Rs)", "Invoice Total (Rs)"],
               [(nm, ivf(nm)) for _k, nm in sorted(parties_.items())], "Total Invoice")
    c = sm.cell(r_, 1, "LR Summary LR ki date se aur Invoice Summary bill ki date se bani hai."); c.font = F(size=9, italic=True, color="555555")
    sm.page_setup.orientation = "portrait"
    wb.active = 0
    for w_ in wb.worksheets:
        w_.sheet_view.tabSelected = w_ is sm
    buf = io.BytesIO(); wb.save(buf)
    return buf.getvalue()

def invoice_summary(invs):
    st.caption("Bill ki date ke hisaab se.")
    if not invs:
        st.info("Is samay mein koi invoice nahi bana."); return
    ex = lambda x: x["kata"] + x["loading"] + x["other"]
    S_ = lambda f: sum(f(x) for x in invs)
    k = st.columns(5)
    k[0].metric("Kul Invoice", len(invs)); k[1].metric("Freight", f"₹ {F.rs(S_(lambda x: x['freight']))}"); k[2].metric("Kata + Loading + Other", f"₹ {F.rs(S_(ex))}")
    k[3].metric("Advance", f"₹ {F.rs(S_(lambda x: x['adv']))}"); k[4].metric("Invoice Total", f"₹ {F.rs(S_(lambda x: x['total']))}")
    def grp(key):
        g = {}
        for x in invs:
            v = g.setdefault(key(x), [x, 0, 0.0, 0.0, 0.0, 0.0])
            v[1] += 1; v[2] += x["freight"]; v[3] += ex(x); v[4] += x["adv"]; v[5] += x["total"]
        return g
    row = lambda v: {"No. of Invoice": v[1], "Freight": F.rs(v[2]), "Kata + Loading + Other": F.rs(v[3]), "Advance": F.rs(v[4]), "Invoice Total": F.rs(v[5])}
    a, b, c = st.tabs(["🏢 Party-wise", "🗓️ Month-wise", "🧾 Invoice list"])
    a.dataframe(pd.DataFrame([dict({"Party": v[0]["party"]}, **row(v)) for _k, v in sorted(grp(lambda x: _pkey(x["party"])).items(), key=lambda t: -t[1][5])]), hide_index=True, use_container_width=True)
    b.dataframe(pd.DataFrame([dict({"Month": m.strftime("%B %Y")}, **row(v)) for m, v in sorted(grp(lambda x: x["date"].replace(day=1)).items())]), hide_index=True, use_container_width=True)
    c.dataframe(pd.DataFrame([{"Invoice No": x["inv_no"], "Date": x["date"].strftime("%d-%m-%Y"), "Party": x["party"], "LR No": ", ".join(x["lrs"]), "Lorry": x["lorry"],
                               "Freight": F.rs(x["freight"]), "Kata": F.rs(x["kata"], True), "Loading": F.rs(x["loading"], True), "Other": F.rs(x["other"], True),
                               "Advance": F.rs(x["adv"], True), "Invoice Total": F.rs(x["total"])} for x in invs]), hide_index=True, use_container_width=True)

def reports_page():
    import pandas as pd
    st.subheader("📊 Reports - LR aur Invoice Summary")
    today = dt.date.today()
    fy0 = today.year if today.month >= 4 else today.year - 1
    mode = st.radio("Kis samay ki report?", ["Is mahina", "Mahina chunein", "Financial year", "Apni dates"], horizontal=True, key="rp_mode")
    if mode == "Is mahina":
        d_from, d_to = today.replace(day=1), today
    elif mode == "Mahina chunein":
        opts = []
        y, m = today.year, today.month
        for _ in range(24):
            opts.append(dt.date(y, m, 1)); m -= 1
            if m == 0:
                y, m = y - 1, 12
        m1 = st.selectbox("Mahina", opts, format_func=lambda x: x.strftime("%B %Y"), key="rp_month")
        nxt = dt.date(m1.year + (m1.month == 12), m1.month % 12 + 1, 1)
        d_from, d_to = m1, min(nxt - dt.timedelta(days=1), today) if m1 <= today else nxt - dt.timedelta(days=1)
    elif mode == "Financial year":
        fy = st.selectbox("Financial year", [fy0 - k for k in range(5)], format_func=lambda y: f"{y}-{str(y + 1)[2:]} (Apr {y} - Mar {y + 1})", key="rp_fy")
        d_from, d_to = dt.date(fy, 4, 1), min(dt.date(fy + 1, 3, 31), today)
    else:
        c1, c2 = st.columns(2)
        d_from = c1.date_input("Kab se", value=today.replace(day=1), format="DD-MM-YYYY", key="rp_from")
        d_to = c2.date_input("Kab tak", value=today, format="DD-MM-YYYY", key="rp_to")
        if d_to < d_from:
            st.error("'Kab tak' ki date 'Kab se' ke baad honi chahiye."); return
    try:
        rows = report_data(d_from, d_to); invs = invoice_data(d_from, d_to)
    except Exception as e:
        st.error(f"LR nahi mil paye: {e}"); return
    fr = sum(num(r.get("freight")) for r in rows); adv = sum(num(r.get("advance")) for r in rows); ld = sum(num(r.get("loading")) + num(r.get("kata")) for r in rows)
    st.caption(f"{d_from.strftime('%d-%m-%Y')} se {d_to.strftime('%d-%m-%Y')}")
    T_LR, T_INV = st.tabs(["📄 LR Summary", "🧾 Invoice Summary"])
    with T_INV:
        invoice_summary(invs)
    with T_LR:
        k1, k2, k3, k4, k5 = st.columns(5)
        k1.metric("Kul LR", len(rows)); k2.metric("Freight", f"₹ {F.rs(fr)}"); k3.metric("Loading + Kata", f"₹ {F.rs(ld)}"); k4.metric("Advance", f"₹ {F.rs(adv)}"); k5.metric("Balance", f"₹ {F.rs(fr + ld - adv)}")
        if not rows:
            st.info("Is samay mein koi LR nahi bani.")
        t0, t1, t2, t3 = st.tabs(["📦 Freight type / Invoice", "📅 Day-wise", "🗓️ Month-wise", "📄 LR list"])
        with t0:
            def line(lab, rs_):
                v = [sum(c) for c in zip(*(lr_amt(r) for r in rs_))] or [0, 0, 0, 0]
                return {"": lab, "No. of LR": len(rs_), "Freight": F.rs(v[0]), "Loading + Kata": F.rs(v[1]), "Advance": F.rs(v[2]), "Balance": F.rs(v[3])}
            st.dataframe(pd.DataFrame([line(lab, [r for r in rows if r.get("ftype") == k]) for k, lab in FTYPES]), hide_index=True, use_container_width=True)
            left = [r for r in rows if not lr_bill_no(r)]
            st.dataframe(pd.DataFrame([line("Invoice ban gaya", [r for r in rows if lr_bill_no(r)]), line("Invoice baaki hai", left)]), hide_index=True, use_container_width=True)
            if left:
                st.caption("Invoice baaki LR: " + ", ".join(str(r["lr_no"]) for r in left[:40]) + (" ..." if len(left) > 40 else ""))
        with t1:
            by = {}
            for r in rows:
                g = by.setdefault(_lr_date(r), [0, 0.0, 0.0, 0.0]); g[0] += 1; g[1] += num(r.get("freight")); g[2] += num(r.get("advance")); g[3] += num(r.get("loading")) + num(r.get("kata"))
            st.dataframe(pd.DataFrame([{"Date": dd.strftime("%d-%m-%Y"), "Day": dd.strftime("%A"), "No. of LR": v[0],
                                        "Freight": inr(v[1]), "Loading + Kata": inr(v[3]), "Advance": inr(v[2]), "Balance": inr(v[1] + v[3] - v[2])}
                                       for dd, v in sorted(by.items())]), hide_index=True, use_container_width=True)
            st.caption("Screen par sirf LR wale din. Excel mein poore samay ka har din aata hai.")
        with t2:
            bm = {}
            for r in rows:
                k = _lr_date(r).replace(day=1); g = bm.setdefault(k, [0, 0.0, 0.0, 0.0]); g[0] += 1; g[1] += num(r.get("freight")); g[2] += num(r.get("advance")); g[3] += num(r.get("loading")) + num(r.get("kata"))
            st.dataframe(pd.DataFrame([{"Month": k.strftime("%B %Y"), "No. of LR": v[0], "Freight": inr(v[1]), "Loading + Kata": inr(v[3]), "Advance": inr(v[2]),
                                        "Balance": inr(v[1] + v[3] - v[2])} for k, v in sorted(bm.items())]), hide_index=True, use_container_width=True)
        with t3:
            st.dataframe(pd.DataFrame([{"Date": _lr_date(r).strftime("%d-%m-%Y"), "LR No": r["lr_no"], "Consignor": r.get("consignor", ""),
                                        "Consignee": r.get("consignee", ""), "From": r.get("frm", ""), "To": r.get("to", ""),
                                        "Truck": r.get("truck", ""), "Freight": inr(num(r.get("freight"))), "Balance": inr(lr_amt(r)[3]), "Invoice No": lr_bill_no(r)} for r in rows]),
                         hide_index=True, use_container_width=True)
    st.download_button("📥 Excel Report download karein (LR + Invoice Summary, Day-wise, Month-wise, Details)", report_xlsx(rows, d_from, d_to, invs),
                       file_name=f"LR_Report_{d_from.strftime('%d-%m-%Y')}_to_{d_to.strftime('%d-%m-%Y')}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", type="primary", use_container_width=True)

# ---------- Password (login ID nahi, sirf password) ----------
import secrets as _secrets

def _pw_hash(pw, salt=None):
    salt = salt or _secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), bytes.fromhex(salt), 200_000).hex()
    return f"{salt}${h}"

def _pw_ok(pw, stored):
    try:
        salt, h = stored.split("$", 1)
        return hmac.compare_digest(_pw_hash(pw, salt).split("$", 1)[1], h)
    except Exception:
        return False

def pw_get():
    """Saved password ka hash ('' = abhi password nahi bana). Online ho to Supabase, warna lr.db."""
    sb = _sb()
    if sb:
        import requests
        r = requests.get(sb[0] + f"/rest/v1/{_tbl()}?select=data&lr_no=eq.{PW_ROW}", headers=sb[1], timeout=20)
        _chk(r)
        rows = r.json()
        return rows[0]["data"] if rows else ""
    with db() as c:
        r = c.execute("select v from settings where k='APP_PASSWORD_HASH'").fetchone()
    return r[0] if r and r[0] else ""

def pw_set(pw):
    hv = _pw_hash(pw)
    sb = _sb()
    if sb:
        import requests
        h = dict(sb[1]); h["Prefer"] = "resolution=merge-duplicates"
        r = requests.post(sb[0] + f"/rest/v1/{_tbl()}?on_conflict=lr_no", headers=h, timeout=20,
                          json={"lr_no": PW_ROW, "data": hv, "updated": dt.datetime.utcnow().isoformat(timespec="seconds") + "Z"})
        _chk(r)
        return
    with db() as c:
        c.execute("insert or replace into settings values('APP_PASSWORD_HASH', ?)", (hv,))

def pw_check(pw, stored):
    """Saved password, ya secrets ka MASTER_PASSWORD (password bhool jaane par)."""
    master = str(S.get("MASTER_PASSWORD", "")).strip()
    return bool(pw) and ((stored and _pw_ok(pw, stored)) or (master and hmac.compare_digest(pw, master)))

def _login_header(name, emoji="🚚", logo_file="logo.png"):
    """Login page par beech mein company ka logo aur naam (logo na ho to purana title)."""
    import base64, html as _h
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), logo_file)
    if os.path.exists(p):
        try:
            b64 = base64.b64encode(open(p, "rb").read()).decode()
            st.markdown(
                f'<div style="text-align:center;margin:6px 0 2px"><img src="data:image/png;base64,{b64}" '
                f'style="max-height:140px;max-width:85%;object-fit:contain"></div>'
                f'<h2 style="text-align:center;margin:4px 0 10px">{_h.escape(str(name))}</h2>', unsafe_allow_html=True)
            return
        except Exception:
            pass
    st.title(f"{emoji} {name}")


def login_gate():
    ss = st.session_state
    if ss.get("auth"):
        return
    try:
        stored = pw_get()
    except Exception as e:
        st.error(f"Password check nahi ho paya: {e}")
        st.stop()
    _login_header((cfg("COMPANY_NAME") or "Voice LR"), "🚚")
    if not stored:
        st.subheader("🔐 Naya password banayein")
        st.caption("Pehli baar: app ke liye password rakhein. Aage se app kholne par sirf yahi password daalna hoga.")
        with st.form("pw_new"):
            p1 = st.text_input("Naya password", type="password")
            p2 = st.text_input("Password dobara", type="password")
            if st.form_submit_button("✅ Password set karein", type="primary", use_container_width=True):
                if len(p1) < 4:
                    st.error("Password kam se kam 4 akshar ka rakhein.")
                elif p1 != p2:
                    st.error("Dono password ek jaise nahi hain.")
                else:
                    try:
                        pw_set(p1); ss["auth"] = True; st.rerun()
                    except Exception as e:
                        st.error(f"Password save nahi hua: {e}")
    else:
        st.subheader("🔐 Password daalein")
        with st.form("pw_login"):
            p = st.text_input("Password", type="password")
            if st.form_submit_button("🔓 Kholein", type="primary", use_container_width=True):
                if pw_check(p, stored):
                    ss["auth"] = True; st.rerun()
                else:
                    st.error("Password galat hai.")
    st.stop()

# ---------- QR viewer: QR scan karne par LR khulta hai ----------
if "lr" in st.query_params:
    try:
        _d = lr_from_token(str(st.query_params["lr"]))
        st.title("🚚 " + (cfg("COMPANY_NAME") or "LR"))
        st.subheader(f"LR No: {_d['lr_no']}")
        _pdf = make_pdf(_d)
        _png = pdf_to_png(_pdf)
        if _png:
            st.image(_png, use_container_width=True)
        else:
            st.info(f"{_d['frm']} se {_d['to']} | {_d['consignor']} -> {_d['consignee']} | Truck {_d['truck']}")
        st.download_button("📄 LR PDF download karein", _pdf, file_name=pdf_name(_d), mime="application/pdf",
                           use_container_width=True, type="primary")
    except Exception:
        st.error("Ye LR link sahi nahi hai ya badal diya gaya hai. Nayi QR scan karein.")
    st.stop()


# ---------- Bill QR viewer: QR scan karne par bill khulta hai ----------
if "bill" in st.query_params:
    try:
        _d, _b = bill_from_token(str(st.query_params["bill"]))
        st.title("🧾 " + (cfg("COMPANY_NAME") or "Invoice"))
        st.subheader(f"Invoice No: {_b['inv_no']}  |  LR: {_d['lr_no']}")
        _pdf = make_bill_pdf(_d, _b)
        _png = pdf_to_png(_pdf)
        if _png:
            st.image(_png, use_container_width=True)
        st.download_button("📄 Bill PDF download karein", _pdf, file_name=bill_pdf_name(_d, _b), mime="application/pdf",
                           use_container_width=True, type="primary")
    except Exception:
        st.error("Ye bill link sahi nahi hai ya badal diya gaya hai. Nayi QR scan karein.")
    st.stop()

# ---------- SOFTWARE_ACCESS (Secrets): "on" / "off" - poora software chalu ya band ----------
def access_on():
    """Secrets mein SOFTWARE_ACCESS na ho to chalu. off / false / no / 0 / band = band."""
    v = next((v for k, v in S.items() if str(k).strip().upper() == "SOFTWARE_ACCESS"), "on")
    return str(v).strip().lower() not in ("off", "false", "no", "0", "band", "stop", "disabled")

if not access_on():
    st.session_state["auth"] = False      # jo pehle se login hain wo bhi bahar
    _login_header(cfg("COMPANY_NAME") or "Voice LR")
    st.error("🔒 Software ka access abhi band hai.")
    st.info(str(S.get("ACCESS_MESSAGE") or "Dobara chalu karwane ke liye SSG Softech Solution se sampark karein: 9993199719"))
    st.caption("Aapka saara data surakshit hai.")
    st.stop()

login_gate()

# ---------- UI ----------
init()   # yahan, taaki saare helper functions pehle ban chuke hon (warna agla LR number galat aata tha)
st.title("🎤 बोलकर या फॉर्म भरकर LR बनाएं")
with st.expander("📲 Mobile par icon banayein – baar baar WhatsApp mein link na dhoondhein"):
    st.markdown(
        "Ek baar ye kar lein, phir mobile ki screen par software ka **icon** ban jayega. Us par tap karte hi software seedha khulega.\n\n"
        "**Android (Chrome):**\n"
        "1. Ye software **Chrome** mein kholein (WhatsApp ke andar khula ho to upar ⋮ dabakar **Open in Chrome** chunein).\n"
        "2. Chrome mein upar daayein **⋮ (teen dot)** dabayein.\n"
        "3. **Add to Home screen** (ya *Home screen par jodein*) dabayein, naam rakhein, phir **Add**.\n\n"
        "**iPhone (Safari):**\n"
        "1. Ye software **Safari** mein kholein.\n"
        "2. Neeche **Share ⬆️** button dabayein.\n"
        "3. **Add to Home Screen** chunkar **Add** dabayein.\n\n"
        "💡 Computer par: Chrome mein upar address bar ke paas ⭐ dabakar bookmark kar lein, ya ⋮ → *Cast, save and share* → **Install page as app**."
    )
st.caption(cfg("COMPANY_NAME"))
# ---------- 💾 Backup / Restore (saara data ek file mein; password kabhi file mein nahi jaata) ----------
def _bk_skip(k):
    k = str(k or "")
    return k == globals().get("PW_ROW", "__APP_PASSWORD__") or "PASSWORD" in k.upper()

def _bk_sb_fetch(sb):
    import requests
    out, off = [], 0
    while True:
        r = requests.get(sb[0] + "/rest/v1/" + _tbl() + f"?select=lr_no,data,updated&order=lr_no.asc&limit=1000&offset={off}", headers=sb[1], timeout=60)
        _chk(r)
        part = r.json()
        out += part; off += len(part)
        if len(part) < 1000:
            return out

def backup_make():
    """Saare LR, bill, party aur settings ek JSON dict mein."""
    out = {"app": "VoiceLR", "made": dt.datetime.now().isoformat(timespec="seconds"), "version": 1,
           "rows": [], "settings": {}, "parties": []}
    sb = _sb()
    if sb:
        for x in _bk_sb_fetch(sb):
            if not _bk_skip(x.get("lr_no")):
                out["rows"].append({"lr_no": x["lr_no"], "data": x.get("data") or "", "updated": x.get("updated") or ""})
    else:
        for d in lr_all(True):
            out["rows"].append({"lr_no": d["lr_no"], "data": json.dumps(lr_pack(d), ensure_ascii=False), "updated": d.get("_updated", "")})
    with db() as c:   # Company Details aur baaki settings
        try:
            for k, v in c.execute("select k, v from settings"):
                if not _bk_skip(k):
                    out["settings"][k] = v
        except Exception:
            pass
        try:
            out["parties"] = [r[0] for r in c.execute("select name from parties")]
        except Exception:
            pass
    return out

def backup_excel(bk):
    """Padhne layak Excel: LR sheet + Bills sheet (sirf dekhne/rakhne ke liye; restore JSON se hota hai)."""
    import io
    lrs, bills = [], []
    for x in bk["rows"]:
        if str(x["lr_no"]).startswith("__"):
            continue
        try:
            d = json.loads(x["data"])
        except Exception:
            continue
        try:
            pk, pg, ds = items_summary(d.get("items") or [])
        except Exception:
            pk, pg, ds = d.get("packages", ""), d.get("packing", ""), d.get("descr", "")
        lrs.append({"LR No": d.get("lr_no", ""), "Date": d.get("date", ""), "Consignor": d.get("consignor", ""),
                    "Consignee": d.get("consignee", ""), "From": d.get("frm", ""), "To": d.get("to", ""),
                    "Truck": d.get("truck", ""), "Packages": pk, "Packing": pg, "Description": ds,
                    "Weight": d.get("weight", ""), "Freight": d.get("freight", ""), "Advance": d.get("advance", ""),
                    "Pay Type": d.get("ftype", ""), "PO No": d.get("po_no", ""), "Bill No": (d.get("bill") or {}).get("inv_no", "")})
        b = d.get("bill")
        if b:
            bills.append({"Bill No": b.get("inv_no", ""), "Bill Date": b.get("inv_date", ""), "Party": b.get("buyer", ""),
                          "LR No": d.get("lr_no", ""), "Amount": b.get("amount", "") or d.get("freight", ""),
                          "Tax": b.get("tax", ""), "Remarks": b.get("remarks", "")})
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        pd.DataFrame(lrs or [{"LR No": ""}]).to_excel(w, sheet_name="LR", index=False)
        pd.DataFrame(bills or [{"Bill No": ""}]).to_excel(w, sheet_name="Bills", index=False)
    return buf.getvalue(), len(lrs), len(bills)

def backup_restore(bk):
    """Backup file ka data wapas daalta hai. Jo LR software mein abhi hain aur file mein nahi, wo nahi mitte."""
    rows = [x for x in bk.get("rows", []) if x.get("lr_no") and not _bk_skip(x.get("lr_no"))]
    n = 0
    sb = _sb()
    if sb:
        import requests
        h = dict(sb[1]); h["Prefer"] = "resolution=merge-duplicates"
        for i in range(0, len(rows), 500):
            part = [{"lr_no": x["lr_no"], "data": x["data"], "updated": x.get("updated") or "2000-01-01T00:00:00Z"} for x in rows[i:i + 500]]
            r = requests.post(sb[0] + "/rest/v1/" + _tbl() + "?on_conflict=lr_no", headers=h, timeout=60, json=part)
            _chk(r)
        n = len([x for x in rows if not str(x["lr_no"]).startswith("__")])
    else:
        for x in rows:
            if str(x["lr_no"]).startswith("__"):
                kv_set(x["lr_no"], x["data"])
                continue
            try:
                d = json.loads(x["data"])
            except Exception:
                continue
            d.setdefault("lr_no", x["lr_no"])
            try:
                d["packages"], d["packing"], d["descr"] = items_summary(d.get("items") or [])
            except Exception:
                pass
            for k in ("consignor", "consignee"):
                d.setdefault(k, "")
            lr_save(d); n += 1
    with db() as c:
        for k, v in (bk.get("settings") or {}).items():
            if not _bk_skip(k):
                c.execute("insert or replace into settings values(?,?)", (k, v))
        for p in bk.get("parties") or []:
            try:
                c.execute("insert or ignore into parties values(?)", (p,))
            except Exception:
                pass
    try:
        _lr_cache().clear()
    except Exception:
        pass
    st.cache_data.clear()
    return n

def backup_page():
    st.subheader("💾 Data Backup / Restore")
    if "is_super" in globals() and not is_super():
        st.warning("Backup / Restore sirf Super Admin kar sakta hai.")
        return
    try:
        where = storage_mode()
    except Exception:
        where = "Supabase (online)" if _sb() else "Is computer ki file"
    st.caption(f"Data abhi yahan hai: **{where}**. Hafte mein kam se kam ek baar backup download karke mobile / computer / Google Drive mein rakh lein.")
    st.markdown("#### 1️⃣ Backup download karein")
    if st.button("📦 Backup taiyaar karein", type="primary", key="bk_make"):
        try:
            with st.spinner("Saara data ikattha ho raha hai..."):
                bk = backup_make()
                st.session_state["_bk"] = (json.dumps(bk, ensure_ascii=False).encode("utf-8"), backup_excel(bk), bk["made"])
        except Exception as e:
            st.error(f"Backup nahi ban paya: {e}")
    if st.session_state.get("_bk"):
        js, (xl, n_lr, n_bill), made = st.session_state["_bk"]
        stamp = made[:16].replace(":", "-").replace("T", "_")
        st.success(f"Backup taiyaar ({made[:16].replace('T', ' ')}): **{n_lr} LR**, **{n_bill} Bill**.")
        a, b_ = st.columns(2)
        a.download_button("⬇️ Poora Backup (.json) – restore ke liye", js, f"VoiceLR_Backup_{stamp}.json", "application/json",
                          use_container_width=True, key="bk_dl_json")
        b_.download_button("⬇️ Excel (LR + Bills) – dekhne ke liye", xl, f"VoiceLR_Data_{stamp}.xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", use_container_width=True, key="bk_dl_xl")
        st.caption("🔒 Password backup file mein nahi jaata. JSON file sambhal kar rakhein, isme aapka poora data hai.")
    st.divider()
    st.markdown("#### 2️⃣ Backup se data wapas laayein (Restore)")
    st.caption("Pehle liya hua **.json** backup chunein. File ke LR / Bill software mein wapas aa jayenge. Jo LR abhi software mein hain aur file mein nahi, wo nahi mitenge. Same LR number ho to file wala data lag jayega.")
    up = st.file_uploader("Backup file (.json)", type=["json"], key="bk_up")
    if up is not None:
        try:
            bk = json.loads(up.getvalue().decode("utf-8"))
            assert isinstance(bk, dict) and isinstance(bk.get("rows"), list)
        except Exception:
            st.error("Ye sahi backup file nahi hai. Isi software ka '📦 Backup' wala .json file chunein.")
            return
        n = len([x for x in bk["rows"] if not str(x.get("lr_no", "")).startswith("__")])
        nb = 0
        for x in bk["rows"]:
            try:
                nb += 1 if json.loads(x.get("data") or "{}").get("bill") else 0
            except Exception:
                pass
        st.info(f"File: {str(bk.get('made', ''))[:16].replace('T', ' ')} ka backup – **{n} LR**, **{nb} Bill**.")
        ok = st.checkbox("Haan, main is backup ka data software mein wapas daalna chahta hoon", key="bk_ok")
        if st.button("♻️ Restore karein", type="primary", disabled=not ok, key="bk_restore"):
            try:
                with st.spinner("Data wapas daala ja raha hai..."):
                    cnt = backup_restore(bk)
                st.success(f"✅ {cnt} LR wapas aa gaye. 'Saved LR' / 'Saved Bills' mein dekh lein.")
            except Exception as e:
                st.error(f"Restore nahi ho paya: {e}")

MENU = ["Naya LR", "Saved LR", "🚛 Truck Report", "🧾 Bill", "🗂️ Saved Bills", "🏢 Parties", "📒 LR Register", "📊 Reports", "Company Details", "💾 Backup", "🔐 Password"]
if st.session_state.get("_open_bill_next"):
    open_bill_cb(st.session_state.pop("_open_bill_next"))
page = st.radio("Menu", MENU, horizontal=True, key="page", label_visibility="collapsed")

if page == "💾 Backup":
    backup_page()

if page == "🔐 Password":
    st.subheader("Password badlein")
    with st.form("pw_change", clear_on_submit=True):
        old = st.text_input("Purana password", type="password")
        n1 = st.text_input("Naya password", type="password")
        n2 = st.text_input("Naya password dobara", type="password")
        if st.form_submit_button("💾 Password badlein", type="primary", use_container_width=True):
            try:
                if not pw_check(old, pw_get()):
                    st.error("Purana password galat hai.")
                elif len(n1) < 4:
                    st.error("Naya password kam se kam 4 akshar ka rakhein.")
                elif n1 != n2:
                    st.error("Naye dono password ek jaise nahi hain.")
                else:
                    pw_set(n1)
                    st.success("Password badal gaya. Agli baar naya password daalein.")
            except Exception as e:
                st.error(f"Password nahi badla: {e}")
    st.caption("Password bhool jaayein to Streamlit Secrets mein MASTER_PASSWORD = \"koi password\" daalkar usse khol sakte hain, phir yahan naya password rakh dein.")
    st.divider()
    if st.button("🚪 Logout", use_container_width=True):
        st.session_state["auth"] = False
        st.rerun()

if page == "🧾 Bill":
    bill_page()

if page == "🚛 Truck Report":
    truck_page()

if page == "🗂️ Saved Bills":
    saved_bills_page()

if page == "🏢 Parties":
    parties_page()

if page == "📒 LR Register":
    register_page()

if page == "📊 Reports":
    reports_page()


if page == "Naya LR":
    if st.session_state.get("edit_lr"):
        st.info(f"✏️ Edit mode: LR {st.session_state['edit_lr']} - badlav karke PDF download karein, LR apne aap update ho jaayega.")
    _g = st.session_state.get("audio_gen", 0)
    st.audio_input("🎤 Mic dabake bolein, phir rok dein", key=f"mic_{_g}")
    st.file_uploader("📁 Ya voice file upload karein (WhatsApp voice note, mp3, m4a, wav, ogg, opus)",
                     type=["wav", "mp3", "m4a", "aac", "ogg", "opus", "oga", "flac"], key=f"upl_{_g}")
    st.text_area("Ya yahan type karein / bola hua text edit karein", key="spoken", height=80)
    st.button("🤖 Form bharein", type="primary", use_container_width=True, on_click=do_fill)
    if "msg" in st.session_state:
        kind, txt = st.session_state.pop("msg")
        getattr(st, kind)(txt)

    st.subheader("LR Form")
    c1, c2 = st.columns(2)
    c1.text_input("LR No.", key="f_lr_no")
    c2.date_input("Date", key="f_date")
    _no = _norm_no(st.session_state["f_lr_no"])
    if _no and _no in lr_numbers() and _norm_no(st.session_state.get("edit_lr")) != _no:
        st.warning(f"⚠️ LR {st.session_state['f_lr_no'].strip()} pehle se ban chuki hai! Naya LR number daalein, "
                   "ya purani LR badalni ho to 'Saved LR' se Edit karein.")
    st.session_state["_pb_full"] = True
    _party_block()
    st.session_state["_pb_full"] = False
    t1, t2 = st.columns(2)
    t1.selectbox("📋 Purana truck chunein", truck_names(), index=None, key="pick_truck", placeholder="Truck number type karke dhoondhein", on_change=_place_pick_cb, args=("truck",))
    t2.text_input("Lorry No.", key="f_truck", placeholder="jaise MH-25-U-4201")
    v1, v2, v3 = st.columns(3)
    v1.text_input("Driver Name", key="f_driver"); v2.text_input("Driver's Mobile No.", key="f_driver_mob"); v3.text_input("D.L. No.", key="f_dl_no")
    st.radio("GST Payable By", GST_BY, key="f_gst_by", horizontal=True)
    st.markdown("**Items** (No. of Articles · Packing · Nature of Goods · Weight sirf pehli line mein)")
    _wtext, _ = parse_wt(st.session_state["f_weight"])
    for i in range(int(st.session_state["n_items"])):
        if i:
            st.markdown(f"<div style='margin-top:4px;font-size:0.85em;opacity:.7'>Item {i + 1}</div>", unsafe_allow_html=True)
        if i == 0:
            a, b, w1, w2 = st.columns([1, 1.6, 1.5, 1.1])
        else:   # doosre item mein weight nahi - khaali jagah na bane
            a, b = st.columns([1, 1.6])
        a.text_input("No. of Articles", key=f"f_ipk_{i}", placeholder="510")
        b.text_input("Packing", key=f"f_ipack_{i}", placeholder="Bags")
        # Description: poori chaudai, 2 line ooncha - lamba description poora dikhe
        st.text_area("Nature of Goods (said to contain)", key=f"f_idesc_{i}", height=72, placeholder="jaise Soyabean")
        if i == 0:   # Actual / Charged weight sirf pehle item ke saath; 2nd, 3rd item mein khaali
            w1.text_input("Weight", key="f_weight", placeholder="25.610 MT", on_change=_lr_rate_cb,
                          help="Unit saath mein likhein: 25.610 MT, 500 KG ya Fixed. Sirf number likha to 100 se kam = MT (ton), 100 ya zyada = KG.")
            w2.text_input("LR par chhapega", value=_wtext, disabled=True)
    i1, i2 = st.columns(2)
    i1.button("➕ Item jodein", use_container_width=True, on_click=add_item, disabled=st.session_state["n_items"] >= MAXI)
    i2.button("➖ Aakhri item hatayein", use_container_width=True, on_click=del_item, disabled=st.session_state["n_items"] <= 1)
    r1, r2, r3 = st.columns(3)
    r1.text_input("Rate Rs.", key="f_rate", on_change=_lr_rate_cb, placeholder="jaise 1700",
                  help="Rate daalte hi Freight apne aap ban jaata hai (Weight x Rate, poore rupaye mein). Freight haath se bhi badal sakte hain. Ye rate bill mein bhi jaata hai.")
    r2.selectbox("Rate kis par", list(RATE_UNITS), key="f_runit", format_func=RATE_UNITS.get, on_change=_lr_rate_cb)
    if num(st.session_state.get("f_rate")):
        r3.caption(f"Freight = {st.session_state.get('f_weight') or '?'} x Rs {st.session_state['f_rate']} {RATE_UNITS[st.session_state['f_runit']].lower()}")
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.selectbox("Freight type", ["TBB", "To Pay", "Paid"], key="f_ftype")
    c2.text_input("Freight Rs.", key="f_freight"); c3.text_input("Advance Rs.", key="f_advance"); c4.text_input("Loading Rs.", key="f_loading"); c5.text_input("Kata Rs.", key="f_kata", placeholder="jaise 300")
    c1, c2 = st.columns(2)
    c1.text_input("Value", key="f_value")
    c2.text_input("Invoice Number (ek se zyada ho to comma se alag karein)", key="f_invoice")
    c1.text_input("PO Number", key="f_po", placeholder="Purchase Order no. (na ho to khaali)")
    tot = num(st.session_state["f_freight"])
    _ld, _kt, _ad = num(st.session_state["f_loading"]), num(st.session_state["f_kata"]), num(st.session_state["f_advance"])
    st.write(f"**Total: Rs {F.rs(tot + _ld + _kt - _ad)}**  (Freight {F.rs(tot)} + Loading {F.rs(_ld)} + Kata {F.rs(_kt)} − Advance {F.rs(_ad)})")

    st.checkbox("✍️ Digital signature lagayein", value=True, key="f_sign")
    d = {k: st.session_state["f_" + k] for k in KEYS}
    d["items"] = get_items(st.session_state)
    d["packages"], d["packing"], d["descr"] = items_summary(d["items"])
    d["sign"] = st.session_state["f_sign"]
    d["weight"], d["wunit"] = parse_wt(st.session_state["f_weight"])
    d["cweight"] = ""; d["cunit"] = d["wunit"]
    d["consignor_addr"] = str(st.session_state["f_cnor_addr"]).strip(); d["consignee_addr"] = str(st.session_state["f_cnee_addr"]).strip()
    d["gst_by"] = st.session_state["f_gst_by"]
    d["truck"] = str(d["truck"] or "").strip().upper()
    d["ftype"] = st.session_state["f_ftype"]; d["date"] = str(st.session_state["f_date"])
    d["consignor_gst"] = str(st.session_state["f_cnor_gst"]).strip().upper()
    d["consignee_gst"] = str(st.session_state["f_cnee_gst"]).strip().upper()
    d["po_no"] = str(st.session_state.get("f_po", "")).strip()
    d["rate"] = str(st.session_state.get("f_rate", "")).strip(); d["runit"] = st.session_state.get("f_runit", "MT")
    copy_choice("ncopy_new")
    b1, b2, b3 = st.columns(3)
    editing = st.session_state.get("edit_lr")
    sv = "💾 Update" if editing else "💾 Save"
    pdf = make_pdf(d)
    fname = pdf_name(d)
    wa_to = cfg("WA_TO")
    if wa_ready() and wa_number(wa_to):
        st.checkbox(f"📲 PDF download karte hi WhatsApp par {wa_number(wa_to)} ko bhejein", value=True, key="f_wa")
    send = wa_ready() and wa_number(wa_to) and st.session_state.get("f_wa", True)
    if send:
        summary = f"{d['lr_no']} | {d['frm']} se {d['to']} | {d['consignor']}"[:200]
        caption = f"LR No: {d['lr_no']}\n{d['frm']} to {d['to']}\nConsignor: {d['consignor']}\nConsignee: {d['consignee']}\nTruck: {d['truck']}\nGoods: {d['packages']} {d['packing']} {d['descr']}"
        b1.button(f"{sv} + 📄 PDF + WhatsApp", use_container_width=True, type="primary", key='dfr2509', on_click=_defer_cb, args=('dfr2509',))
        _run_defer('dfr2509', dl_cb, (d, pdf, fname, wa_to, caption, summary), dl=(pdf, fname))
    else:
        b1.button(f"{sv} + 📄 PDF", use_container_width=True, type="primary", key='dfr2512', on_click=_defer_cb, args=('dfr2512',))
        _run_defer('dfr2512', dl_cb, (d,), dl=(pdf, fname))
        if not wa_ready():
            st.caption("WhatsApp par apne aap bhejne ke liye secrets mein WA_TOKEN aur WA_PHONE_ID daalein.")
    try:
        b3.download_button("🔳 QR (PNG)", qr_png(lr_qr_payload(d)), file_name=f"{d['lr_no']}_QR.png", mime="image/png", use_container_width=True)
    except Exception as e:
        b3.caption(f"QR nahi bana: {e}")
    b2.button(f"{sv} + 🖨️ Print", use_container_width=True, key='dfr2520', on_click=_defer_cb, args=('dfr2520',))
    _run_defer('dfr2520', save_print_cb, (d,))
    if st.session_state.pop("do_print_lr", False):
        st.caption("LR save ho gaya. Print window na khule (mobile par) to ye button dabayein:")
        print_button(pdf, "🖨️ LR Print karein", "plr", auto=True)
    if "msg2" in st.session_state:
        kind, txt = st.session_state.pop("msg2")
        getattr(st, kind)(txt)
    with st.expander("👁️ LR ka preview"):
        _png = pdf_to_png(pdf)
        if _png:
            st.image(_png, use_container_width=True)
    st.button("🧾 Is LR ka Bill banayein", use_container_width=True, key='dfr2531', on_click=_defer_cb, args=('dfr2531',))
    _run_defer('dfr2531', bill_from_form_cb, (d,))
    st.button("➕ Naya LR (form saaf)", use_container_width=True, on_click=reset_form)


def _lr_table(df):
    """Saved LR list: line par click karke LR chunein. Chuni hui rows lautata hai."""
    st.caption("👇 List mein kisi bhi LR ki line par click karein, neeche uske Edit / Bill / Print button aa jayenge.")
    try:
        ev = st.dataframe(df, use_container_width=True, hide_index=True, on_select="rerun",
                          selection_mode="single-row", key="lr_table")
        return list(ev.selection.rows) if ev is not None else []
    except TypeError:   # bahut purana Streamlit
        st.dataframe(df, use_container_width=True, hide_index=True)
        return []


def _lr_pick_ui(shown, sel):
    """List click ya LR number se ek LR chunein; kuch na chuna ho to None."""
    j1, _j2 = st.columns([3, 1])
    jn = j1.text_input("Ya LR number likhein", key="lr_jump", placeholder="LR number").strip().upper()
    if jn:
        hit = [i for i, r in enumerate(shown) if str(r.get("lr_no", "")).strip().upper() == jn]
        if hit:
            pick = hit[0]
        else:
            j1.caption("Ye LR number list mein nahi mila.")
            return None
    elif sel and sel[0] < len(shown):
        pick = sel[0]
    else:
        st.info("Upar list mein LR par click karein (ya LR number likhein).")
        return None
    r_ = shown[pick]
    st.markdown(f"**Chuna gaya LR: {r_.get('lr_no', '')}** | {r_.get('date', '')} | {r_.get('consignor', '')} ➜ {r_.get('consignee', '')}")
    return pick


if page == "Saved LR":
    st.caption("Storage: " + storage_mode())
    try:
        rows = lr_all()
    except Exception as e:
        rows = []
        st.error(f"Saved LR nahi mil paye: {e}")
    if not rows:
        st.info("Abhi koi LR save nahi hua. PDF download karte hi LR apne aap save ho jaata hai.")
    else:
        q = st.text_input("🔎 Khojein (LR number, party, truck, city...)", key="lr_q").strip().lower()
        def _line(r):
            return " ".join(str(r.get(k, "")) for k in ("lr_no", "consignor", "consignee", "frm", "to", "truck", "invoice")).lower()
        shown = [r for r in rows if q in _line(r)] if q else rows
        def _dd(x):
            try:
                return dt.date.fromisoformat(str(x)).strftime("%d-%m-%Y")
            except ValueError:
                return str(x)
        df = pd.DataFrame([{"LR No": r["lr_no"], "Date": _dd(r["date"]), "Consignor": r["consignor"], "Consignee": r["consignee"],
                            "From": r["frm"], "To": r["to"], "Truck": r["truck"], "Weight": wtxt(r), "Freight": r["freight"],
                            "Advance": r["advance"], "Invoice": r["invoice"],
                            "Bill No": (r.get("bill") or r.get("billed_in") or {}).get("inv_no", "")} for r in shown])
        _sel_rows = _lr_table(df)
        if shown:
            idx = _lr_pick_ui(shown, _sel_rows)
            if idx is not None:
                e1, e2 = st.columns(2)
                e1.button("✏️ Ye LR edit karein / PDF dobara banayein", type="primary", use_container_width=True,
                          on_click=edit_lr_cb, args=(shown[idx],))
                e2.button("🧾 Bill dekhein" if (shown[idx].get("bill") or shown[idx].get("billed_in")) else "🧾 Is LR ka Bill banayein", use_container_width=True,
                          on_click=open_bill_cb, args=(shown[idx]["lr_no"],))
                copy_choice("ncopy_saved")
                p1, p2 = st.columns(2)
                with p1:
                    try:
                        print_button(make_pdf(shown[idx]), f"🖨️ LR {shown[idx]['lr_no']} Print", "slr")
                    except Exception as e:
                        st.caption(f"LR print nahi bana: {e}")
                with p2:
                    if shown[idx].get("bill"):
                        try:
                            print_button(make_bill_pdf(shown[idx], shown[idx]["bill"]), f"🖨️ Bill {shown[idx]['bill'].get('inv_no', '')} Print", "sbill")
                        except Exception as e:
                            st.caption(f"Bill print nahi bana: {e}")
        else:
            st.warning("Koi LR nahi mila.")
        st.download_button("⬇️ Excel/CSV", df.to_csv(index=False).encode("utf-8-sig"), "lr_list.csv", "text/csv")

if page == "Company Details":
    st.caption("Ye details LR ke PDF mein upar chhapti hain. Badalkar Save karein.")
    FIELDS = [("COMPANY_NAME", "Company ka naam"), ("LR_TAGLINE", "LR par naam ke neeche wali line"), ("DAILY_SERVICE", "LR par Daily Service wali line"),
              ("TAGLINE", "Invoice par naam ke neeche wali line"), ("COMPANY_ADDRESS", "Poora address"),
              ("MOBILES", "Mobile numbers (comma se alag)"), ("TEL", "Tel. No. (invoice par)"), ("EMAIL", "Email"),
              ("PAN", "PAN No. (invoice par)"), ("GSTIN", "Company ka GSTIN (na ho to khaali)"), ("JURISDICTION", "Jurisdiction"),
              ("LR_FOOTER", "LR ke sabse neeche wali line"),
              ("LR_PREFIX", "LR number ka prefix (na ho to khaali)"), ("LR_START", "Is software se pehla LR number"),
              ("BILL_PREFIX", "Bill number ka prefix (na ho to khaali)"), ("BILL_START", "Is software se pehla Bill number"),
              ("LR_COPIES", "LR ki copies (comma se alag; har copy ka alag page)"),
              ("BILL_COPIES", "Bill ki copies (comma se alag, jaise ORIGINAL,DUPLICATE; khaali = 1 copy bina naam)"),
              ("WT_HEAD", "Invoice mein weight column ka naam (jaise Weight Kgs ya Weight MT)"), ("LR_QR", "LR par QR chhapna hai? (Yes / No)"),
              ("BANK_NAME", "Bank ka naam"), ("BANK_BRANCH", "Bank Branch"), ("BANK_AC", "Bank A/c No."), ("BANK_IFSC", "IFSC Code"),
              ("APP_URL", "App ka online link (QR scan par LR/bill isi se khulega, jaise https://xxxx.streamlit.app)"),
              ("WA_TO", "WhatsApp number jis par LR PDF jaana hai (country code ke saath)")]
    with st.form("company"):
        vals = {k: st.text_input(lab, value=cfg(k), key="cfg_" + k) for k, lab in FIELDS}
        logo = st.file_uploader("Logo (png/jpg) - LR ke upar-baayen kone mein lagega", type=["png", "jpg", "jpeg"])
        stamp_up = st.file_uploader("Rubber stamp (png/jpg) - bill par sign ke saath lagega", type=["png", "jpg", "jpeg"])
        sign_up = st.file_uploader("Digital signature (png/jpg) - LR aur invoice dono par lagega", type=["png", "jpg", "jpeg"])
        qr_up = st.file_uploader("Bank ka asli Payment QR (png/jpg) - upload karne par invoice mein yahi QR chhapega", type=["png", "jpg", "jpeg"])
        qr_del = st.checkbox("Payment QR hatayein (software wala bill QR wapas)") if os.path.exists(PAYQR) else False
        if st.form_submit_button("💾 Save Company Details", use_container_width=True):
            with db() as c:
                for k, v in vals.items():
                    c.execute("insert or replace into settings values(?,?)", (k, v.strip()))
            try:
                if qr_del and qr_up is None:
                    os.remove(PAYQR)
                if qr_up is not None:   # QR ko jaisa hai waisa hi rakho, taaki scan ho
                    from PIL import Image
                    Image.open(io.BytesIO(qr_up.getvalue())).convert("RGB").save(PAYQR, "PNG")
                if logo is not None:
                    open(LOGO, "wb").write(prep_png(logo.getvalue(), max_w=420))
                if stamp_up is not None:
                    open(STAMP, "wb").write(prep_png(stamp_up.getvalue(), ink=(88, 60, 185), max_w=900))
                if sign_up is not None:
                    open(SIGN, "wb").write(prep_png(sign_up.getvalue(), ink=(20, 50, 200), max_w=700))
            except Exception as e:
                st.error(f"Image process nahi hui: {e}")
            st.success("Save ho gaya. Ab se PDF mein ye details aayengi.")
    cc1, cc2 = st.columns(2)
    if os.path.exists(LOGO):
        cc1.image(LOGO, width=90, caption="Current logo")
    if os.path.exists(SIGN):
        cc2.image(SIGN, width=140, caption="Current signature")
    if os.path.exists(STAMP):
        st.image(STAMP, width=200, caption="Current rubber stamp")

st.session_state.pop("_defer", None)   # na chala ho to agli baar mat chalao
