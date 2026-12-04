"""Synk mellom sjekklistene i Dokumentleser og GitHub.

- Hvert punkt blir en issue i repoet (merket «dokumentleser»).
- Krysset av lokalt  <->  issue lukket på GitHub, begge veier.
- Hvis en GitHub Projects-tavle er oppgitt, legges issuene på tavla, og kolonnen
  (Todo / In Progress / Done) følger status: Å gjøre / Pågår / Ferdig.

Krever et GitHub-token (lagres i config.json):
  Classic token: scopes «repo» og «project».
  Fine-grained: Issues (read/write) på repoet, og Projects (read/write) på kontoen.
"""
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request

API = "https://api.github.com"
LABEL = "dokumentleser"
MARK_RE = re.compile(r"<!-- dokumentleser:([0-9a-f]{12}) -->")
STATUS_NAMES = {
    "todo": ["todo", "to do", "å gjøre", "backlog", "ny", "new"],
    "doing": ["in progress", "doing", "pågår", "i gang", "under arbeid"],
    "done": ["done", "ferdig", "completed", "complete", "gjort"],
}


class SyncError(Exception):
    pass


def token_from(cfg: dict) -> str:
    return (cfg.get("github_token") or os.environ.get("GITHUB_TOKEN") or "").strip()


def item_hash(key: str) -> str:
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def parse_project_url(url: str):
    """https://github.com/users/NAVN/projects/3 eller /orgs/ORG/projects/3 -> ('user'|'organization', navn, 3)."""
    m = re.search(r"github\.com/(users|orgs)/([\w.-]+)/projects/(\d+)", url or "")
    if not m:
        return None
    return ("user" if m.group(1) == "users" else "organization", m.group(2), int(m.group(3)))


