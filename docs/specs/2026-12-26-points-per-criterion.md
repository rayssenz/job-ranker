# Points per criterion

Status: scale, criteria and weights wait for the owner

## Problem

The judge answers yes or no. Postings with the same answer cannot be put in an order, so the best posting of the day is not on top.

## What changes

- The judge gives 1 to 5 points for each criterion of the rubric, `src/jobranker/rubric.yaml`, with the reasons and the requirement lists it gave before.
- The program works out a total from 0 to 100 with the weights of that file. Decision record 0012 has the formula. Example with the weights 50, 30 and 20: role 5, skills 3 and level 4 give 50 + 15 + 15 = 80.
- With 1 point for skills or level the total is at most 40, and the card names the criterion that capped it.
- An answer with a missing criterion, one too many, or points outside 1 to 5 is a failed call and stores nothing.
- The dashboard sorts by total, then newest. Postings without a score come last, with a line that says how many there are. Cards show the total, the points per criterion and the reasons.
- The rating page still shows nothing the judge said.

## Storage

The schema version rises to 9 with the table `scores`. It holds the points as they were given, with a hash of what the judge read of the rubric. No other table is changed: ratings, decisions, failures and the old verdicts keep every row.

Version 8 is the table `drafts` of the open pull request for application drafts, with the same text as there. Nothing here uses it. With the number taken once, both branches can be merged in any order, and a database that was opened with either one can be upgraded.

## Acceptance criteria

1. The same points and weights always give the same total.
2. A version 7 database with ratings, a replaced rating, a decision, a failure and old answers is upgraded and keeps every row. So does one that already holds drafts.
3. An old yes or no is shown nowhere as a score.
4. A new weight changes the totals and the order without a call. A new description makes the postings wait again.
5. The dashboard sorts by total across pages, with the switch and with the search.
6. The tests call no model.

## Not included

- A run of the judge on real postings.
- Measuring how good the order is. That is the evaluation of milestone 6.
