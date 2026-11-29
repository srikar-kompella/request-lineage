// SPDX-License-Identifier: Apache-2.0

//go:generate mdatagen metadata.yaml

// Package lineageprocessor projects GenAI request spans to a lineage tier: it
// stamps the lineage profile, replaces content with references to encrypted
// per-tenant content blobs, and emits the metadata-tier spans downstream.
package lineageprocessor // import "github.com/srikar-kompella/request-lineage/processor/go/lineageprocessor"