class GitHub:
    def __init__(self, token: str, sleep: float = 0.4):
        if not token:
            raise SyncError("Mangler GitHub-token. Legg det inn under Innstillinger.")
        self.token = token
        self.sleep = sleep

    def _req(self, method, url, body=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "dokumentleser",
            "Content-Type": "application/json",
        })
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                raw = r.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", "replace")
            try:
                msg = json.loads(msg).get("message", msg)
            except Exception:
                pass
            if e.code == 401:
                raise SyncError("GitHub avviste tokenet (401). Sjekk at det er riktig og ikke utløpt.")
            if e.code == 403:
                raise SyncError(f"Ingen tilgang (403): {msg}. Tokenet trenger tilgang til Issues (og Projects).")
            if e.code == 404:
                raise SyncError(f"Fant ikke repoet eller ingen tilgang (404): {msg}")
            raise SyncError(f"GitHub-feil {e.code}: {msg}")
        except urllib.error.URLError as e:
            raise SyncError(f"Ingen kontakt med GitHub: {e.reason}")

    def rest(self, method, path, body=None):
        return self._req(method, API + path, body)

    def graphql(self, query, variables=None):
        r = self._req("POST", API + "/graphql", {"query": query, "variables": variables or {}})
        if r.get("errors"):
            msg = "; ".join(e.get("message", "") for e in r["errors"])
            if "scope" in msg.lower() or "resource not accessible" in msg.lower():
                msg += " (tokenet mangler «project»-tilgang)"
            raise SyncError("GitHub Projects: " + msg)
        return r.get("data", {})

    # -------------------------------------------------- issues
    def ensure_labels(self, repo, labels):
        existing = {l["name"].lower() for l in self.rest("GET", f"/repos/{repo}/labels?per_page=100")}
        colors = {LABEL: "1d4ed8", "prioritet: høy": "b42318", "forslag": "7aa2f7"}
        for name in labels:
            if name.lower() not in existing:
                try:
                    self.rest("POST", f"/repos/{repo}/labels", {"name": name, "color": colors.get(name, "8b98a8")})
                except SyncError:
                    pass  # labels are nice-to-have

    def list_issues(self, repo):
        out, page = [], 1
        while True:
            batch = self.rest("GET", f"/repos/{repo}/issues?labels={LABEL}&state=all&per_page=100&page={page}")
            out += [i for i in batch if "pull_request" not in i]
            if len(batch) < 100:
                return out
            page += 1

    def create_issue(self, repo, title, body, labels):
        r = self.rest("POST", f"/repos/{repo}/issues", {"title": title, "body": body, "labels": labels})
        time.sleep(self.sleep)  # GitHub limits how fast content can be created
        return r

    def set_issue_state(self, repo, number, closed):
        body = {"state": "closed", "state_reason": "completed"} if closed else {"state": "open"}
        self.rest("PATCH", f"/repos/{repo}/issues/{number}", body)

    # -------------------------------------------------- projects v2
    def project_info(self, kind, owner, number):
        q = """query($owner:String!,$number:Int!){ %s(login:$owner){ projectV2(number:$number){ id title url
                 fields(first:50){ nodes{ ... on ProjectV2SingleSelectField { id name options{ id name } } } } } } }"""
        data = self.graphql(q % kind, {"owner": owner, "number": number})
        p = (data.get(kind) or {}).get("projectV2")
        if not p:
            raise SyncError("Fant ikke GitHub Projects-tavla. Sjekk lenken og at tokenet har «project»-tilgang.")
        status = next((f for f in p["fields"]["nodes"] if f and f.get("name", "").lower() == "status"), None)
        if not status:
            raise SyncError("Tavla mangler feltet «Status». Lag tavla med malen «Board» (Kanban).")
        opts = {}
        for st, names in STATUS_NAMES.items():
            for o in status["options"]:
                if o["name"].strip().lower() in names:
                    opts[st] = o["id"]
                    break
        return {"id": p["id"], "title": p["title"], "url": p["url"], "field": status["id"], "options": opts}

    def add_to_project(self, project_id, content_id):
        q = """mutation($p:ID!,$c:ID!){ addProjectV2ItemById(input:{projectId:$p,contentId:$c}){ item{ id } } }"""
        return self.graphql(q, {"p": project_id, "c": content_id})["addProjectV2ItemById"]["item"]["id"]

    def set_project_status(self, project_id, item_id, field_id, option_id):
        q = """mutation($p:ID!,$i:ID!,$f:ID!,$o:String!){ updateProjectV2ItemFieldValue(input:{projectId:$p,itemId:$i,
               fieldId:$f,value:{singleSelectOptionId:$o}}){ projectV2Item{ id } } }"""
        self.graphql(q, {"p": project_id, "i": item_id, "f": field_id, "o": option_id})


# ------------------------------------------------------ main sync
def _local_state(checks, key):
    v = checks.get(key)
    return "done" if v is True else ("doing" if v == "doing" else "todo")


def _issue_body(doc_name, tab, heading, it, h):
    lines = [f"**Fra dokument:** {doc_name}", f"**Del:** {tab} / {heading}"]
    if it.get("meta"):
        lines.append(f"**{it['meta']}**")
    if it.get("badge"):
        lines.append(f"**Merke:** {it['badge']}")
    if it.get("sub"):
        lines += ["", it["sub"]]
    if it.get("code"):
        lines += ["", "```", it["code"], "```"]
    lines += ["", "_Laget av Dokumentleser. Lukk issuen når punktet er gjort, så krysses det av i appen._",
              f"<!-- dokumentleser:{h} -->"]
    return "\n".join(lines)


