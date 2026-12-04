# PROTOCOL_C4 — configuration-grounded applicability of witnessed hazards

Study: applicability (C4). Folder `corpus/applicability_v2/c4/`.
Hash-locked (PROTOCOL_C4.sha256, local hash + UTC time; "protocol-locked before execution", not pre-registered) before
the sample is drawn and before any sampled rule's configuration is inspected. One analyst (an AI assistant) collects
and classifies the evidence; no human or expert validation is claimed.

## 1. Question

For rules that checker v1.6.1 flags under the declared identity contract **and** for which a promtool-replayed witness
exists, does the public configuration that ships with or targets the rule make the witness world feasible? A witness is
a small synthetic world; it shows the hazard is semantically possible, not that the rule's real deployment has ≥ 2
independent contributors and a feasible loss path. C4 answers this for a stratified random sample, with unknowns kept.

## 2. Frame and strata (`frame.py` → `frame.csv`, `frame_summary.json`)

- Frame: the 8,311 union rules with v1.6.1 default level L3 and a confirmed witness from any campaign (v1.5 12-label
  worlds, v1.6 contract-induced instance-only worlds, v1.6.1 multi-job W-dup/W-diff) — 1,802 rules — whose source
  repository is public: the pinned (repository, commit) answers `GET /repos/{repo}/commits/{sha}` (GitHub API, checked
  for every pair before the draw). Inaccessible pairs leave the frame (reported).
- Development (pilot) units: 5 frame rules drawn with seed 4401 (one per stratum, uniform within stratum) are used to
  develop the evidence procedure and scripts and are **removed from the frame** before the draw.
- Sampling strata (explicit): S1 = the N2 additions (v1.6.1 F1 L2-only → L3, witnessed by the multi-job builder);
  S2–S5 = all other frame rules by repository family: S2 GitHub code search, S3 awesome-prometheus-alerts,
  S4 monitoring-mixins, S5 kube-prometheus.
- Implicit strata: within each explicit stratum, units are sorted by (aggregation shape, witness campaign, SHA-256 of
  "4402:"+key) and drawn by systematic sampling with a random start (seed 4402), so shapes (quantile, ratio, avg, count,
  sum, other; `common_v2.shape`, deterministic) and witness types are represented proportionally.
- Allocation (n = 100): S1 24, S2 46, S3 12, S4 12, S5 6. Design weight of a unit = N_h / n_h.
- No replacement is needed for accessibility (inaccessible units are already outside the frame). A drawn unit whose
  configuration cannot be inspected for any other reason stays in the sample and is classified unknown.

## 3. Evidence procedure per rule (fixed search order; stop when a classification is reached or the order is exhausted)

A. Read the rule (from the local corpus): selectors, metric families, `job`/label matchers, aggregation grouping; the
   witness world (contributors K, deleted contributor, resolved key, campaign: v1.5 K-target world, v1.6 instance-only
   world, W-dup = one endpoint scraped by two jobs with identical copies, W-diff = two jobs, same `instance` value,
   different sources).
B. Locate the configuration, in this order:
   B1 *repo-config*: the rule's repository at the pinned commit (GitHub tree listing at the commit; candidate files:
      Prometheus `scrape_configs`, ServiceMonitor/PodMonitor/Probe/ScrapeConfig CRs, Helm values/templates, Kubernetes
      workloads (Deployment/StatefulSet/DaemonSet/HPA), docker-compose files, Grafana Agent/Alloy/OTel Collector configs,
      jsonnet). Only files that define how the rule's families are produced or scraped count.
   B2 *reference-config*: the configuration the rule's source declares it targets — kube-prometheus manifests (same
      repository and commit); for monitoring-mixins the upstream mixin's configuration/README and the deployment it
      names; for awesome-prometheus-alerts the exporter named by the catalogue entry, its official chart/manifests.
      For GitHub rules without B1 evidence: the official deployment manifests/chart of the exporter that produces the
      families, only if the family names identify the exporter unambiguously.
   B3 *docs-only*: component/exporter documentation of the deployment model (no concrete configuration).
