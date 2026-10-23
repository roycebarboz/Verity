# 13: Prompt v1 vs v2 experiments

**What to build:** A quality owner can compare two prompt versions on the eval set against the deployed system and promote the winner by hand.

**Blocked by:** 08, 09, 11, 12

**Status:** ready-for-agent

- [ ] The 30 eval cases are converted to a Datadog Experiments dataset: a first Customer message, the expected specialists, the expected source docs, and the expected outcome (answered, escalated or blocked)
- [ ] Prompt files carry versions in the repo, and provisioning publishes v1 and v2 to the Config bundle
- [ ] An experiment runner sends each case to the deployed Harness once per prompt version and scores routing, sources, outcome and grounding
- [ ] Promotion of a winning version to the Harness is a documented manual step
- [ ] Failed and slow production Conversations can be added to the dataset
- [ ] The runner is skipped cleanly when the Experiments flag is off
