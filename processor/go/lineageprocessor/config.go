// SPDX-License-Identifier: Apache-2.0

package lineageprocessor // import "github.com/srikar-kompella/request-lineage/processor/go/lineageprocessor"

import (
	"errors"
	"fmt"
	"strings"

	"go.opentelemetry.io/collector/confmap/xconfmap"

	"github.com/srikar-kompella/request-lineage/processor/go/pkg/lineagerecord"
)

// Config defines the configuration of the lineage processor.
type Config struct {
	// Tier is the lineage tier the processor projects every request to: t0, t0u,
	// t0u+v, t0u+p, t0u+t, t0u+vp, t0u+vpt, t1 or t2. Default t0, which keeps no content.
	Tier string `mapstructure:"tier"`

	// ContentDir is the directory of the content tier. Blobs are written to
	// <content_dir>/<tenant>/<content id>.bin. Required for the tiers that hold
	// content by reference (t0u to t1).
	ContentDir string `mapstructure:"content_dir"`

	// TenantKeyDir holds one 32-byte AES-256 key per tenant, <tenant>.key, created
	// on first use. Required for the tiers that hold content by reference.
	TenantKeyDir string `mapstructure:"tenant_key_dir"`

	// prevent unkeyed literal initialization
	_ struct{}
}

var _ xconfmap.Validator = (*Config)(nil)

// Validate checks that the tier is known and that the stores a tier needs are set.
func (cfg *Config) Validate() error {
	if !lineagerecord.ValidTier(cfg.Tier) {
		return fmt.Errorf("tier %q is not one of %s", cfg.Tier, strings.Join(lineagerecord.Tiers, ", "))
	}
	if !lineagerecord.HoldsReferences(cfg.Tier) {
		return nil
	}
	var errs error
	if cfg.ContentDir == "" {
		errs = errors.Join(errs, fmt.Errorf("content_dir is required for tier %s", cfg.Tier))
	}
	if cfg.TenantKeyDir == "" {
		errs = errors.Join(errs, fmt.Errorf("tenant_key_dir is required for tier %s", cfg.Tier))
	}
	if cfg.ContentDir != "" && cfg.ContentDir == cfg.TenantKeyDir {
		errs = errors.Join(errs, errors.New("content_dir and tenant_key_dir must differ, so that keys can be destroyed without touching blobs"))
	}
	return errs
}
