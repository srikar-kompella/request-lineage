// SPDX-License-Identifier: Apache-2.0

package lineagerecord // import "github.com/srikar-kompella/request-lineage/processor/go/pkg/lineagerecord"

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"math/big"
	"sort"
	"strconv"
	"strings"
	"unicode/utf8"
)

// The value model mirrors the reference implementation's decoded JSON values so that
// the canonical serialisation is byte-identical to Python's
// json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=False).
//
// A value is one of: nil, bool, string, Int, float64, []any, map[string]any.
// Integers and floats are distinct types because Python keeps them distinct:
// 1 serialises as "1" and 1.0 as "1.0".

// Int is an integer of arbitrary size held as its canonical decimal text.
type Int string

// IntOf returns the Int for n.
func IntOf(n int64) Int { return Int(strconv.FormatInt(n, 10)) }

// Int64 returns the value as an int64 and whether it fits.
func (i Int) Int64() (int64, bool) {
	n, err := strconv.ParseInt(string(i), 10, 64)
	return n, err == nil
}

// DecodeJSON parses one JSON document with the semantics of Python's json.loads:
// numbers containing '.', 'e' or 'E' are floats, every other number is an integer of
// any size, and a repeated object key keeps its last value.
func DecodeJSON(text string) (any, error) {
	dec := json.NewDecoder(strings.NewReader(text))
	dec.UseNumber()
	var v any
	if err := dec.Decode(&v); err != nil {
		return nil, fmt.Errorf("invalid JSON: %w", err)
	}
	if _, err := dec.Token(); !errors.Is(err, io.EOF) {
		return nil, errors.New("invalid JSON: extra data after the document")
	}
	return fromStd(v)
}

func fromStd(v any) (any, error) {
	switch t := v.(type) {
	case nil, bool, string:
		return t, nil
	case json.Number:
		s := string(t)
		if strings.ContainsAny(s, ".eE") {
			f, err := strconv.ParseFloat(s, 64)
			if err != nil && !errors.Is(err, strconv.ErrRange) {
				return nil, err
			}
			return f, nil
		}
		n, ok := new(big.Int).SetString(s, 10)
		if !ok {
			return nil, fmt.Errorf("invalid integer %q", s)
		}
		return Int(n.String()), nil
	case []any:
		out := make([]any, len(t))
		for i, x := range t {
			y, err := fromStd(x)
			if err != nil {
				return nil, err
			}
			out[i] = y
		}
		return out, nil
	case map[string]any:
		out := make(map[string]any, len(t))
		for k, x := range t {
			y, err := fromStd(x)
			if err != nil {
				return nil, err
			}
			out[k] = y
		}
		return out, nil
	}
	return nil, fmt.Errorf("unexpected JSON value of type %T", v)
}

// Canonical returns the canonical JSON serialisation of v: sorted keys, no
// insignificant whitespace, UTF-8, non-ASCII characters kept literally.
func Canonical(v any) ([]byte, error) {
	var b bytes.Buffer
	if err := appendCanonical(&b, v); err != nil {
		return nil, err
	}
	return b.Bytes(), nil
}

func appendCanonical(b *bytes.Buffer, v any) error {
	switch t := v.(type) {
	case nil:
		b.WriteString("null")
	case bool:
		if t {
			b.WriteString("true")
		} else {
			b.WriteString("false")
		}
	case string:
		return appendString(b, t)
	case Int:
		b.WriteString(string(t))
	case float64:
		b.WriteString(FormatFloat(t))
	case []any:
		b.WriteByte('[')
		for i, x := range t {
			if i > 0 {
				b.WriteByte(',')
			}
			if err := appendCanonical(b, x); err != nil {
				return err
			}
		}
		b.WriteByte(']')
	case map[string]any:
		keys := make([]string, 0, len(t))
		for k := range t {
			keys = append(keys, k)
		}
		// Byte order of UTF-8 strings equals code point order, which is Python's
		// order for str keys.
		sort.Strings(keys)
		b.WriteByte('{')
		for i, k := range keys {
			if i > 0 {
				b.WriteByte(',')
			}
			if err := appendString(b, k); err != nil {
				return err
			}
			b.WriteByte(':')
			if err := appendCanonical(b, t[k]); err != nil {
				return err
			}
		}
		b.WriteByte('}')
	default:
		return fmt.Errorf("cannot serialise value of type %T", v)
	}
	return nil
}

const hexDigits = "0123456789abcdef"

