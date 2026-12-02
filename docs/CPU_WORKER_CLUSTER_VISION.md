# CPU worker clusters: a vision

Draft: 2026-12-02. An idea catalog for future work, not a deployed fleet or purchasing plan.

## The idea

An inexpensive 2 GB Orange Pi can be an independent pair of hands: fetch a source, run a test, watch a sensor, transform a file, or check a service while the GPU rig handles model inference. Eight workers make a useful starting bundle. With 32 or 128, the interesting shift is from "a few spare computers" to a small, programmable field of observers and processors. Jobs can run simultaneously, recover from a failed board, and leave durable evidence for a human or model to interpret. Their memory remains distributed: 128 boards with 2 GB each do not act like one 256 GB computer.

This scale is real. Southampton's [64-node Lego Iridis-Pi](https://eprints.soton.ac.uk/362918/1/Raspberry_pi_iridis_lego_supercomputer_paper_cox_Jun2013.pdf) explored parallel computing. Oracle's [1,050-Pi cluster](https://cs.ucsb.edu/happenings/news/very-large-slice-pi), now at UC Santa Barbara, shows how far the concept has been taken. Alex Ellis built [Pi clusters for Kubernetes and OpenFaaS](https://www.raspberrypi.com/news/five-years-of-raspberry-pi-clusters/). Raspberry Pi documents an [eight-node PoE cluster](https://www.raspberrypi.com/tutorials/cluster-raspberry-pi-tutorial/). The excitement is in what many small machines can coordinate and observe, not a claim that they beat a large server at every calculation.

## What could the workers do?

**Build a living research library.** Give workers known journals, government portals, repositories, data catalogs, and document collections. They can fetch new material, detect revisions, extract metadata, validate links, deduplicate documents, and produce source-backed change feeds. A GPU-hosted model can then read the small set of interesting changes instead of spending tokens on mechanical collection. For a large mapping project, workers could watch county sources, download updates, check formats, and flag changed boundaries or tables for review.

**Run a distributed observatory.** Assign each worker a set of websites, APIs, services, sensors, or network paths to check over time. One could watch a local power or temperature sensor; another could check whether a public dataset changed; others could measure latency from different parts of the network. The result is a history of what changed, when, and from which viewpoint. This scales especially well when each observation is small but there are thousands of sources.

**Make a software test farm.** Split a test matrix by operating system image, dependency version, repository, feature, or input case. Workers can run unit and integration tests, build ARM packages, replay API contracts, fuzz parsers with bounded inputs, or verify that a release artifact still installs. A failure comes back with the exact input, version, logs, and worker identity. Eight boards could shorten a routine suite; dozens could keep testing continuously while code changes.

**Process large collections of small files.** Images can be tiled, resized, fingerprinted, or checked for corruption. Audio can be segmented, measured, or transcribed through an appropriate remote model. PDFs can be classified, indexed, or sent through OCR in bounded batches. Geospatial files can be validated and summarized before expensive downstream builds. Independent files are natural work units, though heavy OCR or browser automation may exceed a 2 GB board's comfortable memory.

**Explore many independent scientific possibilities.** Parameter sweeps, Monte Carlo trials, cellular automata, search over candidate configurations, and citizen-science tasks can each assign a seed or slice to a worker. The cluster returns a distribution of results rather than one answer. This is the kind of work where adding boards can directly add experiments, provided each trial fits a board and network transfers stay modest.

**Host small edge services.** Workers can serve local DNS or caching roles, collect telemetry, relay messages, maintain a small index, or expose a narrow tool on the LAN. Different boards can host different services, and replicas can keep a service available during maintenance. A cluster is also a hands-on laboratory for queues, service discovery, rolling updates, and failure recovery.

**Watch and test the network you own.** Workers can check device inventory, certificate expiry, configuration drift, exposed services, and authorized security test cases. Multiple workers can divide an approved asset list or run different safe checks, then combine evidence and remove duplicate findings. ARTEX is one example of agent-directed security work, but [CERT-EU reports](https://www.cert.europa.eu/blog/from-penetration-testing-to-cyber-threat-beware-of-artex) that its scope controls are not a hard technical boundary. Any swarm security job needs an enforced allowlist, a shared traffic budget, logs, and a stop control. More workers improve coverage and repeatability; they do not expand permission or justify overwhelming a target. The [OWASP testing guide](https://wstg.owasp.org/) is a useful catalog of test objectives.

**Add specialists to the same pool.** An FPGA-equipped node could take streaming radio/DSP, precise sensor timing, packet analysis, video preprocessing, or a purpose-built quantized classifier. [CaribouLite's Pi radio](https://github.com/cariboulabs/cariboulite) and [AMD FINN](https://xilinx.github.io/finn/) are examples of real FPGA applications. A board with an attached FPGA or an FPGA board with its own processor can be one more worker capability. The accelerator needs a design for its particular task, so the useful question is which repeated stream in this system is worth implementing in hardware.

## What changes at 8, 32, and 128?

- **8 workers:** A useful pod. Run several monitors, a sharded test suite, and a data collection pipeline at once. Learn which jobs actually benefit from independent workers.
- **32 workers:** A persistent service across four pods. Dedicate groups to source monitoring, scheduled validation, experiments, and specialist hardware. Failed workers become routine events rather than reasons to stop an entire campaign.
- **128 workers:** A small computing facility across sixteen pods. The compelling projects are continuous observatories, broad test matrices, large collections of independent experiments, and many edge locations or instruments. At this scale, power, storage, network capacity, maintenance, and the quality of the job queue matter as much as CPU count.

The strongest jobs are divisible, resumable, and cheap to move over the network. Search-engine and website rate limits still apply to the entire cluster. The next exciting proof would be an eight-worker campaign that collects or tests something useful, preserves each result, and finishes correctly even after one board disappears.
