// SPDX-License-Identifier: Apache-2.0

package lineageprocessor

import (
	"bufio"
	"bytes"
	"context"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"testing"

	"go.opentelemetry.io/collector/component/componenttest"
	"go.opentelemetry.io/collector/consumer/consumertest"
	"go.opentelemetry.io/collector/pdata/pcommon"
	"go.opentelemetry.io/collector/pdata/ptrace"
	"go.opentelemetry.io/collector/processor"
	"go.opentelemetry.io/collector/processor/processortest"

	"github.com/srikar-kompella/request-lineage/processor/go/lineageprocessor/internal/metadata"
	"github.com/srikar-kompella/request-lineage/processor/go/pkg/lineagerecord"
)

// testdata/golden is a copy of the reference harness's golden corpus: three
// captured requests (plain, retrieval, tool with two calls) and the reference's
// record for each at every tier.

func readLines(t *testing.T, name string) [][]byte {
	t.Helper()
	b, err := os.ReadFile(filepath.Join("testdata", "golden", name))
	if err != nil {
		t.Fatal(err)
	}
	var out [][]byte
	sc := bufio.NewScanner(bytes.NewReader(b))
	sc.Buffer(make([]byte, 1<<20), 1<<24)
	for sc.Scan() {
		out = append(out, append([]byte(nil), sc.Bytes()...))
	}
	return out
}

// goldenBatch returns the golden requests merged into one batch, in order.
func goldenBatch(t *testing.T) ptrace.Traces {
	t.Helper()
	td := ptrace.NewTraces()
	var um ptrace.JSONUnmarshaler
	for _, line := range readLines(t, "input.spans.jsonl") {
		one, err := um.UnmarshalTraces(line)
		if err != nil {
			t.Fatal(err)
		}
		one.ResourceSpans().MoveAndAppendTo(td.ResourceSpans())
	}
	return td
}

func newProcessor(t *testing.T, cfg *Config, sink *consumertest.TracesSink) processor.Traces {
	t.Helper()
	p, err := NewFactory().CreateTraces(context.Background(), processortest.NewNopSettings(metadata.Type), cfg, sink)
	if err != nil {
		t.Fatal(err)
	}
	if err := p.Start(context.Background(), componenttest.NewNopHost()); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = p.Shutdown(context.Background()) })
	return p
}

// recordOf reads one emitted ResourceSpans back into the canonical record line, so
// that the processor's downstream output can be compared with the reference's
// records. It also returns the content references.
func recordOf(t *testing.T, rs ptrace.ResourceSpans) ([]byte, []lineagerecord.Ref) {
	t.Helper()
	attrs := pcommon.NewMap()
	rs.Resource().Attributes().CopyTo(attrs)
	if v, _ := attrs.Get(lineagerecord.AttrRecordVersion); v.Str() != lineagerecord.RecordVersion {
		t.Fatalf("record version %q", v.Str())
	}
	tier, _ := attrs.Get(lineagerecord.AttrRecordTier)
	rec := &lineagerecord.Record{Tier: tier.Str()}
	if v, ok := attrs.Get(lineagerecord.AttrContent); ok {
		for i := 0; i < v.Slice().Len(); i++ {
			m := v.Slice().At(i).Map()
			get := func(k string) pcommon.Value { x, _ := m.Get(k); return x }
			rec.Content = append(rec.Content, lineagerecord.Ref{
				Element: get("element").Str(), Index: int(get("index").Int()),
				ID: get("id").Str(), SHA256: get("sha256").Str(), URI: get("uri").Str(),
			})
		}
	}
	for _, k := range []string{lineagerecord.AttrRecordVersion, lineagerecord.AttrRecordTier, lineagerecord.AttrContent, "service.name"} {
		attrs.Remove(k)
	}
	var err error
	if rec.Resource, err = lineagerecord.DecodeAttributes(attrs); err != nil {
		t.Fatal(err)
	}
	for i := 0; i < rs.ScopeSpans().Len(); i++ {
		spans := rs.ScopeSpans().At(i).Spans()
		for j := 0; j < spans.Len(); j++ {
			sp := spans.At(j)
			a, err := lineagerecord.DecodeAttributes(sp.Attributes())
			if err != nil {
				t.Fatal(err)
			}
			rec.Spans = append(rec.Spans, lineagerecord.Span{
				Name: sp.Name(), StartTimeUnixNano: strconv.FormatUint(uint64(sp.StartTimestamp()), 10), Attributes: a,
			})
		}
	}
	js, err := rec.MarshalCanonical()
	if err != nil {
		t.Fatal(err)
	}
	return js, rec.Content
}

func TestGoldenProjectMatchesReference(t *testing.T) {
	var um ptrace.JSONUnmarshaler
	inputs := readLines(t, "input.spans.jsonl")
	for _, tier := range lineagerecord.Tiers {
		want := readLines(t, tier+".jsonl")
		for i, line := range inputs {
			td, err := um.UnmarshalTraces(line)
			if err != nil {
				t.Fatal(err)
			}
			spans, err := lineagerecord.SpansOf(td)
			if err != nil {
				t.Fatal(err)
			}
			plain, _ := lineagerecord.Request{Spans: spans}.Plain()
			rec, _, err := lineagerecord.Project(plain, tier)
			if err != nil {
				t.Fatal(err)
			}
			got, err := rec.MarshalCanonical()
			if err != nil {
				t.Fatal(err)
			}
			if !bytes.Equal(got, want[i]) {
				t.Errorf("%s request %d:\n got %s\nwant %s", tier, i, got, want[i])
			}
		}
	}
}

