// SPDX-License-Identifier: Apache-2.0

//go:build tools

// Package tools pins the versions of the build tools (mdatagen and the
// OpenTelemetry Collector Builder) used by the Makefile.
package tools // import "github.com/srikar-kompella/request-lineage/processor/go/internal/tools"

import (
	_ "go.opentelemetry.io/collector/cmd/builder"
	_ "go.opentelemetry.io/collector/cmd/mdatagen"
)
