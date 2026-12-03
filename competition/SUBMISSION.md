# Submission

<!-- One page at most. This file says in words what submission.yaml says in fields, so keep the two in step:
update this file in the same commit as the manifest, and state no number here that the manifest does not hold. -->

## Track

- Track: ft-hf
- Model: Qwen/Qwen3-4B-Instruct-2507
- Category (optimization tracks): not applicable
- Reference row (optimization tracks): not applicable
- Best-use tracks: none
- Team lead: @ofirkris
- Branch of the public fork that holds the final code: work

## What changed and why

A help-desk agent gets a page of written rules and tools that carry out anything they are told. We post-trained Qwen3-4B with Halo SFT (LoRA) so that it reads the page it is given, looks up the records that decide a request, makes only the allowed changes and ends with a line that says what was done. The training rows come from a generator in `competition/entry` (16 themed desks whose rules pages draw their conditions per episode, played by a scripted agent that copies each rule sentence from the page before checking it), plus keep rows with the base model's own answers to everyday instructions. Nothing in Halo itself is changed; the entry adds the data code, the eval and the training config under `competition/entry`. The untrained model with the plain rules page mostly does not act; the tuned model does, on a desk it never saw.

## Result

Task success on the gym desk (final data equals gold and the outcome line is right), a desk with no training rows that no model was run on before the final measurement: 18.2 percent for the base model, 58.6 percent for the tuned model. 108 tasks, task seed 501, 3 repeats (sampling seeds 0, 1 and 2), temperature 0.7, plain rules page, one B200, training seed 42.

- Gym desk, base with a guidance text and one reminder against tuned with the plain page, 3 seeds: 37.7 and 58.6
- Four held-out desk themes, 216 tasks, 1 seed, same comparison: 47.2 and 99.1
- Library desk, 216 tasks, 1 seed, same comparison: 53.7 and 91.2
- Held-out themes with rule kinds no training row shows, 216 tasks, 1 seed, same comparison: 68.5 and 78.2
- General check, math: 91.0 and 92.5; reply form: 95.0 and 94.2; single tool calls: 84.5 and 81.9

## How to reproduce

```bash
python competition/entry/run_desk2.py --model Qwen/Qwen3-4B-Instruct-2507 --revision cdbee75f17c01a7cc42f958dc650907174af0554 --adapter kriss/qwen3-4b-helpdesk-rules-lora --desk gym --n 108 --conditions plain --out /tmp/desk_eval --seeds 0
```

One GPU, measured on a B200, about 6 minutes. Drop `--adapter` for the base model.

## What it builds on

Nothing.

## Limits

New bookings on the gym desk mostly fail: the model does not retry a lookup under a shorter name. Rule kinds it never trained on improve only a little (68.5 to 78.2). Single tool calls outside the desk drop from 84.5 to 81.9. All desks come from our own generator, requests are single messages, the further points are one sampling seed and everything is one training seed.

## Acknowledgment

<!-- Filled once per participant, after reading the Competition Terms and the README of this branch. -->

- Rules read and accepted by: @ofirkris, 2026-12-03
