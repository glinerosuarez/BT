# Resume notes: Mark 8 gene-sequence pipeline delivery (Sep 23 – Oct 27, 2026)

Source: Claude Code session `974e99d4-22af-4200-b6fb-8be85fc3f1d1` (five compaction cycles, ~25k transcript records).
Epic: LSCON-6229. Repo: `content-tech/life-sciences/sequence`. Merge requests !24–!36 shipped in this window.

---

## 1. One-paragraph summary (for a cover letter or LinkedIn "About")

Led the end-to-end production delivery of a genomic data pipeline (MarkLogic → Airflow/MWAA → Spark on EMR → S3 → MarkLogic) that loaded ~51 million gene-feature sequence documents across nine taxonomic collections into production over five weeks. Re-architected the extract stage to chunk a corpus that previously exhausted a 125 GiB container disk, raised Spark cluster utilisation from ~14% to full, built a subnet IP-budgeting layer so EMR clusters stop starving other teams' jobs, and added resumable chunk-level recovery that saved a 30-hour production run from being thrown away. Shipped 13 merge requests through code review, dev validation and gated prod deploys, created and closed out 7 Jira tickets, and coordinated across data QA, platform engineering and cloud/network owners.

---

## 2. Resume bullets (pick 4–6; all figures are from the session)

**Scale and outcome**
- Delivered the production load of **~51.1M gene-sequence documents** across 8 taxa (vertebrate 24.4M, invertebrate 10.6M, plants 7.6M, fungi 7.0M, protozoa 1.3M, bacteria 210K, archaea 38K, viral 16K) from **>60M input gene records**, with every load verified by set-difference checks between the target and source collections (zero discrepancies).
- Shipped **13 merge requests** (MR !24–!36) in five weeks, each through multi-round review, dev validation, and a manually gated prod deploy; test suite grew from **33 to 380 tests**.

**Architecture and performance**
- Re-architected the extract stage from a single job that ran out of a 125 GiB ECS disk at 24% of the vertebrate corpus into a **hash-partitioned, manifest-driven chunked pipeline** (crc32 partitioning, streaming S3 multipart upload, Airflow dynamic task mapping); full plants corpus then fit at 46% disk and vertebrate completed in 6 chunks.
- Diagnosed a **~86% idle Spark cluster** (200 fixed partitions on a 1,440-vCPU EMR fleet) caused by `defaultParallelism` reading 2 under dynamic allocation at startup; replaced with tier-based partition sizing (1,440 for large) that scales with planned capacity.
- Built **chunk selection and extract-reuse** DAG parameters so a stopped 6-chunk vertebrate run could resume from completed chunks instead of restarting, avoiding ~13 cluster-hours of large-tier EMR rework and a lost 30-hour run.
- Implemented an **EMR subnet IP budget** (min of 90% of free IPs and free-minus-10, lightest-instance-type fit, 25% task-fleet floor, pre-launch recheck) after a vertebrate cluster held 39 instances / 1,376 vCPUs on a shared production subnet.

**Reliability and correctness**
- Root-caused a prod import incident (83 orphaned documents) to a non-transactional `xdmp:save` preceding a deferred `document-insert`; hardened the CORB import with bounded exponential-backoff retries on transient S3 reads that **fail loudly rather than skip**, repaired all orphans, and resumed; throughput rose from 551 to 711+ tps.
- Added layered S3 fault tolerance to the Spark enhance step (botocore adaptive retries, s3transfer error unwrapping, jittered per-chromosome upload retry, `spark.task.maxFailures=8` with executor exclusion) after 628 of 1,022 genome preparations failed with `S3UploadFailedError`; subsequent prod runs showed **0 enhance exceptions across 14,400 partitions**.
- Fixed an Ensembl join-key truncation bug that was dropping headers (dev protozoa lost headers **3,184 → 1,245**) and a protein-id versioning mismatch (LSCON-6809), each validated with A/B dev runs before merging.
- Built a **targeted gene-ID rerun** feature (S3-supplied ID list, BOM/leading-zero/overflow-safe normalisation in both Python and XQuery, guards against lazy-evaluation elision) so QA could request reprocessing of 44,376 specific genes without a full collection reload.

**Observability**
- Instrumented the Spark enhance stage with per-partition metrics (drop reasons, lost headers, join diagnostics, timers) and opt-in executor-memory polling, then used the data to measure **~50 GiB Python memory per executor** on vertebrate vs 15.7 GiB on invertebrate, redirecting a planned right-sizing effort.

