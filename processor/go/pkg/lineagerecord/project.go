// SPDX-License-Identifier: Apache-2.0

package lineagerecord // import "github.com/srikar-kompella/request-lineage/processor/go/pkg/lineagerecord"

import (
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"strings"
)

// RecordVersion is the value of the record's lineage.record.version field.
const RecordVersion = "lineage-record/1"

// Element names of a request's content.
const (
	ElementUserTurn       = "user_turn"
	ElementPromptVars     = "prompt_vars"
	ElementPassages       = "passages"
	ElementToolResult     = "tool_result"
	ElementToolArgs       = "tool_args"
	ElementInputMessages  = "input_messages"
	ElementOutputMessages = "output_messages"
	ElementRetrievalQuery = "retrieval_query"
	// System instructions and tool definitions of a chat span, and the
	// content a span's operation does not consume. Held under t1, embedded in t2.
	ElementSystemInstructions = "system_instructions"
	ElementToolDefinitions    = "tool_definitions"
	ElementSpanContent        = "span_content"
)

// Tiers in ladder order.
var Tiers = []string{"t0", "t0u", "t0u+v", "t0u+p", "t0u+t", "t0u+vp", "t0u+vpt", "t1", "t2"}

// tierHeld lists the elements a tier holds by reference. nil means every element
// (t1); t2 embeds content and holds nothing by reference.
var tierHeld = map[string][]string{
	"t0":      {},
	"t0u":     {ElementUserTurn},
	"t0u+v":   {ElementUserTurn, ElementPromptVars},
	"t0u+p":   {ElementUserTurn, ElementPassages}, // single-element tiers (amendment A10, D3)
	"t0u+t":   {ElementUserTurn, ElementToolResult},
	"t0u+vp":  {ElementUserTurn, ElementPromptVars, ElementPassages},
	"t0u+vpt": {ElementUserTurn, ElementPromptVars, ElementPassages, ElementToolResult},
	"t1":      nil,
	"t2":      {},
}

// ValidTier reports whether tier is one of Tiers.
func ValidTier(tier string) bool {
	_, ok := tierHeld[tier]
	return ok
}

// HoldsReferences reports whether records of tier can reference content blobs.
func HoldsReferences(tier string) bool {
	return tier != "t0" && tier != "t2" && ValidTier(tier)
}

func embedded(tier string) bool { return tier == "t2" }

func holds(tier, element string) bool {
	held := tierHeld[tier]
	if held == nil {
		return true
	}
	for _, e := range held {
		if e == element {
			return true
		}
	}
	return false
}

// Attribute names the projection reads.
const (
	attrOperation      = "gen_ai.operation.name"
	attrInputMessages  = "gen_ai.input.messages"
	attrOutputMessages = "gen_ai.output.messages"
	attrQueryText      = "gen_ai.retrieval.query.text"
	attrDocuments      = "gen_ai.retrieval.documents"
	attrToolArguments  = "gen_ai.tool.call.arguments"
	attrToolResult     = "gen_ai.tool.call.result"
	attrSystemInstr    = "gen_ai.system_instructions"
	attrToolDefs       = "gen_ai.tool.definitions"
	attrOrigin         = "lineage.evidence.origin"
	attrRequestID      = "lineage.request.id"
	attrTenantID       = "lineage.tenant.id"
	varPrefix          = "gen_ai.prompt.variable."
	originEndUser      = "end_user"
	contentRefType     = "lineage.content_ref"
)

// AttrRequestID is the request-scoped attribute that groups spans into a request.
const AttrRequestID = attrRequestID

// hoisted are the request-scoped attributes moved from every span to the record's
// resource.
var hoisted = []string{
	"lineage.request.id", "lineage.tenant.id", "lineage.user.id", "lineage.tenant.policy_version",
	"lineage.capture.task_id", "lineage.model.revision", "lineage.hardware.gpu_class",
	"lineage.hardware.driver", "lineage.engine.layout", "lineage.engine.batch_invariant",
}

