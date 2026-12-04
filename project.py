"""Kobler et dokument til et prosjekt (lokal mappe og/eller GitHub-repo) og lar Claude sjekke
hvilke punkter i sjekklistene som faktisk er gjort i prosjektet."""
import json
import os
import re
import subprocess
from datetime import datetime
from pathlib import Path

import docscan as core

PROJECTS_PATH = core.HERE / "projects.json"
CLONE_DIR = core.HERE / ".github_kopier"

SKIP_DIRS = {".git", "venv", ".venv", "env", "node_modules", "__pycache__", ".idea", ".vscode", "dist", "build",
             ".mypy_cache", ".pytest_cache", "site-packages", ".next", "target", "bin", "obj"}
TEXT_EXT = {".py", ".html", ".htm", ".css", ".js", ".ts", ".jsx", ".tsx", ".sql", ".md", ".txt", ".json", ".cfg",
            ".ini", ".toml", ".yml", ".yaml", ".env", ".example", ".sh", ".bat", ".ps1", ".php", ".java", ".cs",
            ".c", ".cpp", ".h", ".go", ".rs", ".rb", ".xml", ".csv", ".jinja", ".j2", ".vue", ".svelte"}
TEXT_NAMES = {".gitignore", "requirements.txt", "Dockerfile", "README", "Procfile", "Makefile", ".env.example"}
MAX_FILES_LISTED = 400
MAX_FILE_CHARS = 8000
MAX_TOTAL_CHARS = 140000