**Cross-team and operations**
- Coordinated with data QA (sample validation, prod approvals), the platform lead (code review, CI/CD), the data owner who loaded vendor genomes (S3 object-ownership 403s), and the cloud/network owner (Secrets Manager VPC endpoint, security-group rules, private DNS blast radius) to unblock a production subnet migration.
- Caught a VPC-wide outage risk in real time: a private-DNS change on a Secrets Manager endpoint would have refused every team's CORB containers; added two CIDR-scoped 443 rules before the next prod import started.
- Found a CI/CD sync Lambda gap (merges mirrored in the same push as a `[skip ci]` version bump never deployed) and documented it for the integration owner.

**Optional: AI-assisted engineering**
- Directed an agentic AI coding assistant through a five-week production delivery, enforcing review gates, explicit approval for every Jira/Slack/prod write, and "no silent skips" data-integrity policy; the assistant's recorded self-corrections (e.g., wrong throughput prediction, misread success-state signature) were caught by the verification discipline you imposed.

---

## 3. Skills / keywords this experience supports

Apache Spark (PySpark, EMR, YARN, dynamic allocation, partitioning, skew), Apache Airflow 2.8 / MWAA (dynamic task mapping, TriggerDagRunOperator, deferrable operators, REST API), MarkLogic (XQuery, CORB, transactions, external binaries), AWS (S3 multipart/ranged GET, EMR fleets, ECS Fargate, VPC endpoints, security groups, CloudTrail, CloudWatch, CodePipeline, CDK), boto3/botocore retry modes, Python testing (unittest, cloudpickle serialisation pitfalls), GitLab MR workflow, Jira, incident response, capacity planning, cost optimisation.

---

## 4. STAR-style interview questions and answers

