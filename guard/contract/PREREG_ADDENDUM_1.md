# PREREG addendum 1 (written before any outcome run; see GUARD_CONTRACT.md §Deviations, D1)

Reason. While writing the generator (no outcome looked at) I noticed that in a pure replacement (TR1/TR1n/TR2 of
PREREG §3: pod b deleted and pod e started at the same instant) the deleted pod's samples remain in the 2 m range
windows (a "ghost") with a weight that falls as fast as the new pod's weight rises. The pooled histogram then stays
close to REF, so TR1n/TR2 may show no hazard. The live L7 case that motivated the coverage clause was different: the
pod's evidence was **lost first** and the pod was replaced later (`rq5_remedies\live\LATCH_LIVE_REPORT.md`, L7).
TR1/TR1n/TR2 stay exactly as pre-registered; the following scenarios are **added**:

| ID | Perturbation | Profiles | v1 prediction | v2 prediction |
|---|---|---|---|---|
| TRL | faulty pod b's scrapes fail from 10 min (`up` = 0, b keeps serving with the fault); b is deleted and new pod e (same fault) starts at 12 min + k s, k = 0…29; kube-state-metrics reflects both changes at its next 30 s scrape | strong (a and b lost, both replaced), near1, near2 | strong: preserved; **near1: latch FR in some phases** (e passes 22/24 at ≈ 105–110 s with weight ≈ 0.9; hold absorbs); near2: preserved | preserved |
| TR2L | as TRL, but kube-state-metrics adds e one 30 s cycle later than it removes b | near1 | **latch FR** (e is unexpected and unchecked for ≈ 30 s); hold absorbs | preserved (no unexpected reporter) |
| E5 | as TRL near, but e is scraped every 4 s | near1, near2 | **FR in more phases than TRL**, also for near2 | preserved |

PREREG §3's E5 ("as TR1n") is implemented on top of TRL instead; the TR1n-based E5 is also run and reported.
Outcome definitions, worlds and v2 are unchanged.
