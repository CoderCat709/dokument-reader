#!/usr/bin/env python3
"""
DocScan - scans PDF and Word documents (especially delivery documents)
and summarises what you need to do.

Usage:
    python docscan.py                      -> opens the window (GUI)
    python docscan.py file1.pdf file2.docx -> prints summaries in the terminal
    python docscan.py C:\\folder            -> scans every PDF/DOCX in the folder
    python docscan.py --ai file.pdf        -> use Claude for the summary
                                              (needs ANTHROPIC_API_KEY + `pip install anthropic`)

Works offline by default (rule-based, English + Norwegian).
Install:  pip install pypdf python-docx
"""
import os
import re
import sys
from datetime import datetime
from pathlib import Path

SUPPORTED = {".pdf", ".docx"}

# --------------------------------------------------------------------------
# 1. Text extraction
# --------------------------------------------------------------------------

def extract_text(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".pdf":
        from pypdf import PdfReader
        try:
            reader = PdfReader(str(path))
            if reader.is_encrypted:
                reader.decrypt("")
        except Exception as e:
            if "cryptography" in str(e):
                raise RuntimeError("Denne PDF-en er AES-kryptert. Kjør: python -m pip install cryptography")
            raise RuntimeError("PDF-en er passordbeskyttet eller kan ikke åpnes: " + str(e)[:120])
        pages = [(p.extract_text() or "") for p in reader.pages]
        text = "\n".join(pages)
        if len(text.strip()) < 20:
            raise RuntimeError(
                "No readable text found - this looks like a scanned image PDF. "
                "It needs OCR first (e.g. run it through Adobe or ocrmypdf)."
            )
        return text
    if ext == ".docx":
        import docx
        d = docx.Document(str(path))
        parts = [p.text for p in d.paragraphs]
        for table in d.tables:
            for row in table.rows:
                cells = []
                for c in row.cells:
                    t = c.text.strip().replace("\n", " ")
                    if t and (not cells or cells[-1] != t):  # skip merged duplicates
                        cells.append(t)
                parts.append(" | ".join(cells))
        # headers / footers often hold order numbers and addresses
        for s in d.sections:
            parts += [p.text for p in s.header.paragraphs]
            parts += [p.text for p in s.footer.paragraphs]
        return "\n".join(parts)
    raise RuntimeError(f"Unsupported file type: {ext}")


# --------------------------------------------------------------------------
# 2. Rule-based analysis
# --------------------------------------------------------------------------

# label patterns -> (display name, regex capturing the value after the label)
FIELDS = [
    ("Delivery note / reference", r"(?:delivery[ \t]*note(?:[ \t]*(?:no|nr|number)\.?)?|delivery[ \t]*(?:no|number)\.?|waybill|consignment(?:\s*note)?|f[øo]lgeseddel|leveringsnr\.?|sendingsnr\.?|tracking(?:[ \t]*(?:no|number|nr))?)[ \t]*[:#.\-]?[ \t]*((?=[A-Z0-9\-/]*\d)[A-Z0-9][A-Z0-9\-/]{3,})"),
    ("Order number", r"(?:order\s*(?:no|number|nr|#)\.?|purchase\s*order|PO\s*(?:no|number|#)?|ordre(?:nr|nummer)?\.?|bestillingsnr\.?)[ \t]*[:#.\-]?[ \t]*((?=[A-Z0-9\-/]*\d)[A-Z0-9][A-Z0-9\-/]{2,})"),
    ("Invoice number", r"(?:invoice\s*(?:no|number|nr|#)\.?|faktura(?:nr|nummer)?\.?)[ \t]*[:#.\-]?[ \t]*((?=[A-Z0-9\-/]*\d)[A-Z0-9][A-Z0-9\-/]{2,})"),
    ("Customer ref.", r"(?:customer\s*ref(?:erence)?|your\s*ref(?:erence)?|v[åa]r\s*ref|deres\s*ref|kundenr\.?)\s*[:#.\-]?\s*([^\n]{2,40})"),
    ("Supplier / sender", r"(?:supplier|sender|shipper|from|leverand[øo]r|avsender|fra)\s*[:\-]\s*([^\n]{2,70})"),
    ("Deliver to", r"(?:deliver(?:y)?\s*to|ship\s*to|consignee|recipient|mottaker|leveres\s*til|leveringsadresse|delivery\s*address)\s*[:\-]\s*([^\n]{2,90})"),
    ("Carrier", r"(?:carrier|transporter|freight\s*forwarder|fraktf[øo]rer|transport[øo]r)\s*[:\-]\s*([^\n]{2,60})"),
    ("Weight", r"(?:total\s*)?(?:gross\s*)?(?:weight|vekt)\s*[:\-]?\s*([\d.,]+\s*(?:kg|t|lbs?|tonn))"),
    ("Packages / pallets", r"(\d+\s*(?:pallets?|pallet|pcs\.? of pallets?|packages?|parcels?|cartons?|boxes|colli|paller?|kolli|pakker|kasser|esker))"),
]

DATE_PATTERNS = [
    r"\b\d{1,2}[./-]\d{1,2}[./-]\d{2,4}\b",
    r"\b\d{4}-\d{2}-\d{2}\b",
    r"\b\d{1,2}\.?\s+(?:jan(?:uary|uar)?|feb(?:ruary|ruar)?|mar(?:ch|s)?|apr(?:il)?|may|mai|jun(?:e|i)?|jul(?:y|i)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|okt(?:ober)?|nov(?:ember)?|dec(?:ember)?|des(?:ember)?)\.?,?\s+\d{2,4}\b",
]
DATE_RE = re.compile("|".join(DATE_PATTERNS), re.I)

# date context words -> label
DATE_LABELS = [
    ("Leveringsdato", r"deliver|leveringsdato|leveres|levering|arriv|eta\b|ankomst"),
    ("Hente-/sendedato", r"pick[- ]?up|collect|ship(?:ping|ped)?\s*date|dispatch|hentes|henting|avsendt|sendt"),
    ("Frist", r"due|deadline|no later than|by\s|latest|innen|frist|senest|forfall"),
    ("Ordredato", r"order\s*date|ordredato|bestilt"),
    ("Dokumentdato", r"\bdate\b|dato|issued|utstedt"),
]

# lines that read as an instruction / something the reader must do
ACTION_RE = re.compile(
    r"\b(must|shall|should|need(?:s)? to|required?|requirement|please|ensure|make sure|"
    r"remember|do not|don'?t|never|always|only|mandatory|obligatory|"
    r"sign|signature|stamp|confirm|acknowledge|inspect|check|verify|count|"
    r"report|notify|contact|call|phone|email|e-mail|book|schedule|arrange|"
    r"bring|bring along|provide|submit|return|send back|collect|pick up|unload|"
    r"store|keep|handle with care|"
    r"m[åa]\b|skal\b|b[øo]r\b|husk|vennligst|sjekk|kontroller|signer|bekreft|"
    r"ring\b|kontakt|meld fra|varsle|bestill|hent(?:es)?\b|ta med|"
    r"ikke\b|aldri|alltid|kun\b|obligatorisk|p[åa]krevd|kreves)",
    re.I,
)

# special handling / risk flags
FLAGS = [
    ("Skjørt - håndteres forsiktig", r"fragile|handle with care|skj[øo]rt|forsiktig"),
    ("Temperaturkontrollert", r"refrigerat|chilled|frozen|cold chain|temperature|temperatur|kj[øo]l|frys|[-+]?\d+\s*°\s*C"),
    ("Farlig gods (ADR/IMDG)", r"\bADR\b|dangerous goods|hazard|IMDG|UN\s?\d{4}|farlig gods|farlig"),
    ("Tungt / krever løfteutstyr", r"forklift|pallet\s*truck|heavy|crane|truck\b|l[øo]ftehjelp|tung"),
    ("Avtale / tidsvindu kreves", r"appointment|time\s*slot|booking|avtale|tidsvindu|timebestilling|forh[åa]ndsvarsl"),
    ("Signatur / leveringsbevis", r"signature|signed|proof of delivery|\bPOD\b|signatur|kvittering|leveringsbevis"),
    ("Toll / tolldokumenter", r"customs|tariff|HS\s*code|EORI|toll|tollagent"),
    ("Skade / avvik må meldes", r"damage|discrepanc|shortage|claim|skade|avvik|reklamasjon|mangel"),
    ("IT-utstyr (serienummer/modell/lisens)", r"serial\s*(?:no|number)|serienummer|\bS/N\b|service\s*tag|licen[sc]e|lisens|firmware|laptop|b[æe]rbar|switch|router|access\s*point|monitor|skjerm|server|docking|chromebook|ipad|iphone"),
    ("Installasjon / oppsett kreves", r"install|configur|konfigur|oppsett|setup|enroll|intune|jamf|active\s*directory|azure|vpn|nettverk|network|vlan|imaging"),
    ("Garanti / support", r"warranty|garanti|support|\bSLA\b|rma\b|service\s*agreement|serviceavtale"),
    ("Åpningstider / adkomst",r"opening hours|open\s+\d|access|gate|ramp|[åa]pningstid|port\b|rampe"),
]

PHONE_RE = re.compile(r"(?<![\w-])(?:(?:\+|00)\d{2}[ ]?)?\d{2,3}(?:[ ]\d{2,3}){2,3}(?![\w-])|(?<![\w-])\d{8}(?![\w-])")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")

# product / quantity lines, e.g. "12 x Widget", "Widget 24 pcs", "Qty: 5"
ITEM_RE = re.compile(
    r"(\b\d+(?:[.,]\d+)?\s*(?:x|pcs?|stk|ea|units?|enheter|st\.)\b)|(\b(?:qty|quantity|antall|stk)\s*[:.]?\s*\d+)",
    re.I,
)


def _lines(text: str):
    out = []
    for raw in text.replace("\r", "").split("\n"):
        s = re.sub(r"\s+", " ", raw).strip()
        if s:
            out.append(s)
    return out


def _clean_value(v: str) -> str:
    return v.strip(" .:;-|\t")


def analyse(text: str, name: str = "") -> dict:
    lines = _lines(text)
    flat = "\n".join(lines)

    # -- key fields
    fields = {}
    for label, pat in FIELDS:
        m = re.search(pat, flat, re.I)
        if m:
            val = _clean_value(re.split(r"\.\s+(?=[A-ZÆØÅ])", m.group(1))[0])
            if val and label not in fields:
                fields[label] = val

    # -- dates with a label based on the line they appear on
    dates = []
    seen = set()
    for ln in lines:
        for dm in DATE_RE.finditer(ln):
            d = dm.group(0)
            if d in seen:
                continue
            label = "Dato"
            for lab, pat in DATE_LABELS:
                if re.search(pat, ln, re.I):
                    label = lab
                    break
            seen.add(d)
            dates.append((label, d))

    # -- actions: sentences/lines that contain instruction words
    actions = []
    seen_a = set()
    for ln in lines:
        if len(ln) < 12 or len(ln) > 400:
            continue
        # skip pure table rows full of digits
        if sum(ch.isdigit() for ch in ln) > len(ln) * 0.5:
            continue
        for sent in re.split(r"(?<=[.!?])\s+(?=[A-ZÆØÅ])", ln):
            sent = sent.strip()
            if len(sent) >= 12 and ACTION_RE.search(sent):
                key = sent.lower()
                if key not in seen_a:
                    seen_a.add(key)
                    actions.append(sent)

    # -- flags
    flags = [(label, True) for label, pat in FLAGS if re.search(pat, flat, re.I)]
    flags = [l for l, _ in flags]

    # -- contacts
    emails = sorted(set(EMAIL_RE.findall(flat)))
    phones = []
    for m in PHONE_RE.finditer(flat):
        p = m.group(0).strip()
        digits = re.sub(r"\D", "", p)
        # ignore things that look like dates / order numbers
        if 8 <= len(digits) <= 13 and not DATE_RE.fullmatch(p) and p not in phones:
            phones.append(p)
    phones = phones[:5]

    # -- items
    items = [ln for ln in lines if ITEM_RE.search(ln) and len(ln) < 200][:15]

    # -- document type
    low = flat.lower()
    if re.search(r"delivery note|packing slip|waybill|f[øo]lgeseddel|pakkseddel|consignment", low):
        doc_type = "Følgeseddel"
    elif re.search(r"\binvoice\b|faktura", low):
        doc_type = "Faktura"
    elif re.search(r"purchase order|order confirmation|ordrebekreftelse|bestilling", low):
        doc_type = "Ordre"
    elif re.search(r"instruction|procedure|rutine|instruks", low):
        doc_type = "Instruks / rutine"
    else:
        doc_type = "Generelt dokument"

    todo = build_todo(fields, dates, flags, actions, emails, phones)

    return {
        "name": name,
        "type": doc_type,
        "fields": fields,
        "dates": dates,
        "flags": flags,
        "actions": actions[:20],
        "emails": emails[:6],
        "phones": phones,
        "items": items,
        "todo": todo,
        "chars": len(text),
    }


def build_todo(fields, dates, flags, actions, emails, phones):
    """Turn what was found into a short, ordered to-do list."""
    todo = []
    for label, d in dates:
        if label in ("Leveringsdato", "Hente-/sendedato", "Frist"):
            todo.append(f"Vær klar: {label.lower()} {d}")
    if "Deliver to" in fields:
        todo.append(f"Kontroller leveringsadressen: {fields['Deliver to']}")
    flag_todo = {
        "Skjørt - håndteres forsiktig": "Håndter varene forsiktig - de er skjøre",
        "Temperaturkontrollert": "Oppbevar varene ved oppgitt temperatur",
        "Farlig gods (ADR/IMDG)": "Farlig gods - følg sikkerhets-/ADR-regler",
        "Tungt / krever løfteutstyr": "Ha truck/løfteutstyr klart",
        "Avtale / tidsvindu kreves": "Bestill eller bekreft tidsvindu for levering",
        "Signatur / leveringsbevis": "Få leveringen signert og ta vare på kvitteringen",
        "Toll / tolldokumenter": "Kontroller at tolldokumentene er i orden",
        "Skade / avvik må meldes": "Kontroller varene ved mottak og meld fra om skade eller mangler",
        "Åpningstider / adkomst": "Sørg for at adkomst/åpningstider passer til leveringen",
    }
    for f in flags:
        if f in flag_todo:
            todo.append(flag_todo[f])
    if "Order number" in fields or "Delivery note / reference" in fields:
        ref = fields.get("Delivery note / reference") or fields.get("Order number")
        todo.append(f"Kontroller varene mot dokumentet (ref {ref})")
    if phones or emails:
        todo.append("Kontakt avsender/transportør hvis noe er uklart")
    # de-duplicate, keep order
    out, seen = [], set()
    for t in todo:
        if t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return out


def format_report(r: dict) -> str:
    L = []
    L.append("=" * 70)
    L.append(f"{r['name']}   [{r['type']}]")
    L.append("=" * 70)
    L.append("")
    L.append("WHAT YOU NEED TO DO")
    if r["todo"]:
        for i, t in enumerate(r["todo"], 1):
            L.append(f"  [ ] {i}. {t}")
    else:
        L.append("  (no clear to-dos detected - read the instructions below)")
    if r["actions"]:
        L.append("")
        L.append("INSTRUCTIONS FOUND IN THE DOCUMENT")
        for a in r["actions"]:
            L.append(f"  - {a}")
    if r["fields"]:
        L.append("")
        L.append("KEY DETAILS")
        for k, v in r["fields"].items():
            L.append(f"  {k}: {v}")
    if r["dates"]:
        L.append("")
        L.append("DATES")
        for lab, d in r["dates"][:10]:
            L.append(f"  {lab}: {d}")
    if r["flags"]:
        L.append("")
        L.append("WATCH OUT FOR")
        for f in r["flags"]:
            L.append(f"  ! {f}")
    if r["items"]:
        L.append("")
        L.append("GOODS / QUANTITIES")
        for it in r["items"]:
            L.append(f"  - {it}")
    if r["emails"] or r["phones"]:
        L.append("")
        L.append("CONTACTS")
        for p in r["phones"]:
            L.append(f"  Phone: {p}")
        for e in r["emails"]:
            L.append(f"  Email: {e}")
    L.append("")
    return "\n".join(L)


# --------------------------------------------------------------------------
# 3. Optional: Claude summary
# --------------------------------------------------------------------------

AI_PROMPT = """You read delivery documents (delivery notes, waybills, orders, instructions).
Summarise what the person receiving/handling this document needs to DO.
Reply in the same language as the document, in this format:

TYPE: <document type>
KEY DETAILS: <reference numbers, sender, recipient, dates, quantities - short bullets>
TO DO:
 [ ] <concrete action, ordered by urgency, with dates/deadlines>
WATCH OUT FOR: <special handling, risks, missing information, anything odd>

Be concise. Only use facts from the document. If something is unclear, say so.

DOCUMENT:
"""


def ai_summary(text: str, name: str) -> str:
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise RuntimeError("Set the ANTHROPIC_API_KEY environment variable to use --ai")
    try:
        import anthropic
    except ImportError:
        raise RuntimeError("Run `pip install anthropic` to use --ai")
    client = anthropic.Anthropic(api_key=key)
    msg = client.messages.create(
        model=os.environ.get("DOCSCAN_MODEL", "claude-sonnet-5-5"),
        max_tokens=1500,
        messages=[{"role": "user", "content": AI_PROMPT + text[:60000]}],
    )
    body = "".join(b.text for b in msg.content if getattr(b, "text", None))
    return f"{'=' * 70}\n{name}   [AI summary]\n{'=' * 70}\n\n{body}\n"


# --------------------------------------------------------------------------
# 4. Driving it
# --------------------------------------------------------------------------

def collect_files(args):
    files = []
    for a in args:
        p = Path(a)
        if p.is_dir():
            files += sorted(f for f in p.rglob("*") if f.suffix.lower() in SUPPORTED and not f.name.startswith("~$"))
        elif p.is_file() and p.suffix.lower() in SUPPORTED:
            files.append(p)
        else:
            print(f"Skipping (not a PDF/DOCX or not found): {a}", file=sys.stderr)
    return files


def scan_file(path: Path, use_ai: bool = False) -> str:
    try:
        text = extract_text(path)
    except Exception as e:
        return f"{'=' * 70}\n{path.name}\n{'=' * 70}\n  Could not read: {e}\n"
    if use_ai:
        try:
            return ai_summary(text, path.name)
        except Exception as e:
            return f"(AI failed: {e} - showing offline summary)\n" + format_report(analyse(text, path.name))
    return format_report(analyse(text, path.name))


def run_cli(args):
    use_ai = "--ai" in args
    args = [a for a in args if a != "--ai"]
    files = collect_files(args)
    if not files:
        print("No PDF or Word files found.")
        return 1
    out = [scan_file(f, use_ai) for f in files]
    report = "\n".join(out)
    try:
        print(report)
    except UnicodeEncodeError:
        sys.stdout.buffer.write(report.encode("utf-8", "replace"))
    return 0


# --------------------------------------------------------------------------
# 5. Simple window
# --------------------------------------------------------------------------

def run_gui():
    import threading
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    root.title("DocScan - what do I need to do?")
    root.geometry("900x700")

    files: list[Path] = []
    use_ai = tk.BooleanVar(value=False)

    top = ttk.Frame(root, padding=8)
    top.pack(fill="x")
    listbox = tk.Listbox(root, height=5)
    listbox.pack(fill="x", padx=8)
    out = tk.Text(root, wrap="word", font=("Consolas", 10), padx=8, pady=8)
    out.pack(fill="both", expand=True, padx=8, pady=8)
    status = ttk.Label(root, text="Add PDF or Word files, then press Scan.")
    status.pack(fill="x", padx=8, pady=(0, 8))

    def refresh():
        listbox.delete(0, "end")
        for f in files:
            listbox.insert("end", str(f))

    def add_files():
        sel = filedialog.askopenfilenames(
            title="Choose documents",
            filetypes=[("Documents", "*.pdf *.docx"), ("PDF", "*.pdf"), ("Word", "*.docx")],
        )
        for s in sel:
            p = Path(s)
            if p not in files:
                files.append(p)
        refresh()

    def add_folder():
        d = filedialog.askdirectory(title="Choose a folder")
        if d:
            for p in collect_files([d]):
                if p not in files:
                    files.append(p)
            refresh()

    def clear():
        files.clear()
        refresh()
        out.delete("1.0", "end")

    def scan():
        if not files:
            messagebox.showinfo("DocScan", "Add at least one PDF or Word file first.")
            return
        out.delete("1.0", "end")
        status.config(text="Scanning...")
        scan_btn.state(["disabled"])
        ai = use_ai.get()

        def work():
            for f in list(files):
                rep = scan_file(f, ai)
                root.after(0, lambda r=rep: (out.insert("end", r + "\n"), out.see("end")))
            root.after(0, lambda: (status.config(text=f"Done - {len(files)} document(s) scanned."), scan_btn.state(["!disabled"])))

        threading.Thread(target=work, daemon=True).start()

    def save():
        txt = out.get("1.0", "end").strip()
        if not txt:
            return
        p = filedialog.asksaveasfilename(
            defaultextension=".txt",
            initialfile=f"summary_{datetime.now():%Y%m%d_%H%M}.txt",
            filetypes=[("Text", "*.txt")],
        )
        if p:
            Path(p).write_text(txt, encoding="utf-8")
            status.config(text=f"Saved to {p}")

    ttk.Button(top, text="Add files...", command=add_files).pack(side="left", padx=2)
    ttk.Button(top, text="Add folder...", command=add_folder).pack(side="left", padx=2)
    ttk.Button(top, text="Clear", command=clear).pack(side="left", padx=2)
    scan_btn = ttk.Button(top, text="Scan", command=scan)
    scan_btn.pack(side="left", padx=12)
    ttk.Button(top, text="Save summary...", command=save).pack(side="left", padx=2)
    ttk.Checkbutton(top, text="Use Claude AI (needs API key)", variable=use_ai).pack(side="right")

    root.mainloop()


if __name__ == "__main__":
    if len(sys.argv) > 1:
        sys.exit(run_cli(sys.argv[1:]))
    run_gui()


