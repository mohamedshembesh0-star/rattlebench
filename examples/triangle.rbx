@requires(n >= 0 and n <= 1000000)
@ensures(result * 2 == n * (n + 1))
fn triangular(n: int) -> int:
    i: int = 0
    acc: int = 0
    while i < n:
        invariant(i >= 0 and i <= n and acc >= 0 and acc <= 1000000000000 and acc * 2 == i * (i + 1))
        decreases(n - i)
        i = i + 1
        acc = acc + i
    return acc

fn main():
    for value in args():
        print(triangular(parse_int(value)))
