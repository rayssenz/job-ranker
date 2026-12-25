"""The dashboard application: pages built on the server from the stored postings.

It shows text that third parties wrote and it can change stored data. So every text is
escaped, every answer carries the safety headers, and a request is served only when it
names this machine, and changes data only with the token of this start.
"""

import secrets
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, PackageLoader, StrictUndefined
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from jobranker.collect import utc_now
from jobranker.judge.prompt import PROMPT_VERSION
from jobranker.labels import BACKUP_NAME, TARGET, shuffled, write_backup
from jobranker.models import Verdict
from jobranker.profile import Profile
from jobranker.rules import RULES_VERSION
from jobranker.screening import apply_rules
from jobranker.store import (
    FITS,
    Decision,
    Label,
    RunSummary,
    Store,
    StoredPosting,
    TextChangedError,
    text_digest,
)
from jobranker.web import view
from jobranker.web.brief import application_brief

PAGE_SIZE = 50
RUNS_SHOWN = 10
# A longer search text is cut, so a pasted page of text cannot fill the address.
QUERY_LIMIT = 100
_PACKAGE = "jobranker.web"

REVIEW, APPLIED, DISMISSED, RATE, RUNS = "/", "/applied", "/dismissed", "/rate", "/runs"
# The page of one posting. It is reached from a card and is no tab of its own.
PREPARE = "/prepare"
_TAB_LABELS = {
    REVIEW: "To review",
    APPLIED: "Applied",
    DISMISSED: "Not for me",
    RATE: "Rate",
    RUNS: "Runs",
}
_DECISION_OF = {APPLIED: Decision.APPLIED, DISMISSED: Decision.DISMISSED}
_TAB_PATHS = {"applied": APPLIED, "dismissed": DISMISSED}
# The longest row number that is accepted. SQLite cannot hold a longer one.
_ID_DIGITS = 18
# Only the files of this application may load, nothing may frame it, forms post to it only.
SAFETY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    # The referrer stays inside the application. With no referrer at all, a browser sends
    # a plain form with `Origin: null`, and the guard would refuse the dashboard's own forms.
    "Referrer-Policy": "same-origin",
    "X-Frame-Options": "DENY",
    "Cache-Control": "no-store",
}
_READING_METHODS = frozenset({"GET", "HEAD"})
_EMPTY = {
    APPLIED: "No applications yet. Mark a job as Applied on the To review tab and it lands here.",
    DISMISSED: "Nothing marked not for me. Jobs you set aside on the To review tab land here.",
}


@dataclass(frozen=True)
class Card:
    """What one card shows. Every field is plain text that the template escapes."""

    id: int
    title: str
    company: str
    location: str
    found: str
    fresh: bool
    excerpt: str
    cut: bool
    description: str
    link: str | None
    stamp: str | None = None
    # "yes", "no", or empty when the posting has no verdict that still counts.
    verdict: str = ""
    reasons: tuple[str, ...] = ()


# What each rating means, in the words shown on its button.
_SCALE = {1: "No fit", 2: "Weak", 3: "Maybe", 4: "Good", 5: "Great"}
_RATINGS = frozenset(str(fit) for fit in FITS)
_REMOTE = {"yes": "Remote: yes", "no": "Remote: no", "unknown": "Remote: not stated"}


@dataclass(frozen=True)
class RateJob:
    """The job on the rating page. It carries nothing the judge said and no decision."""

    id: int
    title: str
    company: str
    location: str
    description: str
    link: str | None
    # The rating it has, or 0 for a job that is rated for the first time.
    fit: int = 0
    # The fingerprint of the text shown, sent back with a first rating.
    seen: str = ""
    # What the source says about remote work. A rating keeps it, so the page shows it.
    remote: str = ""


@dataclass(frozen=True)
class Tab:
    path: str
    label: str
    # None for a tab that shows only its latest rows, where a number would look like a total.
    count: int | None


@dataclass(frozen=True)
class RunRow:
    started: str
    sources: int
    not_collected: int
    new: int


def _noun(number: int, one: str, many: str) -> str:
    return one if number == 1 else many


def _day(moment: datetime) -> str:
    """The day in the time zone of this machine, as in `17 Nov`."""
    local = moment.astimezone()
    return f"{local.day} {local:%b}"


def _minute(moment: datetime) -> str:
    return f"{moment.astimezone():%H:%M}"


def _day_and_minute(moment: datetime) -> str:
    return f"{_day(moment)} {moment.astimezone().year}, {_minute(moment)}"


