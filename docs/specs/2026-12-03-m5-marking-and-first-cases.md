# Milestone 5: marking and the first 30 cases

Status: approved on 2026-12-04

## Problem

The judge of milestone 4 answers yes or no, and nothing shows yet how often it is right. Until that is measured, the "only yes" switch stays off and no shortlist can be trusted. Measuring needs postings for which the right answer is known: a person reads the posting and marks it yes or no. No such set exists.

## What this milestone adds

- A command, `jobrank cases add`, that shows one stored posting, takes the mark and the slice tags, and stores the posting as a case.
- A command, `jobrank cases list`, that prints the number of cases per mark, per split and per slice tag.
- A set of 30 marked cases, made with the command.
- Two made-up example cases in the repository, so the format is public and tested.

The evaluation that uses the cases is milestone 6.

## A case

A case holds:

- an ID, `case-001` and upwards, that names no company;
- a snapshot of what the judge reads from the posting: title, location, remote flag and description, with the company name replaced by the ID;
- the mark, `yes` or `no`. Yes means: this posting belongs on the shortlist;
- the slice tags, none or several of a fixed list: `remote`, `onsite`, `student`, `junior`, `senior-wording`, `language`, `skills-gap`, `rules-dropped`;
- the split, `dev` or `heldout`;
- the time it was added.

The snapshot is taken when the case is added and never changes afterwards, also when the posting changes or disappears from the database.

## Where the cases live

This changes section 7 of the technical design, which made the snapshots public.

A snapshot is the text of a real posting. Replacing the company name does not remove the city, the language of the text, or other words that show where and for what the owner searches. The repository is public, so the snapshots stay private.

- Private, `data/cases.jsonl`: the full cases with the snapshots.
- Public, `evals/cases.jsonl`: per case the ID, the mark, the slice tags, the split and a hash of the snapshot. No posting text.
- Public, `evals/examples.jsonl`: two full cases with made-up postings, for the tests and as a model of the format.

The public file is enough for milestone 6: CI replays recorded answers against the marks by ID, and the hash shows when a snapshot changed without a new recording.

## The command

`jobrank cases add [POSTING_ID]`

- With an ID it takes that posting. Without one it offers the next candidate: a posting that has a decision on the dashboard and is not yet a case, newest decision first. `--dropped` offers postings that the rules dropped, so the set also holds cases of that kind.
- It prints title, company, location, remote flag and the description, as the judge would read them.
- It asks for the mark: `y`, `n`, or `s` to skip the posting. For a posting with a decision it proposes a mark, yes for "Applied" and no for "Not for me", and Enter accepts it.
- It asks for the slice tags and proposes those it can see from the data: `remote` or `onsite` from the remote flag, `student` and `junior` from the title words of the profile, `rules-dropped` from the rule result.
- It replaces the company name in title and description by the case ID. It refuses to store a case whose snapshot still holds the company name, in any letter case, and names the field.
- It assigns the split so that two of three cases go to `dev`, in the order of adding, and it never moves a stored case to the other split.
- It appends the case to the private file and its public line to the public file. A posting that is already a case is refused.
- `--limit N` goes through N candidates in one start and stops earlier on `q`.

The command calls no model and sends nothing anywhere.

## The first 30 cases

The owner marks 30 postings with the command. The aim for the set:

- at least 10 yes and at least 10 no, so neither answer alone scores well;
- at least 5 that the rules dropped, with the mark the owner would give, so milestone 6 can report yes postings that the rules lose;
- each slice tag on at least 3 cases, where the stored postings allow it.

`jobrank cases list` shows how far the set is from these numbers.

## What is private

The snapshots, the company behind an ID and the proposed marks stay on the machine. The public file holds IDs, marks, tags, splits and hashes. Messages and logs hold counts and fixed words. The terminal shows the posting to the person marking it, as `jobrank list` does.

Before the public file is pushed, it is scanned as every diff is: it must hold no posting text.

## Non-goals

- Judging the cases, metrics, a report and a CI gate. That is milestone 6.
- Tuning the prompt.
- Marking on the dashboard or by Telegram reply.
- Growing the set to 60 cases.
- Removing other names than the company name from a snapshot. The snapshot is private, so this is not needed.

## Acceptance criteria

1. `jobrank cases add ID` on a made-up posting stores one full case in the private file and one line without posting text in the public file, with the same ID and hash.
2. The company name is replaced in title and description. A snapshot that still holds the name is refused with exit code 1, and nothing is written to either file.
3. A posting that is already a case is refused, and nothing is written.
4. Without an ID the command offers decided postings that are not cases, newest decision first, and proposes yes for "Applied" and no for "Not for me". `--dropped` offers postings the rules dropped.
5. `s` skips a posting and stores nothing. `q` ends the run and keeps the cases stored so far.
6. A tag outside the fixed list is refused and asked for again.
7. Of every three cases in the order of adding, two are `dev` and one is `heldout`. Adding a case changes no stored case.
8. A snapshot does not change when its posting changes or is removed from the database.
9. `jobrank cases list` prints the counts per mark, split and tag, and no posting text.
10. A test reads `evals/examples.jsonl` and checks that every public line of `evals/cases.jsonl` fits the public format and holds no field for text.
11. No posting text or company name is written into a log or an error message.
12. The set holds 30 cases with at least 10 yes, at least 10 no and at least 5 that the rules dropped.

## Changes to the technical design

- Section 5, Marking postings: the candidates, the proposed mark and tags, the skip, and the two files.
- Section 6: `evals/cases.jsonl` holds no snapshot. The snapshots are in `data/cases.jsonl`.
- Section 7: the snapshots move from public to private. A reviewer sees the marks and the recorded answers, and not the postings.

## Decision records

- 0011: the case snapshots are private, and the public file holds marks and hashes only.
