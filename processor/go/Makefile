# SPDX-License-Identifier: Apache-2.0
#
# Targets:
#   make test       go vet and the unit tests of every package
#   make static     the static linux/amd64 lineage-file binary at bin/lineage-file-linux-amd64
#   make parity     the Python parity tests against processor/reference.py (needs make static)
#   make generate   regenerate internal/metadata and the README status table with mdatagen
#   make otelcol    build a Collector with the processor using ocb (builder-config.yaml)
#   make sync-golden  copy the harness golden corpus into lineageprocessor/testdata/golden

GO        ?= go
export GOTOOLCHAIN := local
TOOLS_DIR := $(CURDIR)/.tools
MDATAGEN  := $(TOOLS_DIR)/mdatagen
OCB       := $(TOOLS_DIR)/ocb
HARNESS   := $(CURDIR)/../..
STATIC_BIN := bin/lineage-file-linux-amd64

.PHONY: all test static parity generate otelcol sync-golden tools clean

all: test static

test:
	$(GO) vet ./...
	$(GO) test -race -count=1 ./...

# Reproducible: no cgo, no paths, no build id, no VCS stamp.
static:
	CGO_ENABLED=0 GOOS=linux GOARCH=amd64 $(GO) build -trimpath -buildvcs=false \
		-ldflags='-s -w -buildid=' -o $(STATIC_BIN) ./cmd/lineage-file

parity: static
	cd $(HARNESS) && python3 -m pytest -q tests/test_go_parity.py

$(MDATAGEN):
	cd internal/tools && $(GO) build -o $(MDATAGEN) go.opentelemetry.io/collector/cmd/mdatagen

$(OCB):
	cd internal/tools && $(GO) build -o $(OCB) go.opentelemetry.io/collector/cmd/builder

tools: $(MDATAGEN) $(OCB)

generate: $(MDATAGEN)
	cd lineageprocessor && $(MDATAGEN) metadata.yaml

otelcol: $(OCB)
	mkdir -p _build
	$(OCB) --config builder-config.yaml

sync-golden:
	cp $(HARNESS)/tests/golden/input.spans.jsonl $(HARNESS)/tests/golden/t*.jsonl \
		$(HARNESS)/tests/golden/edge.*.jsonl lineageprocessor/testdata/golden/

clean:
	rm -rf _build $(TOOLS_DIR)
