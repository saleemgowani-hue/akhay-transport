AKSHAY TRANSPORT  -  Voice LR, Invoice aur Truck Report
SSG Softech Solution

LAPTOP PAR CHALANE KE STEPS (Windows)
1. Python 3.10+ install karein (python.org) - "Add Python to PATH" zaroor tick karein.
2. ZIP ko extract karein.
3. run.bat par double-click karein.
   - Pehli baar internet chahiye (libraries install hongi, 2-5 minute).
   - Notepad khulega: GEMINI_API_KEY daalkar save karein (sirf voice ke liye chahiye).
4. Browser mein http://localhost:8501 khulega. Pehli baar apna password banayein.
5. "Shortcut to Desktop.bat" chalane se Desktop par icon ban jaata hai.

SABSE PEHLE CHECK KAREIN (Company Details page)
- Pehla LR number 11257 aur pehla Bill number 1693 rakha hai (photo ki LR 11256 aur Bill 1692 ke baad). Alag ho to badal dein.
- Bank ka asli Payment QR upload kar dein. Tab tak invoice par software ka bill QR chhapega.

LR
- Bolkar ya haath se bharein: Lorry No., Consignor, Consignee, From, To, Driver, GST Payable By, Goods, Weight, Rate, Advance, Loading, Kata.
- Freight = Weight x Rate apne aap (poore rupaye mein). Total = Freight + Loading + Kata - Advance.
- Weight mein sirf number likha to 100 se kam = MT (ton), 100 ya zyada = KG.
- Invoice No., PO No., Value aur GSTIN sirf bharne par hi LR par chhapte hain.
- "Save + PDF" ya "Save + Print". 1 copy ya 4 copies (naam upar daayein khaali khane mein).

INVOICE (Bill)
- "Bill" page par LR chunein. LR ki details (Kata aur Loading bhi) apne aap aati hain. Kata, Loading aur ek doosra charge jod sakte hain.
- Ek bill mein kai LR jod sakte hain. LR zyada hon to akshar chhote, phir doosra page.
- P.L.R No. mein apna LR number apne aap aata hai, badal ya mita sakte hain.
- GST: "Non GST" (jaisa aapke bill mein hai) ya "GST (RCM 5%)" - RCM ki ek line chhapti hai, total mein nahi judti.

TRUCK REPORT
- "Truck Report" page par truck number chunein. Ek din ki loading, apni dates, ya shuru se ab tak.
- Saari LR, goods, packages, weight, freight, advance, balance aur To Pay ka kul. PDF, Excel aur Print.
- MH-25-U-4201, MH25U4201 aur mh 25 u 4201 ek hi truck maana jaata hai.

BAAKI PAGE
- Saved LR (edit, print), Saved Bills, Parties (GSTIN/address yaad), LR Register (Excel), Password.
- Reports: LR Summary (To Pay/Paid/TBB, invoice bana ya baaki, day/month-wise) aur Invoice Summary (party-wise, month-wise, list). Excel mein dono.

DATA
- Laptop par data lr.db file mein rehta hai. Backup ke liye is file ko copy karein. UPDATE karte waqt lr.db aur .streamlit\secrets.toml ko mat chhedein.
- Online (Streamlit Cloud) ke liye SUPABASE_SETUP.txt padhein. Data apne alag table lr_akshay mein jaata hai.
- Online par Company Details mein kiya badlaav app restart hone par mit sakta hai; pakka rakhne ke liye wahi naam Secrets mein daalein (jaise LR_START = "12001").
