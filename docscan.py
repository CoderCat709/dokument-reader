#!/usr/bin/env python3
"""
Dokumentleser (Document Reader)
Reads PDF and Word documents (delivery notes, orders, IT documents) and tells you
what you need to do. Uses Claude for real understanding of Norwegian and English
text, and falls back to a rule-based reader when no API key is set.

    python docscan.py                       window (GUI)
    python docscan.py fil.pdf mappe\\        terminal
    python docscan.py --offline fil.pdf     force the rule-based reader
    python docscan.py --lang en fil.pdf     answer in English (default: Norwegian)

API key: set ANTHROPIC_API_KEY, or paste it in the window (Innstillinger).
It is stored in config.json next to this file.
"""
import base64
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

import offline_engine as offline

HERE = Path(__file__).resolve().parent
CONFIG_PATH = HERE / "config.json"
API_URL = "https://api.anthropic.com/v1/messages"
DEFAULT_MODEL = "claude-sonnet-5-5"
MAX_PDF_BYTES = 30 * 1024 * 1024
SUPPORTED = offline.SUPPORTED


# ----------------------------------------------------------------- config
def load_config() -> dict:
    cfg = {"api_key": "", "model": DEFAULT_MODEL, "language": "no"}
    if CONFIG_PATH.exists():
        try:
            cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
        except Exception:
            pass
    if os.environ.get("ANTHROPIC_API_KEY"):
        cfg["api_key"] = os.environ["ANTHROPIC_API_KEY"]
    if os.environ.get("DOCSCAN_MODEL"):
        cfg["model"] = os.environ["DOCSCAN_MODEL"]
    return cfg


def save_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


