import debit

struct Entry:
    label: str
    balance: int
    amount: int

fn main():
    rows: list[Entry] = decode(list[Entry], read(args()[0]))
    totals: dict[str, int] = {}
    for row in rows:
        totals[row.label] = get(totals, row.label, 0) + debit.debit(row.balance, row.amount)
    print(json(totals))
