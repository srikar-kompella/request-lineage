// SPDX-License-Identifier: Apache-2.0

package lineageprocessor // import "github.com/srikar-kompella/request-lineage/processor/go/lineageprocessor"

import (
	"context"

	"go.opentelemetry.io/collector/component"
	"go.opentelemetry.io/collector/consumer"
	"go.opentelemetry.io/collector/processor"
	"go.opentelemetry.io/collector/processor/processorhelper"

	"github.com/srikar-kompella/request-lineage/processor/go/lineageprocessor/internal/metadata"
)

var processorCapabilities = consumer.Capabilities{MutatesData: false}

// NewFactory returns a new factory for the lineage processor.
func NewFactory() processor.Factory {
	return processor.NewFactory(
		metadata.Type,
		createDefaultConfig,
		processor.WithTraces(createTracesProcessor, metadata.TracesStability),
	)
}

func createDefaultConfig() component.Config {
	return &Config{Tier: "t0"}
}

func createTracesProcessor(
	ctx context.Context,
	set processor.Settings,
	cfg component.Config,
	next consumer.Traces,
) (processor.Traces, error) {
	lp := newLineageProcessor(set, cfg.(*Config))
	return processorhelper.NewTraces(
		ctx,
		set,
		cfg,
		next,
		lp.processTraces,
		processorhelper.WithCapabilities(processorCapabilities),
		processorhelper.WithStart(lp.start),
	)
}
