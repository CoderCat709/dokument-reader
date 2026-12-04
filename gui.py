"""Vinduet til Dokumentleser (tkinter). Startes via docscan.py.

Utseendet følger Apples designprinsipper: rolig, lys flate, ett aksentfarge-valg,
hårfine skillelinjer, tydelig hierarki og systemfont. All tekst kan markeres og kopieres.
"""
import json
import os
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
import tkinter.font as tkfont

import docscan as core
import project as proj
import github_sync as ghs

# ---- farger (Apple-lignende, lys modus)
INK = "#1d1d1f"
NAVY = INK
MUTED = "#6e6e73"
LINE = "#e5e5ea"
BG = "#f5f5f7"
SIDE = "#efeff4"
CARD = "#ffffff"
ACCENT = "#0071e3"
ACCENT_DARK = "#0062c4"
GREEN = "#248a3d"
RED = "#d70015"
AMBER = "#c77700"
BADGES = {
    "høy": ("#ffe5e3", "#d70015"),
    "middels": ("#fff1d6", "#a05a00"),
    "lav": ("#ececf0", "#6e6e73"),
    "forslag": ("#e1efff", "#0062c4"),
    "fra dokumentet": ("#e0f5e8", "#1f7a38"),
}
CHECKS_PATH = core.HERE / "checks.json"
STATUS_STYLE = {  # prosjektsjekk-status -> (tekst, bakgrunn, farge)
    "ferdig": ("FERDIG I PROSJEKTET", "#e0f5e8", "#1f7a38"),
    "delvis": ("DELVIS", "#fff1d6", "#a05a00"),
    "mangler": ("MANGLER", "#ffe5e3", "#d70015"),
    "kan_ikke_sjekkes": ("KAN IKKE SJEKKES", "#ececf0", "#6e6e73"),
}
TAB_ORDER = ["Oversikt", "Gjøremål", "Bygge / gjøre", "Innlevering", "Advarsler"]
SHORT = {"Bygge / gjøre": "Bygge"}
FONT = "Segoe UI"          # settes til Segoe UI Variable hvis den finnes (Windows 11)
DISPLAY = "Segoe UI"


def pick_fonts():
    global FONT, DISPLAY
    fams = set(tkfont.families())
    if "Segoe UI Variable Text" in fams:
        FONT = "Segoe UI Variable Text"
    if "Segoe UI Variable Display" in fams:
        DISPLAY = "Segoe UI Variable Display"


