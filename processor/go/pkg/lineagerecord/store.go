// SPDX-License-Identifier: Apache-2.0

package lineagerecord // import "github.com/srikar-kompella/request-lineage/processor/go/pkg/lineagerecord"

import (
	"crypto/aes"
	"crypto/cipher"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"errors"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"strings"
	"time"
)

// KeySize is the size of a tenant key in bytes (AES-256).
const KeySize = 32

// NonceSize is the AES-GCM nonce size in bytes.
const NonceSize = 12

// Store is the content tier on a local file system: one AES-256-GCM blob per
// content id, encrypted under a per-tenant key.
//
// Layout: <ContentDir>/<tenant>/<content id>.bin holds nonce || ciphertext || tag,
// with additional data "<tenant>|<content id>"; <KeyDir>/<tenant>.key holds the
// tenant's 32-byte key, created on first use. The nonce is the first 12 bytes of
// HMAC-SHA256(key, content id), so a blob is a deterministic function of its key
// and plaintext, and equal nonces occur only for equal plaintext under one key.
// Destroying a tenant's key file makes every blob of that tenant unreadable.
//
// Keys are read from disk on every Put and Get and never cached, so a key that is
// destroyed (tenant erasure) is never used again by a running process.
type Store struct {
	ContentDir string
	KeyDir     string
}

// Status values returned by Get.
const (
	StatusOK          = "ok"
	StatusMissingBlob = "missing_blob"
	StatusNoKey       = "no_key"
	StatusBadTag      = "bad_tag"
)

// checkName rejects a tenant or content id that would escape its directory.
func checkName(kind, s string) error {
	if s == "" || s == "." || s == ".." || strings.ContainsAny(s, "/\\\x00") {
		return fmt.Errorf("%w: %s %q cannot be used as a file name", ErrMalformed, kind, s)
	}
	return nil
}

// BlobPath is the file holding a content blob.
func (st *Store) BlobPath(tenant, cid string) string {
	return filepath.Join(st.ContentDir, tenant, cid+".bin")
}

// KeyPath is the file holding a tenant's key.
func (st *Store) KeyPath(tenant string) string {
	return filepath.Join(st.KeyDir, tenant+".key")
}

// TenantKey returns the tenant's key. With create it makes the key on first use
// with an exclusive create, so concurrent creators cannot end up with different
// keys; a reader that catches the file mid-write waits for all 32 bytes. Without
// create a missing key returns (nil, nil).
func (st *Store) TenantKey(tenant string, create bool) ([]byte, error) {
	if err := checkName("tenant", tenant); err != nil {
		return nil, err
	}
	p := st.KeyPath(tenant)
	if _, err := os.Stat(p); errors.Is(err, fs.ErrNotExist) {
		if !create {
			return nil, nil
		}
		if err := os.MkdirAll(st.KeyDir, 0o700); err != nil {
			return nil, err
		}
		f, err := os.OpenFile(p, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0o600)
		switch {
		case err == nil:
			k := make([]byte, KeySize)
			if _, err := rand.Read(k); err != nil {
				f.Close()
				return nil, err
			}
			if _, err := f.Write(k); err != nil {
				f.Close()
				return nil, err
			}
			if err := f.Sync(); err != nil {
				f.Close()
				return nil, err
			}
			if err := f.Close(); err != nil {
				return nil, err
			}
		case !errors.Is(err, fs.ErrExist):
			return nil, err
		}
	} else if err != nil {
		return nil, err
	}
	for i := 0; i < 200; i++ {
		k, err := os.ReadFile(p)
		if err != nil {
			return nil, err
		}
		if len(k) == KeySize {
			return k, nil
		}
		time.Sleep(10 * time.Millisecond)
	}
	return nil, fmt.Errorf("key file for tenant %s is not %d bytes", tenant, KeySize)
}

func aad(tenant, cid string) []byte { return []byte(tenant + "|" + cid) }

// Nonce is the deterministic nonce of a content id under a key.
func Nonce(key []byte, cid string) []byte {
	m := hmac.New(sha256.New, key)
	m.Write([]byte(cid))
	return m.Sum(nil)[:NonceSize]
}

// Seal returns the blob bytes for plaintext: nonce || ciphertext || tag.
func Seal(key []byte, tenant, cid string, plaintext []byte) ([]byte, error) {
	gcm, err := newGCM(key)
	if err != nil {
		return nil, err
	}
	nonce := Nonce(key, cid)
	out := make([]byte, 0, NonceSize+len(plaintext)+gcm.Overhead())
	out = append(out, nonce...)
	return gcm.Seal(out, nonce, plaintext, aad(tenant, cid)), nil
}

func newGCM(key []byte) (cipher.AEAD, error) {
	block, err := aes.NewCipher(key)
	if err != nil {
		return nil, err
	}
	return cipher.NewGCM(block)
}

// Put encrypts and stores a blob and returns its size in bytes. It is idempotent:
// an existing blob is left as it is.
func (st *Store) Put(tenant, cid string, plaintext []byte) (int, error) {
	if err := checkName("tenant", tenant); err != nil {
		return 0, err
	}
	if err := checkName("content id", cid); err != nil {
		return 0, err
	}
	p := st.BlobPath(tenant, cid)
	if fi, err := os.Stat(p); err == nil {
		return int(fi.Size()), nil
	}
	key, err := st.TenantKey(tenant, true)
	if err != nil {
		return 0, err
	}
	blob, err := Seal(key, tenant, cid, plaintext)
	if err != nil {
		return 0, err
	}
	dir := filepath.Dir(p)
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return 0, err
	}
	// A uniquely named temporary file and a rename, so concurrent writers of the
	// same blob never interleave and readers never see a partial blob.
	tmp, err := os.CreateTemp(dir, cid+".*.tmp")
	if err != nil {
		return 0, err
	}
	if _, err := tmp.Write(blob); err != nil {
		tmp.Close()
		os.Remove(tmp.Name())
		return 0, err
	}
	if err := tmp.Close(); err != nil {
		os.Remove(tmp.Name())
		return 0, err
	}
	if err := os.Rename(tmp.Name(), p); err != nil {
		os.Remove(tmp.Name())
		return 0, err
	}
	return len(blob), nil
}

// Get returns the plaintext of a blob and a status: ok, missing_blob, no_key or
// bad_tag. The error is set only for I/O failures.
func (st *Store) Get(tenant, cid string) ([]byte, string, error) {
	if err := checkName("tenant", tenant); err != nil {
		return nil, "", err
	}
	if err := checkName("content id", cid); err != nil {
		return nil, "", err
	}
	blob, err := os.ReadFile(st.BlobPath(tenant, cid))
	if errors.Is(err, fs.ErrNotExist) {
		return nil, StatusMissingBlob, nil
	} else if err != nil {
		return nil, "", err
	}
	key, err := st.TenantKey(tenant, false)
	if err != nil {
		return nil, "", err
	}
	if key == nil {
		return nil, StatusNoKey, nil
	}
	gcm, err := newGCM(key)
	if err != nil {
		return nil, "", err
	}
	if len(blob) < NonceSize {
		return nil, StatusBadTag, nil
	}
	plain, err := gcm.Open(nil, blob[:NonceSize], blob[NonceSize:], aad(tenant, cid))
	if err != nil {
		return nil, StatusBadTag, nil
	}
	return plain, StatusOK, nil
}