# ----------------------------------------------------------------- storage
def load_projects() -> dict:
    try:
        return json.loads(PROJECTS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_projects(p: dict) -> None:
    PROJECTS_PATH.write_text(json.dumps(p, ensure_ascii=False, indent=1), encoding="utf-8")


# ----------------------------------------------------------------- git / github
def _git(args, cwd=None, timeout=120):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def parse_github(url: str):
    """'https://github.com/eier/repo(.git)', 'github.com/eier/repo' eller 'eier/repo' -> (eier, repo)."""
    u = url.strip()
    m = re.search(r"github\.com[/:]([\w.-]+)/([\w.-]+?)(?:\.git)?(?:/.*)?$", u) or \
        re.fullmatch(r"([\w.-]+)/([\w.-]+?)(?:\.git)?", u)
    return (m.group(1), m.group(2)) if m else None


def fetch_github(url: str) -> Path:
    """Henter (eller oppdaterer) en kopi av repoet. Bruker git, så private repoer virker hvis du er logget inn i git."""
    parsed = parse_github(url)
    if not parsed:
        raise RuntimeError("Forstår ikke GitHub-adressen. Bruk f.eks. https://github.com/brukernavn/repo")
    owner, repo = parsed
    dest = CLONE_DIR / f"{owner}__{repo}"
    CLONE_DIR.mkdir(exist_ok=True)
    if (dest / ".git").exists():
        code, out = _git(["pull", "--ff-only", "-q"], cwd=dest)
        if code != 0:  # history rewritten etc. -> fresh copy
            import shutil
            shutil.rmtree(dest, ignore_errors=True)
    if not (dest / ".git").exists():
        code, out = _git(["clone", "--depth", "30", "-q", f"https://github.com/{owner}/{repo}.git", str(dest)],
                         timeout=300)
        if code != 0:
            raise RuntimeError("Kunne ikke hente repoet fra GitHub. Finnes det, og har du tilgang?\n" + out.strip()[:300])
    return dest


def git_info(path: Path) -> str:
    if not (path / ".git").exists():
        code, out = _git(["rev-parse", "--show-toplevel"], cwd=path)
        if code != 0:
            return "Mappen er ikke et Git-repo."
    parts = []
    for title, args in [("Remote", ["remote", "-v"]), ("Gren", ["branch", "--show-current"]),
                        ("Siste commits", ["log", "--oneline", "-20", "--date=short", "--format=%h %ad %s"]),
                        ("Ikke committede endringer", ["status", "--short"]),
                        ("Filer som er sporet i Git", ["ls-files"])]:
        code, out = _git(args, cwd=path)
        out = out.strip()
        if title == "Filer som er sporet i Git":
            lines = out.splitlines()
            out = "\n".join(lines[:300]) + (f"\n... ({len(lines)} filer totalt)" if len(lines) > 300 else "")
        parts.append(f"## {title}\n{out or '(ingen)'}")
    return "\n\n".join(parts)


# ----------------------------------------------------------------- snapshot
def _is_text(p: Path) -> bool:
    return p.suffix.lower() in TEXT_EXT or p.name in TEXT_NAMES or p.name.lower().startswith("readme")


def snapshot(path: Path, label: str) -> str:
    """Filtre + innhold i viktige tekstfiler + git-info, som tekst Claude kan lese."""
    files = []
    for p in sorted(path.rglob("*")):
        rel = p.relative_to(path)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        if p.is_file():
            files.append(p)
    tree = "\n".join(str(f.relative_to(path)).replace("\\", "/") for f in files[:MAX_FILES_LISTED])
    if len(files) > MAX_FILES_LISTED:
        tree += f"\n... ({len(files)} filer totalt)"

    # prioriter filer som sier mest om prosjektet
    def prio(f: Path):
        n = f.name.lower()
        if n in (".gitignore", "requirements.txt", "readme.md", "app.py", "main.py", "config.example.py"):
            return 0
        if f.suffix.lower() in (".py", ".sql", ".html", ".js", ".php", ".cs", ".java"):
            return 1
        return 2

    texts, total = [], 0
    for f in sorted((f for f in files if _is_text(f)), key=lambda f: (prio(f), len(f.relative_to(path).parts))):
        try:
            if f.stat().st_size > 400_000:
                continue
            t = f.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        rel = str(f.relative_to(path)).replace("\\", "/")
        # skjul det som ser ut som passord, nøkler og tokens før noe sendes videre
        t = re.sub(r"(?i)((?:password|passord|passwd|pwd|secret|token|api_?key)\s*[=:]\s*)(['\"]?)[^'\"\n]{1,200}\2",
                   r"\1\2***SKJULT***\2", t)
        t = t[:MAX_FILE_CHARS] + ("\n... (avkortet)" if len(t) > MAX_FILE_CHARS else "")
        if total + len(t) > MAX_TOTAL_CHARS:
            texts.append(f"### {rel}\n(ikke tatt med - for mye tekst totalt)")
            continue
        total += len(t)
        texts.append(f"### {rel}\n{t}")
    return (f"# Prosjekt: {label}\n\n## Filtre ({len(files)} filer)\n{tree}\n\n{git_info(path)}\n\n"
            f"## Filinnhold\n" + "\n\n".join(texts))


# ----------------------------------------------------------------- AI check
CHECK_SYSTEM = """Du er en nøye sensor og senior utvikler som vurderer en elevs/ansatts prosjekt mot et oppgavedokument.

Du får: hele teksten i oppgavedokumentet, en nummerert liste med punkter (krav, steg, oppgaver, sjekkliste før \
innlevering), og et kart over prosjektet (filtre, git-historikk, sammenligning med GitHub, tekst fra Word/PDF-filer).
{VERKTOY}

Slik jobber du:
1. Forstå først hva oppgavedokumentet ber om, og hva prosjektet faktisk er. Avgjør om prosjektet hører til \
   dette dokumentet. Hvis det tydelig er et annet prosjekt/oppdrag, si det i "passer_til_dokumentet" - \
   men vurder likevel punktene ærlig (noe kan være gjort i et annet prosjekt med andre navn).
2. Vurder HVERT punkt ut fra innholdet, ikke bare navn. Er kravet oppfylt i praksis med andre navn \
   (f.eks. en annen tabell eller database der dokumentet tillater eget tema), teller det som ferdig - si det i bevis. \
   Krever dokumentet eksakte navn, er det "delvis" når bare navnet avviker.
3. Bevis kan ligge i kode, SQL-filer, README/dokumentasjon, Word/PDF-svar, skjermbilder (les bildene!) og commits.
4. Status:
   - "ferdig": tydelig bevis (oppgi fil, linje, bilde eller commit).
   - "delvis": påbegynt eller noe mangler (si hva).
   - "mangler": burde vært synlig i prosjektet, men finnes ikke.
   - Status og bevis MÅ stemme overens: viser beviset at kravet er brutt eller bare delvis oppfylt (f.eks. «app.py er      committet» på et punkt som krever at den IKKE er det), er statusen "mangler" eller "delvis", aldri "ferdig".
   - "kan_ikke_sjekkes": kan ikke sees i filer (f.eks. muntlig, «lever i Teams», «ring»). Gi da et konkret tips.
5. Sjekk sikkerhet: passord i filer som er sporet i Git eller pushet til GitHub, manglende .gitignore, SQL-injeksjon.
   Gjenta aldri selve passordet i svaret.
6. Lag en prioritert liste over de viktigste neste stegene (maks 7), med det mest kritiske først.

Svar KUN med ett gyldig JSON-objekt til slutt, uten markdown, alt på norsk:
{
  "passer_til_dokumentet": {"passer": true, "forklaring": "kort: hva prosjektet er, og om det svarer på dokumentet"},
  "oppsummering": "3-5 setninger: hvor langt prosjektet har kommet, hva som er bra, hva som gjenstår",
  "neste_steg": ["prioritert liste, mest kritisk først"],
  "punkter": [{"id": "p1", "status": "ferdig|delvis|mangler|kan_ikke_sjekkes",
               "bevis": "hva du så (fil/linje/bilde/commit) eller hvorfor det mangler",
               "neste_steg": "konkret hva som må gjøres, tom streng hvis ferdig"}],
  "funn": ["andre problemer du så: feil, sikkerhet, manglende filer, ting som ikke er pushet"]
}
Ta med ALLE punktene i "punkter", med samme id som i listen."""

VERKTOY_AGENT = """Du har verktøyene Glob, Grep og Read og står i prosjektmappen. BRUK DEM: let gjennom mappene, \
åpne kodefiler, SQL-filer, README, notater, PDF-er og skjermbilder (Read viser bilder) før du konkluderer. \
Ikke gjett ut fra filnavn. Du kan bare lese, ikke endre noe."""
VERKTOY_SNAPSHOT = "Du har ikke verktøy; filinnholdet står i kartet under (passord er erstattet med ***SKJULT***)."

DOC_EXT = {".docx", ".pdf"}
IMG_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}