// contentAttrs are the content attributes of a span (with every gen_ai.prompt.variable.*
// and the content of each retrieval document). None is left in t0 to t1.
var contentAttrs = map[string]bool{
	attrInputMessages: true, attrOutputMessages: true, attrQueryText: true,
	attrToolArguments: true, attrToolResult: true, attrSystemInstr: true, attrToolDefs: true,
}

// consumed lists, per operation, the content attributes its named elements hold. Content a
// span's operation does not consume is held as the span's span_content element, so that no
// content is dropped without being stored when the tier keeps content.
var consumed = map[string]map[string]bool{
	"chat":         {attrInputMessages: true, attrOutputMessages: true, attrSystemInstr: true, attrToolDefs: true},
	"retrieval":    {attrQueryText: true, attrDocuments: true},
	"execute_tool": {attrToolArguments: true, attrToolResult: true},
}

func isContentKey(k string) bool { return contentAttrs[k] || strings.HasPrefix(k, varPrefix) }

// Ref is a reference from a record to one content blob.
type Ref struct {
	Element string
	Index   int
	ID      string
	SHA256  string
	URI     string
}

// Blob is the plaintext of one content element, to be stored encrypted under its
// tenant's key at its content id.
type Blob struct {
	Tenant    string
	ID        string
	Plaintext []byte
}

// Record is one request projected to one tier.
type Record struct {
	Tier     string
	Resource map[string]any
	Spans    []Span
	Content  []Ref
}

// value returns the record as a decoded value for canonical serialisation.
func (r *Record) value() map[string]any {
	spans := make([]any, len(r.Spans))
	for i, s := range r.Spans {
		spans[i] = map[string]any{
			"name":                 s.Name,
			"start_time_unix_nano": s.StartTimeUnixNano,
			"attributes":           s.Attributes,
		}
	}
	out := map[string]any{
		"lineage.record.version": RecordVersion,
		"tier":                   r.Tier,
		"resource":               r.Resource,
		"spans":                  spans,
	}
	if len(r.Content) > 0 {
		refs := make([]any, len(r.Content))
		for i, c := range r.Content {
			refs[i] = map[string]any{
				"element": c.Element, "index": IntOf(int64(c.Index)),
				"id": c.ID, "sha256": c.SHA256, "uri": c.URI,
			}
		}
		out["content"] = refs
	}
	return out
}

// MarshalCanonical returns the record's canonical JSON (one record line without
// its newline). Its length is the record size.
func (r *Record) MarshalCanonical() ([]byte, error) {
	return Canonical(r.value())
}

// ErrMalformed marks a request whose spans lack something the projection needs.
var ErrMalformed = errors.New("malformed request")

func malformed(format string, a ...any) error {
	return fmt.Errorf("%w: %s", ErrMalformed, fmt.Sprintf(format, a...))
}

// Project projects the decoded spans of one request to tier. It returns the record
// and the blobs the record references, in reference order (a blob may repeat when
// several elements share a plaintext). The caller stores the blobs.
func Project(spans []Span, tier string) (*Record, []Blob, error) {
	if !ValidTier(tier) {
		return nil, nil, fmt.Errorf("unknown tier %q", tier)
	}
	resource, hspans, err := hoist(spans)
	if err != nil {
		return nil, nil, err
	}
	rec := &Record{Tier: tier, Resource: resource}
	if embedded(tier) {
		rec.Spans, err = embedOnce(hspans)
		return rec, nil, err
	}
	rec.Spans = make([]Span, len(hspans))
	for i, s := range hspans {
		if rec.Spans[i], err = stripContent(s); err != nil {
			return nil, nil, err
		}
	}
	tenant, ok := resource[attrTenantID]
	if !ok {
		return nil, nil, malformed("no %s", attrTenantID)
	}
	if _, ok := resource[attrRequestID]; !ok {
		return nil, nil, malformed("no %s", attrRequestID)
	}
	elems, err := extractContent(spans, true)
	if err != nil {
		return nil, nil, err
	}
	var blobs []Blob
	for _, el := range elems {
		if !holds(tier, el.element) {
			continue
		}
		ts, ok := tenant.(string)
		if !ok {
			return nil, nil, malformed("%s is not a string", attrTenantID)
		}
		plain, err := Canonical(el.value)
		if err != nil {
			return nil, nil, malformed("%s: %v", el.element, err)
		}
		psha := sha256Hex(plain)
		cid := ContentAddress(ts, psha)
		blobs = append(blobs, Blob{Tenant: ts, ID: cid, Plaintext: plain})
		rec.Content = append(rec.Content, Ref{
			Element: el.element, Index: el.index, ID: cid, SHA256: psha, URI: URI(ts, cid),
		})
	}
	return rec, blobs, nil
}

