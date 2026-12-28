## Deviations, and places the pre-registration left open

Each was settled the way least favourable to the candidate.

1. **G0's fixtures were not listed.** The fixtures above were written before any
   corpus value was computed, but by someone who knew B's definition. The fourth,
   a cycle with a shortcut, was chosen because it is the case where B's shortest
   route can hide a longer chain. **C's outcome rests on this one fixture** (see
   below).
2. **G3 on numpy.** #2083 has no found chain for numpy, because it could not be
   scanned then. The ratio uses numpy's `max_depth`, the smallest value that
   column could have held (it is the larger of the search and `max_depth`). This
   only affects A and A2, which fail on four other projects too.
3. **"Every back import along the heaviest chain" (G2).** A's heaviest path for A;
   for B, that and B's own chain together.
4. **G4** times each candidate returning its chain, not only the number. The
   generator places the 5,000-module ring at a random point in the order the
   other modules follow.
5. **archy** was cloned from GitHub at `64dba540`, under the cache name
   `archy-pinned`.

## Reading the result

- **A and A2** fail as expected on G3, and A on G7. New here: they also reorder
  the corpus (G5), so they would have failed without the gates already known.
- **B** passes every gate but G0 and G2. It failed G2 on about as many imports as
  today's axis does: 3,031 of 36,048 against 2,969 of 33,960. So G2 asks for more
  than the current score gives. That is a finding, not a reason to move the gate.
- **C** fails only G0, and only on the fourth fixture. Without that fixture it
  would pass G0, G1, G3, G4 and G8 and the rule would ship it. A reader who thinks
  "lengthening a chain" means the chain the measure reports, and not any real
  chain, would read the gate that way. This study does not.
- **Today's axis** rose on 2,969 of 33,960 added imports, on 25 projects. #1057
  is not a corner case: it is a regular property of the current depth score.
