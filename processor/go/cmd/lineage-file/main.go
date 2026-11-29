// SPDX-License-Identifier: Apache-2.0

// Command lineage-file projects a file of OTLP JSON trace exports (one export
// request per line, one request per line) to one lineage tier, writing one
// canonical JSON record per line and the content blobs that the records reference.
//
//	lineage-file --tier t0u --in spans.jsonl --out records.jsonl \
//	    --content-dir DIR --tenant-key-dir DIR [--sizes sizes.jsonl]
//
// It runs the same projection, content store and OTLP encoding as the lineage
// processor, without a Collector, so that its output can be compared byte for byte
// with the reference implementation. With --sizes it also writes, per record, the
// size of the record as the processor emits it in OTLP protobuf, the size of its
// canonical JSON, and the processing time in nanoseconds.
package main

import (
	"bufio"
	"bytes"
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
	"strings"
	"time"

	"go.opentelemetry.io/collector/pdata/ptrace"

	"github.com/srikar-kompella/request-lineage/processor/go/pkg/lineagerecord"
)

type options struct {
	tier, in, out, contentDir, keyDir, sizes string
}

func main() {
	var o options
	fs := flag.NewFlagSet("lineage-file", flag.ContinueOnError)
	fs.StringVar(&o.tier, "tier", "", "tier: "+strings.Join(lineagerecord.Tiers, ", "))
	fs.StringVar(&o.in, "in", "", "input file of OTLP JSON export requests, one per line")
	fs.StringVar(&o.out, "out", "", "output file of canonical JSON records, one per line")
	fs.StringVar(&o.contentDir, "content-dir", "", "content tier directory (required for tiers holding references)")
	fs.StringVar(&o.keyDir, "tenant-key-dir", "", "tenant key directory (required for tiers holding references)")
	fs.StringVar(&o.sizes, "sizes", "", "optional output file of per-record sizes and timings")
	if err := fs.Parse(os.Args[1:]); err != nil {
		os.Exit(2)
	}
	if err := o.validate(); err != nil {
		fmt.Fprintln(os.Stderr, "lineage-file:", err)
		fs.Usage()
		os.Exit(2)
	}
	n, err := run(o)
	if err != nil {
		fmt.Fprintln(os.Stderr, "lineage-file:", err)
		os.Exit(1)
	}
	fmt.Fprintf(os.Stderr, "lineage-file: %s: %d records\n", o.tier, n)
}

func (o options) validate() error {
	var errs []string
	if !lineagerecord.ValidTier(o.tier) {
		errs = append(errs, fmt.Sprintf("--tier %q is not one of %s", o.tier, strings.Join(lineagerecord.Tiers, ", ")))
	}
	if o.in == "" || o.out == "" {
		errs = append(errs, "--in and --out are required")
	}
	if lineagerecord.HoldsReferences(o.tier) && (o.contentDir == "" || o.keyDir == "") {
		errs = append(errs, fmt.Sprintf("--content-dir and --tenant-key-dir are required for tier %s", o.tier))
	}
	if len(errs) > 0 {
		return errors.New(strings.Join(errs, "; "))
	}
	return nil
}

// sizeRow is one line of the --sizes file.
func sizeRow(rid, tier string, proto, canonical int, ns int64) ([]byte, error) {
	return lineagerecord.Canonical(map[string]any{
		"request_id":           rid,
		"tier":                 tier,
		"otlp_proto_bytes":     lineagerecord.IntOf(int64(proto)),
		"canonical_json_bytes": lineagerecord.IntOf(int64(canonical)),
		"processing_ns":        lineagerecord.IntOf(ns),
	})
}

func run(o options) (int, error) {
	in, err := os.Open(o.in)
	if err != nil {
		return 0, err
	}
	defer in.Close()
	outF, err := os.Create(o.out)
	if err != nil {
		return 0, err
	}
	defer outF.Close()
	out := bufio.NewWriterSize(outF, 1<<20)
	var sizes *bufio.Writer
	if o.sizes != "" {
		f, err := os.Create(o.sizes)
		if err != nil {
			return 0, err
		}
		defer f.Close()
		sizes = bufio.NewWriter(f)
	}
	var store *lineagerecord.Store
	if lineagerecord.HoldsReferences(o.tier) {
		store = &lineagerecord.Store{ContentDir: o.contentDir, KeyDir: o.keyDir}
	}

	var (
		um   ptrace.JSONUnmarshaler
		pm   ptrace.ProtoMarshaler
		seen = map[string]bool{}
		n    int
	)
	r := bufio.NewReaderSize(in, 1<<20)
	for lineNo := 1; ; lineNo++ {
		line, err := r.ReadBytes('\n')
		if errors.Is(err, io.EOF) {
			// Like the reference, a final line without a newline is incomplete and
			// is not read.
			break
		} else if err != nil {
			return n, err
		}
		if len(bytes.TrimSpace(line)) == 0 {
			continue
		}
		td, err := um.UnmarshalTraces(line)
		if err != nil {
			return n, fmt.Errorf("line %d: %w", lineNo, err)
		}
		spans, err := lineagerecord.SpansOf(td)
		if err != nil {
			return n, fmt.Errorf("line %d: %w", lineNo, err)
		}
		rid, err := requestID(spans)
		if err != nil {
			return n, fmt.Errorf("line %d: %w", lineNo, err)
		}
		if seen[rid] {
			// The reference skips a request id it has already written.
			continue
		}
		plain := make([]lineagerecord.Span, len(spans))
		for i, s := range spans {
			plain[i] = s.Span
		}

		start := time.Now()
		rec, blobs, err := lineagerecord.Project(plain, o.tier)
		if err != nil {
			return n, fmt.Errorf("line %d (request %s): %w", lineNo, rid, err)
		}
		for _, b := range blobs {
			if _, err := store.Put(b.Tenant, b.ID, b.Plaintext); err != nil {
				return n, fmt.Errorf("line %d (request %s): %w", lineNo, rid, err)
			}
		}
		js, err := rec.MarshalCanonical()
		if err != nil {
			return n, fmt.Errorf("line %d (request %s): %w", lineNo, rid, err)
		}
		elapsed := time.Since(start).Nanoseconds()

		out.Write(js)
		if err := out.WriteByte('\n'); err != nil {
			return n, err
		}
		if sizes != nil {
			otd := ptrace.NewTraces()
			if err := lineagerecord.AppendTraces(otd, rec, spans); err != nil {
				return n, fmt.Errorf("line %d (request %s): %w", lineNo, rid, err)
			}
			row, err := sizeRow(rid, o.tier, pm.TracesSize(otd), len(js), elapsed)
			if err != nil {
				return n, err
			}
			sizes.Write(row)
			sizes.WriteByte('\n')
		}
		seen[rid] = true
		n++
	}
	if err := out.Flush(); err != nil {
		return n, err
	}
	if sizes != nil {
		if err := sizes.Flush(); err != nil {
			return n, err
		}
	}
	return n, nil
}

// requestID is the lineage.request.id of the first span that has one, as the
// reference reads it.
func requestID(spans []lineagerecord.SourceSpan) (string, error) {
	for _, s := range spans {
		if v, ok := s.Attributes[lineagerecord.AttrRequestID]; ok {
			id, ok := v.(string)
			if !ok {
				return "", fmt.Errorf("%s is not a string", lineagerecord.AttrRequestID)
			}
			return id, nil
		}
	}
	return "", fmt.Errorf("no span has %s", lineagerecord.AttrRequestID)
}
