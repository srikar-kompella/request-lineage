// SPDX-License-Identifier: Apache-2.0

package lineageprocessor

import (
	"context"
	"testing"

	"go.opentelemetry.io/collector/component/componenttest"
	"go.opentelemetry.io/collector/consumer/consumertest"
	"go.opentelemetry.io/collector/processor/processortest"

	"github.com/srikar-kompella/request-lineage/processor/go/lineageprocessor/internal/metadata"
)

func TestFactoryDefaultConfigIsValidAndKeepsNoContent(t *testing.T) {
	cfg := NewFactory().CreateDefaultConfig().(*Config)
	if cfg.Tier != "t0" {
		t.Errorf("default tier %q", cfg.Tier)
	}
	if err := cfg.Validate(); err != nil {
		t.Error(err)
	}
	if err := componenttest.CheckConfigStruct(cfg); err != nil {
		t.Error(err)
	}
}

func TestFactoryCreatesTracesProcessorThatStartsAndStops(t *testing.T) {
	f := NewFactory()
	if f.Type() != metadata.Type || f.TracesStability() != metadata.TracesStability {
		t.Fatalf("type %s, stability %s", f.Type(), f.TracesStability())
	}
	d := t.TempDir()
	cfg := &Config{Tier: "t1", ContentDir: d + "/content", TenantKeyDir: d + "/keys"}
	p, err := f.CreateTraces(context.Background(), processortest.NewNopSettings(metadata.Type), cfg, consumertest.NewNop())
	if err != nil {
		t.Fatal(err)
	}
	if p.Capabilities().MutatesData {
		t.Error("the processor builds new spans and does not mutate its input")
	}
	if err := p.Start(context.Background(), componenttest.NewNopHost()); err != nil {
		t.Fatal(err)
	}
	if err := p.Shutdown(context.Background()); err != nil {
		t.Fatal(err)
	}
}