func sha256Hex(b []byte) string {
	h := sha256.Sum256(b)
	return hex.EncodeToString(h[:])
}

// ContentAddress is the content id of a plaintext within a tenant: the first 32
// hex digits of SHA-256("<tenant>|<hex SHA-256 of the plaintext>").
func ContentAddress(tenant, plaintextSHA256 string) string {
	return sha256Hex([]byte(tenant + "|" + plaintextSHA256))[:32]
}

// URIScheme prefixes every content URI.
const URIScheme = "lineage-content://"

// URI is the store URI of a content blob.
func URI(tenant, cid string) string { return URIScheme + tenant + "/" + cid }

func operation(s Span) any {
	if v, ok := s.Attributes[attrOperation]; ok {
		return v
	}
	return ""
}

func isOp(s Span, name string) bool { return pyEqual(operation(s), name) }

func copySpan(s Span) Span {
	return Span{Name: s.Name, StartTimeUnixNano: s.StartTimeUnixNano,
		Attributes: deepCopy(s.Attributes).(map[string]any)}
}

func hoist(spans []Span) (map[string]any, []Span, error) {
	res := map[string]any{}
	out := make([]Span, len(spans))
	for i, s := range spans {
		s = copySpan(s)
		for _, k := range hoisted {
			v, ok := s.Attributes[k]
			if !ok {
				continue
			}
			delete(s.Attributes, k)
			if prev, ok := res[k]; ok && !pyEqual(prev, v) {
				return nil, nil, malformed("%s differs across spans of one request", k)
			}
			res[k] = v
		}
		out[i] = s
	}
	return res, out, nil
}

func stripContent(s Span) (Span, error) {
	s = copySpan(s)
	a := s.Attributes
	for k := range a {
		if isContentKey(k) {
			delete(a, k)
		}
	}
	if _, ok := a[attrDocuments]; ok {
		list, err := documents(a)
		if err != nil {
			return s, err
		}
		kept := make([]any, len(list))
		for i, m := range list {
			id, ok1 := m["id"]
			score, ok2 := m["score"]
			if !ok1 || !ok2 {
				return s, malformed("%s item %d lacks id or score", attrDocuments, i)
			}
			kept[i] = map[string]any{"id": id, "score": score}
		}
		a[attrDocuments] = kept
	}
	return s, nil
}

// documents returns the retrieval documents of a span as a list of objects.
func documents(a map[string]any) ([]map[string]any, error) {
	list, ok := a[attrDocuments].([]any)
	if !ok {
		return nil, malformed("%s is not a list", attrDocuments)
	}
	out := make([]map[string]any, len(list))
	for i, d := range list {
		m, ok := d.(map[string]any)
		if !ok {
			return nil, malformed("%s item %d is not an object", attrDocuments, i)
		}
		out[i] = m
	}
	return out, nil
}

// passagesOf returns per document its content, or nil for a document without content: such
// a document keeps its id and score in the metadata and is marked absent here.
func passagesOf(docs []map[string]any) []any {
	out := make([]any, len(docs))
	for i, d := range docs {
		if c, ok := d["content"]; ok {
			out[i] = c
		}
	}
	return out
}

type element struct {
	element string
	index   int
	value   any
}

// listIndex returns the position of the first item of list equal to want, or -1.
func listIndex(list []any, want any) int {
	for i, x := range list {
		if pyEqual(x, want) {
			return i
		}
	}
	return -1
}

func origins(a map[string]any, required bool) ([]any, error) {
	v, ok := a[attrOrigin]
	if !ok {
		if required {
			return nil, malformed("chat span has no %s", attrOrigin)
		}
		return nil, nil
	}
	list, ok := v.([]any)
	if !ok {
		return nil, malformed("%s is not a list", attrOrigin)
	}
	return list, nil
}

