# Job Ranker

The words this project uses for collecting job postings, scoring them against one person's profile, and measuring how good the scoring is.

## Language

**Posting**:
One job advert as it was collected from a source.
_Avoid_: Job, listing, advert

**Judge**:
The step in which a model reads one posting and the profile and gives a score.
_Avoid_: Scorer, ranker, classifier

**Criterion**:
One named aspect of fit that the judge scores on its own, such as role match.
_Avoid_: Dimension, factor

**Score**:
The points the judge gives a posting: one number per criterion, and a total.
_Avoid_: Verdict, decision, yes or no

**Fit**:
The number from 1 to 5 that the owner gives a posting by hand.
_Avoid_: Score, grade

## Relationships

- The **Judge** gives each **Posting** one **Score**
- A **Score** holds one number per **Criterion**, and a total
- A **Fit** comes from a person, a **Score** from the **Judge**; the two are compared and never mixed

## Example dialogue

> **Dev:** "The **Judge** read the posting for a junior data engineer in Lisbon. Did it say yes?"
> **Domain expert:** "The **Judge** says neither yes nor no. It gives a **Score**: points for each **Criterion** and a total. The **Fit** of 4 is what I gave that posting by hand."

## Flagged ambiguities

- The judge used to answer yes or no, and that answer was called a "decision" and a "verdict". Resolved on 2026-12-05: the judge gives a **Score** only, because a yes or no cannot put postings in an order.
