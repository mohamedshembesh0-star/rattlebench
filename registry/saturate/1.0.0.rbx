fn saturate(a, b) -> u16
  ensures result == min(a + b, 65535)
  example 65535, 1 => 65535
  example 500, 60 => 560
  return min(a, 65535 - b) + b