def checkable_items(tabs):
    out = []
    for tab, secs in tabs:
        for heading, its in secs:
            for it in its:
                if it["kind"] == "check":
                    out.append((tab, heading, it))
    return out


def _project_files(path: Path):
    out = []
    for p in sorted(path.rglob("*")):
        rel = p.relative_to(path)
        if any(part in SKIP_DIRS for part in rel.parts) or not p.is_file():
            continue
        out.append(p)
    return out


def project_map(path: Path, label: str) -> str:
    """Kart over prosjektet for agent-modus: filtre, git, tekst fra Word/PDF, liste over bilder."""
    files = _project_files(path)
    tree = "\n".join(f"{str(f.relative_to(path)).replace(chr(92), '/')}  ({f.stat().st_size} B)"
                     for f in files[:MAX_FILES_LISTED])
    docs, total = [], 0
    for f in files:
        if f.suffix.lower() in DOC_EXT and f.stat().st_size < 20_000_000:
            try:
                t = core.offline.extract_text(f)
            except Exception as e:
                t = f"(kunne ikke leses: {e})"
            t = t[:15000]
            if total + len(t) > 60000:
                break
            total += len(t)
            docs.append(f"### {f.relative_to(path)}\n{t}")
    imgs = [str(f.relative_to(path)) for f in files if f.suffix.lower() in IMG_EXT]
    return (f"# Prosjekt: {label}\n\n## Filtre ({len(files)} filer)\n{tree}\n\n{git_info(path)}\n\n"
            f"## Bilder/skjermbilder ({len(imgs)}) - les dem med Read\n" + ("\n".join(imgs[:80]) or "(ingen)") + "\n\n"
            "## Tekst fra Word/PDF-filer i prosjektet (Read kan ikke åpne .docx, så teksten står her)\n"
            + ("\n\n".join(docs) or "(ingen)"))


