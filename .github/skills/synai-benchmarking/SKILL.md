---
name: synai-benchmarking
description: Reproducible performance benchmarking and AI model evaluation for SynAI. Use when measuring latency, resource use, database or inference efficiency, or comparing models for coding-agent tasks and routing.
---
# Benchmarking and model evaluation

The repository has no benchmark harness. Do not build a framework: write the
smallest script needed and store it where the task brief approves.

## Procedure

1. State the question, the metric, and the decision the result will inform.
2. Record the environment: commit, hardware (CPU, GPU, RAM), OS, Python version, model name, quantization and Ollama version where relevant.
3. Fix the inputs (prompts, repositories, seeds), warm up, then repeat enough runs to report median and spread.
4. Change one variable at a time. Measure the baseline before any optimization.
5. Model evaluation: score planning, implementation, repair, tool-use validity, structured-output compliance, context use, tokens and latency on fixed tasks with explicit pass criteria. Use only models already available locally unless a download is authorized.
6. Run the relevant regression tests after any optimization.

## Expected evidence

The commands, raw results, summary statistics, environment and limitations.

## Prohibited without authorization

Model downloads, paid or external APIs, host tuning, privileged profilers,
and production routing configuration changes.