def _card(
    stored: StoredPosting,
    now: datetime,
    decided_at: datetime | None = None,
    verdict: Verdict | None = None,
) -> Card:
    posting = stored.posting
    short, cut = view.excerpt(posting.description)
    source = view.SOURCE_NAMES.get(posting.source, posting.source)
    return Card(
        id=stored.id,
        title=posting.title,
        company=posting.company,
        location=posting.location,
        found=f"{source}, {view.age(stored.first_seen, now)}",
        fresh=view.is_new(stored.first_seen, now),
        excerpt=short,
        cut=cut,
        description=posting.description,
        link=view.safe_link(posting.url),
        stamp=None if decided_at is None else f"Applied {_day(decided_at)}",
        verdict="" if verdict is None else verdict.decision,
        reasons=() if verdict is None else verdict.reasons,
    )


class Guard:
    """The outermost layer: refuses requests meant for another machine, adds the headers.

    A page on another site can make the browser send a request here. The `Host` check
    stops a foreign name that was pointed at this machine, and the `Origin` check stops
    a form or a script of another site. The port is compared too, so another local
    program is not mistaken for this one.
    """

    def __init__(self, app: ASGIApp, port: int) -> None:
        self._app = app
        self._hosts = frozenset({f"127.0.0.1:{port}", f"localhost:{port}"})
        self._origins = frozenset(f"http://{host}" for host in self._hosts)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        async def with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in SAFETY_HEADERS.items():
                    headers[name] = value
            await send(message)

        headers = Headers(scope=scope)
        hosts = headers.getlist("host")
        if len(hosts) != 1 or hosts[0].lower() not in self._hosts:
            refusal = PlainTextResponse("This address is not served by the dashboard.", 400)
            await refusal(scope, receive, with_headers)
            return
        # A browser names the page a changing request comes from. No name is allowed here,
        # because the token is still required, but a wrong name is refused at once.
        origins = headers.getlist("origin")
        if scope["method"] not in _READING_METHODS and any(o not in self._origins for o in origins):
            refusal = PlainTextResponse("This request came from another page.", 403)
            await refusal(scope, receive, with_headers)
            return
        await self._app(scope, receive, with_headers)


def _query(value: str) -> str:
    """The search text of a request: single spaces, cut at the limit."""
    return " ".join(value.split())[:QUERY_LIMIT].strip()


def _row_id(value: str) -> int | None:
    """The row number a form names, or None when the field holds anything else."""
    if value.isascii() and value.isdigit() and len(value) <= _ID_DIGITS:
        return int(value)
    return None


def _page_number(value: str) -> int:
    """The page a request asks for. Anything that is not a number means the first page."""
    try:
        return max(1, int(value))
    except ValueError:
        return 1


def review_address(entry: bool, query: str, page: int, yes: bool = False) -> str:
    """The address of a view of the review tab, built from checked values only."""
    values = {}
    if entry:
        values["entry"] = "1"
    if yes:
        values["yes"] = "1"
    if query:
        values["q"] = query
    if page > 1:
        values["page"] = str(page)
    return REVIEW + (f"?{urlencode(values)}" if values else "")