// endUserMessage returns the position and the message of the end user in a chat span's
// input messages, or -1 when the origins name no end user.
func endUserMessage(msgs any, ors []any) (int, any, error) {
	idx := listIndex(ors, originEndUser)
	if idx < 0 {
		return -1, nil, nil
	}
	list, ok := msgs.([]any)
	if !ok || idx >= len(list) {
		return -1, nil, malformed("%s has no message at the end user's position", attrInputMessages)
	}
	return idx, list[idx], nil
}

// userValue is the end user's message as the user_turn element holds it: the text when the
// message is exactly one text part {"type": "text", "content": ...}, otherwise the whole
// list of parts, so that several parts and non-text parts are held and restored.
func userValue(msg any) (any, error) {
	m, ok := msg.(map[string]any)
	if !ok {
		return nil, malformed("the end user's message has no list of parts")
	}
	parts, ok := m["parts"].([]any)
	if !ok {
		return nil, malformed("the end user's message has no list of parts")
	}
	if len(parts) == 1 {
		if p, ok := parts[0].(map[string]any); ok && len(p) == 2 {
			_, hasType := p["type"]
			c, hasContent := p["content"]
			if hasType && hasContent && pyEqual(p["type"], "text") {
				return c, nil
			}
		}
	}
	return deepCopy(parts), nil
}

// userTurnOf returns the user_turn element of a request: the end user's message on the
// first chat span, or nil when that span has no end-user message.
func userTurnOf(spans []Span) (any, error) {
	for _, s := range spans {
		if !isOp(s, "chat") {
			continue
		}
		a := s.Attributes
		ors, err := origins(a, false)
		if err != nil {
			return nil, err
		}
		if listIndex(ors, originEndUser) < 0 {
			return nil, nil
		}
		msgs, ok := a[attrInputMessages]
		if !ok {
			return nil, malformed("chat span has no %s", attrInputMessages)
		}
		_, msg, err := endUserMessage(msgs, ors)
		if err != nil {
			return nil, err
		}
		return userValue(msg)
	}
	return nil, nil
}

func queryIsUserTurn(a map[string]any, userTurn any) bool {
	if userTurn == nil {
		return false
	}
	q, ok := a[attrQueryText]
	return ok && pyEqual(q, userTurn)
}

// dedupeMessages returns a copy of msgs with the end user's message replaced by a reference
// part, only when the user_turn element holds exactly that message.
func dedupeMessages(msgs any, ors []any, userTurn any) (any, error) {
	out := deepCopy(msgs)
	idx, msg, err := endUserMessage(out, ors)
	if err != nil || idx < 0 || userTurn == nil {
		return out, err
	}
	v, err := userValue(msg)
	if err != nil {
		return nil, err
	}
	if pyEqual(v, userTurn) {
		msg.(map[string]any)["parts"] = []any{map[string]any{"type": contentRefType, "element": ElementUserTurn}}
	}
	return out, nil
}

func required(a map[string]any, key string) (any, error) {
	v, ok := a[key]
	if !ok {
		return nil, malformed("span has no %s", key)
	}
	return v, nil
}

// opName is the span's operation when it is one whose content has named elements, else "".
func opName(s Span) string {
	for _, o := range []string{"chat", "retrieval", "execute_tool"} {
		if isOp(s, o) {
			return o
		}
	}
	return ""
}

// leftoverContent returns the content attributes of a span that its operation's named
// elements do not consume (documents as their per-document content), or nil.
func leftoverContent(a map[string]any, op string) (map[string]any, error) {
	used := consumed[op]
	out := map[string]any{}
	for k, v := range a {
		if isContentKey(k) && !used[k] && !(op == "chat" && strings.HasPrefix(k, varPrefix)) {
			out[k] = v
		}
	}
	if _, ok := a[attrDocuments]; ok && !used[attrDocuments] {
		docs, err := documents(a)
		if err != nil {
			return nil, err
		}
		for _, d := range docs {
			if _, ok := d["content"]; ok {
				out[attrDocuments] = passagesOf(docs)
				break
			}
		}
	}
	if len(out) == 0 {
		return nil, nil
	}
	return out, nil
}

