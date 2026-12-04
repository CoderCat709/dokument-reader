# Dokumentleser

Leser PDF og Word (.docx) - følgesedler, ordrer, fakturaer, IT-dokumenter - og sier hva du må gjøre.

## Start
Dobbeltklikk `Start Dokumentleser.bat` (installerer pypdf og python-docx første gang).

## Smart modus (anbefalt) - krever IKKE API-nøkkel
Programmet bruker din vanlige Claude-innlogging via Claude Code (`claude.exe`). Er du innlogget der, er det ferdig.
Har du i stedet en API-nøkkel, lim den inn under **Innstillinger** (eller sett `ANTHROPIC_API_KEY`); den trengs bare for skannede PDF-er.
Da får du: hovedpoeng, «bør vurderes» (anbefalinger utover det dokumentet krever), forutsetninger, forståelse av norsk og engelsk, sammendrag, oppgaveliste med frister og prioritet,
tekniske detaljer (modeller, serienr, lisenser), risiko, det som er uklart, og du kan
stille spørsmål til dokumentet. Skannede PDF-er (bilder) leses også.
Innlogging utløper av og til: kjør `claude auth login` i en terminal hvis det feiler.

## Uten nøkkel
Enkel regelbasert lesing (norsk + engelsk). Fungerer, men er ikke like smart.

## Terminal
    python docscan.py fil.pdf mappe\
    python docscan.py --offline fil.pdf
    python docscan.py --lang en fil.pdf

Dokumentene sendes til Claude sin API når AI er på. Ikke bruk AI-modus på dokumenter som ikke får forlate organisasjonen.

## Fanene i vinduet
- **Oversikt** - sammendrag, hovedpoeng, nøkkelinfo, varer, kontakt
- **Gjøremål** - det som må gjøres (med frist og prioritet), mine anbefalinger og forutsetninger. Kryss av underveis.
- **Bygge / gjøre** - mål, teknologi, krav, steg for steg med kommandoer/kode, og når det er ferdig
- **Innlevering** - hvor, når og hvordan du leverer, med sjekkliste før innlevering
- **Advarsler** - risiko, uklarheter og tekniske detaljer
- **Spør** - still spørsmål til dokumentet

Avkrysninger lagres i `checks.json`, og tidligere skanninger i `cache.json` (samme fil skannes ikke på nytt).
«Lagre valgt» eksporterer alt som Markdown med avkrysningene.

## Prosjekt og Kanban
- **Prosjekt**-fanen: koble dokumentet til prosjektmappen din og/eller et GitHub-repo (og en valgfri lenke til en
  ekstern kanban-tavle). «Sjekk prosjektet nå» lar Claude lese koden, filene og Git-historikken og merke hvert punkt
  som FERDIG / DELVIS / MANGLER / KAN IKKE SJEKKES, med bevis og neste steg. Ferdige punkter krysses av automatisk
  (dine egne kryss fjernes aldri). Den finner også ting som passord i Git og SQL-injeksjon.
- Passord, nøkler og tokens i filene skjules (***SKJULT***) før noe sendes til Claude.
- GitHub-repoer hentes med git til mappen `.github_kopier`. Private repoer virker hvis git er logget inn på GitHub.
- **Kanban**-fanen: alle punktene som kort i Å gjøre / Pågår / Ferdig. Ferdig = krysset av.
  «Eksporter CSV» lager en fil du kan importere i Trello, Planner, GitHub Projects osv.

## GitHub-synk
1. Lag et GitHub-token: github.com > Settings > Developer settings > Personal access tokens.
   Classic: kryss av «repo» og «project». Fine-grained: Issues (read/write) på repoet og Projects (read/write).
2. Lim det inn under **Innstillinger**.
3. I **Prosjekt**-fanen: fyll inn GitHub-repo og eventuelt en GitHub Projects-tavle som kanban-lenke
   (f.eks. https://github.com/users/brukernavn/projects/1, laget med malen «Board»).
4. Trykk **Synk med GitHub**.

- Hvert punkt blir én issue med merket `dokumentleser` (+ fane og «prioritet: høy»). Forslag tas bare med hvis du krysser av «Ta med forslag».
- Krysset av i appen = lukket issue, og omvendt. Endringer går begge veier, og endringen i appen vinner hvis begge er endret.
- På tavla følger kolonnen status: Å gjøre -> Todo, Pågår -> In Progress, Ferdig -> Done (eller norske navn med samme betydning).
- Synker du flere ganger, lages det aldri dobbelt opp; issuene kjennes igjen på et skjult merke.
- Synk-tilstanden lagres i `projects.json`, tokenet i `config.json`. Ikke del disse filene.

## Smartere prosjektsjekk (fra v4)
- «Mappen med koden din» = mappen der prosjektkoden ligger. Claude utforsker den selv med lese-verktøy
  (åpner kode, SQL, README, PDF-er og skjermbilder) og kan ikke endre noe. Word-filer i mappen leses også.
- Claude får hele oppgaveteksten, sier fra hvis prosjektet ikke hører til dokumentet, og godtar arbeid som er gjort med andre navn.
- Er mappen samme repo som GitHub-lenken, sjekkes også hva som ikke er committet eller pushet.
- Avkrysning: ferdig -> krysset av, delvis -> Pågår, mangler -> krysset fjernes (kan slås av). «Kan ikke sjekkes» røres ikke.
- **Fiks-liste**-fanen: alt du må fikse som tekst. «Kopier alt», eller «Kopier som AI-prompt» for å lime inn i Claude.
