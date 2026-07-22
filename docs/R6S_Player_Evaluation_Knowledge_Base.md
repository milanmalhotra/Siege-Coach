# Rainbow Six Siege Player Evaluation Knowledge Base

**Note:** this is the original 10-metric input rubric. The shipped Impact Score
(`siege_coach_backend/domain/impact_score.py`) re-normalizes it to 6 computable metrics — see
`docs/superpowers/specs/2026-07-03-player-evaluation-impact-score-design.md` for the actual
shipped weights. The tier bands below are unchanged and still authoritative.

## Goal

Evaluate player skill using impact on winning rounds rather than raw
kills.

## Priority Metrics

  ------------------------------------------------------------------------
  Metric                                      Weight Notes
  --------------------- ---------------------------- ---------------------
  Win Rate                                        25 Normalize by rank/MMR
                                                     and sample size.

  KOST                                            15 Kill, Objective,
                                                     Survived, Traded.
                                                     Strong all-around
                                                     metric.

  Entry Success                                   15 Opening kills minus
                                                     opening deaths.

  Utility Efficiency                              10 Gadget destruction,
                                                     denial, drones, EMPs,
                                                     etc.

  Trade Rate                                      10 Percent of deaths
                                                     traded or trades
                                                     secured.

  K/D (Role Adjusted)                             10 Compare against
                                                     expected values for
                                                     operator role.

  Objective                                        5 Plants, disables,
  Contribution                                       post-plant success.

  Clutch Rate                                      5 1vX success.

  Survival Rate                                    5 Staying alive while
                                                     providing value.

  Headshot % / Damage                              5 Mechanical skill
  per Round                                          indicators.
  ------------------------------------------------------------------------

Total = 100.

## Metric Definitions

### Win Rate

-   \<45%: Poor
-   48--52%: Average
-   53--57%: Good
-   58--62%: Very Good
-   65%+: Exceptional (large sample only)

### KOST

A round counts if ANY of: - Kill - Objective action (plant/disable) -
Survived - Traded

### Entry Metrics

Track: - Opening Kills - Opening Deaths - Entry Win % - Opening Duel
Differential

Frequent opening deaths are a major negative.

### K/D

Interpret by role. Support operators should not be judged using the same
expectations as fraggers.

General guidance: - \<0.8 Poor - 0.9--1.0 Average - 1.0--1.15 Good -
1.15--1.3 Very Good - 1.3+ Excellent

### Utility Efficiency

Attack: - Hard walls opened - Drones preserved - Gadgets destroyed - EMP
effectiveness - Plants

Defense: - Wall denial - Utility destroyed - Trap activations -
Camera/intel usage - Time wasted - Area denial

### Additional Metrics

-   Trade %
-   Survival %
-   Damage/Round
-   Headshot %
-   Objective Contribution
-   Operator Diversity
-   Clutch Success

## Advanced Metrics

-   Expected Win Contribution
-   Utility Value Score
-   Information Score
-   Time Wasted
-   Pressure Score

## Design Principles

1.  Winning is more important than kills.
2.  Context matters.
3.  Adjust expectations by operator role.
4.  Normalize by rank/MMR.
5.  Require sufficient sample sizes.
6.  Explain scores rather than outputting a single number.

## Example Explanation

"You are a high-impact support player. Your K/D is only 0.96, but you
rank in the top 8% for wall-opening efficiency, top 5% for trade rate,
and top 12% for KOST among players at your MMR. Your overall impact is
well above average."

## Suggested System Prompt

When evaluating a player: - Never rely on K/D alone. - Consider role,
operator, and rank. - Prioritize impact metrics. - Explain strengths and
weaknesses. - Highlight metrics that most influence winning.
