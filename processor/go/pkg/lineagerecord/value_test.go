// SPDX-License-Identifier: Apache-2.0

package lineagerecord

import (
	"math"
	"testing"
)

// Expected strings are Python's json.dumps output for the same values.
func TestFormatFloatMatchesPythonRepr(t *testing.T) {
	tenth, fifth := 0.1, 0.2 // variables, so the sum is computed in float64
	cases := []struct {
		in   float64
		want string
	}{
		{0, "0.0"}, {math.Copysign(0, -1), "-0.0"}, {1, "1.0"}, {0.7, "0.7"}, {100, "100.0"},
		{1e16, "1e+16"}, {1e15, "1000000000000000.0"}, {123456789012345678, "1.2345678901234568e+17"},
		{1e-4, "0.0001"}, {1e-5, "1e-05"}, {1.5e-7, "1.5e-07"}, {2.5e300, "2.5e+300"},
		{5e-324, "5e-324"}, {tenth + fifth, "0.30000000000000004"}, {1234.5678, "1234.5678"},
		{-1e22, "-1e+22"}, {math.Inf(1), "Infinity"}, {math.Inf(-1), "-Infinity"}, {math.NaN(), "NaN"},
	}
	for _, c := range cases {
		if got := FormatFloat(c.in); got != c.want {
			t.Errorf("FormatFloat(%v) = %q, want %q", c.in, got, c.want)
		}
	}
}

func TestCanonicalStringEscapingMatchesPython(t *testing.T) {
	in := "a\"b\\c\x00\x1f\x7f é\U0001F600\b\f\t\r\n"
	want := "\"a\\\"b\\\\c\\u0000\\u001f\x7f é\U0001F600\\b\\f\\t\\r\\n\""
	got, err := Canonical(in)
	if err != nil {
		t.Fatal(err)
	}
	if string(got) != want {
		t.Errorf("Canonical(%q) = %q, want %q", in, got, want)
	}
	if _, err := Canonical("\xff"); err == nil {
		t.Error("invalid UTF-8 was serialised")
	}
}

func TestDecodeJSONKeepsPythonNumberTypesAndLastDuplicate(t *testing.T) {
	v, err := DecodeJSON(`{"b":1,"a":[1.0,-0,1E2,12345678901234567890123,-0.0],"b":2}`)
	if err != nil {
		t.Fatal(err)
	}
	got, err := Canonical(v)
	if err != nil {
		t.Fatal(err)
	}
	if want := `{"a":[1.0,0,100.0,12345678901234567890123,-0.0],"b":2}`; string(got) != want {
		t.Errorf("got %s, want %s", got, want)
	}
	for _, bad := range []string{``, `{"a":1} x`, `NaN`, `[1,]`} {
		if _, err := DecodeJSON(bad); err == nil {
			t.Errorf("DecodeJSON(%q) succeeded", bad)
		}
	}
}

func TestPyEqual(t *testing.T) {
	eq := [][2]any{
		{true, Int("1")}, {Int("1"), 1.0}, {false, 0.0}, {"x", "x"}, {math.Inf(1), math.Inf(1)},
		{[]any{Int("1"), "a"}, []any{1.0, "a"}}, {map[string]any{"k": true}, map[string]any{"k": Int("1")}},
		{nil, nil},
	}
	ne := [][2]any{
		{"1", Int("1")}, {math.NaN(), math.NaN()}, {Int("2"), 2.5}, {[]any{"a"}, []any{"a", "b"}},
		{nil, false}, {map[string]any{"k": 1.0}, map[string]any{"j": 1.0}},
	}
	for _, c := range eq {
		if !pyEqual(c[0], c[1]) {
			t.Errorf("pyEqual(%#v, %#v) = false", c[0], c[1])
		}
	}
	for _, c := range ne {
		if pyEqual(c[0], c[1]) {
			t.Errorf("pyEqual(%#v, %#v) = true", c[0], c[1])
		}
	}
}
