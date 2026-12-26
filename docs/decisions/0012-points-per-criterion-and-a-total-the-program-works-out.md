# The judge gives points per criterion and the program works out the total

Status: proposed
Date: 2026-12-26

## Context

The technical design and the milestone 4 spec chose yes or no over a score from 1 to 5, because neighbouring scores are subjective and need more data to measure. A yes or no cannot put postings in an order, and the goal is now a ranking. Since record 0011 the owner rates postings from 1 to 5 by hand, so graded data to measure a ranking is being collected.

## Decision

* This replaces the choice of yes or no in the technical design and in the milestone 4 spec.
* The judge gives 1 to 5 points for each criterion and never a yes, a no or a total.
* The criteria, their descriptions and their weights are in `src/jobranker/rubric.yaml`, which is committed and part of the package. A `config/rubric.yaml` in the current folder is used in its place. The first criteria are role, skills and level, with the weights 50, 30 and 20.
* The program works out the total from 0 to 100: `sum(weight * (points - 1)) / (4 * sum(weight))`, times 100, in whole numbers, with a half rounded up.
* A criterion can be marked as a dealbreaker in the rubric. With 1 point for one of them the total is at most 40, the `dealbreaker_cap`. Skills and level are marked. A plain sum would give a job with the points 5, 5 and 1 a total of 80, above a job with 4, 4 and 4.
* The total is not stored. It is worked out from the stored points and the weights of today.
* The judge does not see the weights, the dealbreakers or the cap. A change of these needs no new call. A new name or description of a criterion makes the stored scores stale.
* The old yes and no answers stay in their table. Nothing reads them, and they are not turned into points.
* The dashboard sorts by total, then newest, and puts postings without a score last. The switch "Only yes" is gone.

## Consequences

* The same points and weights always give the same total. The model can still give other points for the same posting on another run. How often it does is measured with the evaluation.
* Neighbouring points stay subjective. Whether the order is good is not known until it is compared with the ratings by hand.
* Every posting that waits for a decision has to be judged once more, which draws from the plan limit.
* A decided posting keeps its last score. When the posting, the profile, a criterion or the prompt changed since, its card says that the score is older.
* A posting decided before this change shows no score, since it is not judged again.
* The weights of the default rubric are public. They say how much a criterion counts and not what the person looks for.
* Record 0010 still holds. Where it speaks of a yes, a no or a verdict, a score is meant.
