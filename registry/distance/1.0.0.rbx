fn distance(x, y) -> u32
  ensures result == max(x, y) - min(x, y)
  example 9, 2 => 7
  example 0, 4294967295 => 4294967295
  return max(x, y) - min(x, y)
