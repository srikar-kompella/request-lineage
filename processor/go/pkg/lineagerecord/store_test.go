// SPDX-License-Identifier: Apache-2.0

package lineagerecord

import (
	"encoding/hex"
	"errors"
	"os"
	"path/filepath"
	"testing"
)

// Known answer from the reference (processor/crypto.py) with key bytes 0..31.
const (
	kaPlain = "{\"a\":null,\"b\":[1,2.5,\"hé\\n\"]}"
	kaCID   = "5805511df3eee1b4e44e856782846c6b"
	kaBlob  = "dba85031d3aed31f7da100d241d90c26680bfd262b5f05c7f6636ac20fd737ee62b63ed28c5be61c47ade1e9e0aa6810a7fcd99658da53f2731e"
)

func newStore(t *testing.T) *Store {
	d := t.TempDir()
	return &Store{ContentDir: filepath.Join(d, "content"), KeyDir: filepath.Join(d, "keys")}
}

func TestStoreMatchesReferenceKnownAnswer(t *testing.T) {
	st := newStore(t)
	if err := os.MkdirAll(st.KeyDir, 0o700); err != nil {
		t.Fatal(err)
	}
	key := make([]byte, KeySize)
	for i := range key {
		key[i] = byte(i)
	}
	if err := os.WriteFile(st.KeyPath("A"), key, 0o600); err != nil {
		t.Fatal(err)
	}
	if got := ContentAddress("A", sha256Hex([]byte(kaPlain))); got != kaCID {
		t.Fatalf("content id %s, want %s", got, kaCID)
	}
	n, err := st.Put("A", kaCID, []byte(kaPlain))
	if err != nil {
		t.Fatal(err)
	}
	blob, err := os.ReadFile(st.BlobPath("A", kaCID))
	if err != nil {
		t.Fatal(err)
	}
	if hex.EncodeToString(blob) != kaBlob || n != len(blob) {
		t.Fatalf("blob %x (%d), want %s", blob, n, kaBlob)
	}
	plain, status, err := st.Get("A", kaCID)
	if err != nil || status != StatusOK || string(plain) != kaPlain {
		t.Fatalf("Get = %q, %s, %v", plain, status, err)
	}
}

func TestStoreIdempotentTamperAndKeyDestruction(t *testing.T) {
	st := newStore(t)
	cid := ContentAddress("A", sha256Hex([]byte(`"hello"`)))
	for i := 0; i < 2; i++ {
		if _, err := st.Put("A", cid, []byte(`"hello"`)); err != nil {
			t.Fatal(err)
		}
	}
	entries, _ := os.ReadDir(filepath.Join(st.ContentDir, "A"))
	if len(entries) != 1 {
		t.Fatalf("%d files after two puts of one blob", len(entries))
	}
	key, err := os.ReadFile(st.KeyPath("A"))
	if err != nil || len(key) != KeySize {
		t.Fatalf("key file: %v, %d bytes", err, len(key))
	}
	if fi, _ := os.Stat(st.KeyPath("A")); fi.Mode().Perm() != 0o600 {
		t.Errorf("key file mode %v", fi.Mode().Perm())
	}
	p := st.BlobPath("A", cid)
	b, _ := os.ReadFile(p)
	b[len(b)-1] ^= 1
	if err := os.WriteFile(p, b, 0o600); err != nil {
		t.Fatal(err)
	}
	if _, status, _ := st.Get("A", cid); status != StatusBadTag {
		t.Errorf("tampered blob: %s", status)
	}
	if err := os.Remove(st.KeyPath("A")); err != nil {
		t.Fatal(err)
	}
	if _, status, _ := st.Get("A", cid); status != StatusNoKey {
		t.Errorf("destroyed key: %s", status)
	}
	if _, status, _ := st.Get("A", "00000000000000000000000000000000"); status != StatusMissingBlob {
		t.Errorf("missing blob: %s", status)
	}
}

func TestStoreRejectsPathTraversal(t *testing.T) {
	st := newStore(t)
	for _, tenant := range []string{"", "..", "a/b", `a\b`, "x\x00"} {
		if _, err := st.Put(tenant, "00", []byte("x")); !errors.Is(err, ErrMalformed) {
			t.Errorf("tenant %q: %v", tenant, err)
		}
	}
}
