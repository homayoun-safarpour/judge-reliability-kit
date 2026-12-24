# Use it with Inspect

[Inspect](https://inspect.aisi.org.uk) can grade each answer with several model graders. When they disagree, this command shows where to look first: the grading instructions, the sample, or one of the graders. It reads the log after the run and calls no model.

## 1. List each grader twice

```python
scorer=[
    model_graded_qa(model="openai/gpt-6-luna"),
    model_graded_qa(model="openai/gpt-6-luna"),
    model_graded_qa(model="google/gemini-2.5-pro"),
    model_graded_qa(model="google/gemini-2.5-pro"),
]
```

The second pass is what separates the causes. A grader that changes its own grade on the same answer points to an unclear sample. Graders that each repeat their grade, and still differ, point to unclear instructions.

## 2. Read the log

```bash
inspect log dump logs/my-run.eval > log.json
judge-reliability-kit from-inspect log.json -o ratings.json
judge-reliability-kit report ratings.json
```

`from-inspect` takes scorers with the same name and the same written arguments as one judge, and prints the judges it found. Write the arguments the same way both times. If your task differs, name the scores yourself: `--judge gpt=score_a,score_b --judge gemini=score_c,score_d`.

## What it does with your log

- **Epochs are not repeats of a judge.** Each epoch holds a new answer from the model you test, so each sample and epoch is an item of its own.
- **Samples without a grade from every pass are left out.** The command and the report say how many, and `ratings.json` lists each one with the reason.
- **Scorers that are used once are not read.** The command names them.
- **A list of models in one scorer counts as one judge.** `model_graded_qa(model=[...])` stores one grade per sample, by majority, and this command does not read the votes behind it. To compare the models, list them separately.

## Limits

- Listing each grader twice doubles the cost of grading.
- With caching on, or at temperature 0, the second pass can repeat the first by design. Self-consistency then says little.
- Stable graders that differ can also mean that one of them misreads clear instructions. Read some of the contested samples before you rewrite anything.
- Agreement does not show that the grades are correct. For that you need human labels.
