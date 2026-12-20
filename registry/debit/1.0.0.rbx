# Unsigned subtraction stops at zero in contracts.
fn debit(balance, amount) -> u8
  ensures result == balance - amount
  example 10, 4 => 6
  example 2, 8 => 0
  return max(balance, amount) - amount
