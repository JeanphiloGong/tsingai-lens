package credential

import (
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
)

// RandomID creates 32 cryptographically secure random bytes and converts them into a 64-character hexadecimal string
func RandomID() string {
	b := make([]byte, 32)
	if _, e := rand.Read(b); e != nil {
		panic(e)
	}

	return hex.EncodeToString(b)
}

// TokenHash turns an unpredictable session token into a digest for database lookup
func TokenHash(s string) string {
	h := sha256.Sum256([]byte(s))
	return hex.EncodeToString(h[:])
}
