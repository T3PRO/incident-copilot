# incident-copilot

Something broke at 09:30. You have 50,000 log lines. **What changed?**

incident-copilot groups similar lines, compares the time before with the time after, and shows the
differences in order of time:

```
$ incident examples/shop.log

1. 09:30:00 INFO  [payments] config loaded pool_size=<n> timeout=5s
      (4 times before, only once during the incident; pool_size=2, but always pool_size=20 before)
2. 09:30:30 ERROR [web] POST /order 500 in <n>ms host=web-<n> (new, 250 times)
3. 09:30:32 ERROR [orders] order <n> failed: upstream error (new, 125 times)
4. 09:31:00 ERROR [payments] timeout waiting for a free connection (new, 150 times)
```

(Lines wrapped for this page.) The cause is line 1: one harmless looking INFO line, before 525
errors. A search for "ERROR" would never show it.

## Try it

```bash
uv sync
uv run incident examples/shop.log                       # finds the start time by itself
kubectl logs deploy/shop | uv run incident --start 2027-03-01T09:30
uv run incident app.log --event "2027-03-01T09:28=deploy of 4.8.0"
```

It reads JSON logs and text logs that start with a time. Stack traces stay with their line.

## What it notices

| Kind | Example |
|---|---|
| **New** lines | `KeyError: 'voucher'` |
| **More** or **less** than normal | timeouts, 4 before and 200 now |
| Lines that **stopped** | the price update did not run any more |
| **Values** that stand out | `node=cache-2 in 95% of these lines (33% before)` |
| **Changed** values | `pool_size=2, but always pool_size=20 before` |

"More" is not a fixed limit like "twice as many". It asks how surprising the number is: 4 instead of
2 is normal, 400 instead of 200 is not.

## Is it any good?

I wrote 12 incidents in an invented shop, 10 variants of each, with normal errors in the background.
The true cause is known. How high is it in the list?

| | First place | First three |
|---|---|---|
| incident-copilot | 20 of 120 | **94 of 120** |
| Habit 1: look at the most frequent error | 0 | 29 |
| Habit 2: look at the first error | **34** | 49 |

The first place often goes to the loudest symptom. So the output shows the ten best findings
**in order of time**, and does not claim that number one is the cause.

- The start time was found within 3 minutes in 110 of 120 cases. In the other 10, a job stopped, and
  the first errors really came six minutes later.
- In logs where nothing changes, 1 of 70 patterns is shown by chance.
- One kind of finding exists because of this test: the "smaller pool" case was invisible until I added
  changed values. So these 12 cases are not a neutral exam. Your logs are.

## Let a model write the summary

```bash
uv run incident examples/shop.log --summary ollama      # local, with qwen3.5:4b
```

The model gets the numbered findings and not the log lines. Each sentence must name its evidence, and
code checks it: the evidence must exist, and every number in the sentence must be in it. Sentences
that fail are shown under "Removed", with the reason.

**How good is the local model?** I let it explain the 12 incidents. In 8, it named the cause and gave the right
line as evidence. The other four:

- *Job stopped:* the right cause, but the evidence was a line with a result of it.
- *Out of memory:* it named the memory warning before the crash, and not the crash.
- *Name resolution:* the cause was removed, because the model gave no evidence for it.
- *Flood from one client:* wrong. It guessed "a change in traffic patterns or configuration".

One summary takes 45 to 80 seconds on a laptop without a GPU.

The check finds missing evidence and invented numbers, and nothing else. It removed 1 of 54 sentences. It
does not notice a wrong conclusion with correct numbers, so read the evidence below each sentence.

`--summary claude` uses the Claude API. I have not measured it here.

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

## Private data

- Without `--summary`, nothing leaves the program.
- Email addresses are always masked. **Other personal data is not**, for example names or a customer
  number that is the same in every line. Check your logs before you send findings to a hosted model.
- Log lines can contain instructions for the model. It has no tools, and its sentences are checked,
  but do not trust a summary more than the evidence below it.

## Limits

- It finds what changed in the **logs**. If the cause left no line, it is not there.
- Something that comes first is not always the cause.
- Patterns must have the same number of words. A line with a list of changing length becomes several
  patterns.
- Everything is in memory. 5,000 lines take about 0.3 seconds, but it is not made for 100 GB.

The grouping follows the idea of [Drain](https://ieeexplore.ieee.org/document/8029742) (He et al.,
2017).

## Development

```bash
uv run pytest
uv run python evals/run.py                    # the table above, some seconds
uv run python evals/run.py --model ollama     # the summaries, about 10 minutes
```

35 tests, `mypy --strict`. MIT license.
