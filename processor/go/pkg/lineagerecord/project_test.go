// SPDX-License-Identifier: Apache-2.0

package lineagerecord

import (
	"errors"
	"strings"
	"testing"
)

func msgs(user string) []any {
	return []any{
		map[string]any{"role": "system", "parts": []any{map[string]any{"type": "text", "content": "sys"}}},
		map[string]any{"role": "user", "parts": []any{map[string]any{"type": "text", "content": user}}},
	}
}

func request() []Span {
	res := map[string]any{"lineage.request.id": "r1", "lineage.tenant.id": "A", "lineage.user.id": "u1"}
	with := func(a map[string]any) map[string]any {
		for k, v := range res {
			a[k] = v
		}
		return a
	}
	return []Span{
		{Name: "retrieval", StartTimeUnixNano: "1", Attributes: with(map[string]any{
			"gen_ai.operation.name":       "retrieval",
			"gen_ai.retrieval.query.text": "hello",
			"gen_ai.retrieval.documents":  []any{},
		})},
		{Name: "chat m", StartTimeUnixNano: "1", Attributes: with(map[string]any{
			"gen_ai.operation.name":          "chat",
			"gen_ai.input.messages":          msgs("hello"),
			"gen_ai.output.messages":         []any{},
			"gen_ai.prompt.variable.date":    "2026-11-16",
			"lineage.evidence.origin":        []any{"template", "end_user"},
			"gen_ai.request.temperature":     0.0,
			"gen_ai.usage.output_tokens":     IntOf(3),
			"gen_ai.response.finish_reasons": []any{"stop"},
		})},
		{Name: "chat m", StartTimeUnixNano: "1", Attributes: with(map[string]any{
			"gen_ai.operation.name":   "chat",
			"gen_ai.input.messages":   msgs("hello"),
			"gen_ai.output.messages":  []any{},
			"lineage.evidence.origin": []any{"template", "end_user"},
		})},
	}
}

func elementsOf(r *Record) []string {
	var out []string
	for _, c := range r.Content {
		out = append(out, c.Element)
	}
	return out
}

func TestProjectT1HoldsUserTurnOnceAndKeepsEmptyPassages(t *testing.T) {
	rec, blobs, err := Project(request(), "t1")
	if err != nil {
		t.Fatal(err)
	}
	// The reference treats an empty documents list as passages held with value [],
	// and drops the retrieval query because it equals the user's turn.
	want := "passages user_turn prompt_vars input_messages output_messages input_messages output_messages"
	if got := strings.Join(elementsOf(rec), " "); got != want {
		t.Errorf("elements %q, want %q", got, want)
	}
	if len(blobs) != len(rec.Content) {
		t.Errorf("%d blobs for %d references", len(blobs), len(rec.Content))
	}
	holding := map[string]bool{}
	for _, b := range blobs {
		if strings.Contains(string(b.Plaintext), "hello") {
			holding[b.ID] = true
		}
	}
	if len(holding) != 1 || !holding[rec.Content[1].ID] {
		t.Errorf("the user's turn is held by %v, want only the user_turn blob", holding)
	}
	// Both calls' input messages are identical after dedupe, so they share one id.
	if rec.Content[3].ID != rec.Content[5].ID {
		t.Error("identical input messages have different content ids")
	}
	for _, s := range rec.Spans {
		for k := range s.Attributes {
			if contentAttrs[k] || strings.HasPrefix(k, varPrefix) || k == "lineage.request.id" {
				t.Errorf("span keeps %s", k)
			}
		}
	}
	if rec.Resource["lineage.user.id"] != "u1" {
		t.Errorf("resource %v", rec.Resource)
	}
}

func TestProjectT2EmbedsUserTurnOnce(t *testing.T) {
	rec, blobs, err := Project(request(), "t2")
	if err != nil || len(blobs) != 0 {
		t.Fatal(err, blobs)
	}
	js, err := rec.MarshalCanonical()
	if err != nil {
		t.Fatal(err)
	}
	if n := strings.Count(string(js), `"hello"`); n != 1 {
		t.Errorf("user's turn appears %d times in t2: %s", n, js)
	}
	if _, ok := rec.Spans[0].Attributes["gen_ai.retrieval.query.text"]; ok {
		t.Error("t2 keeps a retrieval query equal to the user's turn")
	}
}

