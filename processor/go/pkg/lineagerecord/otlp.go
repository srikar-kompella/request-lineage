// SPDX-License-Identifier: Apache-2.0

package lineagerecord // import "github.com/srikar-kompella/request-lineage/processor/go/pkg/lineagerecord"

import (
	"fmt"

	"go.opentelemetry.io/collector/pdata/ptrace"
)

// Resource attributes that carry the record envelope in OTLP. They are additions
// of the Go processor; the canonical JSON record carries the same information in
// its top-level fields.
const (
	AttrRecordVersion = "lineage.record.version"
	AttrRecordTier    = "lineage.record.tier"
	AttrContent       = "lineage.content"
)

// AppendTraces appends rec to dest as one ResourceSpans: the resource of the
// request's first span plus the hoisted attributes and the record envelope, and
// one ScopeSpans per source scope. src must be the spans rec was projected from,
// in the same order. Span identifiers, kind, timestamps, trace state, flags and
// status code are kept; attributes are the record's; events, links and the status
// message are dropped, because they can carry content the tier does not keep.
func AppendTraces(dest ptrace.Traces, rec *Record, src []SourceSpan) error {
	if len(src) != len(rec.Spans) {
		return fmt.Errorf("record has %d spans, source has %d", len(rec.Spans), len(src))
	}
	rs := dest.ResourceSpans().AppendEmpty()
	if len(src) > 0 {
		src[0].Resource.CopyTo(rs.Resource())
	}
	res := rs.Resource().Attributes()
	if err := PutAttributes(res, rec.Resource); err != nil {
		return err
	}
	res.PutStr(AttrRecordVersion, RecordVersion)
	res.PutStr(AttrRecordTier, rec.Tier)
	if len(rec.Content) > 0 {
		refs := res.PutEmptySlice(AttrContent)
		refs.EnsureCapacity(len(rec.Content))
		for _, c := range rec.Content {
			m := refs.AppendEmpty().SetEmptyMap()
			m.PutStr("element", c.Element)
			m.PutInt("index", int64(c.Index))
			m.PutStr("id", c.ID)
			m.PutStr("sha256", c.SHA256)
			m.PutStr("uri", c.URI)
		}
	}

	var cur ptrace.ScopeSpans
	var curSrc ptrace.ScopeSpans
	for i, s := range src {
		if i == 0 || s.Scope != curSrc {
			curSrc = s.Scope
			cur = rs.ScopeSpans().AppendEmpty()
			cur.SetSchemaUrl(s.Scope.SchemaUrl())
			s.Scope.Scope().CopyTo(cur.Scope())
		}
		in := s.PData
		out := cur.Spans().AppendEmpty()
		out.SetTraceID(in.TraceID())
		out.SetSpanID(in.SpanID())
		out.SetParentSpanID(in.ParentSpanID())
		out.TraceState().FromRaw(in.TraceState().AsRaw())
		out.SetFlags(in.Flags())
		out.SetName(rec.Spans[i].Name)
		out.SetKind(in.Kind())
		out.SetStartTimestamp(in.StartTimestamp())
		out.SetEndTimestamp(in.EndTimestamp())
		out.Status().SetCode(in.Status().Code())
		if err := PutAttributes(out.Attributes(), rec.Spans[i].Attributes); err != nil {
			return err
		}
	}
	return nil
}

// Request is the spans of one request, in arrival order.
type Request struct {
	ID    string
	Spans []SourceSpan
}

// Plain returns the decoded spans without their pdata, or the decode error of the
// first span that could not be decoded.
func (r Request) Plain() ([]Span, error) {
	out := make([]Span, len(r.Spans))
	for i, s := range r.Spans {
		if s.Err != nil {
			return nil, s.Err
		}
		out[i] = s.Span
	}
	return out, nil
}

// GroupByTrace splits spans into requests, one per trace id, in order of first
// appearance. A request's ID is the first string lineage.request.id among its
// spans (empty if none). The profile has one request per trace; spans of two
// requests in one trace make the projection fail on the differing request ids.
func GroupByTrace(spans []SourceSpan) []Request {
	var out []Request
	index := map[[16]byte]int{}
	for _, s := range spans {
		key := [16]byte(s.PData.TraceID())
		i, ok := index[key]
		if !ok {
			i = len(out)
			index[key] = i
			out = append(out, Request{})
		}
		if v, ok := s.Attributes[attrRequestID].(string); ok && out[i].ID == "" {
			out[i].ID = v
		}
		out[i].Spans = append(out[i].Spans, s)
	}
	return out
}