def compare_with_github(local: Path, github: str) -> tuple[str, bool]:
    """Sammenligner lokal mappe med GitHub-repoet. Returnerer (tekst, samme_repo)."""
    parsed = parse_github(github)
    if not parsed:
        return "", False
    code, remotes = _git(["remote", "-v"], cwd=local)
    same = code == 0 and f"{parsed[0]}/{parsed[1]}".lower() in remotes.lower().replace(".git", "")
    if not same:
        return "", False
    _git(["fetch", "-q"], cwd=local, timeout=120)
    _, sb = _git(["status", "-sb"], cwd=local)
    _, ahead = _git(["log", "--oneline", "@{u}..HEAD"], cwd=local)
    _, behind = _git(["log", "--oneline", "HEAD..@{u}"], cwd=local)
    return ("## Lokal mappe sammenlignet med GitHub\n"
            f"Status: {sb.strip().splitlines()[0] if sb.strip() else '?'}\n"
            f"Commits lokalt som IKKE er pushet:\n{ahead.strip() or '(ingen)'}\n"
            f"Commits på GitHub som ikke er hentet:\n{behind.strip() or '(ingen)'}\n"
            f"Endringer som ikke er committet:\n" + ("\n".join(sb.strip().splitlines()[1:]) or "(ingen)")), True


def _run_agent(cfg, system, prompt, cwd: Path, add_dirs, say, timeout=1200) -> str:
    """Kjør Claude Code med kun lese-verktøy i prosjektmappen og vis hva den leser underveis."""
    import os as _os
    import time as _time
    exe = core.claude_cli_path()
    cmd = [exe, "-p", "--system-prompt", system, "--tools", "Read,Glob,Grep",
           "--no-session-persistence", "--output-format", "stream-json", "--verbose"]
    for d in add_dirs:
        cmd += ["--add-dir", str(d)]
    if cfg.get("cli_model"):
        cmd += ["--model", cfg["cli_model"]]
    env = {k: v for k, v in _os.environ.items() if k != "ANTHROPIC_API_KEY"}
    proc = subprocess.Popen(cmd, cwd=str(cwd), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", env=env)
    proc.stdin.write(prompt)
    proc.stdin.close()
    start, result, reads, last_text = _time.time(), None, 0, ""
    for line in proc.stdout:
        if _time.time() - start > timeout:
            proc.kill()
            raise RuntimeError("Prosjektsjekken tok for lang tid (over 20 min).")
        try:
            ev = json.loads(line)
        except Exception:
            continue
        if ev.get("type") == "assistant":
            for c in ev.get("message", {}).get("content", []):
                if c.get("type") == "tool_use":
                    reads += 1
                    inp = c.get("input", {})
                    what = inp.get("file_path") or inp.get("pattern") or ""
                    name = Path(what).name if inp.get("file_path") else what
                    verb = {"Read": "Leser", "Glob": "Leter etter", "Grep": "Søker etter"}.get(c.get("name"), "Sjekker")
                    say(f"Claude {verb.lower()} {name}   ({reads} oppslag, {int(_time.time() - start)} s)")
                elif c.get("type") == "text":
                    last_text = c.get("text", "")
        elif ev.get("type") == "result":
            result = ev.get("result") or last_text
            if ev.get("is_error"):
                raise RuntimeError("Claude-feil: " + str(result)[:400])
    proc.wait(timeout=30)
    if not result:
        err = (proc.stderr.read() or "").strip()
        if "login" in err.lower() or "auth" in err.lower():
            err += "\nLogg inn på nytt: kjør `claude auth login` i en terminal."
        raise RuntimeError("Claude ga ikke noe svar. " + err[:400])
    return result


_SECRET_RX = re.compile(r"""(?ix)(?:password|passwd|pwd|passord)\s*[=:]\s*["']?([^\s"',)\]]{3,})""")
_SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".github_kopier"}


def collect_secrets(*dirs) -> set:
    """Finn passord-verdier i tekstfilene i prosjektet, slik at de kan sensureres i resultatet."""
    found = set()
    for d in dirs:
        if not d:
            continue
        for root, subs, files in os.walk(d):
            subs[:] = [x for x in subs if x not in _SKIP_DIRS]
            for fn in files:
                f = Path(root) / fn
                if f.suffix.lower() not in {".py", ".md", ".txt", ".env", ".json", ".yml", ".yaml", ".ini", ".cfg", ".sql", ".js", ".php", ".html"}:
                    continue
                try:
                    if f.stat().st_size > 300_000:
                        continue
                    for m in _SECRET_RX.finditer(f.read_text(encoding="utf-8", errors="ignore")):
                        v = m.group(1).strip("`*_")
                        if len(v) >= 3 and v.lower() not in {"none", "null", "true", "false", "os.environ", "input"}:
                            found.add(v)
                except Exception:
                    pass
    return found


