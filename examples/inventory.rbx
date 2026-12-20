import debit

struct Item:
    name: str
    remaining: int

fn total(items: list[Item]) -> int:
    result: int = 0
    for item in items:
        result += item.remaining
    return result

fn main():
    items: list[Item] = [Item("tea", debit.debit(10, 4)), Item("coffee", debit.debit(2, 8))]
    assert total(items) == 6
    print(json(items))