# ----------------------------------------------------------------- prompts
SYSTEM = """Du er en erfaren IT-koordinator, logistikkmedarbeider og faglærer som leser dokumenter for en IT-ansatt eller elev: \
følgesedler, leveringsdokumenter, ordrebekreftelser, fakturaer, avtaler, tekniske instrukser, ukeplaner, \
oppgaveark, prosjektbeskrivelser og e-poster. Det er oftest IT-relatert (PC-er, nettverk, servere, lisenser, \
installasjon, programmering, databaser, garanti, support), på norsk eller engelsk.

Din jobb er å FORSTÅ dokumentet - ikke bare trekke ut tekst - og gi leseren en handlingsplan:
1. Hva er dette og hva er hovedpoenget?
2. Hva MÅ leseren gjøre (krav, frister, ting dokumentet sier skal gjøres)?
3. Hva skal BYGGES eller GJØRES (hvis dokumentet beskriver et prosjekt, en oppgave eller en øvelse): \
   mål, teknologi, krav, konkrete steg i riktig rekkefølge (med kommandoer/kode når det hjelper), og når det er ferdig.
4. HVORDAN skal det leveres inn (hvis relevant): hvor, i hvilket format, filnavn, frist, hva som må være med, \
   og en sjekkliste å gå gjennom før innlevering.
5. Hva BØR leseren vurdere selv om dokumentet ikke sier det? (praktiske forberedelser, sikkerhet, sikkerhetskopi, \
   dokumentasjon, avhengigheter, naturlige neste steg). Dette er dine anbefalinger, ikke dokumentets krav.
6. Hva er uklart, mangler eller motsier hverandre?

Regler:
- "oppgaver" og krav merket kilde "dokument" skal bare bygge på fakta fra dokumentet. Alt du legger til selv \
  skal ha kilde "forslag".
- Hvis dokumentet ikke sier hvordan det skal leveres, sett innlevering.oppgitt til false og gi fornuftige forslag \
  (kilde "forslag") som sjekkliste, og skriv i "hvordan" at det må avklares.
- Hvis dokumentet ikke beskriver noe som skal bygges (f.eks. en følgeseddel), sett bygge.relevant til false.
- Aldri finn på tall, datoer, navn, serienumre eller krav. Skriv "ikke oppgitt" hvis noe mangler.
- Alt skal være på {LANG}, også når dokumentet er på et annet språk. Bruk korte, konkrete setninger.

Svar KUN med ett gyldig JSON-objekt, uten markdown, med disse feltene:
{
  "dokumenttype": "kort type, f.eks. Følgeseddel, Ordrebekreftelse, Faktura, Avtale, Instruks, Ukeplan",
  "sammendrag": "2-4 setninger: hva er dette, fra hvem, til hvem, hva gjelder det",
  "hovedpoeng": ["de 2-4 viktigste tingene å vite"],
  "oppgaver": [
    {"oppgave": "konkret handling dokumentet krever", "frist": "dato/tid eller 'ikke oppgitt'",
     "prioritet": "høy|middels|lav", "hvorfor": "kort begrunnelse eller sitat fra dokumentet"}
  ],
  "bygge": {
    "relevant": true,
    "maal": "hva som skal være ferdig til slutt, 1-2 setninger",
    "beskrivelse": "kort beskrivelse av det som skal bygges/gjøres",
    "teknologi": ["verktøy, språk, programvare, tjenester"],
    "krav": [{"krav": "", "kilde": "dokument|forslag"}],
    "steg": [{"tittel": "kort steg", "detalj": "hva du konkret gjør", "kode": "kommando eller kodeeksempel, eller tom streng"}],
    "ferdig_naar": ["testbare kriterier for at det er ferdig"],
    "fallgruver": ["vanlige feil å unngå"]
  },
  "innlevering": {
    "oppgitt": true,
    "frist": "",
    "hvor": "f.eks. Teams, Canvas, e-post, GitHub, fysisk",
    "format": "filtype, filnavn, mappestruktur",
    "hvordan": ["steg for hvordan du leverer inn, i rekkefølge"],
    "sjekkliste": [{"punkt": "ting å kontrollere før innlevering", "kilde": "dokument|forslag"}]
  },
  "boer_vurdere": [
    {"forslag": "ting du bør vurdere/gjøre selv om det ikke står i dokumentet", "hvorfor": "kort begrunnelse"}
  ],
  "forutsetninger": ["det som må være på plass først: tilgang, verktøy, utstyr, kunnskap, godkjenning"],
  "noekkelinfo": {"referanser": ["ordrenr, følgeseddelnr, kundenr, ..."], "avsender": "", "mottaker": "",
                  "datoer": ["dato - hva den gjelder"], "belop": "", "leveringsadresse": ""},
  "varer": [{"beskrivelse": "", "antall": "", "detaljer": "modell, artikkelnr, serienr, lisens osv."}],
  "tekniske_detaljer": ["IP-adresser, versjoner, kommandoer, spesifikasjoner, krav til installasjon/oppsett/nettverk ..."],
  "risiko_og_advarsler": ["skrøpelig, avvik, garantifrister, reklamasjonsfrister, sikkerhet (f.eks. passord i Git), frister som haster ..."],
  "uklart": ["ting som mangler eller bør avklares med avsender/lærer"],
  "kontakt": ["navn, telefon, e-post med rolle"]
}
Sorter oppgaver etter hvor mye de haster. Tom liste [] eller tom streng hvis noe ikke passer."""

QA_SYSTEM = """Du svarer på spørsmål om et dokument. Bruk bare det som står i dokumentet. \
Hvis svaret ikke finnes der, si det rett ut. Svar kort og konkret på {LANG}."""

LANG_NAMES = {"no": "norsk (bokmål)", "en": "English"}


# ----------------------------------------------------------------- Claude API
class AIError(Exception):
    pass