def scrub_secrets(obj, secrets):
    """Bytt ut hemmelige verdier i hele resultatet (også hvis modellen gjentok dem)."""
    if not secrets:
        return obj
    pats = [re.compile(r"(?<![\w])" + re.escape(s) + r"(?![\w])") for s in sorted(secrets, key=len, reverse=True)]

    def walk(x):
        if isinstance(x, str):
            for p in pats:
                x = p.sub("***SKJULT***", x)
            return x
        if isinstance(x, list):
            return [walk(i) for i in x]
        if isinstance(x, dict):
            return {k: walk(v) for k, v in x.items()}
        return x
    return walk(obj)


def check_project(cfg: dict, doc_data: dict, path: str = "", github: str = "", progress=None,
                  doc_path: Path | None = None) -> dict:
    say = progress or (lambda t: None)
    path = (path or "").strip()
    github = (github or "").strip()
    if not path and not github:
        raise RuntimeError("Legg inn en prosjektmappe eller en GitHub-adresse først.")

    # 1. finn mappene som skal sjekkes
    main_dir, extra_dirs, maps = None, [], []
    if path:
        main_dir = Path(path)
        if not main_dir.is_dir():
            raise RuntimeError(f"Fant ikke prosjektmappen: {path}")
    gh_text, same = "", False
    if main_dir and github:
        say("Sammenligner med GitHub ...")
        gh_text, same = compare_with_github(main_dir, github)
    if github and not same:
        say("Henter repoet fra GitHub ...")
        gh_dir = fetch_github(github)
        if main_dir:
            extra_dirs.append(gh_dir)
        else:
            main_dir = gh_dir

    # 2. oppgaveteksten og punktene
    doc_text = ""
    if doc_path:
        try:
            doc_text = core.offline.extract_text(Path(doc_path))[:60000]
        except Exception:
            doc_text = ""
    items = checkable_items(core.build_tabs(doc_data))
    ids = {f"p{i}": it["key"] for i, (_, _, it) in enumerate(items, 1)}
    listing = "\n".join(f"p{i} [{tab} / {heading}] {it['text']}" + (f" - {it['sub']}" if it.get("sub") else "")
                        for i, (tab, heading, it) in enumerate(items, 1))
    head = (f"# Oppgavedokumentet ({doc_data.get('dokumenttype', '')})\n"
            f"Sammendrag: {doc_data.get('sammendrag', '')}\n\n"
            + (f"## Full tekst\n{doc_text}\n\n" if doc_text else "")
            + f"# Punkter som skal vurderes ({len(items)})\n{listing}\n\n")

    # 3. kjør
    agent = not cfg.get("api_key") and core.claude_cli_path()
    say("Leser prosjektet ...")
    if agent:
        maps.append(project_map(main_dir, main_dir.name))
        for d in extra_dirs:
            maps.append(project_map(d, f"GitHub-kopi i {d} (ikke samme som lokal mappe)"))
        if gh_text:
            maps.append(gh_text)
        system = CHECK_SYSTEM.replace("{VERKTOY}", VERKTOY_AGENT)
        prompt = head + "\n\n".join(maps) + "\n\nUndersøk prosjektet med verktøyene, og svar til slutt med JSON-objektet."
        raw = _run_agent(cfg, system, prompt, main_dir, extra_dirs, say)
    else:
        maps.append(snapshot(main_dir, main_dir.name))
        for d in extra_dirs:
            maps.append(snapshot(d, "GitHub"))
        if gh_text:
            maps.append(gh_text)
        system = CHECK_SYSTEM.replace("{VERKTOY}", VERKTOY_SNAPSHOT)
        say("Claude sjekker prosjektet mot punktene ... (ca. 1-2 minutter)")
        raw = core._call_claude(cfg, system, [{"type": "text", "text": head + "\n\n".join(maps)}], max_tokens=12000)
    try:
        data = core._parse_json(raw)
    except Exception:
        raise RuntimeError("Svaret fra Claude kunne ikke tolkes. Prøv igjen.")

    by_key = {}
    for p in data.get("punkter", []):
        k = ids.get(str(p.get("id", "")).strip())
        if k:
            by_key[k] = {"status": str(p.get("status", "")).strip().lower(), "bevis": p.get("bevis", ""),
                         "neste_steg": p.get("neste_steg", "")}
    match = data.get("passer_til_dokumentet") or {}
    result = {"oppsummering": data.get("oppsummering", ""), "punkter": by_key, "funn": data.get("funn", []),
            "neste_steg": data.get("neste_steg", []),
            "passer": match.get("passer", True) is not False, "passer_forklaring": match.get("forklaring", ""),
            "modus": "utforsket prosjektet selv" if agent else "øyeblikksbilde",
            "tid": datetime.now().strftime("%d.%m.%Y %H:%M"),
            "kilde": ", ".join(x for x in (path, github) if x)}
    return scrub_secrets(result, collect_secrets(main_dir, *extra_dirs))