// appendString escapes exactly what Python's encoder escapes with ensure_ascii=False:
// the quote, the backslash and the C0 control characters. Everything else, including
// U+007F, U+2028 and U+2029, is written as UTF-8.
func appendString(b *bytes.Buffer, s string) error {
	if !utf8.ValidString(s) {
		// Python would fail to encode such a string to UTF-8 as well.
		return errors.New("string is not valid UTF-8")
	}
	b.WriteByte('"')
	start := 0
	for i := 0; i < len(s); i++ {
		c := s[i]
		if c >= 0x20 && c != '"' && c != '\\' {
			continue
		}
		b.WriteString(s[start:i])
		switch c {
		case '"':
			b.WriteString(`\"`)
		case '\\':
			b.WriteString(`\\`)
		case '\n':
			b.WriteString(`\n`)
		case '\r':
			b.WriteString(`\r`)
		case '\t':
			b.WriteString(`\t`)
		case '\b':
			b.WriteString(`\b`)
		case '\f':
			b.WriteString(`\f`)
		default:
			b.WriteString(`\u00`)
			b.WriteByte(hexDigits[c>>4])
			b.WriteByte(hexDigits[c&0xf])
		}
		start = i + 1
	}
	b.WriteString(s[start:])
	b.WriteByte('"')
	return nil
}

// FormatFloat formats f as Python's repr(float) does, which is what json.dumps
// writes: the shortest digit string that round-trips, in positional notation when
// the decimal exponent is in [-4, 16), otherwise in exponent notation with at
// least two exponent digits. Non-finite values use json.dumps' spellings.
func FormatFloat(f float64) string {
	switch {
	case math.IsNaN(f):
		return "NaN"
	case math.IsInf(f, 1):
		return "Infinity"
	case math.IsInf(f, -1):
		return "-Infinity"
	}
	sign := ""
	if math.Signbit(f) {
		sign = "-"
		f = -f
	}
	if f == 0 {
		return sign + "0.0"
	}
	e := strconv.FormatFloat(f, 'e', -1, 64) // d[.ddd]e±XX
	mant, exp, _ := strings.Cut(e, "e")
	digits := strings.Replace(mant, ".", "", 1)
	x, _ := strconv.Atoi(exp)
	decpt := x + 1 // value = 0.digits x 10^decpt
	if decpt <= -4 || decpt > 16 {
		m := digits[:1]
		if len(digits) > 1 {
			m += "." + digits[1:]
		}
		es := "+"
		if x < 0 {
			es = "-"
			x = -x
		}
		xs := strconv.Itoa(x)
		if len(xs) < 2 {
			xs = "0" + xs
		}
		return sign + m + "e" + es + xs
	}
	switch {
	case decpt <= 0:
		return sign + "0." + strings.Repeat("0", -decpt) + digits
	case decpt >= len(digits):
		return sign + digits + strings.Repeat("0", decpt-len(digits)) + ".0"
	default:
		return sign + digits[:decpt] + "." + digits[decpt:]
	}
}

// deepCopy returns a copy of v that shares no list or map with it.
func deepCopy(v any) any {
	switch t := v.(type) {
	case []any:
		out := make([]any, len(t))
		for i, x := range t {
			out[i] = deepCopy(x)
		}
		return out
	case map[string]any:
		out := make(map[string]any, len(t))
		for k, x := range t {
			out[k] = deepCopy(x)
		}
		return out
	}
	return v
}

// pyEqual reports whether a == b under Python's rules for the decoded values:
// bool, int and float compare by numeric value; lists and dicts compare element-wise.
func pyEqual(a, b any) bool {
	if fa, ok := a.(float64); ok {
		if fb, ok := b.(float64); ok {
			return fa == fb
		}
	}
	if ra, ok := numeric(a); ok {
		rb, ok := numeric(b)
		return ok && ra != nil && rb != nil && ra.Cmp(rb) == 0
	}
	switch x := a.(type) {
	case nil:
		return b == nil
	case string:
		y, ok := b.(string)
		return ok && x == y
	case []any:
		y, ok := b.([]any)
		if !ok || len(x) != len(y) {
			return false
		}
		for i := range x {
			if !pyEqual(x[i], y[i]) {
				return false
			}
		}
		return true
	case map[string]any:
		y, ok := b.(map[string]any)
		if !ok || len(x) != len(y) {
			return false
		}
		for k, xv := range x {
			yv, ok := y[k]
			if !ok || !pyEqual(xv, yv) {
				return false
			}
		}
		return true
	}
	return false
}

// numeric returns the exact rational value of a bool, Int or finite float64 (nil
// for NaN and infinities, which pyEqual handles before calling it) and whether v
// is numeric.
func numeric(v any) (*big.Rat, bool) {
	switch t := v.(type) {
	case bool:
		if t {
			return big.NewRat(1, 1), true
		}
		return new(big.Rat), true
	case Int:
		r, ok := new(big.Rat).SetString(string(t))
		if !ok {
			return nil, true
		}
		return r, true
	case float64:
		if math.IsNaN(t) || math.IsInf(t, 0) {
			return nil, true
		}
		return new(big.Rat).SetFloat64(t), true
	}
	return nil, false
}
