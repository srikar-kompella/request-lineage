// SPDX-License-Identifier: Apache-2.0

package main

import (
	"bytes"
	"os"
	"path/filepath"
	"testing"

	"github.com/srikar-kompella/request-lineage/processor/go/pkg/lineagerecord"
)

var golden = filepath.Join("..", "..", "lineageprocessor", "testdata", "golden")

func TestRunReproducesGoldenRecords(t *testing.T) {
	d := t.TempDir()
	for _, tier := range lineagerecord.Tiers {
		o := options{
			tier: tier, in: filepath.Join(golden, "input.spans.jsonl"), out: filepath.Join(d, tier+".jsonl"),
			contentDir: filepath.Join(d, "content"), keyDir: filepath.Join(d, "keys"), sizes: filepath.Join(d, tier+".sizes"),
		}
		if err := o.validate(); err != nil {
			t.Fatal(err)
		}
		n, err := run(o)
		if err != nil || n != 3 {
			t.Fatalf("%s: %d records, %v", tier, n, err)
		}
		got, _ := os.ReadFile(o.out)
		want, _ := os.ReadFile(filepath.Join(golden, tier+".jsonl"))
		if !bytes.Equal(got, want) {
			t.Errorf("%s: records differ from the reference", tier)
		}
		sizes, _ := os.ReadFile(o.sizes)
		if c := bytes.Count(sizes, []byte("\n")); c != 3 {
			t.Errorf("%s: %d size rows", tier, c)
		}
	}
}

// TestRunReproducesEdgeRecords: the edge corpus (several user parts, a
// non-text user part, later user turns, passages without content, content on other
// operations, system instructions and tool definitions) gives the reference's records.
func TestRunReproducesEdgeRecords(t *testing.T) {
	d := t.TempDir()
	in := filepath.Join(golden, "edge.spans.jsonl")
	raw, err := os.ReadFile(in)
	if err != nil {
		t.Fatal(err)
	}
	want := bytes.Count(raw, []byte("\n"))
	for _, tier := range lineagerecord.Tiers {
		o := options{
			tier: tier, in: in, out: filepath.Join(d, tier+".jsonl"),
			contentDir: filepath.Join(d, "content"), keyDir: filepath.Join(d, "keys"),
		}
		n, err := run(o)
		if err != nil || n != want {
			t.Fatalf("%s: %d records (want %d), %v", tier, n, want, err)
		}
		got, _ := os.ReadFile(o.out)
		ref, _ := os.ReadFile(filepath.Join(golden, "edge."+tier+".jsonl"))
		if !bytes.Equal(got, ref) {
			t.Errorf("%s: edge records differ from the reference", tier)
		}
	}
}

func TestValidateRequiresStoresForReferencingTiers(t *testing.T) {
	if err := (options{tier: "t0u", in: "a", out: "b"}).validate(); err == nil {
		t.Error("t0u accepted without stores")
	}
	if err := (options{tier: "t2", in: "a", out: "b"}).validate(); err != nil {
		t.Error(err)
	}
	if err := (options{tier: "t9", in: "a", out: "b"}).validate(); err == nil {
		t.Error("unknown tier accepted")
	}
}