C. Establish, citing URL + commit/tag + path + line for every fact:
   (a) contributor multiplicity per series group of the rule's pooled aggregation (replicas, targets, DaemonSet = one
       per node, static targets), or "user-defined"/"unknown";
   (b) identity labels present after relabelling (job, instance, and any target labels the config adds), and whether
       the grouping labels separate the sources;
   (c) whether one series group receives series from ≥ 2 independently scraped/pushed sources: yes / no / unknown;
   (d) a feasible loss path that removes a strict subset of those sources while the rest keep reporting — scrape
       failure (staleness), service-discovery removal, relabel drop, `sample_limit` rejection, pushed-group deletion —
       and whether it yields the witness world (for W-dup/W-diff: two jobs with one `instance` value, one job's copy
       lost): yes (path named) / no / unknown;
   (e) singleton/leader status of the producer (none / singleton / leader-elected / cluster- or API-view), using the
       B5 knowledge base (`b5/kb_components.json`) where it applies and the configuration otherwise.
D. Classify:
   - **configuration-supported**: (c) = yes and (d) = yes and (e) ∉ {singleton, cluster-view}; for a leader-elected
     producer only if the configuration also shows that standbys emit the family (else unknown).
   - **configuration-contradicted**: a configuration was located (B1 or B2) and, for every group the witness world
     needs, it fixes (c) = no (one replica/target per group, grouping labels separate the sources, only one job
     produces the family where the world needs two) or (d) = no, or (e) ∈ {singleton, cluster-view}.
   - **unknown** (reason recorded): no configuration located; multiplicity left to the user with no shipped default;
     located configuration does not cover the families; relabelling or recording-rule inputs not resolvable;
     docs-only evidence that does not fix multiplicity.
   - Secondary flag `option`: contradicted at the shipped default, but a shipped option of the same configuration
     (values key, HA manifest, documented replica setting) makes it supported. Reported as a sensitivity, never added
     to the primary supported share.
   - Docs-only (B3) evidence can yield contradicted only through (e) (documented singleton/cluster view); it never
     yields supported.

## 4. Analysis (`analyse.py`)

- Design-weighted shares of supported / contradicted / unknown over the frame (Σ_h N_h/N · p̂_h), 95 % percentile
  intervals from a stratified bootstrap (B = 10,000, seed 4403; resampling units within explicit strata), and a
  repository-cluster bootstrap (resampling the sampled clusters — repository for GitHub rules, upstream unit for
  curated collections, as `rule_families.jsonl` `subsource` — within strata; B = 10,000, seed 4404). Number of distinct
  clusters and the largest cluster share are reported.
- N2 subgroup (S1) separately: unweighted shares with Clopper–Pearson 95 % and the cluster bootstrap; split W-dup/W-diff.
- Others (S2–S5) design-weighted; by stratum; by evidence tier (B1/B2/B3/none); `option` sensitivity.
- No population prevalence beyond this frame is claimed (the frame is a collection of public rules, not deployments).

## 5. Reconstructions (`promtool/`)

From the configuration-supported cases, in sample order, take the first cases with a permissive source licence
(LICENCES.md policy) and distinct repositories until ≥ 5 are built (all if fewer). For each: a promtool unit test with
the original rule text (attributed) and series labelled as the real configuration labels them after relabelling, with
three worlds — healthy (no contributor faulty, alert silent), faulty (a contributor faulty, every contributor
reporting: alert fires and stays firing), loss (same fault; the faulty contributor's series end with a staleness marker
via the identified loss path while the others keep reporting: the alert must resolve while the fault persists). A
reconstruction that does not show the hazard is reported as a negative, not dropped. Run with promtool 3.15.0.

## 6. Reporting and licensing

Evidence table: one row per sampled rule, with URLs pinned to commits and line numbers, short derived facts only; no
rule text for rules whose licence is not permissive; third-party files are downloaded to `_scratch/` and deleted at the
end. Every number in RESULTS.md cites its file. Deviations are dated amendments with the original output kept.