def create_app(
    db: Path, profile: Profile, *, port: int, now: Callable[[], datetime] = utc_now
) -> FastAPI:
    """The application for one database and one profile, as it runs on `port`."""
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(Guard, port=port)
    # New at each start and kept in memory only, so a token of an earlier start is worthless.
    token = secrets.token_urlsafe(32)
    # Escaping is on for every template, so no text of a posting can become markup.
    templates = Environment(
        loader=PackageLoader(_PACKAGE), autoescape=True, undefined=StrictUndefined
    )
    app.mount("/static", StaticFiles(packages=[(_PACKAGE, "static")]), name="static")

    def render(name: str, store: Store, active: str, **context: object) -> HTMLResponse:
        counts = {
            REVIEW: len(store.review_groups(profile.digest, RULES_VERSION)),
            APPLIED: len(store.decided_groups(Decision.APPLIED)),
            DISMISSED: len(store.decided_groups(Decision.DISMISSED)),
        }
        tabs = [Tab(path, label, counts.get(path)) for path, label in _TAB_LABELS.items()]
        page = templates.get_template(name).render(tabs=tabs, active=active, token=token, **context)
        return HTMLResponse(page)

    @app.exception_handler(Exception)
    def failed(request: Request, error: Exception) -> PlainTextResponse:
        # This answer is sent outside the guard, so it carries the headers itself.
        return PlainTextResponse(
            "The dashboard hit an error. The terminal shows what happened.",
            500,
            headers=SAFETY_HEADERS,
        )

    # The version mark of the store at the last rule run. Empty before the first request.
    checked: list[int] = []

    @contextmanager
    def opened() -> Iterator[Store]:
        """The store for one page request, with the rules applied to what is new.

        A SQLite connection belongs to one thread, so each request opens its own store.
        A collection run can store postings while the dashboard is open. They get their
        rule results here, so a reload shows them. Looking for postings without a result
        reads every posting, so it is done only when something was stored since the last time.
        """
        with Store(db) as store:
            mark = store.version_mark()
            if checked != [mark]:
                apply_rules(store, profile, now())
                checked[:] = [mark]
            yield store

    def verdicts(store: Store, groups: Sequence[StoredPosting]) -> dict[int, Verdict]:
        """The verdicts that still count for these postings. The dashboard only reads them."""
        ids = [stored.id for stored in groups]
        return store.current_verdicts(ids, profile.judge_digest, PROMPT_VERSION)

    @app.get(REVIEW, response_class=HTMLResponse)
    def review(entry: str = "", q: str = "", page: str = "1", yes: str = "") -> HTMLResponse:
        only_entry = entry == "1"
        only_yes = yes == "1"
        query = _query(q)
        moment = now()
        with opened() as store:
            groups = store.review_groups(profile.digest, RULES_VERSION)
            judged = verdicts(store, groups)
            kept = [
                stored
                for stored in groups
                if (not only_entry or view.is_entry_level(stored.posting.title, profile))
                and view.matches(stored.posting, query)
            ]
            if only_yes:
                kept = [s for s in kept if s.id in judged and judged[s.id].decision == "yes"]
                # Fewest missing requirements first. The sort keeps newest first among equals.
                kept.sort(key=lambda s: len(judged[s.id].missing))
            pages = max(1, -(-len(kept) // PAGE_SIZE))
            number = min(_page_number(page), pages)
            shown = kept[(number - 1) * PAGE_SIZE : number * PAGE_SIZE]
            if kept:
                empty = ""
            elif groups and only_yes and not only_entry and not query:
                empty = (
                    "No job has a yes. Run `jobrank judge` in the terminal, or turn the switch off."
                    " If profile.yaml changed since the dashboard started, start it again."
                )
            elif groups:
                empty = "No job matches. Clear the search or turn the switch off."
            elif not store.count():
                empty = "No jobs yet. Run `jobrank collect` in the terminal, then reload this page."
            elif not store.rule_counts(profile.digest, RULES_VERSION)["groups"]:
                empty = (
                    "No job passed the rules. Run `jobrank collect` in the terminal to look"
                    " for new jobs, or widen the rules in profile.yaml and start the"
                    " dashboard again."
                )
            else:
                empty = (
                    "Everything is reviewed. Run `jobrank collect` in the terminal"
                    " to look for new jobs, then reload this page."
                )
            latest = store.run_summaries(1)
            return render(
                "cards.html",
                store,
                REVIEW,
                count=len(groups),
                words=f"{_noun(len(groups), 'job', 'jobs')} to review",
                cards=[_card(stored, moment, verdict=judged.get(stored.id)) for stored in shown],
                empty=empty,
                filters=True,
                filtered=only_entry or only_yes or bool(query),
                entry=only_entry,
                yes=only_yes,
                query=query,
                kept=len(kept),
                total=len(groups),
                page=number,
                pages=pages,
                previous=(
                    review_address(only_entry, query, number - 1, only_yes) if number > 1 else None
                ),
                next=(
                    review_address(only_entry, query, number + 1, only_yes)
                    if number < pages
                    else None
                ),
                run=_run_row(latest[0]) if latest else None,
                tab="review",
            )

    def decided(path: str, one: str, many: str) -> HTMLResponse:
        moment = now()
        stamped = path == APPLIED
        with opened() as store:
            groups = store.decided_groups(_DECISION_OF[path])
            # A decided posting is never judged again, so its last verdict is shown even when
            # the profile or the prompt changed since.
            judged = store.stored_verdicts([stored.id for stored, _ in groups])
            cards = [
                _card(stored, moment, at if stamped else None, judged.get(stored.id))
                for stored, at in groups
            ]
            return render(
                "cards.html",
                store,
                path,
                count=len(groups),
                words=_noun(len(groups), one, many),
                cards=cards,
                empty="" if cards else _EMPTY[path],
                filters=False,
                tab=path.strip("/"),
            )

    @app.get(APPLIED, response_class=HTMLResponse)
    def applied() -> HTMLResponse:
        return decided(APPLIED, "application", "applications")

    @app.get(DISMISSED, response_class=HTMLResponse)
    def dismissed() -> HTMLResponse:
        return decided(DISMISSED, "job not for me", "jobs not for me")

    @app.get(RUNS, response_class=HTMLResponse)
    def runs() -> HTMLResponse:
        with opened() as store:
            summaries = store.run_summaries(RUNS_SHOWN)
            failures = store.run_failures(summaries[0].run_id) if summaries else []
            return render(
                "runs.html",
                store,
                RUNS,
                count=None,
                words="Runs",
                runs=[_run_row(summary) for summary in summaries],
                failures=[
                    (view.SOURCE_NAMES.get(source, source), target, error)
                    for source, target, error in failures
                ],
            )

    # Jobs set aside on the rating page. Kept in memory only, so they come back at the next
    # start, and looking at the page stores nothing.
    skipped: set[int] = set()

    def next_job(store: Store) -> tuple[RateJob | None, int]:
        """The next job to rate and how many are left, in an order no verdict can steer."""
        waiting = shuffled(store.unlabelled_groups(profile.digest, RULES_VERSION))
        if waiting and all(stored.id in skipped for stored in waiting):
            skipped.clear()
        for stored in waiting:
            if stored.id not in skipped:
                posting = stored.posting
                job = RateJob(
                    id=stored.id,
                    title=posting.title,
                    company=posting.company,
                    location=posting.location,
                    description=posting.description,
                    link=view.safe_link(posting.url),
                    seen=text_digest(
                        posting.company,
                        posting.title,
                        posting.location,
                        posting.remote.value,
                        posting.description,
                    ),
                    remote=_REMOTE[posting.remote.value],
                )
                return job, len(waiting)
        return None, len(waiting)

    def blocks_of(store: Store, text: str) -> list[tuple[str, str]]:
        # Titles that a model named for this text are used. Without them they are guessed.
        return view.outline(text, store.outline_of(view.outline_key(text)))

    def rated_job(label: Label) -> RateJob:
        # The text that was rated is shown, not the posting as it is now.
        return RateJob(
            id=label.posting_id,
            title=label.title,
            company=label.company,
            location=label.location,
            description=label.description,
            link=None,
            fit=label.fit,
            seen=text_digest(
                label.company, label.title, label.location, label.remote, label.description
            ),
            remote=_REMOTE[label.remote],
        )

    @app.get(RATE, response_class=HTMLResponse)
    def rate(job: str = "", changed: str = "") -> HTMLResponse:
        with opened() as store:
            labels = store.labels()
            row = _row_id(job)
            known = None if row is None else store.label_of(row)
            shown, left = next_job(store)
            if known is not None:
                shown = rated_job(known)
            if shown is not None:
                empty = ""
            elif not store.count():
                empty = "No jobs yet. Run `jobrank collect` in the terminal, then reload this page."
            elif labels:
                empty = (
                    "Every job that passed the rules is rated. Run `jobrank collect` in the"
                    " terminal to look for new jobs, then reload this page."
                )
            else:
                empty = "No job passed the rules, so there is nothing to rate."
            latest = max(labels, key=lambda label: label.labelled_at, default=None)
            earlier = [label for label in labels if known is not None and label.case < known.case]
            return render(
                "rate.html",
                store,
                RATE,
                count=len(labels),
                words=f"of about {TARGET} {_noun(TARGET, 'job', 'jobs')} rated",
                job=shown,
                blocks=[] if shown is None else blocks_of(store, shown.description),
                editing=known is not None,
                changed=changed == "1",
                scale=_SCALE,
                empty=empty,
                left=left,
                latest=None if known is not None else latest,
                earlier=earlier[-1].posting_id if earlier else None,
                per_fit=[(fit, sum(label.fit == fit for label in labels)) for fit in FITS],
                tuning=sum(label.split == "dev" for label in labels),
                held=sum(label.split == "test" for label in labels),
            )

    def allowed(sent: str) -> bool:
        return secrets.compare_digest(sent.encode(), token.encode())

    def refused() -> PlainTextResponse:
        return PlainTextResponse("This request did not come from the dashboard page.", 403)

    def unclear() -> PlainTextResponse:
        return PlainTextResponse("This request names no job and decision the dashboard knows.", 400)

    def back(
        tab: str, entry: str = "", q: str = "", page: str = "1", yes: str = ""
    ) -> RedirectResponse:
        """Send the browser to the tab it came from. No posted address is ever used."""
        target = _TAB_PATHS.get(tab) or review_address(
            entry == "1", _query(q), _page_number(page), yes == "1"
        )
        return RedirectResponse(target, status_code=303)

    @app.post("/decide")
    def decide(
        posting: str = Form(""),
        decision: str = Form(""),
        token: str = Form(""),
        tab: str = Form(""),
        entry: str = Form(""),
        q: str = Form(""),
        page: str = Form("1"),
        yes: str = Form(""),
    ) -> Response:
        if not allowed(token):
            return refused()
        row = _row_id(posting)
        if row is None or decision not in set(Decision):
            return unclear()
        with Store(db) as store:
            if not store.decide(row, Decision(decision), now()):
                return PlainTextResponse("This job is not stored.", 404)
        return back(tab, entry, q, page, yes)

    @app.post(RATE)
    def save_rating(
        posting: str = Form(""),
        fit: str = Form(""),
        token: str = Form(""),
        seen: str = Form(""),
    ) -> Response:
        if not allowed(token):
            return refused()
        row = _row_id(posting)
        if row is None or fit not in _RATINGS:
            return PlainTextResponse("This request names no job and rating from 1 to 5.", 400)
        with opened() as store:
            # Only a job the page offers can be rated: one with a rating, or one that waits.
            waiting = store.unlabelled_groups(profile.digest, RULES_VERSION)
            if store.label_of(row) is None and all(stored.id != row for stored in waiting):
                return PlainTextResponse("This job is not offered for rating.", 404)
            try:
                store.label(row, int(fit), now(), seen=seen)
            except TextChangedError:
                # The posting changed while the page was open. Nothing is stored, and the
                # page shows the job again with the text as it is now.
                return RedirectResponse(f"{RATE}?changed=1", status_code=303)
            # One copy is written at a time, so a slower request cannot put back an older one.
            with store.locked():
                write_backup(store, db.parent / BACKUP_NAME, now())
        return RedirectResponse(RATE, status_code=303)

    @app.post(f"{RATE}/skip")
    def skip_rating(posting: str = Form(""), token: str = Form("")) -> Response:
        if not allowed(token):
            return refused()
        row = _row_id(posting)
        if row is None:
            return unclear()
        skipped.add(row)
        return RedirectResponse(RATE, status_code=303)

    def prepare_page(row: int, unsaved: str | None = None) -> Response:
        """The page of one posting. `unsaved` is a draft whose save was refused."""
        with opened() as store:
            stored = store.posting(row)
            if stored is None:
                return PlainTextResponse("This job is not stored.", 404)
            draft = store.draft_of(row)
            page = render(
                "prepare.html",
                store,
                PREPARE,
                count=None,
                words="Prepare application",
                job=stored,
                link=view.safe_link(stored.posting.url),
                brief=application_brief(stored.posting),
                draft=unsaved or ("" if draft is None else draft.text),
                saved=None if draft is None else _day_and_minute(draft.saved_at),
                refused=unsaved is not None,
            )
        if unsaved is not None:
            page.status_code = 403
        return page

    @app.get(PREPARE, response_class=HTMLResponse)
    def prepare(posting: str = "") -> Response:
        row = _row_id(posting)
        if row is None:
            return PlainTextResponse("This address names no job.", 400)
        return prepare_page(row)

    @app.post(PREPARE)
    def save_draft(
        posting: str = Form(""), draft: str = Form(""), token: str = Form("")
    ) -> Response:
        """Store the draft and nothing else. Only `/decide` marks a job as applied."""
        row = _row_id(posting)
        # A browser sends each line break of a text box as CR LF.
        text = draft.replace("\r\n", "\n")
        if not allowed(token):
            # A page from before a restart holds an old token. Nothing is stored, and the
            # text comes back, because it may exist nowhere else.
            return refused() if row is None or not text.strip() else prepare_page(row, text)
        if row is None or not text.strip():
            return PlainTextResponse("This request names no job or holds no draft.", 400)
        with Store(db) as store:
            if not store.save_draft(row, text, now()):
                return PlainTextResponse("This job is not stored.", 404)
        return RedirectResponse(f"{PREPARE}?posting={row}", status_code=303)

    @app.post("/undo")
    def undo(posting: str = Form(""), token: str = Form(""), tab: str = Form("")) -> Response:
        if not allowed(token):
            return refused()
        row = _row_id(posting)
        if row is None:
            return unclear()
        with Store(db) as store:
            store.undo(row)
        return back(tab)

    return app


def _run_row(summary: RunSummary) -> RunRow:
    return RunRow(
        started=_day_and_minute(summary.started_at),
        sources=summary.sources,
        not_collected=summary.not_collected,
        new=summary.new,
    )
