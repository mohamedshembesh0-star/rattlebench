package main

import (
	"bufio"
	"encoding/json"
	"fmt"
	"math"
	"math/big"
	"os"
	"runtime"
	"slices"
	"strconv"
	"strings"
	"sync"
)

func main() {
	defer func() {
		if err := recover(); err != nil {
			fmt.Fprintln(os.Stderr, "runtime error:", err)
			os.Exit(1)
		}
	}()
	entry_main()
}

func require(test bool, msg string) {
	if !test {
		panic(msg)
	}
}
func must[T any](v T, err error) T {
	if err != nil {
		panic(err)
	}
	return v
}
func valueOr[K comparable, V any](m map[K]V, k K, fallback V) V {
	v, ok := m[k]
	if !ok {
		return fallback
	}
	return v
}
func lookup[K comparable, V any](m map[K]V, k K) V {
	v, ok := m[k]
	require(ok, "missing key")
	return v
}
func keys[K ~int64 | ~string, V any](m map[K]V) []K {
	a := make([]K, 0, len(m))
	for k := range m {
		a = append(a, k)
	}
	slices.Sort(a)
	return a
}
func readText(path string) string { return string(must(os.ReadFile(path))) }
func saveText(path string, text string) {
	file := must(os.OpenFile(path, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600))
	defer file.Close()
	must(file.WriteString(text))
}
func stdinLines() []string {
	a := []string{}
	s := bufio.NewScanner(os.Stdin)
	s.Buffer(make([]byte, 4096), 16<<20)
	for s.Scan() {
		a = append(a, s.Text())
	}
	if s.Err() != nil {
		panic(s.Err())
	}
	return a
}
func fromJSON[T any](text string) T {
	var out T
	if err := json.Unmarshal([]byte(text), &out); err != nil {
		panic(err)
	}
	return out
}
func toJSON(v any) string   { return string(must(json.Marshal(v))) }
func number(s string) int64 { return must(strconv.ParseInt(s, 10, 64)) }
func echo(v ...any)         { fmt.Println(v...) }
func asText(v any) string   { return fmt.Sprint(v) }
func checkedAdd(a, b int64) int64 {
	c := a + b
	require(!((b > 0 && c < a) || (b < 0 && c > a)), "integer addition overflow")
	return c
}
func checkedSub(a, b int64) int64 {
	c := a - b
	require(!((b > 0 && c > a) || (b < 0 && c < a)), "integer subtraction overflow")
	return c
}
func checkedMul(a, b int64) int64 {
	c := a * b
	require(a == 0 || (c/a == b && !(a == -1 && b == math.MinInt64)), "integer multiplication overflow")
	return c
}
func checkedDiv(a, b int64) int64 {
	require(b != 0, "division by zero")
	require(!(a == math.MinInt64 && b == -1), "division overflow")
	return a / b
}
func checkedMod(a, b int64) int64        { require(b != 0, "modulo by zero"); return a % b }
func split(s, sep string) []string       { return strings.Split(s, sep) }
func join(a []string, sep string) string { return strings.Join(a, sep) }
func trim(s string) string               { return strings.TrimSpace(s) }
func words(s string) []string            { return strings.Fields(s) }
func lower(s string) string              { return strings.ToLower(s) }
func upper(s string) string              { return strings.ToUpper(s) }
func has(s, sub string) bool             { return strings.Contains(s, sub) }
func chars(s string) []string            { return strings.Split(s, "") }
func sortedCopy[T int64 | string | float64](a []T) []T {
	b := slices.Clone(a)
	slices.Sort(b)
	return b
}
func parallel[A int64 | string | float64 | bool, B int64 | string | float64 | bool](items []A, f func(A) B) []B {
	out := make([]B, len(items))
	jobs := make(chan int)
	failures := make([]any, len(items))
	var wg sync.WaitGroup
	for i := 0; i < min(runtime.GOMAXPROCS(0), len(items), 64); i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for index := range jobs {
				func() { defer func() { failures[index] = recover() }(); out[index] = f(items[index]) }()
			}
		}()
	}
	for i := range items {
		jobs <- i
	}
	close(jobs)
	wg.Wait()
	for _, err := range failures {
		if err != nil {
			panic(err)
		}
	}
	return out
}

// Scalar preconditions operate on mathematical naturals, including intermediate values.
func nat(x int64) *big.Int          { return big.NewInt(x) }
func natAdd(a, b *big.Int) *big.Int { return new(big.Int).Add(a, b) }
func natMul(a, b *big.Int) *big.Int { return new(big.Int).Mul(a, b) }
func natSub(a, b *big.Int) *big.Int { return natMax(new(big.Int).Sub(a, b), nat(0)) }
func natMin(a, b *big.Int) *big.Int {
	if a.Cmp(b) < 0 {
		return a
	}
	return b
}
func natMax(a, b *big.Int) *big.Int {
	if a.Cmp(b) > 0 {
		return a
	}
	return b
}

type outcome[T any] struct {
	item T
	err  error
}

func (r outcome[T]) get() T {
	if r.err != nil {
		panic(r.err)
	}
	return r.item
}
func (r outcome[T]) message() string {
	if r.err == nil {
		return ""
	}
	return r.err.Error()
}
func attemptRead(path string) outcome[string] {
	bytes, err := os.ReadFile(path)
	return outcome[string]{string(bytes), err}
}
func attemptInt(text string) outcome[int64] {
	n, err := strconv.ParseInt(text, 10, 64)
	return outcome[int64]{n, err}
}