def apply_to_checks(result: dict, checks: dict, untick_missing: bool = True) -> dict:
    """Oppdater avkrysningene etter prosjektsjekken.
    ferdig -> krysset av, delvis -> Pågår, mangler -> kryss fjernes (hvis untick_missing).
    'kan_ikke_sjekkes' røres aldri, så det du har krysset av selv for slike punkter blir stående."""
    n = {"krysset": 0, "fjernet": 0, "pagar": 0}
    for key, r in result.get("punkter", {}).items():
        st, cur = r.get("status"), checks.get(key)
        if st == "ferdig":
            if cur is not True:
                checks[key] = True
                n["krysset"] += 1
        elif st == "delvis":
            if cur != "doing":
                checks[key] = "doing"
                n["pagar"] += 1
        elif st == "mangler" and untick_missing and cur:
            checks.pop(key, None)
            n["fjernet"] += 1
    return n


def fix_list_text(doc_name: str, doc_data: dict, res: dict | None, checks: dict, as_prompt: bool = False) -> str:
    """Alt som må fikses, som ren tekst som kan kopieres (eller limes inn hos en AI-assistent)."""
    tabs = core.build_tabs(doc_data)
    items = checkable_items(tabs)
    pr = (res or {}).get("punkter", {})
    L = []
    if as_prompt:
        L += [f"Jeg jobber med oppgaven «{doc_name}» ({doc_data.get('dokumenttype', '')}).",
              "Hjelp meg å fikse punktene under i prosjektet mitt, ett om gangen. Forklar kort hva du endrer og hvorfor.",
              ""]
    L.append(f"FIKS-LISTE - {doc_name}")
    if res:
        L.append(f"Prosjektsjekk: {res.get('tid', '')} ({res.get('kilde', '')})")
        if res.get("passer") is False:
            L += ["", "OBS: Prosjektet ser ikke ut til å høre til dette dokumentet.", f"  {res.get('passer_forklaring', '')}"]
    L.append("")

    nx = core._lst((res or {}).get("neste_steg"))
    if nx:
        L.append("VIKTIGST FØRST")
        L += [f"  {i}. {x}" for i, x in enumerate(nx, 1)]
        L.append("")
    funn = core._lst((res or {}).get("funn"))
    if funn:
        L.append("FEIL OG SIKKERHET I KODEN")
        L += [f"  - {x}" for x in funn]
        L.append("")

    def block(title, status_ok):
        rows = []
        for tab, heading, it in items:
            if checks.get(it["key"]) is True:
                continue
            r = pr.get(it["key"], {})
            st = r.get("status", "")
            if not status_ok(st):
                continue
            rows.append(f"  [ ] {it['text']}  ({tab})")
            if r.get("bevis"):
                rows.append(f"      Nå: {r['bevis']}")
            if r.get("neste_steg"):
                rows.append(f"      Gjør: {r['neste_steg']}")
            elif it.get("sub") and not r:
                rows.append(f"      {it['sub']}")
        if rows:
            L.append(f"{title} ({sum(1 for x in rows if x.startswith('  [ ]'))})")
            L.extend(rows)
            L.append("")

    if res:
        block("MANGLER", lambda s: s == "mangler")
        block("DELVIS GJORT - MÅ FULLFØRES", lambda s: s == "delvis")
        block("GJØR SELV (kan ikke sjekkes i koden)", lambda s: s == "kan_ikke_sjekkes")
        block("IKKE VURDERT", lambda s: s not in ("mangler", "delvis", "kan_ikke_sjekkes", "ferdig"))
    else:
        block("IKKE GJORT ENNÅ", lambda s: True)
        L.append("(Tips: trykk «Sjekk prosjektet nå» for en liste basert på koden din.)")
    return "\n".join(L).rstrip() + "\n"
