| Family | Perturbation | n | hazard | v1 latch/hold FR | v1 FC (FC*) | v1 first FR (s) | v2 latch/hold FR | v2 FC (FC*) | v2b latch/hold FR | v2b FC / FC* | suff=0 checks v1/v2/v2b |
|---|---|---|---|---|---|---|---|---|---|---|---|
| S0 | control, strong | 1 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 0/0/0 |
| S0r | control + recovery | 1 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 0/0/0 |
| N0 | control, near1 | 1 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 0/0/0 |
| N0r | control near1 + recovery | 1 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 0/0/0 |
| ML1 | metric family lost (a,b), up=1 | 30 | 30 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 20.0/20.0/20.0 |
| ML2 | label combination lost (a,b; slow route) | 30 | 30 | 30/30 | 30 | 133.5 | 0/0 | 0 | 0/0 | 0 / 0 | 4.0/20.0/20.0 |
| ML2r | ML2 + recovery | 30 | 30 | 30/30 | 30 | 133.5 | 0/0 | 0 | 0/0 | 0 / 0 | 7.0/11.0/11.0 |
| ML3 | pod label dropped (a,b) | 30 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 20.0/20.0/20.0 |
| PB1 | buckets le>=250 lost (a,b) | 30 | 30 | 30/30 | 30 | 133.5 | 0/0 | 0 | 0/0 | 0 / 0 | 4.0/20.0/20.0 |
| PB1r | PB1 + recovery | 30 | 30 | 30/30 | 30 | 133.5 | 0/0 | 0 | 0/0 | 0 / 0 | 7.0/11.0/11.0 |
| PB2 | +Inf lost | 30 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 4.0/20.0/20.0 |
| PB3 | le=500 lost | 30 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 4.0/20.0/20.0 |
| J1 | jitter +/-1 s (5 seeds) | 5 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 0/0/0 |
| J1r | J1 + recovery | 5 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 0/0/0 |
| J2 | jitter +/-2 s (5 seeds) | 5 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 0/0/0 |
| J2r | J2 + recovery | 5 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 0/0/0 |
| TR1 | b replaced by e, strong | 30 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 3.0/4.0/4.0 |
| TR1n1 | b replaced, near1 | 30 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 3.0/4.0/4.0 |
| TR1n2 | b replaced, near2 | 30 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 3.0/4.0/4.0 |
| TR2 | b replaced, oracle +30 s, near1 | 30 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 2.0/4.0/4.0 |
| TRLs | a,b lost then replaced, strong | 30 | 30 | 0/0 | 0 (0) |  | 0/0 | 0 (0) | 0/0 | 0 / 0 | 7.5/8.0/8.0 |
| TRL1 | b lost then replaced, near1 | 30 | 30 | 5/0 | 5 (5) | 108 | 0/0 | 0 (0) | 0/0 | 0 / 0 | 7.5/8.0/8.0 |
| TRL2 | b lost then replaced, near2 | 30 | 30 | 0/0 | 0 (0) |  | 0/0 | 0 (0) | 0/0 | 0 / 0 | 7.5/8.0/8.0 |
| TR2L | TRL1 + oracle +30 s | 30 | 30 | 30/0 | 30 (30) | 41.5 | 0/0 | 0 (0) | 0/0 | 0 / 0 | 6.5/8.0/8.0 |
| E5L1 | TRL1, e scraped every 4 s | 30 | 30 | 26/0 | 26 (26) | 97.5 | 0/0 | 0 (0) | 0/0 | 0 / 0 | 7.0/8.0/8.0 |
| E5L2 | TRL2, e scraped every 4 s | 30 | 30 | 13/0 | 13 (13) | 91 | 0/0 | 0 (0) | 0/0 | 0 / 0 | 7.0/8.0/8.0 |
| E5n1 | TR1n1, e every 4 s | 30 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 3.0/4.0/4.0 |
| CR1 | exporter restart, no missed scrape, near1 | 30 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 0.0/4.0/4.0 |
| CR2 | exporter restart + 2 failed scrapes, near1 | 30 | 30 | 30/30 | 30 (30) | 28.5 | 0/0 | 0 (0) | 0/0 | 0 / 0 | 0.0/4.0/4.0 |
| CR2r | CR2 + recovery | 30 | 30 | 30/30 | 30 | 28.5 | 0/0 | 0 | 0/0 | 0 / 0 | 0.0/4.0/4.0 |
| E2 | a's front-end combination misses 2 scrapes, near1 | 30 | 10 | 10/0 | 10 (10) | 66.0 | 0/0 | 0 (0) | 0/0 | 0 / 0 | 0.0/4.0/4.0 |
| E3 | a: 2 failed scrapes, near1 | 30 | 5 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 0.0/4.0/4.0 |
| E4 | a: 3 failed scrapes, near1 | 30 | 15 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 4.0/4.0/4.0 |
| B1 | no fault; c misses 1 scrape | 30 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 0.0/4.0/4.0 |
| SD1 | b lost then scaled down, near1 [exploratory] | 30 | 30 | 0/0 | 0 (0) |  | 0/0 | 0 (0) | 0/0 | 0 / 0 | 5.0/5.0/8.0 |
| SDs | a,b lost then scaled down, strong [exploratory] | 30 | 30 | 30/27 | 30 (30) | 161.5 | 30/27 | 30 (30) | 0/0 | 0 / 0 | 5.0/5.0/8.0 |
| NS | new label value never observed [exploratory] | 30 | 30 | 30/30 | 30 | 22.5 | 30/30 | 30 | 30/30 | 30 / 30 | 0.0/0.0/0.0 |