def _call_api(cfg: dict, system: str, content, max_tokens: int = 3000, history=None) -> str:
    messages = list(history or [])
    messages.append({"role": "user", "content": content})
    body = json.dumps({
        "model": cfg.get("model") or DEFAULT_MODEL,
        "max_tokens": max_tokens,
        "system": system,
        "messages": messages,
    }).encode("utf-8")
    req = urllib.request.Request(API_URL, data=body, method="POST", headers={
        "x-api-key": cfg["api_key"],
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")
        try:
            detail = json.loads(detail)["error"]["message"]
        except Exception:
            pass
        if e.code == 401:
            raise AIError("API-nøkkelen ble avvist (401). Sjekk at den er riktig.")
        if e.code == 429:
            raise AIError("For mange forespørsler eller tom saldo (429): " + detail)
        raise AIError(f"API-feil {e.code}: {detail}")
    except urllib.error.URLError as e:
        raise AIError(f"Ingen kontakt med Claude (nettverk?): {e.reason}")
    return "".join(b.get("text", "") for b in data.get("content", []))


# Claude Code CLI backend: uses the user's normal Claude login (no API key needed)
def claude_cli_path():
    import shutil
    p = shutil.which("claude")
    if p:
        return p
    for cand in (Path.home() / ".local" / "bin" / "claude.exe", Path.home() / ".local" / "bin" / "claude"):
        if cand.exists():
            return str(cand)
    return None


def _blocks_to_text(content) -> str:
    if isinstance(content, str):
        return content
    parts = []
    for b in content:
        if b.get("type") == "text":
            parts.append(b["text"])
        else:
            raise AIError("Skannede PDF-er (bilder uten tekst) krever API-nøkkel. "
                          "Kjør dem gjennom OCR først, eller legg inn en nøkkel.")
    return "\n\n".join(parts)


def _call_cli(cfg: dict, system: str, content, history=None) -> str:
    import subprocess
    import tempfile
    exe = claude_cli_path()
    if not exe:
        raise AIError("Fant ikke Claude (claude.exe).")
    convo = []
    for m in (history or []):
        role = "Bruker" if m["role"] == "user" else "Assistent"
        convo.append(f"[{role}]\n{_blocks_to_text(m['content'])}")
    convo.append(f"[Bruker]\n{_blocks_to_text(content)}")
    prompt = "\n\n".join(convo)
    cmd = [exe, "-p", "--system-prompt", system, "--tools", "", "--no-session-persistence",
           "--output-format", "text"]
    if cfg.get("cli_model"):
        cmd += ["--model", cfg["cli_model"]]
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
    try:
        with tempfile.TemporaryDirectory() as tmp:  # neutral folder: no project files/settings loaded
            r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                               timeout=420, cwd=tmp, env=env)
    except subprocess.TimeoutExpired:
        raise AIError("Claude brukte for lang tid (over 7 min).")
    out = (r.stdout or "").strip()
    if r.returncode != 0 or not out:
        err = (r.stderr or out or "ukjent feil").strip()
        if "login" in err.lower() or "auth" in err.lower():
            err += "\nLogg inn på nytt: kjør `claude auth login` i en terminal."
        raise AIError("Claude-feil: " + err[:500])
    return out


def ai_available(cfg: dict) -> bool:
    return bool(cfg.get("api_key")) or bool(claude_cli_path())


def ai_backend_name(cfg: dict) -> str:
    if cfg.get("api_key"):
        return "Claude API"
    if claude_cli_path():
        return "Claude (din innlogging)"
    return ""


def _call_claude(cfg: dict, system: str, content, max_tokens: int = 3000, history=None) -> str:
    if cfg.get("api_key"):
        return _call_api(cfg, system, content, max_tokens, history)
    if claude_cli_path():
        return _call_cli(cfg, system, content, history)
    raise AIError("Ingen AI tilgjengelig.")



def _document_content(path: Path, cfg: dict):
    """Build the content blocks for a document. Returns (blocks, extracted_text_or_None)."""
    text = None
    try:
        text = offline.extract_text(path)
    except Exception:
        text = None
    blocks = []
    if path.suffix.lower() == ".pdf" and (not text or len(text.strip()) < 200) and cfg.get("api_key"):
        # probably a scan: send the PDF itself so Claude can read the images
        raw = path.read_bytes()
        if len(raw) > MAX_PDF_BYTES:
            raise AIError("PDF-en er for stor (over 30 MB).")
        blocks.append({"type": "document", "source": {
            "type": "base64", "media_type": "application/pdf",
            "data": base64.b64encode(raw).decode("ascii")}})
        blocks.append({"type": "text", "text": f"Filnavn: {path.name}\nLes dokumentet over (kan være skannet)."})
        return blocks, text
    if text is None:
        raise AIError("Kunne ikke lese filen (skannet PDF? Det krever API-nøkkel eller OCR).")
    blocks.append({"type": "text", "text": f"Filnavn: {path.name}\n\nDOKUMENT:\n{text[:150000]}"})
    return blocks, text


def _parse_json(s: str) -> dict:
    s = s.strip()
    if s.startswith("```"):
        s = s.strip("`")
        if s.lower().startswith("json"):
            s = s[4:]
    i, j = s.find("{"), s.rfind("}")
    if i == -1 or j == -1:
        raise ValueError("no json")
    return json.loads(s[i:j + 1])


def ai_analyse(cfg: dict, path: Path):
    blocks, text = _document_content(path, cfg)
    system = SYSTEM.replace("{LANG}", LANG_NAMES.get(cfg.get("language"), "norsk (bokmål)"))
    raw = _call_claude(cfg, system, blocks, max_tokens=6000)
    try:
        return _parse_json(raw), blocks
    except Exception:
        # one retry asking for strict JSON
        raw = _call_claude(cfg, system, blocks + [{"type": "text", "text": "Svar KUN med gyldig JSON."}], 6000)
        return _parse_json(raw), blocks


def ai_ask(cfg: dict, blocks, question: str, history) -> str:
    system = QA_SYSTEM.replace("{LANG}", LANG_NAMES.get(cfg.get("language"), "norsk (bokmål)"))
    first = {"role": "user", "content": blocks}
    msgs = [first] + list(history)
    # _call_claude appends the new user turn itself
    return _call_claude(cfg, system, question, max_tokens=1200, history=msgs)


# ----------------------------------------------------------------- structuring
def _s(v):
    return "" if v is None else str(v).strip()


def _none(v):
    return (not _s(v)) or _s(v).lower() in ("ikke oppgitt", "ukjent", "-", "ingen", "n/a")


def _lst(v):
    if not v:
        return []
    if isinstance(v, str):
        return [v]
    out = []
    for x in v:
        out.append(x if isinstance(x, str) else json.dumps(x, ensure_ascii=False))
    return out


def _dicts(v, main_key):
    """Normalise a list that should hold dicts but may hold plain strings."""
    out = []
    for x in (v or []):
        out.append(x if isinstance(x, dict) else {main_key: _s(x)})
    return out


def _badge_source(k):
    k = _s(k).lower()
    if k.startswith("forslag"):
        return "forslag"
    return "fra dokumentet" if k else ""


def build_tabs(d: dict):
    """Turn the analysis into tabs -> sections -> items (shared by the window, text and Markdown)."""
    tabs = []

    # ---- Oversikt
    sec = []
    if d.get("sammendrag"):
        sec.append(("Sammendrag", [dict(kind="text", text=_s(d["sammendrag"]))]))
    hp = _lst(d.get("hovedpoeng"))
    if hp:
        sec.append(("Hovedpoeng", [dict(kind="bullet", text=x) for x in hp]))
    k = d.get("noekkelinfo") or {}
    kv = []
    for lab, key in [("Avsender", "avsender"), ("Mottaker", "mottaker"),
                     ("Leveringsadresse", "leveringsadresse"), ("Beløp", "belop")]:
        if not _none(k.get(key)):
            kv.append(dict(kind="kv", label=lab, text=_s(k[key])))
    for r in _lst(k.get("referanser")):
        kv.append(dict(kind="kv", label="Referanse", text=r))
    for r in _lst(k.get("datoer")):
        kv.append(dict(kind="kv", label="Dato", text=r))
    if kv:
        sec.append(("Nøkkelinfo", kv))
    varer = []
    for v in _dicts(d.get("varer"), "beskrivelse"):
        t = " ".join(x for x in (_s(v.get("antall")), _s(v.get("beskrivelse"))) if x and not _none(x))
        varer.append(dict(kind="bullet", text=t, sub=_s(v.get("detaljer")) if not _none(v.get("detaljer")) else ""))
    if varer:
        sec.append(("Varer / tjenester", varer))
    kon = _lst(d.get("kontakt"))
    if kon:
        sec.append(("Kontakt", [dict(kind="bullet", text=x) for x in kon]))
    tabs.append(("Oversikt", sec))

    # ---- Gjøremål
    sec = []
    items = []
    for t in _dicts(d.get("oppgaver"), "oppgave"):
        meta = "" if _none(t.get("frist")) else "Frist: " + _s(t["frist"])
        items.append(dict(kind="check", text=_s(t.get("oppgave")), sub=_s(t.get("hvorfor")),
                          badge=_s(t.get("prioritet")).lower(), meta=meta))
    sec.append(("Dette må gjøres", items or [dict(kind="note", text="Ingen oppgaver funnet i dokumentet.")]))
    rec = [dict(kind="check", text=_s(r.get("forslag")), sub=_s(r.get("hvorfor")), badge="forslag")
           for r in _dicts(d.get("boer_vurdere"), "forslag")]
    if rec:
        sec.append(("Bør vurderes - mine anbefalinger (står ikke nødvendigvis i dokumentet)", rec))
    pre = [dict(kind="check", text=x) for x in _lst(d.get("forutsetninger"))]
    if pre:
        sec.append(("Må være på plass først", pre))
    tabs.append(("Gjøremål", sec))

    # ---- Bygge / gjøre
    b = d.get("bygge") or {}
    sec = []
    if b and b.get("relevant", True) is not False and any(b.get(x) for x in ("maal", "beskrivelse", "steg", "krav")):
        if not _none(b.get("maal")):
            sec.append(("Mål", [dict(kind="text", text=_s(b["maal"]))]))
        if not _none(b.get("beskrivelse")):
            sec.append(("Dette skal bygges / gjøres", [dict(kind="text", text=_s(b["beskrivelse"]))]))
        tech = _lst(b.get("teknologi"))
        if tech:
            sec.append(("Teknologi og verktøy", [dict(kind="bullet", text=x) for x in tech]))
        krav = [dict(kind="check", text=_s(x.get("krav")), badge=_badge_source(x.get("kilde")))
                for x in _dicts(b.get("krav"), "krav")]
        if krav:
            sec.append(("Krav", krav))
        steg = []
        for i, st in enumerate(_dicts(b.get("steg"), "tittel"), 1):
            steg.append(dict(kind="check", text=f"{i}. {_s(st.get('tittel'))}", sub=_s(st.get("detalj")),
                             code=_s(st.get("kode"))))
        if steg:
            sec.append(("Steg for steg", steg))
        fa = [dict(kind="check", text=x) for x in _lst(b.get("ferdig_naar"))]
        if fa:
            sec.append(("Ferdig når", fa))
        fall = _lst(b.get("fallgruver"))
        if fall:
            sec.append(("Vanlige fallgruver", [dict(kind="bullet", text=x) for x in fall]))
    else:
        sec.append(("Bygge / gjøre", [dict(kind="note", text="Dokumentet beskriver ikke noe som skal bygges. "
                                           "Se fanen Gjøremål for hva du må gjøre.")]))
    tabs.append(("Bygge / gjøre", sec))

    # ---- Innlevering
    iv = d.get("innlevering") or {}
    sec = []
    if iv:
        if iv.get("oppgitt") is False:
            sec.append(("Obs", [dict(kind="note", text="Dokumentet sier ikke tydelig hvordan det skal leveres inn. "
                                     "Forslagene under må avklares med den som ga oppgaven.")]))
        kv = []
        for lab, key in [("Frist", "frist"), ("Leveres hvor", "hvor"), ("Format", "format")]:
            if not _none(iv.get(key)):
                kv.append(dict(kind="kv", label=lab, text=_s(iv[key])))
        if kv:
            sec.append(("Hvor, når og hvordan", kv))
        hv = [dict(kind="numbered", text=x) for x in _lst(iv.get("hvordan"))]
        if hv:
            sec.append(("Slik leverer du inn", hv))
        sj = [dict(kind="check", text=_s(x.get("punkt")), badge=_badge_source(x.get("kilde")))
              for x in _dicts(iv.get("sjekkliste"), "punkt")]
        if sj:
            sec.append(("Sjekk før du leverer", sj))
    if not sec:
        sec.append(("Innlevering", [dict(kind="note", text="Ingen informasjon om innlevering for dette dokumentet.")]))
    tabs.append(("Innlevering", sec))

    # ---- Advarsler
    sec = []
    for title, key in [("Risiko og advarsler", "risiko_og_advarsler"), ("Uklart - avklar med avsender", "uklart"),
                       ("Tekniske detaljer", "tekniske_detaljer")]:
        its = _lst(d.get(key))
        if its:
            sec.append((title, [dict(kind="bullet", text=x) for x in its]))
    if not sec:
        sec.append(("Advarsler", [dict(kind="note", text="Ingen advarsler eller uklarheter funnet.")]))
    tabs.append(("Advarsler", sec))

    for tab, secs in tabs:
        for heading, its in secs:
            for it in its:
                it["key"] = f"{tab}|{heading}|{it.get('text', '')[:70]}"
    return tabs


def progress(tabs, checks: dict):
    """(done, total) over all checkable items, plus per-tab numbers."""
    per, done, total = {}, 0, 0
    for tab, secs in tabs:
        d_, t_ = 0, 0
        for _, its in secs:
            for it in its:
                if it["kind"] == "check":
                    t_ += 1
                    d_ += 1 if checks.get(it["key"]) is True else 0
        per[tab] = (d_, t_)
        done += d_
        total += t_
    return done, total, per


def render_text(d: dict, name: str, checks: dict | None = None, markdown: bool = False) -> str:
    checks = checks or {}
    tabs = build_tabs(d)
    done, total, _ = progress(tabs, checks)
    L = []
    if markdown:
        L += [f"# {name}", f"*{d.get('dokumenttype', 'Dokument')}* - {done}/{total} gjort", ""]
    else:
        L += ["=" * 72, f"{name}   [{d.get('dokumenttype', 'Dokument')}]   {done}/{total} gjort", "=" * 72, ""]
    for tab, secs in tabs:
        L.append(f"## {tab}" if markdown else f"##### {tab.upper()} #####")
        L.append("")
        for heading, its in secs:
            L.append(f"### {heading}" if markdown else heading.upper())
            for it in its:
                kind, t = it["kind"], it.get("text", "")
                if kind == "check":
                    st = checks.get(it["key"])
                    box = "[x]" if st is True else ("[~]" if st == "doing" else "[ ]")
                    extra = "".join(f" ({x})" for x in (it.get("badge"), it.get("meta")) if x)
                    L.append(f"- {box} {t}{extra}" if markdown else f"  {box} {t}{extra}")
                    if it.get("sub"):
                        L.append(f"      {it['sub']}")
                    if it.get("code"):
                        L.append(f"      `{it['code']}`" if markdown else f"      > {it['code']}")
                elif kind == "kv":
                    L.append(f"- **{it['label']}:** {t}" if markdown else f"  {it['label']}: {t}")
                elif kind == "numbered":
                    L.append(f"  - {t}")
                elif kind == "bullet":
                    L.append(f"- {t}" if markdown else f"  - {t}")
                    if it.get("sub"):
                        L.append(f"      {it['sub']}")
                else:
                    L.append(t if markdown else f"  {t}")
            L.append("")
    return "\n".join(L)


# ----------------------------------------------------------------- offline -> same structure
def offline_to_data(r: dict) -> dict:
    f = r["fields"]
    tasks = [{"oppgave": t, "frist": "ikke oppgitt", "prioritet": "middels", "hvorfor": ""} for t in r["todo"]]
    for a in r["actions"]:
        tasks.append({"oppgave": a, "frist": "ikke oppgitt", "prioritet": "middels", "hvorfor": "Står i dokumentet"})
    refs = [f[k] for k in ("Delivery note / reference", "Order number", "Invoice number", "Customer ref.") if k in f]
    return {
        "dokumenttype": r["type"],
        "sammendrag": "Dette er en enkel regelbasert lesing uten AI. For ekte forståelse, innleveringsguide og "
                      "byggeplan: logg inn i Claude Code eller legg inn API-nøkkel.",
        "oppgaver": tasks,
        "noekkelinfo": {"referanser": refs, "avsender": f.get("Supplier / sender", ""),
                        "mottaker": f.get("Deliver to", ""), "leveringsadresse": f.get("Deliver to", ""),
                        "datoer": [f"{a} - {b}" for b, a in [(x, y) for x, y in r["dates"]][:0]] or
                                  [f"{d} - {lab}" for lab, d in r["dates"][:8]]},
        "varer": [{"beskrivelse": it} for it in r["items"]],
        "risiko_og_advarsler": r["flags"],
        "kontakt": r["phones"] + r["emails"],
        "bygge": {"relevant": False},
        "innlevering": {"oppgitt": False},
    }


# ----------------------------------------------------------------- scanning
CACHE_PATH = HERE / "cache.json"


def _cache_key(path: Path) -> str:
    return f"{path.resolve()}|{path.stat().st_mtime_ns}|{path.stat().st_size}"


def _cache_load() -> dict:
    try:
        return json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _cache_save(c: dict) -> None:
    try:
        keys = list(c)[-60:]  # keep the 60 most recent
        CACHE_PATH.write_text(json.dumps({k: c[k] for k in keys}, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


class Result:
    def __init__(self, data, mode="offline", note=""):
        self.data = data
        self.mode = mode
        self.note = note


def scan_file(path: Path, cfg: dict, force_offline: bool = False, use_cache: bool = True) -> Result:
    note = ""
    if ai_available(cfg) and not force_offline:
        cache = _cache_load()
        key = _cache_key(path)
        if use_cache and key in cache:
            return Result(cache[key], "ai", "Hentet fra tidligere skanning")
        try:
            d, _ = ai_analyse(cfg, path)
            cache.pop(key, None)
            cache[key] = d
            _cache_save(cache)
            return Result(d, "ai")
        except AIError as e:
            note = f"AI feilet: {e}. Viser enkel offline-analyse i stedet."
        except Exception as e:
            note = f"AI-svaret kunne ikke tolkes ({e}). Viser enkel offline-analyse i stedet."
    else:
        note = "Offline-modus uten AI."
    try:
        text = offline.extract_text(path)
    except Exception as e:
        return Result({"dokumenttype": "Kunne ikke leses", "sammendrag": f"Kunne ikke lese filen: {e}"}, "error", note)
    return Result(offline_to_data(offline.analyse(text, path.name)), "offline", note)


def collect_files(args):
    return offline.collect_files(args)


def run_cli(args):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    force_off = "--offline" in args
    cfg = load_config()
    if "--lang" in args:
        i = args.index("--lang")
        cfg["language"] = args[i + 1]
        args = args[:i] + args[i + 2:]
    md = "--md" in args
    args = [a for a in args if a not in ("--offline", "--md")]
    files = collect_files(args)
    if not files:
        print("Fant ingen PDF- eller Word-filer.")
        return 1
    for f in files:
        res = scan_file(f, cfg, force_off)
        if res.note:
            print(f"({res.note})")
        print(render_text(res.data, f.name, markdown=md) + "\n")
    return 0


def run_gui():
    import gui
    gui.main()


if __name__ == "__main__":
    if len(sys.argv) > 1:
        sys.exit(run_cli(sys.argv[1:]))
    run_gui()