func TestConsumeTracesEmitsTheReferenceRecordForEveryTier(t *testing.T) {
	for _, tier := range lineagerecord.Tiers {
		t.Run(tier, func(t *testing.T) {
			d := t.TempDir()
			cfg := &Config{Tier: tier, ContentDir: filepath.Join(d, "content"), TenantKeyDir: filepath.Join(d, "keys")}
			sink := new(consumertest.TracesSink)
			p := newProcessor(t, cfg, sink)
			in := goldenBatch(t)
			inSpans := in.SpanCount()
			if err := p.ConsumeTraces(context.Background(), in); err != nil {
				t.Fatal(err)
			}
			got := sink.AllTraces()
			if len(got) != 1 || got[0].SpanCount() != inSpans {
				t.Fatalf("%d batches; spans in %d", len(got), inSpans)
			}
			want := readLines(t, tier+".jsonl")
			rss := got[0].ResourceSpans()
			if rss.Len() != len(want) {
				t.Fatalf("%d requests emitted, want %d", rss.Len(), len(want))
			}
			store := &lineagerecord.Store{ContentDir: cfg.ContentDir, KeyDir: cfg.TenantKeyDir}
			for i := 0; i < rss.Len(); i++ {
				js, refs := recordOf(t, rss.At(i))
				if !bytes.Equal(js, want[i]) {
					t.Errorf("request %d:\n got %s\nwant %s", i, js, want[i])
				}
				tenant, _ := rss.At(i).Resource().Attributes().Get("lineage.tenant.id")
				for _, r := range refs {
					plain, status, err := store.Get(tenant.Str(), r.ID)
					if err != nil || status != lineagerecord.StatusOK {
						t.Fatalf("blob %s: %s %v", r.ID, status, err)
					}
					if lineagerecord.ContentAddress(tenant.Str(), sha256Hex(plain)) != r.ID {
						t.Errorf("blob %s does not hold the referenced plaintext", r.ID)
					}
				}
			}
			if !lineagerecord.HoldsReferences(tier) {
				if _, err := os.Stat(cfg.ContentDir); err == nil {
					t.Errorf("tier %s created the content directory", tier)
				}
			}
		})
	}
}

func TestConsumeTracesKeepsSpanIdentity(t *testing.T) {
	sink := new(consumertest.TracesSink)
	p := newProcessor(t, &Config{Tier: "t0"}, sink)
	in := goldenBatch(t)
	src, _ := lineagerecord.SpansOf(in)
	if err := p.ConsumeTraces(context.Background(), in); err != nil {
		t.Fatal(err)
	}
	out, _ := lineagerecord.SpansOf(sink.AllTraces()[0])
	if len(out) != len(src) {
		t.Fatalf("%d spans out, %d in", len(out), len(src))
	}
	for i := range src {
		a, b := src[i].PData, out[i].PData
		if a.TraceID() != b.TraceID() || a.SpanID() != b.SpanID() || a.Kind() != b.Kind() ||
			a.StartTimestamp() != b.StartTimestamp() || a.EndTimestamp() != b.EndTimestamp() {
			t.Errorf("span %d identity changed", i)
		}
		if svc, _ := out[i].Resource.Attributes().Get("service.name"); svc.Str() != "lineage-capture" {
			t.Errorf("span %d lost its resource", i)
		}
		for k := range out[i].Attributes {
			if k == "gen_ai.input.messages" || k == "gen_ai.output.messages" || strings.HasPrefix(k, "gen_ai.prompt.variable.") {
				t.Errorf("t0 span %d keeps %s", i, k)
			}
		}
	}
}

func TestConsumeTracesDropsOnlyTheMalformedRequest(t *testing.T) {
	in := goldenBatch(t)
	bad := ptrace.NewTraces()
	in.ResourceSpans().At(0).CopyTo(bad.ResourceSpans().AppendEmpty())
	sp := bad.ResourceSpans().At(0).ScopeSpans().At(0).Spans().At(0)
	sp.Attributes().Remove("gen_ai.output.messages")
	tid := sp.TraceID()
	tid[0] ^= 0xff
	sp.SetTraceID(tid)
	sp.Attributes().PutStr("lineage.request.id", "malformed")
	bad.ResourceSpans().MoveAndAppendTo(in.ResourceSpans())

	d := t.TempDir()
	sink := new(consumertest.TracesSink)
	p := newProcessor(t, &Config{Tier: "t1", ContentDir: filepath.Join(d, "c"), TenantKeyDir: filepath.Join(d, "k")}, sink)
	if err := p.ConsumeTraces(context.Background(), in); err != nil {
		t.Fatal(err)
	}
	if n := sink.AllTraces()[0].ResourceSpans().Len(); n != 3 {
		t.Errorf("%d requests emitted, want the 3 well-formed ones", n)
	}
}

func TestConsumeTracesFailsTheBatchWhenContentCannotBeStored(t *testing.T) {
	d := t.TempDir()
	blocked := filepath.Join(d, "content")
	cfg := &Config{Tier: "t0u", ContentDir: blocked, TenantKeyDir: filepath.Join(d, "keys")}
	sink := new(consumertest.TracesSink)
	p := newProcessor(t, cfg, sink)
	// A file where a tenant's content directory must go.
	if err := os.WriteFile(filepath.Join(blocked, "A"), nil, 0o600); err != nil {
		t.Fatal(err)
	}
	if err := p.ConsumeTraces(context.Background(), goldenBatch(t)); err == nil {
		t.Fatal("batch accepted although a blob could not be written")
	}
	if len(sink.AllTraces()) != 0 {
		t.Error("spans were forwarded although a blob could not be written")
	}
}
