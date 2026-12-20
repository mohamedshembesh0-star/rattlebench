#!/usr/bin/env bash
set -euo pipefail
root=$PWD/upstream
test -x "$root/rattle/build/rattle"
command -v bazel
rattlebench repair examples/debit.rt --engine bazel --upstream "$root" -o debit-fixed.rt
rattlebench verify debit-fixed.rt --engine bazel --upstream "$root"
rattlebench emit debit-fixed.rt --upstream "$root" -o smoke
cd smoke
sed -i 's/rattle_library/rattle_binary/g' BUILD.bazel
mv src/{lib,main}.rt
cat >> src/main.rt <<'RT'

#[total]
fn main() -> u8
    ensures { result ≡ 6 }
{
    debit(10, 4)
}
RT
bazel build --jobs=3 //:generated
status=0
bazel-bin/generated || status=$?
test "$status" = 6
sed -i 's/result ≡ 6/result ≡ 7/' src/main.rt
if bazel build --jobs=3 //:generated > negative.log 2>&1; then
  echo 'Invalid postcondition passed' >&2
  exit 1
fi
cat negative.log
grep -Ei 'open goal|proof|obligation|returns-clause' negative.log