def load_checks() -> dict:
    try:
        return json.loads(CHECKS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_checks(c: dict) -> None:
    try:
        CHECKS_PATH.write_text(json.dumps(c, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass


# ---------------------------------------------------------------- kopiering
def copy_text(w, all_if_none=True):
    try:
        s = w.get("sel.first", "sel.last")
    except tk.TclError:
        s = w.get("1.0", "end-1c") if all_if_none else ""
    if s:
        w.clipboard_clear()
        w.clipboard_append(s)


def add_copy_menu(w):
    """Høyreklikk gir Kopier / Velg alt. Ctrl+C og Ctrl+A virker allerede."""
    m = tk.Menu(w, tearoff=0, font=(FONT, 10))
    m.add_command(label="Kopier", command=lambda: copy_text(w))
    m.add_command(label="Velg alt", command=lambda: w.tag_add("sel", "1.0", "end-1c"))

    def popup(e):
        w.focus_set()
        m.tk_popup(e.x_root, e.y_root)
    w.bind("<Button-3>", popup)
    w.bind("<Button-1>", lambda e: w.focus_set(), add="+")


class CopyText(tk.Text):
    """Som en Label, men teksten kan markeres og kopieres (dra, dobbeltklikk, Ctrl+C, høyreklikk)."""

    def __init__(self, master, text="", font=None, fg=INK, bg=CARD, wrap="word", **kw):
        super().__init__(master, font=font, fg=fg, bg=bg, bd=0, highlightthickness=0, padx=0, pady=0,
                         wrap=wrap, height=1, width=1, relief="flat", cursor="xterm", takefocus=0,
                         selectbackground="#b3d4fc", selectforeground=INK, inactiveselectbackground="#cfe2fa",
                         insertwidth=0, exportselection=False, **kw)
        self.bind("<Configure>", lambda e: self.after_idle(self._fit))
        add_copy_menu(self)
        self.set(text)

    def set(self, text):
        super().configure(state="normal")
        self.delete("1.0", "end")
        self.insert("1.0", text or "")
        super().configure(state="disabled")
        self._fit()

    def configure(self, cnf=None, **kw):
        if "text" in kw:
            t = kw.pop("text")
            self.set(t)
        kw.pop("wraplength", None)
        kw.pop("anchor", None)
        kw.pop("justify", None)
        if kw or cnf:
            super().configure(cnf, **kw)
            if "font" in kw:
                self._fit()
    config = configure

    def _fit(self, again=True):
        try:
            if not self.winfo_exists():
                return
            res = self.tk.call(self._w, "count", "-update", "-ypixels", "1.0", "end")
            px = int(res[0] if isinstance(res, (tuple, list)) else res)
            lh = max(1, tkfont.Font(font=self.cget("font")).metrics("linespace"))
            n = round(px / lh)
        except Exception:
            return
        n = max(1, n)
        if int(self.cget("height")) != n:
            super().configure(height=n)
        if again:  # layout er ikke alltid ferdig første gang; mål en gang til rett etter
            self.after(30, lambda: self._fit(False))


class RoundCheck(tk.Canvas):
    """Rund avkrysning (som i Påminnelser): tom = å gjøre, halv = pågår, full = ferdig."""

    def __init__(self, master, value=False, bg=CARD, command=None):
        super().__init__(master, width=24, height=24, bg=bg, highlightthickness=0, cursor="hand2", takefocus=1)
        self.value, self.command = value, command
        self.bind("<Button-1>", self._click)
        self.bind("<space>", self._click)
        self.draw()

    def draw(self):
        self.delete("all")
        box = (3, 3, 21, 21)
        if self.value is True:
            self.create_oval(*box, fill=GREEN, outline=GREEN)
            self.create_line(8, 12.5, 11, 16, 16.5, 8.5, fill="white", width=2.2, capstyle="round", joinstyle="round")
        elif self.value == "doing":
            self.create_oval(*box, outline=AMBER, width=2)
            self.create_arc(5, 5, 19, 19, start=90, extent=180, fill=AMBER, outline=AMBER)
        else:
            self.create_oval(*box, outline="#b8b8c0", width=2)

    def _click(self, _=None):
        self.value = False if self.value is True else True
        self.draw()
        if self.command:
            self.command()


class Toggle(tk.Frame):
    """Valg med rund markering + tekst; klikk på begge. Bruker en BooleanVar."""

    def __init__(self, master, text, variable, bg=CARD):
        super().__init__(master, bg=bg)
        self.var = variable
        self.box = RoundCheck(self, value=bool(variable.get()), bg=bg, command=lambda: variable.set(self.box.value is True))
        self.box.pack(side="left")
        lbl = tk.Label(self, text=text, font=(FONT, 10), fg=INK, bg=bg, cursor="hand2")
        lbl.pack(side="left", padx=(2, 0))
        lbl.bind("<Button-1>", lambda e: self.box._click())


class ScrollPanel(ttk.Frame):
    """Rullbart panel som tegner seksjoner med avkrysning, punkter og kort."""

    def __init__(self, master, on_toggle):
        super().__init__(master)
        self.on_toggle = on_toggle
        self.pres = {}
        self.canvas = tk.Canvas(self, bg=BG, highlightthickness=0)
        sb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = tk.Frame(self.canvas, bg=BG)
        self.win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.win, width=e.width))
        self.bind("<Enter>", lambda e: self.canvas.bind_all("<MouseWheel>", self._wheel))
        self.bind("<Leave>", self._leave)
        self.f_body = tkfont.Font(family=FONT, size=10)
        self.f_bold = tkfont.Font(family=FONT, size=10, weight="bold")
        self.f_head = tkfont.Font(family=DISPLAY, size=13, weight="bold")
        self.f_small = tkfont.Font(family=FONT, size=9)
        self.f_badge = tkfont.Font(family=FONT, size=8, weight="bold")
        self.f_code = tkfont.Font(family="Consolas", size=9)
        self.f_done = tkfont.Font(family=FONT, size=10, overstrike=True)

    def _wheel(self, e):
        self.canvas.yview_scroll(int(-e.delta / 120) * 2, "units")

    def _leave(self, e):
        w = self.winfo_containing(e.x_root, e.y_root)
        if w is None or not str(w).startswith(str(self)):
            self.canvas.unbind_all("<MouseWheel>")

    def clear(self):
        for w in self.inner.winfo_children():
            w.destroy()
        self.canvas.yview_moveto(0)

    def render(self, sections, checks, pres=None):
        self.pres = pres or {}
        self.clear()
        pad = 16
        for heading, items in sections:
            CopyText(self.inner, heading, font=self.f_head, fg=INK, bg=BG).pack(fill="x", padx=pad + 2, pady=(20, 8))
            card = tk.Frame(self.inner, bg=CARD, highlightbackground=LINE, highlightthickness=1)
            card.pack(fill="x", padx=pad)
            for i, it in enumerate(items):
                self._item(card, it, checks, last=(i == len(items) - 1))
        tk.Frame(self.inner, bg=BG, height=28).pack()

    def _label(self, parent, text, font=None, fg=INK, bg=CARD, offset=0, **kw):
        return CopyText(parent, text, font=font or self.f_body, fg=fg, bg=bg)

    def _item(self, card, it, checks, last):
        kind = it["kind"]
        row = tk.Frame(card, bg=CARD)
        row.pack(fill="x")
        body = tk.Frame(row, bg=CARD)
        if kind == "check":
            st = checks.get(it["key"])
            done = st is True
            cb = RoundCheck(row, value=st if st in (True, "doing") else False, bg=CARD)
            cb.pack(side="left", anchor="n", padx=(14, 0), pady=(10, 0))
            body.pack(side="left", fill="x", expand=True, padx=(6, 14), pady=10)
            top = tk.Frame(body, bg=CARD)
            top.pack(fill="x")
            title = self._label(top, it["text"], font=self.f_done if done else self.f_body,
                                fg=MUTED if done else INK)
            if it.get("badge"):
                bg, fg = BADGES.get(it["badge"], ("#ececf0", "#6e6e73"))
                tk.Label(top, text=it["badge"].upper(), font=self.f_badge, bg=bg, fg=fg,
                         padx=7, pady=2).pack(side="right", padx=(10, 0), anchor="n")
            title.pack(side="left", fill="x", expand=True)
            if it.get("meta"):
                self._label(body, it["meta"], font=self.f_bold, fg=RED).pack(fill="x", pady=(3, 0))
            if it.get("sub"):
                self._label(body, it["sub"], font=self.f_small, fg=MUTED).pack(fill="x", pady=(3, 0))
            pr = self.pres.get(it["key"])
            if pr and pr.get("status") in STATUS_STYLE:
                txt, pbg, pfg = STATUS_STYLE[pr["status"]]
                line = tk.Frame(body, bg=pbg)
                line.pack(fill="x", pady=(8, 0))
                tk.Label(line, text=txt, font=self.f_badge, bg=pbg, fg=pfg).pack(side="left", anchor="n", padx=(10, 8), pady=7)
                info = " - ".join(x for x in (pr.get("bevis"), pr.get("neste_steg")) if x)
                self._label(line, info, font=self.f_small, fg=pfg, bg=pbg).pack(side="left", fill="x", expand=True,
                                                                                padx=(0, 10), pady=6)
            if it.get("code"):
                fr = tk.Frame(body, bg="#f5f5f7")
                fr.pack(fill="x", pady=(8, 0))
                CopyText(fr, it["code"], font=self.f_code, bg="#f5f5f7", wrap="char").pack(fill="x", padx=10, pady=8)

            def toggle(it=it, title=title, cb=cb):
                d = cb.value is True
                title.configure(font=self.f_done if d else self.f_body, fg=MUTED if d else INK)
                self.on_toggle(it["key"], d)

            cb.command = toggle
        elif kind == "kv":
            body.pack(fill="x", padx=16, pady=8)
            tk.Label(body, text=it["label"], font=self.f_bold, fg=MUTED, bg=CARD, width=14, anchor="nw",
                     justify="left").pack(side="left", anchor="n")
            self._label(body, it["text"]).pack(side="left", fill="x", expand=True)
        elif kind in ("bullet", "numbered"):
            body.pack(fill="x", padx=16, pady=7)
            tk.Label(body, text="•", font=self.f_body, fg=ACCENT, bg=CARD).pack(side="left", anchor="n")
            col = tk.Frame(body, bg=CARD)
            col.pack(side="left", fill="x", expand=True, padx=(8, 0))
            self._label(col, it["text"]).pack(fill="x")
            if it.get("sub"):
                self._label(col, it["sub"], font=self.f_small, fg=MUTED).pack(fill="x", pady=(2, 0))
        elif kind == "note":
            body.pack(fill="x")
            n = tk.Frame(body, bg="#fff6e0")
            n.pack(fill="x")
            self._label(n, it["text"], bg="#fff6e0", fg="#6b4e00").pack(fill="x", padx=16, pady=12)
        else:  # text
            body.pack(fill="x", padx=16, pady=12)
            self._label(body, it["text"]).pack(fill="x")
        if not last:
            tk.Frame(card, bg=LINE, height=1).pack(fill="x", padx=16)


class App:
    def __init__(self, root: tk.Tk, cfg: dict):
        self.root, self.cfg = root, cfg
        self.files: list[Path] = []
        self.results: dict[Path, core.Result] = {}
        self.history: dict[Path, list] = {}
        self.checks = load_checks()
        self.projects = proj.load_projects()
        self.current: Path | None = None
        self._build()

    # ------------------------------------------------------------ layout
    def _build(self):
        root = self.root
        pick_fonts()
        root.title("Dokumentleser")
        root.geometry("1280x820")
        root.minsize(900, 600)
        root.configure(bg=BG)
        self._style()

        # ---- verktøylinje (som en macOS-toolbar: lys flate + hårfin linje under)
        header = tk.Frame(root, bg=CARD)
        header.pack(fill="x")
        tk.Label(header, text="Dokumentleser", font=(DISPLAY, 16, "bold"), fg=INK, bg=CARD).pack(side="left", padx=(20, 12), pady=14)
        tk.Label(header, text="Hva skal jeg gjøre, bygge og levere?", font=(FONT, 10), fg=MUTED, bg=CARD).pack(side="left")
        ttk.Button(header, text="Innstillinger", command=self.settings).pack(side="right", padx=(0, 20))
        self.chip = tk.Label(header, font=(FONT, 9, "bold"), padx=12, pady=4)
        self.chip.pack(side="right", padx=14)
        tk.Frame(root, bg=LINE, height=1).pack(fill="x")
        self.status = CopyText(root, "", font=(FONT, 9), fg=MUTED, bg=BG)
        self.status.pack(side="bottom", fill="x", padx=24, pady=8)

        main = tk.Frame(root, bg=BG)
        main.pack(fill="both", expand=True)

        # ---- venstre: filer (sidestolpe)
        side = tk.Frame(main, bg=SIDE, width=280)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        tk.Frame(main, bg=LINE, width=1).pack(side="left", fill="y")
        btns = tk.Frame(side, bg=SIDE)
        btns.pack(fill="x", padx=14, pady=(16, 10))
        self.scan_btn = ttk.Button(btns, text="Skann dokumenter", style="Accent.TButton", command=self.scan)
        self.scan_btn.pack(fill="x")
        ttk.Button(btns, text="Legg til filer", command=self.add_files).pack(fill="x", pady=(10, 0))
        ttk.Button(btns, text="Legg til mappe", command=self.add_folder).pack(fill="x", pady=(6, 0))
        tk.Label(side, text="DOKUMENTER", font=(FONT, 8, "bold"), fg=MUTED, bg=SIDE, anchor="w").pack(fill="x", padx=18, pady=(10, 2))
        self.listbox = tk.Listbox(side, font=(FONT, 10), bd=0, highlightthickness=0, activestyle="none", bg=SIDE,
                                  fg=INK, selectbackground=ACCENT, selectforeground="white", exportselection=False)
        self.listbox.pack(fill="both", expand=True, padx=(10, 6))
        self.listbox.bind("<<ListboxSelect>>", self.on_select)
        bottom = tk.Frame(side, bg=SIDE)
        bottom.pack(fill="x", padx=14, pady=14)
        ttk.Button(bottom, text="Lagre valgt (Markdown)", command=self.save_one).pack(fill="x")
        ttk.Button(bottom, text="Fjern valgt", command=self.remove).pack(fill="x", pady=(6, 0))
        ttk.Button(bottom, text="Tøm listen", command=self.clear).pack(fill="x", pady=(6, 0))

        # ---- høyre
        right = tk.Frame(main, bg=BG)
        right.pack(side="left", fill="both", expand=True)
        info = tk.Frame(right, bg=BG)
        info.pack(fill="x", padx=24, pady=(20, 6))
        self.title = CopyText(info, "Legg til et dokument for å begynne", font=(DISPLAY, 20, "bold"), fg=INK, bg=BG)
        self.title.pack(fill="x")
        self.subtitle = CopyText(info, "Støtter PDF og Word (.docx). Du kan legge til flere om gangen.",
                                 font=(FONT, 10), fg=MUTED, bg=BG)
        self.subtitle.pack(fill="x", pady=(2, 0))
        prog = tk.Frame(info, bg=BG)
        prog.pack(fill="x", pady=(12, 0))
        self.pbar = ttk.Progressbar(prog, style="Green.Horizontal.TProgressbar", maximum=1, value=0)
        self.pbar.pack(side="left", fill="x", expand=True)
        self.plabel = tk.Label(prog, text="", font=(FONT, 9, "bold"), fg=GREEN, bg=BG, width=14, anchor="e")
        self.plabel.pack(side="left", padx=(8, 0))

        self.nb = ttk.Notebook(right)
        self.nb.pack(fill="both", expand=True, padx=24, pady=(10, 0))
        self.panels = {}
        for name in TAB_ORDER:
            p = ScrollPanel(self.nb, self.on_toggle)
            self.nb.add(p, text=SHORT.get(name, name))
            self.panels[name] = p
        self._build_project()
        self._build_kanban()
        self._build_fixlist()
        self._build_chat()
        self.nb.bind("<<NotebookTabChanged>>", self.on_tab)

        self.refresh_chip()

    def _style(self):
        st = ttk.Style()
        try:
            st.theme_use("clam")
        except Exception:
            pass
        st.configure(".", font=(FONT, 10))
        st.configure("TFrame", background=BG)
        # faner: rolige, flate, valgt fane løftes til hvit flate
        st.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(0, 0, 0, 0), bordercolor=LINE,
                     lightcolor=BG, darkcolor=BG)
        st.configure("TNotebook.Tab", font=("Segoe UI", 10), padding=(11, 9), background=BG, foreground=MUTED,
                     borderwidth=1, bordercolor=BG, lightcolor=BG, darkcolor=BG, focuscolor=BG)
        st.map("TNotebook.Tab", background=[("selected", CARD), ("active", "#ebebf0")],
               foreground=[("selected", ACCENT), ("active", INK)],
               bordercolor=[("selected", LINE)], lightcolor=[("selected", CARD)], darkcolor=[("selected", CARD)])
        # knapper: flate, avrundet inntrykk via myk grå fyll, ingen 3D-kant
        flat = dict(relief="flat", borderwidth=0, focuscolor="", lightcolor="#e8e8ed", darkcolor="#e8e8ed", bordercolor="#e8e8ed")
        st.configure("TButton", font=(FONT, 10), padding=(14, 8), background="#e8e8ed", foreground=INK, **flat)
        st.map("TButton", background=[("active", "#dcdce2"), ("pressed", "#d1d1d6"), ("disabled", "#f0f0f3")],
               foreground=[("disabled", "#a1a1a6")], lightcolor=[("active", "#dcdce2")], darkcolor=[("active", "#dcdce2")],
               bordercolor=[("active", "#dcdce2")])
        st.configure("Accent.TButton", font=(FONT, 10, "bold"), padding=(16, 9), background=ACCENT, foreground="white",
                     relief="flat", borderwidth=0, focuscolor="", lightcolor=ACCENT, darkcolor=ACCENT, bordercolor=ACCENT)
        st.map("Accent.TButton", background=[("active", ACCENT_DARK), ("pressed", "#005bb5"), ("disabled", "#a9cdf3")],
               lightcolor=[("active", ACCENT_DARK)], darkcolor=[("active", ACCENT_DARK)], bordercolor=[("active", ACCENT_DARK)],
               foreground=[("disabled", "white")])
        # tekstfelt: hvit flate, hårfin ramme, blå fokusring
        st.configure("TEntry", fieldbackground=CARD, foreground=INK, bordercolor="#d2d2d7", lightcolor="#d2d2d7",
                     darkcolor="#d2d2d7", padding=(8, 6), insertcolor=INK)
        st.map("TEntry", bordercolor=[("focus", ACCENT)], lightcolor=[("focus", ACCENT)], darkcolor=[("focus", ACCENT)])
        st.configure("TCombobox", fieldbackground=CARD, background="#e8e8ed", foreground=INK, bordercolor="#d2d2d7",
                     lightcolor="#d2d2d7", darkcolor="#d2d2d7", arrowcolor=INK, padding=(8, 5))
        st.map("TCombobox", fieldbackground=[("readonly", CARD)], bordercolor=[("focus", ACCENT)])
        for name, bg in (("Card.TCheckbutton", CARD), ("Bar.TCheckbutton", BG)):
            st.configure(name, background=bg, foreground=INK, font=(FONT, 10), focuscolor=bg, indicatorcolor=CARD,
                         bordercolor="#b8b8c0", lightcolor=CARD, darkcolor=CARD)
            st.map(name, indicatorcolor=[("selected", ACCENT)], background=[("active", bg)],
                   bordercolor=[("selected", ACCENT)])
        # tynn rullefelt uten piler
        st.layout("Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
            ("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]})])
        st.configure("Vertical.TScrollbar", background="#c7c7cc", troughcolor=BG, bordercolor=BG, lightcolor="#c7c7cc",
                     darkcolor="#c7c7cc", width=10, gripcount=0, relief="flat")
        st.map("Vertical.TScrollbar", background=[("active", "#a1a1a6")], lightcolor=[("active", "#a1a1a6")],
               darkcolor=[("active", "#a1a1a6")])
        st.configure("Green.Horizontal.TProgressbar", troughcolor="#e5e5ea", background=GREEN, thickness=6,
                     borderwidth=0, lightcolor=GREEN, darkcolor=GREEN, bordercolor="#e5e5ea")

    def _build_chat(self):
        f = tk.Frame(self.nb, bg=BG)
        self.nb.add(f, text="Spør")
        self.chat = tk.Text(f, wrap="word", height=4, font=(FONT, 10), bg=CARD, bd=0, padx=16, pady=12,
                            highlightbackground=LINE, highlightthickness=1, state="disabled",
                            selectbackground="#b3d4fc", selectforeground=INK, inactiveselectbackground="#cfe2fa")
        add_copy_menu(self.chat)
        self.chat.pack(fill="both", expand=True, pady=(12, 0))
        self.chat.tag_configure("q", foreground=ACCENT, font=(FONT, 10, "bold"), spacing1=10)
        self.chat.tag_configure("a", foreground=INK, spacing3=6)
        row = tk.Frame(f, bg=BG)
        row.pack(fill="x", pady=8)
        self.q_var = tk.StringVar()
        e = ttk.Entry(row, textvariable=self.q_var, font=(FONT, 10))
        e.pack(side="left", fill="x", expand=True, ipady=4)
        e.bind("<Return>", self.ask)
        ttk.Button(row, text="Spør", style="Accent.TButton", command=self.ask).pack(side="left", padx=(8, 0))

    # ------------------------------------------------------------ helpers
    def refresh_chip(self):
        b = core.ai_backend_name(self.cfg)
        if b:
            self.chip.configure(text=f"AI: {b}", bg="#e0f5e8", fg="#1f7a38")
        else:
            self.chip.configure(text="Offline - ingen AI funnet", bg="#ffe5e3", fg=RED)

    def fkey(self, p: Path) -> str:
        return str(p.resolve())

    def file_checks(self, p: Path) -> dict:
        return self.checks.setdefault(self.fkey(p), {})

    def label_for(self, p: Path) -> str:
        r = self.results.get(p)
        if not r:
            return "      " + p.name
        tabs = core.build_tabs(r.data)
        done, total, _ = core.progress(tabs, self.file_checks(p))
        mark = "✔" if total and done == total else "●"
        return f"{mark}  {p.name}" + (f"   {done}/{total}" if total else "")

    def refresh_list(self):
        sel = self.listbox.curselection()
        self.listbox.delete(0, "end")
        for p in self.files:
            self.listbox.insert("end", self.label_for(p))
        if sel:
            self.listbox.selection_set(sel[0])

    def set_status(self, t):
        self.status.configure(text=t)

    # ------------------------------------------------------------ file ops
    def add_files(self):
        for s in filedialog.askopenfilenames(title="Velg dokumenter",
                                             filetypes=[("Dokumenter", "*.pdf *.docx"), ("PDF", "*.pdf"), ("Word", "*.docx")]):
            self.add_path(Path(s))
        self.refresh_list()

    def add_folder(self):
        d = filedialog.askdirectory(title="Velg mappe")
        if d:
            for p in core.collect_files([d]):
                self.add_path(p)
            self.refresh_list()

    def add_path(self, p: Path):
        if p not in self.files:
            self.files.append(p)

    def remove(self):
        p = self.current
        if p in self.files:
            self.files.remove(p)
            self.results.pop(p, None)
            self.current = None
            self.refresh_list()
            self.show_empty()

    def clear(self):
        self.files.clear()
        self.results.clear()
        self.history.clear()
        self.current = None
        self.refresh_list()
        self.show_empty()

    def show_empty(self):
        self.title.configure(text="Legg til et dokument for å begynne")
        self.subtitle.configure(text="Støtter PDF og Word (.docx). Du kan legge til flere om gangen.")
        self.pbar.configure(value=0)
        self.plabel.configure(text="")
        for pn in self.panels.values():
            pn.clear()

    def on_select(self, _=None):
        sel = self.listbox.curselection()
        if not sel:
            return
        self.current = self.files[sel[0]]
        self.show(self.current)

    # ------------------------------------------------------------ scanning
    def scan(self):
        if not self.files:
            messagebox.showinfo("Dokumentleser", "Legg til minst én PDF- eller Word-fil først.")
            return
        self.scan_btn.state(["disabled"])
        todo = [f for f in self.files if f not in self.results]
        if not todo:
            todo = list(self.files)

        def work():
            for f in todo:
                self.root.after(0, lambda f=f: self.set_status(f"Leser {f.name} ... (kan ta ca. 30-60 sekunder)"))
                res = core.scan_file(f, self.cfg)
                self.results[f] = res
                self.history.setdefault(f, [])
                self.root.after(0, lambda f=f: self.after_scan(f))
            self.root.after(0, self.scan_done)

        threading.Thread(target=work, daemon=True).start()

    def after_scan(self, f):
        self.refresh_list()
        if self.current is None or self.current == f or len(self.files) == 1:
            self.current = f
            self.listbox.selection_clear(0, "end")
            self.listbox.selection_set(self.files.index(f))
            self.show(f)

    def scan_done(self):
        self.scan_btn.state(["!disabled"])
        notes = [r.note for r in self.results.values() if r.note and r.mode != "ai"]
        self.set_status(notes[-1] if notes else "Ferdig.")

    # ------------------------------------------------------------ show
    def show(self, p: Path):
        r = self.results.get(p)
        self.title.configure(text=p.name)
        if not r:
            self.subtitle.configure(text="Ikke skannet ennå - trykk «Skann dokumenter».")
            self.pbar.configure(value=0)
            self.plabel.configure(text="")
            for pn in self.panels.values():
                pn.clear()
            return
        d = r.data
        self.subtitle.configure(text=f"{d.get('dokumenttype', 'Dokument')}"
                                     + ("" if r.mode == "ai" else "   -   enkel offline-analyse"))
        tabs = dict(core.build_tabs(d))
        checks = self.file_checks(p)
        pres = (self.projects.get(self.fkey(p), {}).get("sjekk") or {}).get("punkter", {})
        for name in TAB_ORDER:
            self.panels[name].render(tabs.get(name, []), checks, pres)
        self.update_progress()
        self.reload_chat()
        self.load_project_form()
        self.render_project_result()
        self.render_kanban()
        self.render_fixlist()

    def update_progress(self):
        p = self.current
        if not p or p not in self.results:
            return
        tabs = core.build_tabs(self.results[p].data)
        done, total, per = core.progress(tabs, self.file_checks(p))
        self.pbar.configure(maximum=max(total, 1), value=done)
        self.plabel.configure(text=f"{done} av {total} gjort" if total else "")
        for i, name in enumerate(TAB_ORDER):
            d_, t_ = per.get(name, (0, 0))
            short = SHORT.get(name, name)
            self.nb.tab(i, text=f"{short} {d_}/{t_}" if t_ else short)

    def on_toggle(self, key, done):
        ck = self.file_checks(self.current)
        if done:
            ck[key] = True
        else:
            ck.pop(key, None)
        save_checks(self.checks)
        self.update_progress()
        self.refresh_list()
        self.render_fixlist()

    # ------------------------------------------------------------ prosjekt
    def _build_project(self):
        f = tk.Frame(self.nb, bg=BG)
        self.nb.add(f, text="Prosjekt")
        form = tk.Frame(f, bg=CARD, highlightbackground=LINE, highlightthickness=1)
        form.pack(fill="x", padx=0, pady=(16, 0))
        tk.Label(form, text="Koble dokumentet til prosjektet ditt", font=(DISPLAY, 13, "bold"), fg=INK,
                 bg=CARD).grid(row=0, column=0, columnspan=3, sticky="w", padx=14, pady=(12, 2))
        tk.Label(form, text="Claude sjekker koden, filene og Git-historikken og krysser av det som er gjort.",
                 font=(FONT, 9), fg=MUTED, bg=CARD).grid(row=1, column=0, columnspan=3, sticky="w", padx=14)
        self.v_path, self.v_gh, self.v_board = tk.StringVar(), tk.StringVar(), tk.StringVar()
        self.v_auto = tk.BooleanVar(value=True)
        rows = [("Mappen med koden din", self.v_path, ("Bla gjennom ...", self.browse_project)),
                ("GitHub-repo", self.v_gh, ("Åpne", lambda: self.open_url(self.v_gh.get()))),
                ("Kanban-tavle (lenke)", self.v_board, ("Åpne", lambda: self.open_url(self.v_board.get())))]
        for i, (lab, var, (btxt, cmd)) in enumerate(rows, 2):
            tk.Label(form, text=lab, font=(FONT, 10, "bold"), fg=MUTED, bg=CARD, width=20,
                     anchor="w").grid(row=i, column=0, sticky="w", padx=(14, 6), pady=4)
            ttk.Entry(form, textvariable=var, font=(FONT, 10)).grid(row=i, column=1, sticky="ew", pady=4, ipady=2)
            ttk.Button(form, text=btxt, command=cmd).grid(row=i, column=2, padx=(6, 14), pady=4, sticky="ew")
        tk.Label(form, text="F.eks. https://github.com/brukernavn/repo. Er kanban-lenken en GitHub Projects-tavle, synkes kortene dit.",
                 font=(FONT, 9), fg=MUTED, bg=CARD).grid(row=5, column=1, columnspan=2, sticky="w")
        form.columnconfigure(1, weight=1)
        bar = tk.Frame(form, bg=CARD)
        bar.grid(row=6, column=0, columnspan=3, sticky="ew", padx=14, pady=(10, 12))
        self.check_btn = ttk.Button(bar, text="Sjekk prosjektet nå", style="Accent.TButton", command=self.check_project)
        self.check_btn.pack(side="left")
        ttk.Button(bar, text="Lagre kobling", command=self.save_project_form).pack(side="left", padx=8)
        Toggle(bar, "Kryss av det som er ferdig", self.v_auto, CARD).pack(side="left", padx=8)
        self.v_untick = tk.BooleanVar(value=True)
        Toggle(bar, "Fjern kryss for det som mangler", self.v_untick, CARD).pack(side="left", padx=4)
        ghbar = tk.Frame(form, bg=BG)
        ghbar.grid(row=7, column=0, columnspan=3, sticky="ew")
        tk.Label(ghbar, text="GitHub-synk", font=(FONT, 10, "bold"), fg=INK, bg=BG).pack(side="left", padx=(14, 10), pady=10)
        self.sync_btn = ttk.Button(ghbar, text="Synk med GitHub", command=self.github_sync)
        self.sync_btn.pack(side="left")
        self.v_sugg = tk.BooleanVar(value=False)
        Toggle(ghbar, "Ta med forslag", self.v_sugg, BG).pack(side="left", padx=8)
        self.sync_info = CopyText(ghbar, "", font=(FONT, 9), fg=MUTED, bg=BG)
        self.sync_info.pack(side="left", fill="x", expand=True, padx=(4, 14), pady=6)
        self.proj_panel = ScrollPanel(f, self.on_toggle)
        self.proj_panel.pack(fill="both", expand=True)

    def open_url(self, url):
        import webbrowser
        url = url.strip()
        if not url:
            return
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        webbrowser.open(url)

    def browse_project(self):
        d = filedialog.askdirectory(title="Velg prosjektmappen")
        if d:
            self.v_path.set(str(Path(d)))
            self.save_project_form()

    def project_entry(self):
        return self.projects.setdefault(self.fkey(self.current), {}) if self.current else {}

    def load_project_form(self):
        e = self.projects.get(self.fkey(self.current), {}) if self.current else {}
        self.v_path.set(e.get("path", ""))
        self.v_gh.set(e.get("github", ""))
        self.v_board.set(e.get("board", ""))
        last = (e.get("github_sync") or {}).get("siste")
        self.sync_info.configure(text=f"Sist synket {last['tid']}: {ghs.report_text(last)[16:]}" if last else
                                 "Lager én issue per punkt. Lukket issue = krysset av, begge veier.")

    def save_project_form(self):
        if not self.current:
            messagebox.showinfo("Dokumentleser", "Velg et dokument først.")
            return
        e = self.project_entry()
        e.update(path=self.v_path.get().strip(), github=self.v_gh.get().strip(), board=self.v_board.get().strip())
        proj.save_projects(self.projects)
        self.set_status("Prosjektkobling lagret.")

    def check_project(self):
        p = self.current
        r = self.results.get(p) if p else None
        if not r or r.mode != "ai":
            messagebox.showinfo("Dokumentleser", "Skann dokumentet med AI først.")
            return
        self.save_project_form()
        e = self.project_entry()
        if not e.get("path") and not e.get("github"):
            messagebox.showinfo("Dokumentleser", "Legg inn prosjektmappe og/eller GitHub-repo først.")
            return
        self.check_btn.state(["disabled"])
        auto = self.v_auto.get()
        untick = self.v_untick.get()

        def say(t):
            self.root.after(0, lambda: self.set_status(t))

        def work():
            try:
                res = proj.check_project(self.cfg, r.data, e.get("path", ""), e.get("github", ""), say, doc_path=p)
                err = None
            except Exception as ex:
                res, err = None, str(ex)

            def done():
                self.check_btn.state(["!disabled"])
                if err:
                    self.set_status("")
                    messagebox.showerror("Prosjektsjekk", err)
                    return
                e["sjekk"] = res
                tick = auto
                if auto and res.get("passer") is False:
                    tick = messagebox.askyesno(
                        "Prosjektet passer kanskje ikke",
                        (res.get("passer_forklaring") or "Prosjektet ser ikke ut til å høre til dette dokumentet.")
                        + "\n\nSkal jeg likevel krysse av punktene ut fra prosjektet?\n"
                          "Velger du Nei, lagres bare rapporten, og avkrysningene dine endres ikke.")
                n = proj.apply_to_checks(res, self.file_checks(p), untick) if tick else None
                proj.save_projects(self.projects)
                save_checks(self.checks)
                cur = self.nb.index(self.nb.select())
                if self.current == p:
                    self.show(p)
                    self.nb.select(cur)
                self.refresh_list()
                if n:
                    self.set_status(f"Prosjektsjekk ferdig: {n['krysset']} krysset av, {n['pagar']} satt til pågår, "
                                    f"{n['fjernet']} kryss fjernet fordi det mangler.")
                else:
                    self.set_status("Prosjektsjekk ferdig.")
                self.nb.select(5)
            self.root.after(0, done)

        threading.Thread(target=work, daemon=True).start()

    def github_sync(self):
        p = self.current
        r = self.results.get(p) if p else None
        if not r:
            messagebox.showinfo("Dokumentleser", "Skann dokumentet først.")
            return
        self.save_project_form()
        e = self.project_entry()
        parsed = proj.parse_github(e.get("github", ""))
        if not parsed:
            messagebox.showinfo("Dokumentleser", "Legg inn GitHub-repoet først, f.eks. https://github.com/brukernavn/repo")
            return
        token = ghs.token_from(self.cfg)
        if not token:
            messagebox.showinfo("Dokumentleser", "Legg inn et GitHub-token under Innstillinger først.")
            self.settings()
            return
        repo = f"{parsed[0]}/{parsed[1]}"
        items = proj.checkable_items(core.build_tabs(r.data))
        n = sum(1 for _, _, it in items if self.v_sugg.get() or it.get("badge") != "forslag")
        if not (e.get("github_sync") or {}).get("issues"):
            if not messagebox.askyesno("GitHub-synk", f"Dette lager opptil {n} issues i {repo}"
                                       + (" og legger dem på tavla" if ghs.parse_project_url(e.get("board", "")) else "")
                                       + ". Fortsette?"):
                return
        self.sync_btn.state(["disabled"])
        checks = self.file_checks(p)
        state = e.setdefault("github_sync", {})
        sugg = self.v_sugg.get()

        def say(t):
            self.root.after(0, lambda: self.set_status(t))

        def work():
            try:
                rep = ghs.sync(ghs.GitHub(token), repo, p.name, items, checks, state,
                               e.get("board", ""), sugg, say)
                err = None
            except Exception as ex:
                rep, err = None, str(ex)

            def done():
                self.sync_btn.state(["!disabled"])
                proj.save_projects(self.projects)  # lagre også delvis fremdrift
                save_checks(self.checks)
                if err:
                    self.set_status("")
                    messagebox.showerror("GitHub-synk", err)
                    return
                cur = self.nb.index(self.nb.select())
                if self.current == p:
                    self.show(p)
                    self.nb.select(cur)
                self.refresh_list()
                self.set_status(ghs.report_text(rep))
            self.root.after(0, done)

        threading.Thread(target=work, daemon=True).start()

    def render_project_result(self):
        e = self.projects.get(self.fkey(self.current), {}) if self.current else {}
        res = e.get("sjekk")
        if not res:
            self.proj_panel.render([("Ingen sjekk ennå", [dict(kind="note", text="Legg inn prosjektmappen eller GitHub-repoet "
                                    "og trykk «Sjekk prosjektet nå».")])], {})
            return
        tabs = core.build_tabs(self.results[self.current].data)
        items = {it["key"]: it for _, _, it in proj.checkable_items(tabs)}
        groups = {"mangler": [], "delvis": [], "ferdig": [], "kan_ikke_sjekkes": []}
        for key, pr in res.get("punkter", {}).items():
            it = items.get(key)
            if it and pr.get("status") in groups:
                sub = " - ".join(x for x in (pr.get("bevis"), ("Neste steg: " + pr["neste_steg"]) if pr.get("neste_steg") else "") if x)
                groups[pr["status"]].append(dict(kind="bullet", text=it["text"], sub=sub))
        kilde = ", ".join(Path(x).name if Path(x).is_dir() else x for x in res.get("kilde", "").split(", ") if x)
        secs = []
        if res.get("passer") is False:
            secs.append(("Obs: prosjektet ser ikke ut til å høre til dette dokumentet",
                         [dict(kind="note", text=res.get("passer_forklaring") or
                               "Sjekk at du har valgt riktig prosjektmappe eller GitHub-repo.")]))
        counts = {k: len(v) for k, v in groups.items()}
        secs.append((f"Resultat - sjekket {res.get('tid', '')} ({kilde})",
                     [dict(kind="text", text=res.get("oppsummering") or "-"),
                      dict(kind="kv", label="Status", text=f"{counts['ferdig']} ferdig, {counts['delvis']} delvis, "
                           f"{counts['mangler']} mangler, {counts['kan_ikke_sjekkes']} kan ikke sjekkes"),
                      dict(kind="kv", label="Metode", text=res.get("modus", "øyeblikksbilde"))]
                     + ([dict(kind="kv", label="Om prosjektet", text=res["passer_forklaring"])]
                        if res.get("passer") is not False and res.get("passer_forklaring") else [])))
        nx = core._lst(res.get("neste_steg"))
        if nx:
            secs.append(("Gjør dette nå (viktigst først)", [dict(kind="numbered", text=f"{i}. {x}") for i, x in enumerate(nx, 1)]))
        for st, title in [("mangler", "Mangler"), ("delvis", "Delvis gjort"), ("ferdig", "Ferdig i prosjektet"),
                          ("kan_ikke_sjekkes", "Kan ikke sjekkes i koden - gjør selv")]:
            if groups[st]:
                secs.append((f"{title} ({len(groups[st])})", groups[st]))
        funn = core._lst(res.get("funn"))
        if funn:
            secs.append(("Andre funn i prosjektet", [dict(kind="bullet", text=x) for x in funn]))
        self.proj_panel.render(secs, {})

    # ------------------------------------------------------------ kanban
    def _build_kanban(self):
        f = tk.Frame(self.nb, bg=BG)
        self.nb.add(f, text="Kanban")
        top = tk.Frame(f, bg=BG)
        top.pack(fill="x", padx=0, pady=(14, 6))
        tk.Label(top, text="Flytt kortene med pilene. Ferdig = krysset av.", font=(FONT, 9),
                 fg=MUTED, bg=BG).pack(side="left")
        ttk.Button(top, text="Eksporter CSV (Trello / Planner / GitHub)", command=self.export_csv).pack(side="right")
        self.v_kfilter = tk.StringVar(value="Alle")
        cb = ttk.Combobox(top, textvariable=self.v_kfilter, state="readonly", width=16,
                          values=["Alle"] + TAB_ORDER[1:4])
        cb.pack(side="right", padx=8)
        cb.bind("<<ComboboxSelected>>", lambda e: self.render_kanban())
        tk.Label(top, text="Vis:", font=(FONT, 9), fg=MUTED, bg=BG).pack(side="right")
        cols = tk.Frame(f, bg=BG)
        cols.pack(fill="both", expand=True, padx=0, pady=(4, 10))
        self.kcols = {}
        for i, (st, title, color) in enumerate([("todo", "Å gjøre", MUTED), ("doing", "Pågår", AMBER),
                                                 ("done", "Ferdig", GREEN)]):
            col = tk.Frame(cols, bg="#ebebf0")
            col.grid(row=0, column=i, sticky="nsew", padx=4)
            cols.columnconfigure(i, weight=1, uniform="k")
            head = tk.Label(col, text=title, font=(DISPLAY, 11, "bold"), fg=color, bg="#ebebf0", anchor="w")
            head.pack(fill="x", padx=10, pady=(8, 4))
            panel = ScrollPanel(col, None)
            panel.canvas.configure(bg="#ebebf0")
            panel.inner.configure(bg="#ebebf0")
            panel.pack(fill="both", expand=True)
            self.kcols[st] = (head, title, panel)
        cols.rowconfigure(0, weight=1)

    def _build_fixlist(self):
        f = tk.Frame(self.nb, bg=BG)
        self.nb.add(f, text="Fiks-liste")
        top = tk.Frame(f, bg=BG)
        top.pack(fill="x", padx=0, pady=(14, 6))
        ttk.Button(top, text="Kopier som AI-prompt", command=lambda: self.copy_fixlist(True)).pack(side="right")
        ttk.Button(top, text="Kopier alt", style="Accent.TButton", width=11,
                   command=lambda: self.copy_fixlist(False)).pack(side="right", padx=8)
        tk.Label(top, text="Alt du må fikse, som tekst du kan kopiere. Oppdateres når du krysser av eller sjekker prosjektet.",
                 font=(FONT, 9), fg=MUTED, bg=BG, wraplength=520, justify="left").pack(side="left")
        self.fix_text = tk.Text(f, wrap="word", height=4, font=("Consolas", 10), bg=CARD, fg=INK, bd=0, padx=18, pady=14,
                                highlightbackground=LINE, highlightthickness=1,
                                selectbackground="#b3d4fc", selectforeground=INK, inactiveselectbackground="#cfe2fa")
        add_copy_menu(self.fix_text)
        self.fix_text.pack(fill="both", expand=True, padx=0, pady=(4, 10))
        # skrivebeskyttet, men markering og Ctrl+C virker
        self.fix_text.bind("<Key>", lambda e: None if (e.state & 4 and e.keysym.lower() in ("c", "a")) else "break")

    def fixlist(self, as_prompt=False):
        p = self.current
        if not p or p not in self.results:
            return ""
        res = self.projects.get(self.fkey(p), {}).get("sjekk")
        return proj.fix_list_text(p.name, self.results[p].data, res, self.file_checks(p), as_prompt)

    def render_fixlist(self):
        self.fix_text.delete("1.0", "end")
        self.fix_text.insert("1.0", self.fixlist())

    def copy_fixlist(self, as_prompt):
        txt = self.fixlist(as_prompt)
        if not txt:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(txt)
        self.set_status("Fiks-listen er kopiert" + (" som AI-prompt." if as_prompt else ".") + " Lim inn med Ctrl+V.")

    def on_tab(self, _=None):
        try:
            if self.nb.tab(self.nb.select(), "text").startswith("Kanban"):
                self.render_kanban()
        except Exception:
            pass

    def render_kanban(self):
        for st, (head, title, panel) in self.kcols.items():
            panel.clear()
            head.configure(text=title)
        p = self.current
        if not p or p not in self.results:
            return
        checks = self.file_checks(p)
        flt = self.v_kfilter.get()
        tabs = core.build_tabs(self.results[p].data)
        counts = {"todo": 0, "doing": 0, "done": 0}
        for tab, heading, it in proj.checkable_items(tabs):
            if flt != "Alle" and tab != flt:
                continue
            v = checks.get(it["key"])
            st = "done" if v is True else ("doing" if v == "doing" else "todo")
            counts[st] += 1
            self._card(self.kcols[st][2], it, tab, st)
        for st, (head, title, panel) in self.kcols.items():
            head.configure(text=f"{title}  ({counts[st]})")

    def _card(self, panel, it, tab, st):
        card = tk.Frame(panel.inner, bg=CARD, highlightbackground=LINE, highlightthickness=1)
        card.pack(fill="x", padx=8, pady=5)
        top = tk.Frame(card, bg=CARD)
        top.pack(fill="x", padx=12, pady=(10, 0))
        tk.Label(top, text=tab.upper(), font=panel.f_badge, fg=MUTED, bg=CARD).pack(side="left")
        if it.get("badge"):
            bg, fg = BADGES.get(it["badge"], ("#ececf0", "#6e6e73"))
            tk.Label(top, text=it["badge"].upper(), font=panel.f_badge, bg=bg, fg=fg, padx=6, pady=1).pack(side="right")
        CopyText(card, it["text"], font=panel.f_body, fg=INK, bg=CARD).pack(fill="x", padx=12, pady=(4, 4))
        if it.get("meta"):
            CopyText(card, it["meta"], font=panel.f_small, fg=RED, bg=CARD).pack(fill="x", padx=12)
        btns = tk.Frame(card, bg=CARD)
        btns.pack(fill="x", padx=8, pady=(2, 8))
        order = ["todo", "doing", "done"]
        i = order.index(st)
        if i < 2:
            ttk.Button(btns, text="▶", width=3, command=lambda: self.move(it["key"], order[i + 1])).pack(side="right")
        if i > 0:
            ttk.Button(btns, text="◀", width=3, command=lambda: self.move(it["key"], order[i - 1])).pack(side="right", padx=4)

    def move(self, key, st):
        ck = self.file_checks(self.current)
        if st == "done":
            ck[key] = True
        elif st == "doing":
            ck[key] = "doing"
        else:
            ck.pop(key, None)
        save_checks(self.checks)
        cur = self.nb.index(self.nb.select())
        self.show(self.current)
        self.nb.select(cur)
        self.refresh_list()

    def export_csv(self):
        import csv
        p = self.current
        if not p or p not in self.results:
            return
        target = filedialog.asksaveasfilename(defaultextension=".csv", initialfile=f"{p.stem}_kanban.csv",
                                              filetypes=[("CSV", "*.csv")])
        if not target:
            return
        checks = self.file_checks(p)
        names = {"todo": "Å gjøre", "doing": "Pågår", "done": "Ferdig"}
        with open(target, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh, delimiter=";")
            w.writerow(["Tittel", "Status", "Kategori", "Seksjon", "Prioritet", "Frist", "Beskrivelse"])
            for tab, heading, it in proj.checkable_items(core.build_tabs(self.results[p].data)):
                v = checks.get(it["key"])
                st = "done" if v is True else ("doing" if v == "doing" else "todo")
                w.writerow([it["text"], names[st], tab, heading, it.get("badge", ""),
                            it.get("meta", "").replace("Frist: ", ""), it.get("sub", "")])
        self.set_status(f"Lagret: {target}")

    # ------------------------------------------------------------ chat
    def reload_chat(self):
        self.chat.configure(state="normal")
        self.chat.delete("1.0", "end")
        for q, a in self.history.get(self.current, []):
            self.chat.insert("end", f"Spørsmål: {q}\n", "q")
            self.chat.insert("end", a + "\n", "a")
        self.chat.configure(state="disabled")

    def ask(self, _=None):
        p, q = self.current, self.q_var.get().strip()
        if not p or not q:
            return
        r = self.results.get(p)
        if not r or r.mode != "ai":
            messagebox.showinfo("Dokumentleser", "Spørsmål krever AI og et skannet dokument.")
            return
        self.q_var.set("")
        self.chat.configure(state="normal")
        self.chat.insert("end", f"Spørsmål: {q}\n", "q")
        self.chat.configure(state="disabled")
        self.set_status("Tenker ...")

        def work():
            try:
                blocks, _ = core._document_content(p, self.cfg)
                hist = []
                for hq, ha in self.history[p]:
                    hist += [{"role": "user", "content": hq}, {"role": "assistant", "content": ha}]
                ans = core.ai_ask(self.cfg, blocks, q, hist)
            except Exception as e:
                ans = f"Feil: {e}"
            else:
                self.history[p].append((q, ans))

            def done():
                self.chat.configure(state="normal")
                self.chat.insert("end", ans + "\n", "a")
                self.chat.configure(state="disabled")
                self.chat.see("end")
                self.set_status("")
            self.root.after(0, done)

        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------ save / settings
    def save_one(self):
        p = self.current
        if not p or p not in self.results:
            return
        target = filedialog.asksaveasfilename(defaultextension=".md", initialfile=f"{p.stem}_sammendrag.md",
                                              filetypes=[("Markdown", "*.md"), ("Tekst", "*.txt")])
        if target:
            Path(target).write_text(core.render_text(self.results[p].data, p.name, self.file_checks(p), markdown=True),
                                    encoding="utf-8")
            self.set_status(f"Lagret: {target}")

    def settings(self):
        w = tk.Toplevel(self.root)
        w.title("Innstillinger")
        w.geometry("660x470")
        w.transient(self.root)
        w.configure(bg=BG)
        b = core.ai_backend_name({"api_key": ""})
        msg = ("Claude funnet på maskinen - du er klar, ingen nøkkel nødvendig." if b else
               "Fant ikke Claude Code. Installer det og logg inn, eller lim inn en API-nøkkel under.")
        tk.Label(w, text=msg, bg=BG, fg=GREEN if b else RED, font=(FONT, 10, "bold"),
                 wraplength=520, justify="left").pack(anchor="w", padx=16, pady=(16, 8))
        tk.Label(w, text="Claude API-nøkkel (valgfri - trengs bare for skannede PDF-er):", bg=BG,
                 font=(FONT, 10)).pack(anchor="w", padx=16)
        key = tk.StringVar(value=self.cfg.get("api_key", ""))
        ttk.Entry(w, textvariable=key, show="•").pack(fill="x", padx=16, pady=6, ipady=3)
        tk.Label(w, text="GitHub-token (for GitHub-synk):", bg=BG,
                 font=(FONT, 10)).pack(anchor="w", padx=16, pady=(12, 0))
        gtok = tk.StringVar(value=self.cfg.get("github_token", ""))
        ttk.Entry(w, textvariable=gtok, show="•").pack(fill="x", padx=16, pady=6, ipady=3)
        tk.Label(w, text="Lag det på github.com > Settings > Developer settings > Personal access tokens.\n"
                         "Classic: kryss av «repo» og «project». Fine-grained: Issues (skrive) på repoet og Projects (skrive).",
                 bg=BG, fg=MUTED, font=(FONT, 9), justify="left", wraplength=580).pack(anchor="w", padx=16)
        ttk.Button(w, text="Åpne GitHub-token-siden", command=lambda: self.open_url("https://github.com/settings/tokens")).pack(anchor="w", padx=16, pady=(6, 0))
        tk.Label(w, text="Nøkkelen og tokenet lagres lokalt i config.json i denne mappen.", bg=BG, fg=MUTED,
                 font=(FONT, 9)).pack(anchor="w", padx=16)

        def ok():
            self.cfg["api_key"] = key.get().strip()
            self.cfg["github_token"] = gtok.get().strip()
            core.save_config({k: v for k, v in self.cfg.items()
                              if not (k == "api_key" and os.environ.get("ANTHROPIC_API_KEY") == v)})
            self.refresh_chip()
            w.destroy()
        ttk.Button(w, text="Lagre", style="Accent.TButton", command=ok).pack(pady=14)


def main():
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    cfg = core.load_config()
    cfg["language"] = "no"
    root = tk.Tk()
    app = App(root, cfg)
    if not core.ai_available(cfg):
        root.after(500, app.settings)
    root.mainloop()


if __name__ == "__main__":
    main()
