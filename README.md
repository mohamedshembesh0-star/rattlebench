# Rattlebench

[![Tests](https://github.com/mohamedshembesh0-star/rattlebench/actions/workflows/test.yml/badge.svg)](https://github.com/mohamedshembesh0-star/rattlebench/actions/workflows/test.yml)

Find a counterexample, repair a small unsigned function under a fixed contract, and export the candidate to Rattle, C or WebAssembly. Review existing Rattle source trees and track local package assumptions. Independent MIT-licensed research software, unaffiliated with Anthropic.

## First run

Python 3.11 or later. From a checkout, use a virtual environment and run these commands.

```sh
python -m pip install .
rattlebench check examples/subtract.json
```

The check intentionally fails. Debiting 1 from a balance of 0 underflows. The contract uses natural subtraction, which stops at zero. Ask the synthesizer for a different implementation and check it.

```sh
rattlebench repair examples/subtract.json -o fixed.json
rattlebench check fixed.json
rattlebench emit fixed.json -o crate
```

The replacement computes `max(balance, amount) - amount`. It keeps all fields except the body unchanged. The solver searches for violating inputs over the full declared domain. An inconclusive solver response stops the operation.

## Limits

This is an experimental expression language and static review tool. Solver results apply to the model. The translation, generated binaries, package metadata and underlying tools remain trusted or unchecked. Use only on trusted local projects. Never treat a successful scan as proof of a program. See [Rattle's threat model](https://github.com/anthropics/rattle/blob/main/rattle/docs/THREAT_MODEL.md).