### Q1. Tell me about a time you had to redesign a system that was failing at scale.
**Situation.** The gene-sequence extract step wrote every taxon's FASTA headers to a single ECS Fargate task's local disk before uploading. On the first full vertebrate run it died at 130 GB having processed only 24% of the corpus.
**Task.** Make full-corpus production runs fit, for every collection, without a per-taxon workaround.
**Action.** I rejected the obvious fix of raising the container's ephemeral storage because it only moved the ceiling and wouldn't hold for all collections. I measured per-taxon output rates (bytes per URI) on dev to size the problem, then designed a manifest-and-split stage: a CORB job emits `collection-id\turi` lines, a stdlib-only Python module hash-partitions URIs with crc32 (not Python's salted `hash()`) into disjoint chunks, and a streaming S3 multipart writer keeps memory bounded. Airflow dynamic task mapping runs one extract per chunk, pinned to concurrency 1 because the MarkLogic cluster, not the orchestrator, was the bottleneck. I proved gene-disjointness across 7.5M URIs with zero collisions before trusting it in prod.
**Result.** The full plants corpus wrote 57 GiB of a 125 GiB disk, and vertebrate completed as six chunks. The rate table I measured predicted real outputs within 1–3%. The design later made chunk-level recovery possible.

### Q2. Describe a production incident you handled under pressure.
**Situation.** Midway through the plants production import, documents stopped appearing while the job kept running. Investigation found 83 "orphans": S3 objects written with no corresponding MarkLogic document.
**Task.** Find the root cause, bound the damage, fix it without risking the 197,600 documents already correct, and resume.
**Action.** The cause was a transaction-semantics gap: `xdmp:save` is an immediate filesystem side effect while `xdmp:document-insert` defers to commit, so a transient S3 read error between them leaked a file. A first proposal was to skip a URI after a bad read; I rejected it because a silent skip loses valid data. Instead I implemented retry with quadratic backoff and jitter, failing loudly after three attempts, plus path-shape and missing-marker guards. I lowered the batch size from 100 to 10 to shrink the blast radius of any future leak, deliberately checked that the dangerous signature was "marker absent AND document absent" rather than misreading normal state as damage, exercised the fix in dev first, repaired the 83 orphans, and resumed.
**Result.** The import finished and verified exactly against the source collection. Throughput actually rose from 551 to 711+ tps despite ten times more transactions, which I reported plainly since I had predicted the opposite. I opened a separate ticket for the remaining read fragility so it wasn't lost.

### Q3. Give an example of finding a performance problem nobody had noticed.
**Situation.** The Spark enhance stage ran with 200 active tasks on a cluster the user asked me to check the core count for.
**Task.** Explain the gap and fix it without killing a running production job.
**Action.** I pulled the Spark stage details and found the cluster had about 1,440 vCPUs, so ~86% sat idle. Tracing the code, `choose_num_partitions` read `defaultParallelism` at startup, which returns 2 under dynamic allocation, so the logic collapsed to a constant 200 or 100. AQE doesn't help because the hot path was an RDD `groupByKey`. I documented the finding in a shared follow-ups doc so we could continue loading small taxa, then implemented tier-based partition counts (1,440 for the large tier) with a `num_partitions` override, and later scaled the count by the fraction of planned capacity actually obtained. I also measured that small-file loading was 80–87% of enhance time and that higher partition counts multiply duplicate small-file loads, so the fix was validated rather than assumed.
**Result.** Partition waves dropped to 2–3 across the fleet, and vertebrate chunks ran in about 6.5 hours instead of 8.4. I was explicit with the cost-conscious stakeholder that this was faster, not cheaper, because it used a bigger cluster for less time.

### Q4. Tell me about a time you had to make a hard call to stop something.
**Situation.** A full vertebrate production run (27.5M genes, 6 chunks of ~8.4 hours) would exceed the pipeline's single 30-hour EMR wait and lose everything at the deadline. It was also holding 39 instances / 1,376 vCPUs of a shared subnet's IP addresses that other teams needed.
**Task.** Avoid both the wasted run and the IP contention.
**Action.** I stopped the run cleanly after chunk 1 (cancelled steps, terminated the cluster, confirmed via CloudTrail), keeping the finished chunk outputs in S3 but not imported. Then I built two DAG parameters: `chunk_selection` to run only chosen chunks, and `reuse_extract_from_run` to reuse a prior run's extract, with checks on the reused run's file sizes, recorded job properties and success state. I imported chunks 0–1 as they were and ran 2, 3–4 and 5 in batches. In parallel I implemented the IP budget so no future cluster takes more than 90% of free addresses, and wrote a design ticket for per-step waits.
**Result.** 24,375,056 vertebrate documents in prod, ~13 large-cluster hours of rework avoided, and the shared subnet stayed usable. The 30-hour limit was later raised to 60 hours as a small MR once the per-step design was judged unnecessary for this cycle.

### Q5. Describe a time you had to build in resilience after a failure.
**Situation.** The vertebrate enhance cluster failed in its preparation phase: 628 of 1,022 genomes hit `S3UploadFailedError`, then 485 on retry, with the root cause truncated in logs.
**Task.** Make preparation and reads robust to transient S3 faults without masking real errors.
**Action.** I classified errors by unwrapping `__context__` and `last_exception` from s3transfer and botocore wrappers, treating transport errors and `IncompleteReadError` as retryable but `ENOSPC`/`EDQUOT`/`EROFS` and 404s as not. I added jittered backoff around per-chromosome uploads and around vendor GET/HEAD/download and chromosome-cache manifest and ranged reads, set botocore to adaptive mode with `total_max_attempts=5` (after catching that `max_attempts` means retries, not attempts), and added Spark `task.maxFailures=8` with executor exclusion. A reviewer found my download-retry test used a fake exception so it never exercised boto3's real chaining; I rewrote the test to reproduce it.
**Result.** Across 8 production runs and 14,400 partitions there were 0 enhance exceptions and every partition finished on attempt 0. Content stayed byte-identical in a 19,725-file dev A/B check.

### Q6. Tell me about a time you worked across teams to unblock something.
**Situation.** A dev validation run failed because four vendor genome files returned 403 to our pipeline role: the objects had been uploaded from another account with no owner mapping, so an ACL alone couldn't grant access. Separately, moving EMR to a less-contended subnet failed because the security-agent bootstrap couldn't reach Secrets Manager.
**Task.** Get both resolved with people outside my team, without breaking anything else.
**Action.** For the 403s I diagnosed object ownership versus ACLs, drafted a precise message for the data owner (copy-in-place or BucketOwnerEnforced), and verified the fix by rerunning. For the subnet I ran five test clusters, discovering progressively that only the S3 gateway endpoint existed, that the real bootstrap needed Secrets Manager, and finally that Falcon and Qualys agents had no return route. When the network owner turned on private DNS for the endpoint, I noticed within minutes that its security group only admitted a few groups, which would refuse every team's CORB containers VPC-wide, with a prod import starting in ten minutes. I added two CIDR-scoped TCP 443 rules, confirmed with CloudTrail, and sent him a factual update.
**Result.** QA got its vertebrate and invertebrate samples; CORB jobs in the VPC kept working; Secrets Manager now works from the new subnet in ~4 seconds. The remaining blocker (agent egress, needs a private NAT) is documented with a recommendation for the cloud team.

### Q7. Give an example of a data-quality issue you found and how you handled it.
**Situation.** QA found 47,911 P. virgatum gene IDs missing from the plants load, and separately protozoa showed dropped records and a doubled per-gene cost.
**Task.** Explain each gap, give QA a way to reprocess specific genes, and fix root causes.
**Action.** I classified all 47,911 IDs and posted both lists as Jira attachments with links. I built a targeted rerun feature accepting an S3 gene-ID list, with normalisation that strips BOMs, canonicalises leading zeros as text (xs:integer overflows past 18 digits), refuses zero and over-long IDs, and reconciles matches on the gene root because `collection-id` over-matched related genes (mouse Egfr 13649 also matched human EGFR 1956). I folded XQuery guards into consumed bindings so lazy evaluation couldn't elide them: an elided empty-file guard would have silently selected the entire collection. For protozoa I instrumented the enhance step with drop-reason classification and join diagnostics, which exposed an Ensembl assembly-key truncation.
**Result.** The plants reload included all 44,376 requested genes; protozoa lost headers fell from 3,184 to 1,245 in dev and the collection was wiped and reloaded with a URI set identical to the pre-wipe snapshot. The "other" collection was shown to have no transcripts or features at all, so a pointless prod run was skipped.

### Q8. Tell me about a time you were wrong and how you handled it.
**Situation.** Several times in this cycle my first read was wrong: I predicted lowering the import batch size would slow the job (it sped up 551 → 711 tps); I attributed a 2.5× per-gene cost gap to partition count when the metric was already partition-normalised; I nearly proposed deleting "intermediate" enhance output that was in fact live data referenced by production external binaries.
**Task.** Keep stakeholders' trust while moving fast.
**Action.** I stated each correction plainly in the same channel where I'd made the claim, with the measured number replacing the predicted one. For the live-data case I added a written rule to the team's notes that enhance output is production data, and built a snapshot-before-wipe step into the protozoa reload. I also stopped using single-page log reads and `grep -c` on multi-line events after each produced a wrong count once.
**Result.** No bad change reached prod from a wrong assumption, and the follow-ups document became the single place where "things we learned the hard way" lived for the next cycle.

### Q9. How have you communicated technical cost or efficiency work to a non-engineering stakeholder?
**Situation.** The cloud-cost owner asked for network help and the user wanted to brief him on how the pipeline work had saved money.
**Task.** Write a short, defensible briefing with no invented dollar figures.
**Action.** I limited the message to measured items: the byte-range chromosome cache that replaced whole-genome scans (one 1,499-record gene previously built ~296 GB of in-memory strings; now one ranged read per record, with a one-time 3.6-minute split of 726 genomes), the partition fix that stopped ~86% of a large cluster sitting idle, and skipping a prod run for a collection with zero producible output. I explicitly excluded the IP-budget speedup from "savings" because it was faster, not cheaper, and left cluster-hour pricing to him.
**Result.** The owner engaged on the network request and later thanked the team for catching the Secrets Manager issue before any jobs failed.

### Q10. Describe how you keep a long-running project organised.
**Situation.** Five weeks, nine collections, 13 MRs, 7 new tickets, multiple people approving at different gates, and standing constraints (data distribution must be disabled before prod writes, no large runs during the Thursday export window, free shared IPs promptly).
**Action.** I kept a living follow-ups document for deferred findings with section references, wrote handoff notes before each context reset, verified every prod load with the same four-check table (collection count vs CORB tally, parent collection total, both set differences zero, zero import error codes), drafted every Jira/Slack write for explicit approval, and kept dev deploys in mind when pushing branches since a push redeployed dev.
**Result.** At close-out every taxon ticket was Done or awaiting QA's prod approval, every pipeline ticket was closed or had a documented reason to stay open, and ~514 GiB of leftover artifacts were cleaned up after confirming nothing referenced them.

---

## 5. Caveats when using this material
- The byte-range chromosome cache (described to the cost owner) was designed and shipped in early/mid September 2026, just before this session began; it was verified and relied on here but not built here.
- Dollar savings were never computed; stick to cluster-hours, utilisation percentages and avoided reruns.
- Several outcomes were produced with an AI coding assistant doing the implementation under your direction and review. Decide how you want to represent that; the design decisions (chunking over bigger disks, retry-not-skip, concurrency 1, 1,440 partitions, IP cap, stopping vertebrate after chunk 1) were yours.