func TestProjectRejectsMalformedRequests(t *testing.T) {
	differing := request()
	differing[2].Attributes["lineage.request.id"] = "r2"
	noTenant := request()
	for _, s := range noTenant {
		delete(s.Attributes, "lineage.tenant.id")
	}
	noOutput := request()
	delete(noOutput[1].Attributes, "gen_ai.output.messages")
	for name, c := range map[string]struct {
		spans []Span
		tier  string
	}{
		"differing request ids": {differing, "t2"},
		"no tenant in t0":       {noTenant, "t0"},
		"no output messages t0": {noOutput, "t0"},
	} {
		if _, _, err := Project(c.spans, c.tier); !errors.Is(err, ErrMalformed) {
			t.Errorf("%s: %v", name, err)
		}
	}
	if _, _, err := Project(noTenant, "t2"); err != nil {
		t.Errorf("t2 needs no tenant: %v", err)
	}
	if _, _, err := Project(request(), "t3"); err == nil {
		t.Error("unknown tier accepted")
	}
}

// ---------------------------------------------------------------- edge cases

func blobOf(t *testing.T, rec *Record, blobs []Blob, element string, index int) string {
	t.Helper()
	for i, c := range rec.Content {
		if c.Element == element && c.Index == index {
			return string(blobs[i].Plaintext)
		}
	}
	t.Fatalf("no %s/%d in %v", element, index, elementsOf(rec))
	return ""
}

func setUserParts(s Span, parts []any) {
	m := s.Attributes["gen_ai.input.messages"].([]any)
	m[1].(map[string]any)["parts"] = parts
}

func twoParts() []any {
	return []any{map[string]any{"type": "text", "content": "first part"},
		map[string]any{"type": "text", "content": "second part"}}
}

func TestW2aSeveralUserPartsAreHeldOnce(t *testing.T) {
	spans := request()
	setUserParts(spans[1], twoParts())
	setUserParts(spans[2], twoParts())
	rec, blobs, err := Project(spans, "t1")
	if err != nil {
		t.Fatal(err)
	}
	want, _ := Canonical(twoParts())
	if got := blobOf(t, rec, blobs, ElementUserTurn, 0); got != string(want) {
		t.Errorf("user_turn holds %s, want every part %s", got, want)
	}
	for i := 0; i < 2; i++ {
		in := blobOf(t, rec, blobs, ElementInputMessages, i)
		if strings.Contains(in, "second part") || !strings.Contains(in, contentRefType) {
			t.Errorf("input_messages %d: %s", i, in)
		}
	}
	rec2, _, err := Project(spans, "t2")
	if err != nil {
		t.Fatal(err)
	}
	js, _ := rec2.MarshalCanonical()
	if n := strings.Count(string(js), "second part"); n != 1 {
		t.Errorf("t2 holds the second part %d times", n)
	}
}

func TestW2bNonTextFirstPartIsStored(t *testing.T) {
	spans := request()
	parts := []any{map[string]any{"type": "uri", "uri": "lineage-test://image/1"}}
	setUserParts(spans[1], parts)
	setUserParts(spans[2], []any{map[string]any{"type": "uri", "uri": "lineage-test://image/1"}})
	for _, tier := range []string{"t0u", "t1"} {
		rec, blobs, err := Project(spans, tier)
		if err != nil {
			t.Fatal(err)
		}
		want, _ := Canonical(parts)
		if got := blobOf(t, rec, blobs, ElementUserTurn, 0); got != string(want) {
			t.Errorf("%s: user_turn %s", tier, got)
		}
	}
}

