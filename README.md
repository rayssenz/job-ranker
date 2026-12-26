# job-ranker

A command-line program that collects new job postings from public company job feeds and from one job search source, drops the ones that cannot fit a profile, has Claude judge the rest, and shows them as cards in the browser. Everything it stores stays on your machine. What the judge reads goes to the model provider, as described under [Judge postings](#judge-postings).

## Status

Milestone 1 is done: `jobrank collect` fetches postings from Greenhouse, Lever and Ashby company feeds (Personio was added later) and from a LinkedIn search, and stores them in a local SQLite file. Milestone 2 is done: `jobrank rules` drops the postings that cannot fit a private profile, and `jobrank list` prints the rest. Milestone 3 is done: `jobrank dashboard` shows the postings that passed as cards in the browser, with a decision per posting. Milestone 4 is done: `jobrank judge` has Claude say yes or no to each posting that passed, with reasons. Milestone 5 adds the page **Rate** to the dashboard, where postings are rated by hand from 1 to 5. These ratings are what the judge will be measured against. How good the judge is has not been measured yet.

## Install

You need a terminal, [git](https://git-scm.com) and [uv](https://docs.astral.sh/uv/getting-started/installation/). uv fetches a fitting Python when there is none.

```bash
uv tool install git+https://github.com/rayssenz/job-ranker
jobrank init
```

When the shell does not find `jobrank`, run `uv tool update-shell` and open a new terminal. `uv tool upgrade jobranker` fetches a newer version later.

`jobrank init` creates the files below with made-up examples and prints where they are. Other accounts on the computer cannot read them. It never overwrites a file, so it can be run again at any time.

| File | What you put in |
| --- | --- |
| `profile.yaml` | What you look for: places, levels, languages, roles and skills |
| `config/companies.yaml` | The companies to collect from |
| `config/searches.yaml` | LinkedIn searches, if you want them. The examples are switched off |
| `.env` | An Apify token, needed for the LinkedIn searches only |
| `data/ranker.db` | Nothing. The postings are stored here |

It also checks that [Claude Code](https://code.claude.com) is installed and signed in with a Claude plan. Only `jobrank judge` and `jobrank outline` need that. Job Ranker has no login of its own and never sees your password or token: you sign in inside Claude Code, with your own account.

Then edit the files and run:

```bash
jobrank collect
jobrank dashboard
```

### Where the files are

The files are in `~/.jobranker`, on Windows in `%APPDATA%\jobranker`. This is called the Job Ranker folder below.

A command started inside a copy of this repository uses the files of that copy instead, as long as the copy belongs to your account. No file is moved between the two. Options such as `--profile` and `--db` name another file for one run.

`uv tool uninstall jobranker` removes the program and leaves the Job Ranker folder alone.

### Run from a copy of the repository

```bash
uv sync
uv run pytest
uv run jobrank init
```

In a copy, write `uv run jobrank` where this page says `jobrank`. The files are created at the top of the copy and are ignored by git.

## Collect postings

```bash
jobrank collect
```

Edit `config/companies.yaml` and `config/searches.yaml` first. The example companies are made up and their feeds do not exist. Either file can be left out.

- `config/companies.yaml` lists companies with their feed type and board name. These feeds are public and need no key.
- `config/searches.yaml` lists LinkedIn searches by words and place. They run through an [Apify](https://apify.com) actor and need an Apify token in `.env` as `APIFY_TOKEN`. Without a token the searches are skipped.

In a terminal the command shows each source as it finishes, a bar with the number of sources done, and the source it is collecting now. `--quiet` prints plain lines only, which is also what a file or a scheduled job gets.

Apify bills each search result. A run asks for at most 200 results in total (`--max-results`), and every request carries a cost cap.

The command prints one line per company and per search: how many postings it fetched and how many of them are new, changed or duplicates. Postings are stored in `data/ranker.db`.

## Filter postings

```bash
jobrank rules
jobrank list
```

Edit `profile.yaml` first. It says which places, level words and languages fit, which words to avoid, and which words a title must hold.

- `jobrank rules` checks every stored posting against the profile and prints how many postings each rule dropped. A posting is dropped only when the mismatch is certain. A posting is checked again only when it or the profile changed.
- `jobrank list` prints the postings that passed, newest first. `--days 7` limits the list to the last week and `--limit` sets its length.

Neither command sends a request.

## Judge postings

```bash
jobrank judge --dry-run
jobrank judge
```

The command has Claude read each posting that passed the rules and answer yes or no, with one to three short reasons and the requirements the profile covers and lacks. It needs [Claude Code](https://code.claude.com) installed and signed in with a Claude plan. Add `roles`, `skills` and `notes` to `profile.yaml` first. The file that `jobrank init` creates shows how.

- `--dry-run` prints how many postings wait and judges nothing.
- One run judges at most 40 postings, newest first (`--limit`). A larger backlog takes several runs.
- A posting is judged once, and again only when its text, the judge's part of the profile, the prompt or the model changes.
- `--model` picks another model than the small default.
- A failed call stores no verdict. The posting is tried again on a later run, behind the postings that have not failed. Three failed calls in a row stop the run.
- The profile needs `roles` or `skills`. Without both the command refuses to start.

The command sends each posting and the roles, skills, notes, languages and level words of the profile to the model provider through Claude Code. It sends nothing else. The verdicts stay in `data/ranker.db`.

### Cost

The judge uses the plan login of Claude Code and no API key, so the calls draw from the usage limits of the plan. Two cases lead to a bill on top of the plan:

- A model API key or token is set in the environment. The command refuses to start and names the variable.
- The account has usage credits turned on. A call after a reached plan limit is then billed and does not fail. The program cannot see this setting, so turn usage credits off in the account settings.

With usage credits off, a reached plan limit stops the run and the next run continues. Judging shares the limits with every other use of the same account. The cost figure stored with each verdict is computed from list prices and is not a charge.

## Review postings in the browser

```bash
jobrank dashboard
```

The command applies the rules, starts a small web application on `http://127.0.0.1:8765` and opens it in the browser. Ctrl+C stops it. Postings collected while it runs show up after a reload.

- **To review** shows the postings that passed the rules as cards, newest first. "Applied" and "Not for me" move a posting to its own tab, so the list gets shorter. A switch keeps student and junior titles only, and a search field looks in title, company and place.
- A card that was judged shows "Fits" or "Does not fit" with the reasons. The switch "Only yes" keeps the yes cards, with the fewest missing requirements first. It is off at the start, so a posting with a no is still shown. The dashboard reads `profile.yaml` once, at its start. After a change of the profile, start it again, or the cards say "Not judged yet".
- **Applied** and **Not for me** show what was decided, each with "Undo".
- **Rate** shows one posting at a time with its full text and takes a rating from 1 (no fit) to 5 (great). The keys `1` to `5` rate, `S` skips and `B` opens the last rating again. The page hides what the judge said and what was decided, so a rating is not copied from either. Every rating is stored in the database and copied to `labels.jsonl` beside it. The text of a job is shown in sections and paragraphs. `jobrank outline` has a small model name the lines that are section titles in the next jobs to rate. It sends the start of each line and no profile, the model answers with line numbers, and the text itself is never rewritten. Without it the titles are guessed from the shape of the lines. `jobrank labels` prints how many jobs are rated per value and per set, and fails when one job is in both sets. `jobrank labels-restore`, followed by the path of that copy, puts the ratings from the copy back into a database that lost them. When some jobs are not collected yet, it can be run again later for the rest.
- **Runs** shows the last ten collection runs and the sources that the latest one did not collect.

The page has a playful look with motion: cards pop in, a card that is new today has eyes that follow the pointer, and "Applied" slaps a sticker on the card. With reduced motion set in the system, nothing moves.

`--port` picks another port (1024 or higher) and `--no-open` leaves the browser alone.

The application answers on this machine only, sends no request, and loads no file from another machine. A posting is text from a third party, so it is always shown as text. Changing a decision needs a token that is made new at each start.

## Design

- [Technical design](docs/specs/2026-11-18-technical-design.md)
- [Milestone 1: sources and storage](docs/specs/2026-11-19-m1-sources-and-storage.md)
- [Milestone 2: rules](docs/specs/2026-11-19-m2-rules.md)
- [Milestone 3: local dashboard](docs/specs/2026-11-19-m3-dashboard.md)
- [Dashboard: the toy box look](docs/specs/2026-11-20-dashboard-toy-box-look.md)
- [Milestone 4: judge](docs/specs/2026-11-20-m4-judge.md)
- [Milestone 5: rating jobs by hand](docs/specs/2026-12-05-m5-rating-page.md)
- Decision records live in `docs/decisions/`.

## How this was built

Built with AI assistance. Specs and tests come before code, and the design decisions are recorded in `docs/decisions/`.

## Licence

MIT. See [LICENSE](LICENSE). This is an independent project. It is not made, endorsed or supported by Anthropic.
