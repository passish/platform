# Evaluation foundation

These synthetic, immutable fixtures establish an independent expectation format and
test scorer accounting for true detections, false positives and missed defects.
They are not an agent benchmark or reference application implementation.

`corpus.json` describes two unrelated future reference applications and controlled
cases. The evaluated system must never change this file or authoritative scorers.
Keep observations separate from expectations, version corpus/scorer/model/tool
configuration, and isolate held-out cases from agent learning.

Before V004 can be validated, build runnable targets, seed controlled functional
defects, add negative controls and held-out journeys, execute actual agents, and
record raw evidence, repeatability, uncertainty and cost. Do not claim detection
performance from fixture unit tests.
