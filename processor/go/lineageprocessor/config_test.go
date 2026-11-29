// SPDX-License-Identifier: Apache-2.0

package lineageprocessor

import (
	"path/filepath"
	"reflect"
	"strings"
	"testing"

	"go.opentelemetry.io/collector/component"
	"go.opentelemetry.io/collector/confmap/confmaptest"
	"go.opentelemetry.io/collector/confmap/xconfmap"

	"github.com/srikar-kompella/request-lineage/processor/go/lineageprocessor/internal/metadata"
)

func TestLoadConfig(t *testing.T) {
	cm, err := confmaptest.LoadConf(filepath.Join("testdata", "config.yaml"))
	if err != nil {
		t.Fatal(err)
	}
	tests := []struct {
		id      component.ID
		want    *Config
		wantErr string
	}{
		{id: component.NewID(metadata.Type), want: &Config{Tier: "t0"}},
		{id: component.NewIDWithName(metadata.Type, "t1"), want: &Config{
			Tier: "t1", ContentDir: "/var/lib/otelcol/lineage/content", TenantKeyDir: "/var/lib/otelcol/lineage/keys",
		}},
		{id: component.NewIDWithName(metadata.Type, "t2"), want: &Config{Tier: "t2"}},
		{id: component.NewIDWithName(metadata.Type, "unknown_tier"), wantErr: `tier "t3" is not one of`},
		{id: component.NewIDWithName(metadata.Type, "missing_dirs"), wantErr: "content_dir is required for tier t0u"},
		{id: component.NewIDWithName(metadata.Type, "same_dirs"), wantErr: "must differ"},
	}
	for _, tt := range tests {
		t.Run(tt.id.String(), func(t *testing.T) {
			cfg := NewFactory().CreateDefaultConfig()
			sub, err := cm.Sub(tt.id.String())
			if err != nil {
				t.Fatal(err)
			}
			if err := sub.Unmarshal(cfg); err != nil {
				t.Fatal(err)
			}
			err = xconfmap.Validate(cfg)
			if tt.wantErr != "" {
				if err == nil || !strings.Contains(err.Error(), tt.wantErr) {
					t.Fatalf("Validate() = %v, want error containing %q", err, tt.wantErr)
				}
				return
			}
			if err != nil {
				t.Fatal(err)
			}
			if !reflect.DeepEqual(cfg, tt.want) {
				t.Errorf("config %+v, want %+v", cfg, tt.want)
			}
		})
	}
}