func TestW2cLaterUserTurnsGetAReferenceOnlyWhenHeld(t *testing.T) {
	spans := request()
	setUserParts(spans[2], []any{map[string]any{"type": "text", "content": "another message"}})
	rec, blobs, err := Project(spans, "t1")
	if err != nil {
		t.Fatal(err)
	}
	if in := blobOf(t, rec, blobs, ElementInputMessages, 1); strings.Contains(in, contentRefType) ||
		!strings.Contains(in, "another message") {
		t.Errorf("later call: %s", in)
	}
	noUser := request()
	for _, s := range noUser[1:2] {
		s.Attributes["lineage.evidence.origin"] = []any{"template", "template"}
	}
	for _, tier := range []string{"t1", "t2"} {
		rec, blobs, err := Project(noUser, tier)
		if err != nil {
			t.Fatal(err)
		}
		js, _ := rec.MarshalCanonical()
		all := string(js)
		for _, b := range blobs {
			all += string(b.Plaintext)
		}
		if strings.Contains(all, contentRefType) {
			t.Errorf("%s: a reference to a user turn that is not held", tier)
		}
	}
}

func TestW2dPassagesAreNeverAllOrNothing(t *testing.T) {
	spans := request()
	spans[0].Attributes["gen_ai.retrieval.documents"] = []any{
		map[string]any{"id": "d1", "score": 0.5, "content": "kept"},
		map[string]any{"id": "d2", "score": 0.4},
	}
	rec, blobs, err := Project(spans, "t0u+vp")
	if err != nil {
		t.Fatal(err)
	}
	if got := blobOf(t, rec, blobs, ElementPassages, 0); got != `["kept",null]` {
		t.Errorf("passages %s", got)
	}
	docs := rec.Spans[0].Attributes["gen_ai.retrieval.documents"].([]any)
	if len(docs) != 2 || docs[1].(map[string]any)["id"] != "d2" {
		t.Errorf("documents %v", docs)
	}
}

func TestW2eContentOnOtherOperationsIsHeldUnderT1Only(t *testing.T) {
	spans := request()
	spans[2].Attributes["gen_ai.operation.name"] = "text_completion"
	for _, tier := range []string{"t0", "t0u", "t0u+vpt"} {
		rec, _, err := Project(spans, tier)
		if err != nil {
			t.Fatal(err)
		}
		for _, s := range rec.Spans {
			for k := range s.Attributes {
				if isContentKey(k) {
					t.Errorf("%s keeps %s", tier, k)
				}
			}
		}
		for _, c := range rec.Content {
			if c.Element == ElementSpanContent {
				t.Errorf("%s holds span_content", tier)
			}
		}
	}
	rec, blobs, err := Project(spans, "t1")
	if err != nil {
		t.Fatal(err)
	}
	if got := blobOf(t, rec, blobs, ElementSpanContent, 2); !strings.Contains(got, "gen_ai.input.messages") {
		t.Errorf("span_content %s", got)
	}
}

func TestW2fSystemInstructionsAndToolDefinitionsAreContent(t *testing.T) {
	spans := request()
	spans[1].Attributes["gen_ai.system_instructions"] = []any{map[string]any{"type": "text", "content": "be brief"}}
	spans[1].Attributes["gen_ai.tool.definitions"] = []any{map[string]any{"name": "clock"}}
	for _, tier := range []string{"t0", "t0u", "t0u+vpt"} {
		rec, _, err := Project(spans, tier)
		if err != nil {
			t.Fatal(err)
		}
		for _, k := range []string{"gen_ai.system_instructions", "gen_ai.tool.definitions"} {
			if _, ok := rec.Spans[1].Attributes[k]; ok {
				t.Errorf("%s keeps %s", tier, k)
			}
		}
	}
	rec, blobs, err := Project(spans, "t1")
	if err != nil {
		t.Fatal(err)
	}
	if got := blobOf(t, rec, blobs, ElementSystemInstructions, 0); !strings.Contains(got, "be brief") {
		t.Errorf("system_instructions %s", got)
	}
	blobOf(t, rec, blobs, ElementToolDefinitions, 0)
}
