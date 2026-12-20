fn clamp(value, low, high) -> u32
  requires low <= high
  ensures result == min(max(value, low), high)
  example 3, 5, 15 => 5
  example 20, 5, 15 => 15
  return min(max(value, low), high)
