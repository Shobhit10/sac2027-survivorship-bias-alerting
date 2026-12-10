# Numbering map for the published 9-page paper

Release v1.0.0 (Zenodo, DOI 10.5281/zenodo.24842391) and the files in this repository use the figure, table and
section numbers of the 10-page camera-ready of 5 Dec 2026. The paper published at ACM SAC 2027 has 9 pages and
numbers them as below. No file or result differs; the labels moved and a few counts from the same files are now printed (listed at the end).

| Label in this repository (10-page version) | Published 9-page paper |
|---|---|
| Fig. 1, 1a, 1b | same |
| Fig. 2 | Fig. 2b (panels 2a and 2c are new) |
| Fig. 3 | Fig. 4 |
| Fig. 4 | Fig. 5 |
| Fig. 5 | Fig. 6a |
| Fig. 6 | Fig. 6b |
| Fig. 7 | Fig. 7 (redrawn: rules as rows, kinds of loss as columns) |
| Table 2 (roadmap) | the problem box on page 2 |
| Table 3 (experiment cards) | Fig. 3 |
| Table 4 | Table 2 |
| Table 5 | Table 3 |
| Sec. 4.1 | opening of Sec. 4 |
| Sec. 4.2, 4.3, 4.4 | Sec. 4.1, 4.2, 4.3 |
| Sec. 5.5 | Sec. 5.4, paragraph "Monitor restarts", with Fig. 8 |
| Sec. 1, 2.x, 3.x, 5.1 to 5.4, 6 to 8 | unchanged |

Items new in the 9-page paper:

- **Fig. 3** shows the experiment cards; their protocols are in the RESULTS_INDEX.md row "Table 3, experiment cards".
- **Fig. 8** prints the monitor-restart counts of the rows "Sec. 5.5, local restart drills" and "Sec. 5.5, live
  restart study (E2)": 0/27, 9/12, 8/8 and 0/16 from `data/restart_drills/drill2d_ha_restart/HEADLINE.json`; the
  default-flag counts 0/4, 4/4, 2/4, 0/4, 0/4 and 0/2 and the tested setting's 0/20 (five conditions) and 0/10 from
  `experiments_cr/E2_restart/results/trials_e2.csv`.
- The count "pair 0 of 16" is now printed in the paper.
- Sec. 5.4 now prints the fault-free insufficient-evidence counts 8, 10 and 15 of 61 evaluations: `U` times
  `steps` for instance C in the rows G12_study5s__s1, G07_churn0__s1 and G10_maxstatic__s1 (churn 0) of
  `data/guard_cost/unknown.csv` (the 13 to 25% of the paper).
