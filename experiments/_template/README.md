# <name>: <the question in one line>

- Status: `not-run` in this lab

## Question

<The situation in one or two sentences. Then the question.>

## What it shows

<The tables that the run makes.>

<The answer words, and the rule for each word. Fix them before the run.>

It does not show <the limit of the result>.

## Inputs

| Input | Content |
| --- | --- |
| <file or tool> | <source, version, SHA-256 or digest> |

## Procedure

1. <Prepare the inputs.>
2. <Run the baseline.>
3. <Run the comparison.>
4. <Check the result.>
5. <Build the tables.>

## Conditions

<The network condition of each step: N0 (connected) or N1 (isolated). See METHOD.md.>

## Results

Each run writes one folder: `results/<run-id>/`. The run ID is `<name>-<UTC time>`.

| File | Content |
| --- | --- |
| `manifest.json` | Git revision, tool versions, image digests, input checksums, isolation probes |
| `summary.json` | <The tables> |
| `report.md` | The findings and the limits |

Raw logs go into `runs/`. Git ignores that folder.