// extractContent returns every content element of a request in span order. With dedupe,
// input messages carry a reference in place of the user's turn (when user_turn holds
// exactly that message) and a retrieval query equal to the user's turn is omitted.
func extractContent(spans []Span, dedupe bool) ([]element, error) {
	var out []element
	chatI, toolI := 0, 0
	userTurn, err := userTurnOf(spans)
	if err != nil {
		return nil, err
	}
	for si, s := range spans {
		a := s.Attributes
		op := opName(s)
		switch op {
		case "retrieval":
			if q, ok := a[attrQueryText]; ok && !(dedupe && queryIsUserTurn(a, userTurn)) {
				out = append(out, element{ElementRetrievalQuery, 0, q})
			}
			if _, err := required(a, attrDocuments); err != nil {
				return nil, err
			}
			docs, err := documents(a)
			if err != nil {
				return nil, err
			}
			out = append(out, element{ElementPassages, 0, passagesOf(docs)})
		case "chat":
			msgs, err := required(a, attrInputMessages)
			if err != nil {
				return nil, err
			}
			ors, err := origins(a, true)
			if err != nil {
				return nil, err
			}
			if chatI == 0 {
				idx, msg, err := endUserMessage(msgs, ors)
				if err != nil {
					return nil, err
				}
				if idx >= 0 {
					v, err := userValue(msg)
					if err != nil {
						return nil, err
					}
					out = append(out, element{ElementUserTurn, 0, v})
				}
			}
			pv := map[string]any{}
			for k, v := range a {
				if strings.HasPrefix(k, varPrefix) {
					pv[k[len(varPrefix):]] = v
				}
			}
			if len(pv) > 0 {
				out = append(out, element{ElementPromptVars, chatI, pv})
			}
			if v, ok := a[attrSystemInstr]; ok {
				out = append(out, element{ElementSystemInstructions, chatI, v})
			}
			if v, ok := a[attrToolDefs]; ok {
				out = append(out, element{ElementToolDefinitions, chatI, v})
			}
			in := msgs
			if dedupe {
				if in, err = dedupeMessages(msgs, ors, userTurn); err != nil {
					return nil, err
				}
			}
			out = append(out, element{ElementInputMessages, chatI, in})
			outMsgs, err := required(a, attrOutputMessages)
			if err != nil {
				return nil, err
			}
			out = append(out, element{ElementOutputMessages, chatI, outMsgs})
			chatI++
		case "execute_tool":
			args, err := required(a, attrToolArguments)
			if err != nil {
				return nil, err
			}
			res, err := required(a, attrToolResult)
			if err != nil {
				return nil, err
			}
			out = append(out, element{ElementToolArgs, toolI, args}, element{ElementToolResult, toolI, res})
			toolI++
		}
		rest, err := leftoverContent(a, op)
		if err != nil {
			return nil, err
		}
		if rest != nil {
			out = append(out, element{ElementSpanContent, si, rest})
		}
	}
	return out, nil
}

// embedOnce is the t2 projection: content stays in the spans, with the user's turn
// literal in the first call's input messages only.
func embedOnce(spans []Span) ([]Span, error) {
	userTurn, err := userTurnOf(spans)
	if err != nil {
		return nil, err
	}
	out := make([]Span, len(spans))
	chatI := 0
	for i, s := range spans {
		s = copySpan(s)
		a := s.Attributes
		switch {
		case isOp(s, "chat"):
			if chatI > 0 {
				msgs, err := required(a, attrInputMessages)
				if err != nil {
					return nil, err
				}
				ors, err := origins(a, true)
				if err != nil {
					return nil, err
				}
				if a[attrInputMessages], err = dedupeMessages(msgs, ors, userTurn); err != nil {
					return nil, err
				}
			}
			chatI++
		case isOp(s, "retrieval") && queryIsUserTurn(a, userTurn):
			delete(a, attrQueryText)
		}
		out[i] = s
	}
	return out, nil
}
