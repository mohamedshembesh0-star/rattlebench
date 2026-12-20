@requires(x >= -1000000 and x <= 1000000)
@ensures(result >= 0 and result == max(x, -x))
fn magnitude(x: int) -> int:
    if x < 0:
        return -x
    return x

fn main():
    for value in args():
        print(magnitude(parse_int(value)))
