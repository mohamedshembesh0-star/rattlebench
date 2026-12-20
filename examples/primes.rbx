fn prime(n: int) -> bool:
    if n < 2:
        return False
    i: int = 2
    while i <= n / i:
        if n % i == 0:
            return False
        i += 1
    return True

fn main():
    values: list[int] = []
    for i in range(2, parse_int(args()[0])):
        values = append(values, i)
    flags: list[bool] = parallel_map(values, prime)
    for k in range(len(values)):
        if flags[k]:
            print(values[k])
