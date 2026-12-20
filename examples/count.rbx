# Count normalized words in the command-line arguments.
fn normalize(word: str) -> str:
    return lower(trim(word))

fn main():
    counts: dict[str, int] = {}
    tokens: list[str] = words(join(args(), " "))
    for token in parallel_map(tokens, normalize):
        counts[token] = get(counts, token, 0) + 1
    print(json(counts))
