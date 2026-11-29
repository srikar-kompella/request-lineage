// SPDX-License-Identifier: Apache-2.0

package lineagerecord // import "github.com/srikar-kompella/request-lineage/processor/go/pkg/lineagerecord"

import (
	"fmt"
	"sort"
	"strconv"

	"go.opentelemetry.io/collector/pdata/pcommon"
	"go.opentelemetry.io/collector/pdata/ptrace"
)

// AnyKeys are the registry attributes of type `any`. Instrumentations carry them as
// JSON text in a string value; the processor decodes them to inspect their content
// and encodes them back to JSON text on the way out.
var AnyKeys = map[string]bool{
	"gen_ai.input.messages":      true,
	"gen_ai.output.messages":     true,
	"gen_ai.retrieval.documents": true,
	"gen_ai.tool.call.arguments": true,
	"gen_ai.tool.call.result":    true,
	"gen_ai.system_instructions": true,
	"gen_ai.tool.definitions":    true,
}

// Span is one span as the record sees it: its name, its start time in nanoseconds
// as decimal text, and its decoded attributes.
type Span struct {
	Name              string
	StartTimeUnixNano string
	Attributes        map[string]any
}

// SourceSpan is a decoded span together with the pdata it came from, which the
// OTLP encoder needs for identifiers, timestamps and the instrumentation scope.
type SourceSpan struct {
	Span
	Resource pcommon.Resource
	Scope    ptrace.ScopeSpans
	PData    ptrace.Span
	// Err is set when the span's attributes could not be decoded; such a span
	// makes its request fail to project.
	Err error
}

// SpansOf decodes every span of td, in order. A span whose attributes cannot be
// decoded is still returned, with Err set; the returned error is the first such.
func SpansOf(td ptrace.Traces) ([]SourceSpan, error) {
	var first error
	var out []SourceSpan
	rss := td.ResourceSpans()
	for i := 0; i < rss.Len(); i++ {
		rs := rss.At(i)
		sss := rs.ScopeSpans()
		for j := 0; j < sss.Len(); j++ {
			ss := sss.At(j)
			spans := ss.Spans()
			for k := 0; k < spans.Len(); k++ {
				sp := spans.At(k)
				attrs, err := DecodeAttributes(sp.Attributes())
				if err != nil {
					err = fmt.Errorf("%w: span %q: %w", ErrMalformed, sp.Name(), err)
					if first == nil {
						first = err
					}
				}
				out = append(out, SourceSpan{
					Span: Span{
						Name:              sp.Name(),
						StartTimeUnixNano: strconv.FormatUint(uint64(sp.StartTimestamp()), 10),
						Attributes:        attrs,
					},
					Resource: rs.Resource(),
					Scope:    ss,
					PData:    sp,
					Err:      err,
				})
			}
		}
	}
	return out, first
}

// DecodeAttributes decodes an attribute map. A string value of an AnyKeys
// attribute is parsed as JSON; arrays must hold only strings; maps and bytes are
// rejected. A repeated key keeps its last value.
func DecodeAttributes(m pcommon.Map) (map[string]any, error) {
	out := make(map[string]any, m.Len())
	var err error
	m.Range(func(k string, v pcommon.Value) bool {
		var d any
		d, err = decodeValue(k, v)
		if err != nil {
			err = fmt.Errorf("attribute %q: %w", k, err)
			return false
		}
		out[k] = d
		return true
	})
	return out, err
}

func decodeValue(key string, v pcommon.Value) (any, error) {
	switch v.Type() {
	case pcommon.ValueTypeStr:
		if AnyKeys[key] {
			return DecodeJSON(v.Str())
		}
		return v.Str(), nil
	case pcommon.ValueTypeBool:
		return v.Bool(), nil
	case pcommon.ValueTypeInt:
		return IntOf(v.Int()), nil
	case pcommon.ValueTypeDouble:
		return v.Double(), nil
	case pcommon.ValueTypeSlice:
		s := v.Slice()
		out := make([]any, s.Len())
		for i := 0; i < s.Len(); i++ {
			if s.At(i).Type() != pcommon.ValueTypeStr {
				return nil, fmt.Errorf("array element %d is %s, not a string", i, s.At(i).Type())
			}
			out[i] = s.At(i).Str()
		}
		return out, nil
	}
	return nil, fmt.Errorf("unsupported value type %s", v.Type())
}

// EncodeValue writes v into dest the way the gateway emits it: AnyKeys attributes
// as canonical JSON text, other values by their natural OTLP type.
func EncodeValue(key string, v any, dest pcommon.Value) error {
	if AnyKeys[key] {
		b, err := Canonical(v)
		if err != nil {
			return err
		}
		dest.SetStr(string(b))
		return nil
	}
	switch t := v.(type) {
	case bool:
		dest.SetBool(t)
		return nil
	case string:
		dest.SetStr(t)
		return nil
	case float64:
		dest.SetDouble(t)
		return nil
	case Int:
		if n, ok := t.Int64(); ok {
			dest.SetInt(n)
			return nil
		}
	case []any:
		if allStrings(t) {
			s := dest.SetEmptySlice()
			s.EnsureCapacity(len(t))
			for _, x := range t {
				s.AppendEmpty().SetStr(x.(string))
			}
			return nil
		}
	}
	// Anything else (only reachable for values this package did not decode) is
	// carried as canonical JSON text rather than dropped.
	b, err := Canonical(v)
	if err != nil {
		return err
	}
	dest.SetStr(string(b))
	return nil
}

// PutAttributes writes attrs into m in sorted key order.
func PutAttributes(m pcommon.Map, attrs map[string]any) error {
	keys := make([]string, 0, len(attrs))
	for k := range attrs {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	m.EnsureCapacity(m.Len() + len(keys))
	for _, k := range keys {
		if err := EncodeValue(k, attrs[k], m.PutEmpty(k)); err != nil {
			return fmt.Errorf("attribute %q: %w", k, err)
		}
	}
	return nil
}

func allStrings(xs []any) bool {
	for _, x := range xs {
		if _, ok := x.(string); !ok {
			return false
		}
	}
	return true
}
