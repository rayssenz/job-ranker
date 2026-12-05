# Postings are rated from 1 to 5 on a page that hides the judge

Status: accepted
Date: 2026-12-05

## Context

The technical design planned marks of yes or no, because neighbouring grades are subjective. The goal is now to measure a ranking, with NDCG@10, precision@10 and a rank correlation. These need graded answers: with yes and no only, every order of the yes postings counts as equally good. The set is planned at about 200 postings, which is more than a command in the terminal makes comfortable. A rating given after seeing the answer of the judge would lean towards it.

## Decision

* A posting is rated by hand with a fit from 1 to 5.
* Rating happens on a page of the local dashboard, one posting at a time, with one key per rating.
* The page shows nothing the judge said and no decision on the posting.
* The postings are offered in a fixed mixed order that does not follow age, verdict or decision.
* A rating keeps a snapshot of the text that was shown, a case number and its set. Only the fit and its time can change afterwards.
* Within each fit value, every third posting goes to the test set and the others to the set to tune on. The first rating of a posting is the one that counts for this.
* Linked postings have one rating that counts. Of two ratings that turn out to be for linked postings, the first counts.
* A posting with the company and title of a rated one gets its own rating and goes to the same set.
* The ratings stay in the database, with a second copy in a file beside it. Neither is committed.

## Consequences

* Ranking metrics can be computed, and a prompt change that orders the good postings worse becomes visible.
* Neighbouring grades stay subjective. The report states the sample size, and the consistency of the judge is measured separately.
* The two sets hold the same mix of ratings, so a small test set still has good and bad postings.
* The set is a sample of the postings that passed the rules. It says nothing about postings the rules dropped.
* The dashboard gains a second kind of stored data that it can change, guarded by the same token as the decisions.
