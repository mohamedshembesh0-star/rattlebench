# RBX applications

An RBX application consists of adjacent UTF-8 modules. The entry file defines `fn main():`. An import names a sibling file, so `import debit` loads `debit.rbx`. Names are qualified, declarations may refer to later functions, and cycles are rejected. There is no implicit remote module loading. Use only trusted source trees. Native programs can read files, write new files and consume arbitrary resources.

## First project

Install Python 3.11+, Go 1.22+ and Rattlebench. In an empty directory run `rattlebench fetch debit@1.0.0`. Save this as `app.rbx`.

```text
import debit

fn main():
    for item in args():
        n: Result[int] = try_int(item)
        if ok(n):
            print(debit.debit(10, value(n)))
        else:
            print(error(n))
```

```sh
rattlebench check app.rbx
rattlebench run app.rbx 3 12
rattlebench build app.rbx -o app
rattlebench build app.rbx --target linux/arm64 -o app-linux-arm64
```

The example prints 7 and 0. Passing 300 fails the imported module's byte range check. The two build commands produce standalone binaries with no Python runtime dependency. Supported native targets combine linux, darwin or windows with amd64 or arm64. Use an .exe filename on Windows.

## Language

Use indentation for blocks and # for comments. The frontend reuses Python's expression grammar, accepts a restricted set of syntax trees, emits Go, and invokes the host Go toolchain. It never evaluates source in Python. Errors can include Go type names and generated identifiers. Native code uses Go's garbage collector and runtime.

| Feature | Syntax and behavior |
| --- | --- |
| Types | `int` is checked signed 64-bit, `float` is binary64, `bool` uses True and False, `str` is UTF-8 text. Omit a return type for a procedure. |
| Variables | `count: int = 0` declares a local. Use assignment or `count += 1` to change it. Shadowing is unsupported. |
| Arithmetic | +, -, *, /, %, min, max and sqrt. Integer division truncates toward zero. Integer overflow and division by zero abort with an error. Use `float(x)` for a floating-point conversion. |
| Decisions | if, elif, else, and, or, not, comparisons and assertions. Use parentheses for mixed boolean and arithmetic expressions. |
| Iteration | while, for over a list, range(stop) or range(start, stop), break and continue. Stops are exclusive. |
| Records | `struct` with indented named fields. Construct in declaration order. Access fields with a dot. Records copy by value, including any references they contain. |
| Collections | `list[T]` and `dict[K,V]`. Dictionary keys are strings or integers. Annotate empty lists and dictionary literals. Maps and list storage can be shared. Indexes start at 0. Missing keys and out-of-bounds indices fail. |
| Functions | Positional parameters with mandatory types, optional return type, recursive calls, module imports. No closures or implicit numeric conversions. |

## Library

- `args()` returns a copy of command-line arguments. `lines()` reads standard input into a list, with a 16 MiB per-line limit. `print(...)` writes a line.
- `read(path)` reads a file. `save(path, contents)` creates a new file exclusively. Use `try_read(path)` or `try_int(text)` to return a Result. Test `ok(r)` before `value(r)`. An unsuccessful Result carries `error(r)`.
- `words(s)`, `trim(s)`, `upper(s)`, `lower(s)`, `split(text, sep)`, `join(items, sep)`, `contains(s, sub)` and `chars(s)` operate on strings. `len(s)` counts bytes. Use `len(chars(s))` for Unicode code points.
- `len(items)`, `append(items, value)`, `sorted(items)`, `get(map, key, fallback)` and `keys(map)` work with collections. Reassign the list returned by append. Keys are sorted.
- `json(value)` encodes a value. `decode(list[Item], text)` decodes JSON using the supplied type. It follows Go JSON semantics including zero values for omitted record fields. Validate input separately. `parse_int(s)` parses decimal text or fails. `text(value)` formats a value.
- `parallel_map(items, function)` runs a named scalar function across a list using at most 64 workers, preserving the input order in the result. Failures are reported in input order after workers finish. Side effects can occur out of order. Use pure functions. The compiler does not prove race freedom.

See [word counts](../examples/count.rbx), [records and JSON](../examples/ledger.rbx), [concurrent primes](../examples/primes.rbx), and [importing a checked scalar](../examples/inventory.rbx).

## What the checker establishes

`check` compiles the entire application without executing it. Each imported unsigned scalar must pass the model checker. Calls enforce parameter widths and preconditions at runtime. Unsigned scalar contracts use natural subtraction. Signed application arithmetic uses signed subtraction.

Signed functions can opt in to symbolic checking.

```text
@requires(x >= -1000000 and x <= 1000000)
@ensures(result >= 0 and result == max(x, -x))
fn magnitude(x: int) -> int:
    if x < 0:
        return -x
    return x
```

The checker asks Z3 for counterexamples to each arithmetic bound, assertion and return condition along the modeled paths. It checks the precondition for satisfiability and emits a runtime guard at function entry. Postconditions refer to the original arguments. The checker enforces the stated predicates, which can still underspecify the intended behavior. Timeouts fail closed.

Checked functions have signed integer parameters and return type. Their supported terms include addition, subtraction, multiplication, min, max, comparisons and boolean logic. They can assign locals and branch. A checked while loop starts with `invariant(condition)` and `decreases(integer)` followed by simple assignments to existing integers. These two annotations are removed after the checker establishes entry, preservation, nonnegative rank on continuing iterations and strict decrease. It assumes the invariant and negated loop guard on exit. A failing proof can describe an abstract loop state allowed by the invariant that actual runs never reach. Strengthen the invariant in that case. See [the triangular sum](../examples/triangle.rbx).

The contract checker limits path exploration to 256 branches and 512 obligations per function, with a four-second timeout per solver call. Checked functions reject unsupported operations. General loops, recursive calls, collections, I/O and worker scheduling are outside this model. Native artifacts are never reported as formally verified. The Go backend and the independent Rattle compiler integration are separate paths.
