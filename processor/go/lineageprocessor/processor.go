// SPDX-License-Identifier: Apache-2.0

package lineageprocessor // import "github.com/srikar-kompella/request-lineage/processor/go/lineageprocessor"

import (
	"context"
	"errors"
	"fmt"
	"os"

	"go.opentelemetry.io/collector/component"
	"go.opentelemetry.io/collector/pdata/ptrace"
	"go.opentelemetry.io/collector/processor"
	"go.uber.org/zap"

	"github.com/srikar-kompella/request-lineage/processor/go/pkg/lineagerecord"
)

type lineageProcessor struct {
	cfg    *Config
	logger *zap.Logger
	store  *lineagerecord.Store
}

func newLineageProcessor(set processor.Settings, cfg *Config) *lineageProcessor {
	lp := &lineageProcessor{cfg: cfg, logger: set.Logger}
	if lineagerecord.HoldsReferences(cfg.Tier) {
		lp.store = &lineagerecord.Store{ContentDir: cfg.ContentDir, KeyDir: cfg.TenantKeyDir}
	}
	return lp
}

func (lp *lineageProcessor) start(context.Context, component.Host) error {
	if lp.store == nil {
		return nil
	}
	if err := os.MkdirAll(lp.store.ContentDir, 0o700); err != nil {
		return fmt.Errorf("content_dir: %w", err)
	}
	if err := os.MkdirAll(lp.store.KeyDir, 0o700); err != nil {
		return fmt.Errorf("tenant_key_dir: %w", err)
	}
	return nil
}

// processTraces projects every request in td to the configured tier. All spans of
// a request (one trace) must arrive in one batch; run groupbytrace upstream when
// the source does not guarantee that. A request whose spans cannot be projected is
// dropped and logged, never forwarded with its content. A failure to store a
// content blob fails the batch, so no record references a blob that was not
// written.
func (lp *lineageProcessor) processTraces(_ context.Context, td ptrace.Traces) (ptrace.Traces, error) {
	// Spans that cannot be decoded are carried with an error and fail their own
	// request only.
	spans, _ := lineagerecord.SpansOf(td)
	out := ptrace.NewTraces()
	for _, req := range lineagerecord.GroupByTrace(spans) {
		if err := lp.processRequest(out, req); err != nil {
			if errors.Is(err, lineagerecord.ErrMalformed) {
				lp.logger.Warn("dropping request that cannot be projected",
					zap.String("request_id", req.ID), zap.Int("spans", len(req.Spans)), zap.Error(err))
				continue
			}
			return out, err
		}
	}
	return out, nil
}

func (lp *lineageProcessor) processRequest(out ptrace.Traces, req lineagerecord.Request) error {
	plain, err := req.Plain()
	if err != nil {
		return err
	}
	rec, blobs, err := lineagerecord.Project(plain, lp.cfg.Tier)
	if err != nil {
		return err
	}
	for _, b := range blobs {
		if _, err := lp.store.Put(b.Tenant, b.ID, b.Plaintext); err != nil {
			return fmt.Errorf("storing content blob %s/%s: %w", b.Tenant, b.ID, err)
		}
	}
	// Build the request's spans aside, so a failure leaves nothing half-written in out.
	td := ptrace.NewTraces()
	if err := lineagerecord.AppendTraces(td, rec, req.Spans); err != nil {
		return fmt.Errorf("%w: %w", lineagerecord.ErrMalformed, err)
	}
	td.ResourceSpans().MoveAndAppendTo(out.ResourceSpans())
	return nil
}
