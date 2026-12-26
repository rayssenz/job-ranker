# Milestone 5: rating jobs by hand

Status: approved on 2026-12-05

This replaces the earlier milestone 5 spec, "marking and the first 30 cases", which was not built.

## Problem

The judge says whether a posting fits, and nothing shows how good its answers are. Measuring that needs postings for which the right answer is known: a person reads the posting and says how well it fits. A ranking can only be checked against graded answers, so yes or no is not enough. No such set exists.

## What this milestone adds

- A page of the dashboard, **Rate**, that shows one posting at a time and takes a rating from 1 to 5 with one key.
- A stored rating per group of linked postings, with the text that was rated.
- A fixed split of the rated postings into a set to tune on and a set that is held back for the final numbers.
- A copy of every rating in a file beside the database.

The set itself, about 200 ratings, is made by the owner with the page. The evaluation that uses it is milestone 6.

## A rating

A rating holds:

- a case number, 1 and upwards, in the order of first rating;
- the fit, 1 to 5. The buttons name the values: 1 no fit, 2 weak, 3 maybe, 4 good, 5 great;
- the set, `dev` or `test`;
- a snapshot of the posting as it was shown: company, title, location, remote flag and description;
- the time of the rating.

The case number, the set and the snapshot are fixed by the first rating. Rating the same posting again changes the fit and the time only. A stored posting is updated in place when its text changes, so without the snapshot a rating could end up attached to a text that nobody rated.

Linked postings share one rating and are offered once.

A posting with the company and title of a rated one, and no link to it, is the same job in another place, posted again, or a copy that lost its link. It is offered and gets its own rating, because the place or the text can differ. It goes to the set of the first one, so no job is tuned on and then tested on. A job that is posted twice then counts twice within its set.

Two postings that were rated apart can be linked later. Both ratings stay stored. The one given first counts, and the other is marked as replaced by it and is left out of the set.

The page sends a fingerprint of the text it showed with a first rating. When the posting changed in between, nothing is stored and the page shows the job again with its new text.

## The two sets

Within each fit value, every third posting goes to `test` and the others to `dev`. Both sets then hold the same mix of good and bad postings, which matters for a small test set. The rounds count the first rating of each posting. A posting never moves between the sets when its rating is changed later, and a changed rating does not shift the rounds.

The prompt and the rubric are tuned on `dev` only. `test` is used for the final numbers.

## Which postings are offered

Every group that passed the rules and has no rating, whether it was marked "Applied" or "Not for me" or not at all. Decided postings are kept in because they are likely to be the clearest good and bad examples.

The order is mixed and always the same: it follows a hash of the row number. It does not follow the age of a posting, a verdict or a decision, so none of these picks what gets rated.

Postings that the rules dropped are not offered in this milestone.

## What the page shows

- The title, the company, the location, the remote flag and the full text of one posting, and a link to the posting. Everything a rating keeps is on the page.
- Five buttons, one per rating. The keys `1` to `5` press them. `S` skips the posting and `B` opens the last rating again.
- How many postings are rated, how many per value, how many in each set, and how many are left.
- After a rating: the rating just given, with a link to change it.

The page shows nothing the judge said and no decision. A rating given after seeing either would repeat it and could not be used to measure the judge.

A skipped posting is stored nowhere. It is set aside until the dashboard is started again, or until every waiting posting was skipped.

## Storage

The schema version rises from 4 to 7. The new table `labels` holds the ratings, and `outlines` holds which lines of a text a small model named as section titles, and `outline_failures` counts the calls for them that failed. A database of version 4, 5 or 6 is upgraded in place when it is opened, as in decision record 0008, and keeps every row.

After each rating, all ratings are written to `labels.jsonl` in the folder of the database, one JSON object per line. The file is written whole and then moved into place. It is a second copy of work done by hand, and it is not committed.

A rating is never removed, and its number and text never change. When the file holds a rating that the database does not, the database was lost or replaced. The file is then kept under a name with the time in it, and a new file is started. `jobrank labels-restore` puts the ratings from a copy back into a database that lost them. A rating is put back only when a posting with exactly the rated text is stored.

A rating takes the write lock of the database before it reads, so two requests for one job at the same moment give one rating. The file is written under the same lock, one request at a time.

## Safety

The page follows the rules of the dashboard. Every text is escaped. A rating or a skip needs the token of this start. A rating is accepted only as one of the characters `1` to `5`, and only for a posting the page offers: a waiting one or one that has a rating. Looking at the page stores no rating and changes none. As on every page of the dashboard, it can store rule results for postings that were collected since. A rating is changed only from a page that shows the text that was rated. The key handling is a file of the application, and the page holds no inline code.

## What is private

The ratings and the snapshots stay in the database and in `labels.jsonl`, both under `data/`. Nothing of them is written to a log or an error message. A public file with the case number, the fit and the set, and no text and no hash of a text, comes with the evaluation.

## Non-goals

- Judging the rated postings, metrics, a report and a CI gate. That is milestone 6.
- A score per criterion from the judge.
- Rating postings that the rules dropped.
- Slice tags by hand and replacing the company name in a snapshot. The snapshots are private, and the failure analysis of milestone 6 names the causes.
- Removing a rating.

## Acceptance criteria

1. The page shows one posting that passed the rules and has no rating, with its full text.
2. A posting with a verdict is shown without the verdict and its reasons. A decided posting is offered and shown without its decision.
3. A rating from 1 to 5 with the token is stored, and the next posting is shown with the rating just given and a link to change it.
4. Without the token nothing is stored. A rating that is not one of `1` to `5` is refused. A posting that the rules dropped or that is not stored cannot be rated.
5. The first rating stores the snapshot, the case number and the set. A second rating changes the fit and the time only, also after the posting changed.
6. Of the postings with the same fit, every third is in `test`. A changed rating moves no posting to the other set.
7. Linked postings are offered once and share one rating.
8. A skip stores nothing and shows another posting.
9. A page request stores no rating and changes none.
10. Every rating is in `labels.jsonl` beside the database after it was given.
11. A database of version 4, 5 or 6 opens, is upgraded to version 7 and keeps every row.
12. In a browser, the key `4` rates the posting on the page and `B` opens it again with its rating marked.
13. Two rated postings that are linked later count as one rating, the first one, and are in one set.
14. A posting with the company and title of a rated one is offered, gets its own rating, and is in the set of the first.
15. A first rating for a posting that changed after the page was opened is not stored.
16. Changed ratings do not shift which posting of a fit value goes to `test`.
17. A copy file that holds ratings the database does not is kept under another name.
18. Two ratings for one job at the same moment give one rating and no error.
19. A page that shows an older text of a posting cannot change the rating of its newer text.
20. Postings that are linked, unlinked and linked again never leave one job in both sets.
21. The copy file and the copies kept under another name are ignored by Git in every folder.

## Changes to the technical design

- Section 5, Marking postings: the rating page replaces the `cases add` command.
- Section 6: the set holds ratings from 1 to 5, about 200 of them, split into `dev` and `test`.
- Section 7: the public file holds the case number, the fit and the set.

## Decision records

- 0011: postings are rated from 1 to 5 on a page that hides the judge.