def sync(gh: GitHub, repo: str, doc_name: str, items, checks: dict, state: dict,
         project_url: str = "", include_suggestions: bool = False, say=lambda t: None) -> dict:
    """items: [(tab, heading, item)] fra project.checkable_items.
    checks: avkrysningene for dokumentet (endres her når GitHub har nyere status).
    state: lagret synk-tilstand for dokumentet (endres her).
    Returnerer en kort rapport."""
    rep = {"opprettet": 0, "lukket": 0, "gjenapnet": 0, "hentet_fra_github": 0, "tavle": 0, "hoppet_over": 0}
    issues_state = state.setdefault("issues", {})      # hash -> {number, node_id, last}
    proj_state = state.setdefault("project_items", {})  # hash -> {item_id, status}

    say("Leser eksisterende issues ...")
    existing = {}
    for iss in gh.list_issues(repo):
        m = MARK_RE.search(iss.get("body") or "")
        if m:
            existing[m.group(1)] = iss
    labels = {LABEL}
    for tab, _, it in items:
        labels.add(tab.split(" /")[0].lower())
        if it.get("badge") == "høy":
            labels.add("prioritet: høy")
        if it.get("badge") == "forslag":
            labels.add("forslag")
    gh.ensure_labels(repo, labels)

    project = None
    kind = parse_project_url(project_url) if project_url else None
    if kind:
        say("Kobler til GitHub Projects-tavla ...")
        project = gh.project_info(*kind)

    total = len(items)
    for n, (tab, heading, it) in enumerate(items, 1):
        if it.get("badge") == "forslag" and not include_suggestions:
            rep["hoppet_over"] += 1
            continue
        key, h = it["key"], item_hash(it["key"])
        local = _local_state(checks, key)
        iss = existing.get(h)
        st = issues_state.get(h)

        if not iss:
            say(f"Lager issue {n}/{total} ...")
            tab_label = tab.split(" /")[0].lower()
            lab = [LABEL, tab_label] + (["prioritet: høy"] if it.get("badge") == "høy" else []) \
                + (["forslag"] if it.get("badge") == "forslag" else [])
            title = it["text"] if len(it["text"]) <= 240 else it["text"][:237] + "..."
            iss = gh.create_issue(repo, title, _issue_body(doc_name, tab, heading, it, h), lab)
            rep["opprettet"] += 1
            if local == "done":
                gh.set_issue_state(repo, iss["number"], True)
                iss["state"] = "closed"
            st = {"number": iss["number"], "node_id": iss.get("node_id", ""), "last": iss["state"]}
        else:
            if not st:  # kjent issue, men ingen lagret tilstand: bruk GitHub som utgangspunkt
                st = {"number": iss["number"], "node_id": iss.get("node_id", ""), "last": iss["state"]}
            remote_closed = iss["state"] == "closed"
            last_closed = st.get("last") == "closed"
            local_closed = local == "done"
            if local_closed != last_closed:          # endret i appen siden sist -> appen vinner
                if local_closed != remote_closed:
                    gh.set_issue_state(repo, iss["number"], local_closed)
                    rep["lukket" if local_closed else "gjenapnet"] += 1
                st["last"] = "closed" if local_closed else "open"
            elif remote_closed != last_closed:       # endret på GitHub -> hent
                if remote_closed:
                    checks[key] = True
                else:
                    checks.pop(key, None)
                local = _local_state(checks, key)
                rep["hentet_fra_github"] += 1
                st["last"] = iss["state"]
        issues_state[h] = st

        if project:
            ps = proj_state.get(h) or {}
            if not ps.get("item_id") or ps.get("project") != project["id"]:
                ps = {"item_id": gh.add_to_project(project["id"], st["node_id"]), "project": project["id"], "status": ""}
            opt = project["options"].get(local)
            if opt and ps.get("status") != local:
                gh.set_project_status(project["id"], ps["item_id"], project["field"], opt)
                ps["status"] = local
                rep["tavle"] += 1
            proj_state[h] = ps

    rep["repo"] = repo
    rep["tavle_navn"] = project["title"] if project else ""
    rep["tid"] = time.strftime("%d.%m.%Y %H:%M")
    state["siste"] = rep
    return rep


def report_text(rep: dict) -> str:
    parts = [f"{rep['opprettet']} nye issues", f"{rep['lukket']} lukket", f"{rep['gjenapnet']} gjenåpnet",
             f"{rep['hentet_fra_github']} oppdatert fra GitHub"]
    if rep.get("tavle_navn"):
        parts.append(f"{rep['tavle']} kort flyttet på «{rep['tavle_navn']}»")
    if rep.get("hoppet_over"):
        parts.append(f"{rep['hoppet_over']} forslag hoppet over")
    return "GitHub-synk ferdig: " + ", ".join(parts) + "."
